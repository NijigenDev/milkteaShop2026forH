"""库存与流水的数据访问。

两条硬规矩，写在这里而不是散在业务层：

1. **任何数量变化都必须同时写一条 ``tbl_stock_ledger``**。库里的 A6 不变量是
   ``tbl_ingredient.qty_on_hand == SUM(tbl_stock_ledger.qty)``，`regression.sql`
   TC-12 会逐原料核对。所以这里不提供"只改数量"的方法 —— 只有
   :func:`apply_movement`，它两个动作一起做。
2. **流水方向的符号**：入库为正、出库为负。``ledger_type`` 只允许
   ``PURCHASE_IN`` / ``SALES_USE`` / ``LOSS``（DOM-04，``OPENING`` 属积分域不在此），
   而 ``ref_type`` 的取值受 ``ck_stock_ledger_ref_consistency`` 约束：
   ``PURCHASE`` 必须挂采购单、``ORDER`` 必须挂订单、``MANUAL`` 两个外键都必须为 NULL。
"""


def list_ingredients(s) -> list:
    return s.query(
        "SELECT ingredient_id, ingredient_code, ingredient_name, unit, spec, "
        "       qty_on_hand, reorder_point, target_level, moving_avg_cost, "
        "       is_sold_out, is_active "
        "  FROM tbl_ingredient ORDER BY ingredient_id"
    )


def get_ingredient(s, ingredient_id: int):
    rows = s.query(
        "SELECT ingredient_id, ingredient_code, ingredient_name, unit, spec, "
        "       qty_on_hand, reorder_point, target_level, moving_avg_cost, "
        "       is_sold_out, is_active "
        "  FROM tbl_ingredient WHERE ingredient_id = ?",
        (ingredient_id,),
    )
    return rows[0] if rows else None


def get_ingredient_for_update(s, ingredient_id: int):
    """加行级更新锁读取原料结存，避免实盘盘点计算 delta 时的 TOCTOU 丢更新。"""
    rows = s.query(
        "SELECT ingredient_id, ingredient_code, ingredient_name, unit, spec, "
        "       qty_on_hand, reorder_point, target_level, moving_avg_cost, "
        "       is_sold_out, is_active "
        "  FROM tbl_ingredient WITH (UPDLOCK, ROWLOCK) WHERE ingredient_id = ?",
        (ingredient_id,),
    )
    return rows[0] if rows else None


def list_alerts(s) -> list:
    """低于补货点的原料（建议进货量来自 ``dbo.fn_replenish_qty``）。

    第 10 周任务⑥：应用里自己算的业务量改由数据库函数提供。
    预警档位（``alert_level`` / ``alert_priority``）仍取视图 —— 那是分类展示，
    不是业务计算；数量口径已由函数统一（迁移前对账过 60/60 完全一致）。

    视图对**所有**原料都给出 ``alert_priority``（5 = 库存健康），所以这里必须
    过滤 —— 不过滤的话「补货预警」会变成一张 60 行的全量台账。
    """
    return s.query(
        "SELECT i.ingredient_id, i.ingredient_code, i.ingredient_name, i.unit, i.spec, "
        "       i.qty_on_hand, i.reorder_point, i.target_level, "
        "       dbo.fn_replenish_qty(i.ingredient_id) AS suggested_order_qty, "
        "       v.alert_level, v.alert_priority, i.is_sold_out "
        "  FROM tbl_ingredient AS i "
        "  JOIN vw_ingredient_reorder_alert AS v ON v.ingredient_id = i.ingredient_id "
        " WHERE v.alert_priority < 5 "
        " ORDER BY v.alert_priority, i.ingredient_id"
    )


def begin_business_write(s) -> None:
    """声明「本次改结存由流水解释」，让审计触发器跳过（ISSUE-027 决策 1 · 方案 B）。

    不这么做的话，``trg_ingredient_qty_audit`` 会把一次正常扣料当成"绕过入口的
    未登记变更"，在流水表里补一条 MANUAL 审计行。
    """
    s.execute("EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = 1;")


def end_business_write(s) -> None:
    """撤掉声明。异常路径下连接可能已不可用，清理失败不掩盖原始异常。"""
    try:
        s.execute("EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = NULL;")
    except Exception:  # noqa: BLE001
        pass


def apply_movement(s, ingredient_id: int, delta, ledger_type: str,
                   ref_type: str, remark: str = None,
                   purchase_order_id: int = None, order_id: int = None,
                   operator_id: int = None) -> None:
    """改库存 + 记流水，两件事必须同事务同调用。

    ``delta`` 带符号：入库为正、出库为负；流水里记的就是这个带符号值。
    """
    begin_business_write(s)
    try:
        s.execute(
            "UPDATE tbl_ingredient SET qty_on_hand = qty_on_hand + ? WHERE ingredient_id = ?",
            (delta, ingredient_id),
        )
        s.execute(
            "INSERT INTO tbl_stock_ledger "
            "    (ingredient_id, ledger_type, qty, ref_type, purchase_order_id, "
            "     order_id, operator_id, ledger_time, remark) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, SYSDATETIME(), ?)",
            (ingredient_id, ledger_type, delta, ref_type,
             purchase_order_id, order_id, operator_id, remark),
        )
    finally:
        end_business_write(s)


def ledger_drift(s) -> list:
    """对账用：返回 ``qty_on_hand != SUM(流水)`` 的原料（正常应为空列表）。"""
    return s.query(
        "SELECT i.ingredient_id, i.ingredient_name, i.qty_on_hand, "
        "       ISNULL(SUM(l.qty), 0) AS flow_total "
        "  FROM tbl_ingredient i "
        "  LEFT JOIN tbl_stock_ledger l ON l.ingredient_id = i.ingredient_id "
        " GROUP BY i.ingredient_id, i.ingredient_name, i.qty_on_hand "
        "HAVING i.qty_on_hand <> ISNULL(SUM(l.qty), 0) "
        " ORDER BY i.ingredient_id"
    )


def adjust_stock(s, ingredient_id, delta, reason, operator_id):
    """调用 ``dbo.usp_stock_adjust``：结存与流水在同一个事务里改。

    第 10 周任务⑥ 的落点 —— 报损原来是「service 里读结存 + DAO 里 UPDATE +
    INSERT 流水」三件事，现在收进一个存储过程：负库存、原因、操作员都在库内校验，
    并且用 ``UPDLOCK`` 把「读结存」和「写结存」之间的空窗关掉。

    返回过程的结果行：原料编号 / 调整前结存 / 调整量 / 调整后结存 / 流水类型 / 流水号。
    """
    return s.query_one(
        "EXEC dbo.usp_stock_adjust ?, ?, ?, ?",
        (ingredient_id, delta, reason, operator_id),
    )


def set_sold_out(s, ingredient_id: int, is_sold_out: bool) -> int:
    """切换原料的手工沽清标记（只改 ``is_sold_out``，不动 ``qty_on_hand``）。"""
    return s.execute(
        "UPDATE tbl_ingredient SET is_sold_out = ? WHERE ingredient_id = ?",
        (1 if is_sold_out else 0, ingredient_id),
    )


def list_ledger_history(
    s,
    ingredient_id=None,
    ledger_type=None,
    limit: int = 100,
    include_operator_name: bool = True,
) -> list:
    """查询近期库存变动流水，支持按原料与变动类型筛选（默认最多 100 条）。

    ``role_manager`` 拥有 ``tbl_employee`` 的 ``SELECT`` 权限，可直接关联展示操作人姓名；
    ``role_stocker`` 按最小权限原则未授予 ``tbl_employee`` 读取权限，调用方传
    ``include_operator_name=False`` 时不关联 ``tbl_employee``，避免触发 229 越权错误。
    """
    safe_limit = max(1, min(int(limit), 500))
    clauses = []
    params = [safe_limit]

    if ingredient_id is not None:
        clauses.append("l.ingredient_id = ?")
        params.append(int(ingredient_id))
    if ledger_type:
        clauses.append("l.ledger_type = ?")
        params.append(str(ledger_type))

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""

    if include_operator_name:
        operator_col = "e.employee_name AS operator_name"
        employee_join = "  LEFT JOIN tbl_employee e ON e.employee_id = l.operator_id "
    else:
        operator_col = "CAST(NULL AS NVARCHAR(20)) AS operator_name"
        employee_join = ""

    return s.query(
        "SELECT TOP (?) "
        "       l.ledger_id, l.ledger_time, l.ingredient_id, i.ingredient_code, "
        "       i.ingredient_name, i.unit, l.ledger_type, l.qty, l.ref_type, "
        "       l.purchase_order_id, l.order_id, po.purchase_no, l.operator_id, "
        "       " + operator_col + ", l.remark "
        "  FROM tbl_stock_ledger l "
        "  JOIN tbl_ingredient i ON i.ingredient_id = l.ingredient_id "
        "  LEFT JOIN tbl_purchase_order po ON po.purchase_order_id = l.purchase_order_id "
        + employee_join
        + where_sql
        + " ORDER BY l.ledger_time DESC, l.ledger_id DESC",
        tuple(params),
    )
