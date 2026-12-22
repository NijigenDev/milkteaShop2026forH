"""订单相关的读写。

本模块只负责「把 SQL 执行掉」，**事务由业务层提交**（``Session.commit()``）。
"""

# 自营网单没有收银员，但 tbl_order_header.cashier_id 是 NOT NULL。
# v1.0 的取舍：记到「系统收银台」这个固定员工上，并在文档里登记为已知边界
# （见 project/app/README.md §5）；正解是把下单封装成存储过程，第 11—12 周再做。
SYSTEM_CASHIER_ID = 2  # E002 李娜，岗位 CASHIER


def calc_discount(s, member_id, amount, coupon_id=None):
    """调用 ``dbo.fn_discount_amount`` 算折扣（第 10 周任务⑥ 的落点）。

    规则在数据库函数里：券面额 / 满 30 减 3 与满 50 减 8 / 会员再减 1 元，
    三档取优（券与满减不叠加），且不超过订单金额。应用只传参数、不重算。
    """
    row = s.query_one(
        "SELECT CAST(dbo.fn_discount_amount(?, ?, ?) AS DECIMAL(10, 2))",
        (member_id, amount, coupon_id),
    )
    return row[0] if row and row[0] is not None else 0


def next_sequence(s, business_date: str):
    """取当日的下一个流水号与取餐号；带 UPDLOCK/HOLDLOCK 串行化并发下单。"""
    row = s.query_one(
        """
        SELECT ISNULL(MAX(CAST(RIGHT(order_no, 4) AS INT)), 0) + 1 AS next_seq,
               ISNULL(MAX(pickup_no), 0) + 1 AS next_pickup
        FROM tbl_order_header WITH (UPDLOCK, HOLDLOCK)
        WHERE business_date = ?
        """,
        (business_date,),
    )
    return int(row[0]), int(row[1])


def insert_header(s, order_no, business_date, pickup_no, member_id,
                  discount_amount, amount_due, amount_paid, pay_method,
                  pay_status, order_status, cashier_id=None, coupon_id=None) -> int:
    row = s.query_one(
        """
        DECLARE @out TABLE (order_id INT);
        INSERT INTO tbl_order_header
            (order_no, business_date, pickup_no, member_id, coupon_id,
             discount_amount, amount_due, amount_paid, pay_method, pay_status,
             order_status, order_time, cashier_id)
        OUTPUT INSERTED.order_id INTO @out (order_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, SYSDATETIME(), ?);
        SELECT order_id FROM @out;
        """,
        (
            order_no, business_date, pickup_no, member_id, coupon_id,
            discount_amount, amount_due, amount_paid, pay_method, pay_status,
            order_status,
            cashier_id if cashier_id is not None else SYSTEM_CASHIER_ID,
        ),
    )
    return int(row[0])


def detach_coupon(s, order_id: int) -> int:
    """把订单上的券解绑（``coupon_id`` 置空）。退券前必须先做这一步。

    ``uq_order_header_coupon`` 是过滤唯一索引：券退回 ``UNUSED`` 但仍挂在这张
    单上时，下一单再用同一张券会撞唯一索引。
    """
    return s.execute(
        """
        UPDATE tbl_order_header
           SET coupon_id = NULL
         WHERE order_id = ? AND coupon_id IS NOT NULL
        """,
        (order_id,),
    )


def insert_detail(s, order_id, line_no, product_id, qty, unit_price,
                  cup_spec_id, sugar_spec_id, ice_spec_id, subtotal) -> int:
    row = s.query_one(
        """
        DECLARE @out TABLE (order_detail_id INT);
        INSERT INTO tbl_order_detail
            (order_id, line_no, product_id, qty, unit_price,
             cup_spec_id, sugar_spec_id, ice_spec_id, subtotal)
        OUTPUT INSERTED.order_detail_id INTO @out (order_detail_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        SELECT order_detail_id FROM @out;
        """,
        (order_id, line_no, product_id, qty, unit_price,
         cup_spec_id, sugar_spec_id, ice_spec_id, subtotal),
    )
    return int(row[0])


def insert_topping(s, order_detail_id, topping_id, qty, unit_extra_price) -> None:
    s.execute(
        """
        INSERT INTO tbl_order_detail_topping
            (order_detail_id, topping_id, qty, unit_extra_price)
        VALUES (?, ?, ?, ?)
        """,
        (order_detail_id, topping_id, qty, unit_extra_price),
    )


def recipe_usage(s, product_id: int, cup_spec_id: int, sugar_spec_id: int) -> list:
    """某商品在「某杯型 + 某糖度」下的原料用量。

    ``tbl_recipe.sugar_spec_id IS NULL`` 表示该原料用量与糖度无关（第 5 周 ER 图 §1.4
    登记的语义），因此取「糖度专有行 ∪ NULL 行」。实测这两类行的 (商品,杯型,原料)
    互不重叠，不会重复计量。
    """
    return s.query(
        """
        SELECT ingredient_id, SUM(qty) AS qty
        FROM tbl_recipe
        WHERE product_id = ?
          AND cup_spec_id = ?
          AND (sugar_spec_id = ? OR sugar_spec_id IS NULL)
        GROUP BY ingredient_id
        """,
        (product_id, cup_spec_id, sugar_spec_id),
    )


def deduct_ingredient(s, ingredient_id: int, qty) -> int:
    return s.execute(
        "UPDATE tbl_ingredient SET qty_on_hand = qty_on_hand - ? WHERE ingredient_id = ?",
        (qty, ingredient_id),
    )


def insert_stock_ledger(s, ingredient_id, qty, order_id, operator_id=None) -> None:
    """销售耗用流水：``qty`` 传负数表示出库，与既有台账口径一致。"""
    s.execute(
        """
        INSERT INTO tbl_stock_ledger
            (ingredient_id, ledger_type, qty, ref_type, order_id,
             operator_id, ledger_time, remark)
        VALUES (?, 'SALES_USE', ?, 'ORDER', ?, ?, SYSDATETIME(), ?)
        """,
        (ingredient_id, qty, order_id, operator_id, "网单销售耗用"),
    )


def insert_points(s, member_id, order_id, point_change) -> None:
    s.execute(
        """
        INSERT INTO tbl_points_ledger
            (member_id, point_type, point_change, order_id, change_time)
        VALUES (?, 'EARN', ?, ?, SYSDATETIME())
        """,
        (member_id, point_change, order_id),
    )


def today(s) -> str:
    """取数据库当天的业务日（'YYYY-MM-DD'），与业务日口径保持一处来源。"""
    return s.query_one(
        "SELECT CONVERT(char(10), CAST(SYSDATETIME() AS date), 120)"
    )[0]


def list_active_queue(s, limit: int = 20) -> list:
    """工作台队列：还没走完的订单及其饮品明细、规格与加料，按 order_id 先进先出。

    仅访问 role_maker 已获 SELECT 授权的表（tbl_order_header / tbl_order_detail /
    tbl_order_detail_topping / tbl_product / tbl_spec_option / tbl_topping），
    不触碰会员隐私表、员工表、原料表或 vw_order_detail_full。
    """
    return s.query(
        """
        WITH active_orders AS (
            SELECT TOP (?) order_id, order_no, pickup_no, order_status, order_time,
                   amount_paid
            FROM tbl_order_header
            WHERE order_status IN ('PENDING', 'MAKING', 'READY')
            ORDER BY order_id
        ),
        topping_agg AS (
            SELECT
                odt.order_detail_id,
                CAST(
                    STRING_AGG(
                        CASE
                            WHEN odt.qty > 1 THEN CONCAT(t.topping_name, N'×', odt.qty)
                            ELSE CAST(t.topping_name AS NVARCHAR(40))
                        END,
                        N'、'
                    ) WITHIN GROUP (ORDER BY odt.od_topping_id)
                    AS NVARCHAR(200)
                ) AS topping_summary
            FROM tbl_order_detail_topping odt
            JOIN tbl_order_detail d ON d.order_detail_id = odt.order_detail_id
            JOIN active_orders ao ON ao.order_id = d.order_id
            JOIN tbl_topping t ON t.topping_id = odt.topping_id
            GROUP BY odt.order_detail_id
        )
        SELECT
            ao.order_id,
            ao.order_no,
            ao.pickup_no,
            ao.order_status,
            ao.order_time,
            ao.amount_paid,
            d.line_no,
            p.product_name,
            d.qty,
            cup.spec_name AS cup_spec,
            sugar.spec_name AS sugar_spec,
            ice.spec_name AS ice_spec,
            ta.topping_summary
        FROM active_orders ao
        LEFT JOIN tbl_order_detail d ON d.order_id = ao.order_id
        LEFT JOIN tbl_product p ON p.product_id = d.product_id
        LEFT JOIN tbl_spec_option cup ON cup.spec_option_id = d.cup_spec_id
        LEFT JOIN tbl_spec_option sugar ON sugar.spec_option_id = d.sugar_spec_id
        LEFT JOIN tbl_spec_option ice ON ice.spec_option_id = d.ice_spec_id
        LEFT JOIN topping_agg ta ON ta.order_detail_id = d.order_detail_id
        ORDER BY ao.order_id, d.line_no, d.order_detail_id
        """,
        (limit,),
    )


def get_status(s, order_id: int):
    row = s.query_one(
        "SELECT order_status FROM tbl_order_header WHERE order_id = ?", (order_id,)
    )
    return row[0] if row else None


def get_order_brief(s, order_id: int):
    """取订单对外展示单号与取餐号；不存在返回 None。"""
    return s.query_one(
        "SELECT order_no, pickup_no FROM tbl_order_header WHERE order_id = ?",
        (order_id,),
    )


def update_status(s, order_id: int, status: str, expected_status: str = None) -> int:
    if expected_status is not None:
        return s.execute(
            "SET NOCOUNT OFF; UPDATE tbl_order_header SET order_status = ? "
            "WHERE order_id = ? AND order_status = ?",
            (status, order_id, expected_status),
        )
    return s.execute(
        "SET NOCOUNT OFF; UPDATE tbl_order_header SET order_status = ? WHERE order_id = ?",
        (status, order_id),
    )


# ── 订单取消（v1.0，仅 PENDING）────────────────────────────────────────
def get_for_cancel(s, order_id: int):
    """取取消所需的订单快照；不存在返回 None。

    返回 ``(member_id, order_status, coupon_id, order_no)``。
    """
    return s.query_one(
        """
        SELECT member_id, order_status, coupon_id, order_no
        FROM tbl_order_header
        WHERE order_id = ?
        """,
        (order_id,),
    )


def list_sales_moves(s, order_id: int) -> list:
    """该单实际写下的销售耗用流水 ``[(ingredient_id, qty)]``，qty 为负数。"""
    return s.query(
        """
        SELECT ingredient_id, qty
        FROM tbl_stock_ledger
        WHERE order_id = ? AND ledger_type = 'SALES_USE'
        ORDER BY ingredient_id
        """,
        (order_id,),
    )


def sum_earned_points(s, order_id: int):
    """该单累计获得的积分（EARN 合计）；没有则 0。"""
    return s.query_one(
        """
        SELECT ISNULL(SUM(point_change), 0)
        FROM tbl_points_ledger
        WHERE order_id = ? AND point_type = 'EARN'
        """,
        (order_id,),
    )[0]


def insert_points_revoke(s, member_id: int, order_id: int, point_change) -> None:
    """订单取消扣回积分：``point_change`` 传负数。"""
    s.execute(
        """
        INSERT INTO tbl_points_ledger
            (member_id, point_type, point_change, order_id, change_time)
        VALUES (?, 'REVOKE', ?, ?, SYSDATETIME())
        """,
        (member_id, point_change, order_id),
    )


def coupon_is_used(s, coupon_id: int) -> bool:
    """券是否已核销（``status = 'USED'`` 或 ``used_time`` 非空）。"""
    row = s.query_one(
        """
        SELECT CASE WHEN status = 'USED' OR used_time IS NOT NULL THEN 1 ELSE 0 END
        FROM tbl_coupon
        WHERE coupon_id = ?
        """,
        (coupon_id,),
    )
    return bool(row and row[0])


def mark_cancelled(s, order_id: int) -> int:
    """置为已取消 —— 带状态前置条件，避免与制作台的推进互相覆盖。"""
    # 显式 SET NOCOUNT OFF 兜底，保证 cursor.rowcount 反映真实受影响行数
    return s.execute(
        """
        SET NOCOUNT OFF;
        UPDATE tbl_order_header
        SET order_status = 'CANCELLED'
        WHERE order_id = ? AND order_status = 'PENDING'
        """,
        (order_id,),
    )


# ── P-2 存储过程调用（ISSUE-021 / ISSUE-026）──────────────────────────


def exec_create_order(s, member_id, cashier_id, coupon_id, items_json: str):
    """调用 ``dbo.usp_create_order``（WITH EXECUTE AS OWNER）原子下单。

    受限角色（``role_cashier`` / ``role_manager``）仅凭 ``EXECUTE`` 即可执行，
    内部按统一锁序与升序 ``UPDLOCK`` 扣料并写流水。
    """
    return s.query_one(
        "EXEC dbo.usp_create_order @member_id = ?, @cashier_id = ?, "
        "@coupon_id = ?, @items_json = ?",
        (member_id, cashier_id, coupon_id, items_json),
    )


def exec_cancel_order(s, order_id: int, member_id=None):
    """调用 ``dbo.usp_cancel_order``（WITH EXECUTE AS OWNER）原子取消待制作订单。

    受限角色（``role_cashier`` / ``role_maker`` / ``role_manager``）仅凭 ``EXECUTE``
    即可完成状态翻转、退券、升序回冲库存与扣回积分。
    """
    return s.query_one(
        "EXEC dbo.usp_cancel_order @order_id = ?, @member_id = ?",
        (order_id, member_id),
    )
