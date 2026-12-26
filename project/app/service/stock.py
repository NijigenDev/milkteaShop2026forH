"""库存查询与调整（课程任务④的"库存查询调整"）。

**调整库存不是"改一个数"，是记一笔账。** 数据库里的 A6 不变量是
``qty_on_hand = SUM(tbl_stock_ledger.qty)``，``regression.sql`` TC-12 逐原料核对，
所以每次调整都走 :func:`dao.stock_dao.apply_movement`：改数量与写流水一次性完成。

``ledger_type`` 只能取 DOM-04 的三个值（``PURCHASE_IN`` / ``SALES_USE`` / ``LOSS``）：

* **收货入库** → ``PURCHASE_IN`` + ``ref_type='PURCHASE'``（必须挂采购单），正数；
* **报损** → ``LOSS`` + ``ref_type='MANUAL'``（两个外键都为空），负数；
* **实盘盘点** → 复用 ``dbo.usp_stock_adjust``：正向盘盈写 ``PURCHASE_IN + MANUAL``，
  负向盘亏写 ``LOSS + MANUAL``，整批在同一数据库事务内原子提交。
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from config import db_user_for
from dao import db, order_dao, purchase_dao, stock_dao
from dao.errors import DaoError
from service.errors import BusinessRuleViolation, NotFound, PermissionDenied, ValidationError

ROLES = ("STOCKER", "MANAGER")

# 对齐 tbl_purchase_order_detail 的 DECIMAL(12,3) / DECIMAL(12,4) 精度上限
_MAX_QTY = Decimal("999999999.999")
_MAX_UNIT_PRICE = Decimal("99999999.9999")

LEDGER_TYPE_LABELS = {
    "PURCHASE_IN": "采购入库",
    "SALES_USE": "销售扣料",
    "LOSS": "报损出库",
    "CANCEL_BACK": "取消回冲",
}


def _require_stock(role: str) -> None:
    if role not in ROLES:
        raise PermissionDenied("库存只有库管员（或店长）可以调整")


def _positive_qty(text, field: str = "数量") -> Decimal:
    try:
        qty = Decimal(str(text).strip())
    except (InvalidOperation, AttributeError, ValueError):
        raise ValidationError("%s必须是数字" % field)
    if not qty.is_finite():
        raise ValidationError("%s必须是有效数字" % field)
    if qty <= 0:
        raise ValidationError("%s必须大于 0" % field)
    if qty > _MAX_QTY:
        raise ValidationError("%s超出允许范围（最大 %s）" % (field, _MAX_QTY))
    if qty != qty.quantize(Decimal("0.001")):
        raise ValidationError("%s最多保留 3 位小数" % field)
    return qty


def _non_negative_qty(text, field: str = "实盘数量") -> Decimal:
    if text is None or str(text).strip() == "":
        raise ValidationError("%s不能为空" % field)
    try:
        qty = Decimal(str(text).strip())
    except (InvalidOperation, AttributeError, ValueError):
        raise ValidationError("%s必须是数字" % field)
    if not qty.is_finite():
        raise ValidationError("%s必须是有效数字" % field)
    if qty < 0:
        raise ValidationError("%s不能小于 0" % field)
    if qty > _MAX_QTY:
        raise ValidationError("%s超出允许范围（最大 %s）" % (field, _MAX_QTY))
    if qty != qty.quantize(Decimal("0.001")):
        raise ValidationError("%s最多保留 3 位小数" % field)
    return qty


_STOCKTAKE_REMARK_PREFIX = "[实盘盘点]"
_MAX_STOCKTAKE_REMARK_LEN = 200


def _build_stocktake_remark(default_remark: str, row_remark: str, ingredient_name: str) -> str:
    """合并统一盘点说明与行级备注，附加 ``[实盘盘点]`` 前缀并校验 200 字符上限。"""
    base = (default_remark or "").strip()
    detail = (row_remark or "").strip()
    if base and detail:
        body = "%s；%s" % (base, detail)
    else:
        body = detail or base
    if not body:
        raise ValidationError(
            "原料「%s」缺少盘点原因，请填写统一盘点说明或行级备注" % ingredient_name
        )
    if body.startswith(_STOCKTAKE_REMARK_PREFIX):
        full = body
    else:
        full = "%s %s" % (_STOCKTAKE_REMARK_PREFIX, body)
    if len(full) > _MAX_STOCKTAKE_REMARK_LEN:
        raise ValidationError(
            "原料「%s」的盘点原因（含前缀）不能超过 %d 个字符"
            % (ingredient_name, _MAX_STOCKTAKE_REMARK_LEN)
        )
    return full


def _non_negative_price(text, field: str = "单价") -> Decimal:
    try:
        price = Decimal(str(text).strip())
    except (InvalidOperation, AttributeError, ValueError):
        raise ValidationError("%s必须是数字" % field)
    if not price.is_finite():
        raise ValidationError("%s必须是有效数字" % field)
    if price < 0:
        raise ValidationError("%s不能小于 0" % field)
    if price > _MAX_UNIT_PRICE:
        raise ValidationError("%s超出允许范围（最大 %s）" % (field, _MAX_UNIT_PRICE))
    if price != price.quantize(Decimal("0.0001")):
        raise ValidationError("%s最多保留 4 位小数" % field)
    return price


def _attention_rank(row) -> int:
    """原料列表的排序权重：越需要处理越靠前。

    0 停用 / 1 手工沽清 / 2 结存低于补货点 / 3 正常。
    库管员打开页面第一眼该看到的是这几类，而不是 60 条按编码排的原料。
    """
    if not row[10]:
        return 0
    if row[9]:
        return 1
    if (row[5] or 0) < (row[6] or 0):
        return 2
    return 3


def _parse_optional_int(value):
    """解析可选正整数筛选参数，返回 ``(parsed_value, is_invalid)``。"""
    if value is None:
        return None, False
    text = str(value).strip()
    if not text:
        return None, False
    try:
        parsed = int(text)
    except ValueError:
        return None, True
    if parsed <= 0:
        return None, True
    return parsed, False


def _parse_optional_ledger_type(value):
    """解析可选流水类型筛选参数，返回 ``(parsed_value, is_invalid)``。"""
    if value is None:
        return None, False
    text = str(value).strip().upper()
    if not text:
        return None, False
    if text in LEDGER_TYPE_LABELS:
        return text, False
    return None, True


def overview(
    role: str,
    ledger_ingredient_id=None,
    ledger_type=None,
    ledger_limit: int = 100,
) -> dict:
    """库存查询：原料全量 + 低于补货点的预警 + 人工沽清清单 + 待收货明细 + 库存流水。"""
    _require_stock(role)
    parsed_ing_id, invalid_ing_id = _parse_optional_int(ledger_ingredient_id)
    parsed_type, invalid_type = _parse_optional_ledger_type(ledger_type)
    ledger_filter_warnings = []
    if invalid_ing_id:
        ledger_filter_warnings.append("流水原料筛选参数无效，已展示全部原料流水")
    if invalid_type:
        ledger_filter_warnings.append("流水变动类型参数无效，已展示全部类型流水")

    with db.open_session(db_user_for(role)) as s:
        ingredients = list(stock_dao.list_ingredients(s))
        ingredients.sort(key=lambda r: (_attention_rank(r), r[1]))
        all_alerts = list(stock_dao.list_alerts(s))
        low_stock_alerts = [a for a in all_alerts if a[10] < 4]
        manual_sold_out = [a for a in all_alerts if a[10] == 4]
        open_lines = purchase_dao.list_open_lines(s)
        drift = stock_dao.ledger_drift(s)
        ledger_history = list(
            stock_dao.list_ledger_history(
                s,
                ingredient_id=parsed_ing_id,
                ledger_type=parsed_type,
                limit=ledger_limit,
                include_operator_name=(role == "MANAGER"),
            )
        )
        if role == "MANAGER":
            suppliers = list(purchase_dao.list_active_suppliers(s))
            preferred_suppliers = purchase_dao.list_preferred_suppliers(s)
        else:
            suppliers = []
            preferred_suppliers = {}

    in_transit_by_ingredient = {}
    for line in open_lines:
        if line[3] not in ("ORDERED", "PARTIAL"):
            continue
        ing_id = int(line[4])
        entry = in_transit_by_ingredient.setdefault(
            ing_id,
            {"purchase_nos": [], "qty_remaining": Decimal("0")},
        )
        if line[2] not in entry["purchase_nos"]:
            entry["purchase_nos"].append(line[2])
        entry["qty_remaining"] += Decimal(str(line[10]))

    ingredient_costs = {row[0]: row[8] for row in ingredients}
    return {
        "ingredients": ingredients,
        "alerts": all_alerts,
        "low_stock_alerts": low_stock_alerts,
        "manual_sold_out": manual_sold_out,
        "open_lines": open_lines,
        "drift": drift,
        "suppliers": suppliers,
        "preferred_suppliers": preferred_suppliers,
        "ingredient_costs": ingredient_costs,
        "in_transit_by_ingredient": in_transit_by_ingredient,
        "ledger_history": ledger_history,
        "ledger_filters": {
            "ingredient_id": parsed_ing_id,
            "ledger_type": parsed_type or "",
        },
        "ledger_filter_warnings": ledger_filter_warnings,
        "ledger_type_labels": LEDGER_TYPE_LABELS,
    }


def create_purchase_orders_from_alerts(
    role: str,
    ordered_by: int,
    items: list,
    order_date=None,
) -> list:
    """店长按供应商分组将勾选的低库存预警转化为 ``ORDERED`` 采购单（单事务原子提交）。

    每条 ``item`` 需包含 ``ingredient_id`` / ``supplier_id`` / ``qty_ordered`` / ``unit_price``。
    任一校验失败都会直接抛异常并回滚整个事务，确保不会留下半成品采购单。
    """
    if role != "MANAGER":
        raise PermissionDenied("只有店长可以生成采购单")
    if not items:
        raise ValidationError("请至少勾选一条低库存原料")

    normalized = []
    seen_per_supplier = set()
    for raw in items:
        try:
            ingredient_id = int(raw.get("ingredient_id"))
        except (TypeError, ValueError, AttributeError):
            raise ValidationError("勾选的原料编号无效")

        raw_supplier = raw.get("supplier_id")
        if raw_supplier is None or str(raw_supplier).strip() == "":
            raise ValidationError("请为所有勾选原料选择供应商")
        try:
            supplier_id = int(raw_supplier)
        except (TypeError, ValueError):
            raise ValidationError("所选供应商无效")

        qty_ordered = _positive_qty(raw.get("qty_ordered"), "采购数量")
        unit_price = _non_negative_price(raw.get("unit_price"), "单价")

        pair = (supplier_id, ingredient_id)
        if pair in seen_per_supplier:
            raise ValidationError("同一供应商的采购单中不能包含重复原料")
        seen_per_supplier.add(pair)

        normalized.append(
            {
                "ingredient_id": ingredient_id,
                "supplier_id": supplier_id,
                "qty_ordered": qty_ordered,
                "unit_price": unit_price,
            }
        )

    created = []
    with db.open_session(db_user_for(role)) as s:
        if order_date is None:
            target_date = date.fromisoformat(str(order_dao.today(s)))
        elif isinstance(order_date, str):
            target_date = date.fromisoformat(order_date)
        else:
            target_date = order_date

        supplier_cache = {}
        ingredient_names = {}
        grouped = {}
        for item in normalized:
            ing = stock_dao.get_ingredient(s, item["ingredient_id"])
            if ing is None:
                raise NotFound("原料不存在")
            if not ing[10]:
                raise BusinessRuleViolation("原料「%s」已停用，无法生成采购单" % ing[2])
            ingredient_names[item["ingredient_id"]] = ing[2]

            sid = item["supplier_id"]
            if sid not in supplier_cache:
                sup = purchase_dao.get_supplier(s, sid)
                if sup is None or not sup[3]:
                    raise ValidationError("所选供应商不存在或已停用")
                supplier_cache[sid] = sup[2]

            grouped.setdefault(sid, []).append(item)

        # 检查本次勾选原料是否已有 ORDERED / PARTIAL 在途采购单，供调用方明确提示
        open_rows = purchase_dao.list_open_orders_by_ingredients(
            s, [item["ingredient_id"] for item in normalized]
        )
        in_transit_map = {}
        for ing_id, po_no, _status, qty_rem in open_rows:
            entry = in_transit_map.setdefault(
                int(ing_id),
                {"purchase_nos": [], "qty_remaining": Decimal("0")},
            )
            if po_no not in entry["purchase_nos"]:
                entry["purchase_nos"].append(po_no)
            entry["qty_remaining"] += Decimal(str(qty_rem))

        for sid, group_items in grouped.items():
            purchase_no = purchase_dao.next_purchase_no(s, order_date=target_date)
            po_id = purchase_dao.create_purchase_order(
                s,
                purchase_no=purchase_no,
                supplier_id=sid,
                order_date=target_date,
                ordered_by=ordered_by,
            )
            group_warnings = []
            for item in group_items:
                purchase_dao.add_purchase_order_detail(
                    s,
                    purchase_order_id=po_id,
                    ingredient_id=item["ingredient_id"],
                    qty_ordered=item["qty_ordered"],
                    unit_price=item["unit_price"],
                )
                existing = in_transit_map.get(item["ingredient_id"])
                if existing:
                    group_warnings.append(
                        {
                            "ingredient_id": item["ingredient_id"],
                            "ingredient_name": ingredient_names[item["ingredient_id"]],
                            "purchase_nos": list(existing["purchase_nos"]),
                            "qty_remaining": existing["qty_remaining"],
                        }
                    )
            created.append(
                {
                    "purchase_order_id": po_id,
                    "purchase_no": purchase_no,
                    "supplier_id": sid,
                    "supplier_name": supplier_cache[sid],
                    "line_count": len(group_items),
                    "in_transit_warnings": group_warnings,
                }
            )
        s.commit()

    return created


def receive(role: str, staff_id, detail_id, qty) -> dict:
    """按采购单收货：写 ``PURCHASE_IN`` 流水，正数。"""
    _require_stock(role)
    qty = _positive_qty(qty, "收货数量")
    try:
        detail_id = int(detail_id)
    except (TypeError, ValueError):
        raise ValidationError("采购明细无效")

    with db.open_session(db_user_for(role)) as s:
        line = purchase_dao.get_line(s, detail_id)
        if line is None:
            raise NotFound("采购明细不存在")
        (_, purchase_order_id, ingredient_id, ingredient_name,
         unit, _, _, remaining, order_status) = line
        if order_status == "CANCELLED":
            raise BusinessRuleViolation("该采购单已取消，不能继续收货")
        if order_status == "ACCEPTED":
            raise BusinessRuleViolation("该采购单已验收结案，不能重复收货")
        remaining = Decimal(str(remaining))
        if qty > remaining:
            raise BusinessRuleViolation(
                "「%s」本单还差 %s%s，不能收 %s%s"
                % (ingredient_name, remaining, unit, qty, unit)
            )

        updated = purchase_dao.add_received(s, detail_id, qty)
        if updated != 1:
            raise BusinessRuleViolation("该采购明细已被其他操作更新，请刷新后重试")
        stock_dao.apply_movement(
            s,
            ingredient_id=ingredient_id,
            delta=qty,
            ledger_type="PURCHASE_IN",
            ref_type="PURCHASE",
            purchase_order_id=purchase_order_id,
            remark="按采购单收货 %d" % purchase_order_id,
            operator_id=staff_id,
        )
        finished = purchase_dao.count_open_lines(s, purchase_order_id) == 0
        if finished:
            purchase_dao.mark_order_received(s, purchase_order_id, staff_id)
        s.commit()

    return {
        "ingredient_name": ingredient_name,
        "qty": qty,
        "unit": unit,
        "order_closed": finished,
    }


def loss(role: str, staff_id, ingredient_id, qty, remark) -> dict:
    """报损：写 ``LOSS`` 流水，负数。"""
    _require_stock(role)
    qty = _positive_qty(qty, "报损数量")
    remark = (remark or "").strip()
    if not remark:
        # week1 §3.4：报损登记的意义就在于"有人负责、有原因可查"
        raise ValidationError("报损必须填写原因")
    try:
        ingredient_id = int(ingredient_id)
    except (TypeError, ValueError):
        raise ValidationError("原料无效")

    with db.open_session(db_user_for(role)) as s:
        row = stock_dao.get_ingredient(s, ingredient_id)
        if row is None:
            raise NotFound("原料不存在")
        name, unit, on_hand = row[2], row[3], Decimal(str(row[5]))
        if Decimal(str(qty)) > on_hand:
            raise BusinessRuleViolation(
                "「%s」当前只有 %s%s，报损 %s%s 会变成负库存"
                % (name, on_hand, unit, qty, unit)
            )

        # 第 10 周任务⑥：结存与流水交给 dbo.usp_stock_adjust 一起改
        # （库内用 UPDLOCK 读结存，关掉「读到 4418.9、两个会话各扣 3000」这种空窗）。
        stock_dao.adjust_stock(s, ingredient_id, -Decimal(str(qty)), remark, staff_id)
        s.commit()

    return {"ingredient_name": name, "qty": qty, "unit": unit, "remark": remark}


def stocktake(role: str, staff_id, items: list, default_remark: str = "") -> dict:
    """实盘盘点批量双向调账：在单一事务内复用 ``dbo.usp_stock_adjust``。

    每条 ``item`` 包含 ``ingredient_id``、``actual_qty`` 与可选 ``remark``。
    在事务内读取最新账面结存并按 ``delta = actual_qty - qty_on_hand`` 重算差值：
      - ``delta > 0`` → ``PURCHASE_IN + MANUAL``（正向盘盈，含零库存复盘）；
      - ``delta < 0`` → ``LOSS + MANUAL``（负向盘亏）；
      - ``delta == 0`` → 无差异跳过。
    任一行校验或存储过程异常都将整批回滚，不残留部分流水。
    """
    _require_stock(role)
    if not items:
        raise ValidationError("暂无差异项需要提交，请先录入实盘数量")

    default_remark_text = (default_remark or "").strip()
    normalized = []
    seen_ids = set()
    for raw in items:
        if not isinstance(raw, dict):
            raise ValidationError("盘点明细格式无效")
        try:
            ingredient_id = int(raw.get("ingredient_id"))
        except (TypeError, ValueError):
            raise ValidationError("盘点原料编号无效")
        if ingredient_id <= 0:
            raise ValidationError("盘点原料编号无效")
        if ingredient_id in seen_ids:
            raise ValidationError("盘点清单中包含重复原料")
        seen_ids.add(ingredient_id)

        actual_qty = _non_negative_qty(raw.get("actual_qty"), "实盘数量")
        row_remark = (raw.get("remark") or "").strip()
        normalized.append(
            {
                "ingredient_id": ingredient_id,
                "actual_qty": actual_qty,
                "remark": row_remark,
            }
        )

    # 按 ingredient_id 升序加锁，避免并发多行盘点死锁
    normalized.sort(key=lambda item: item["ingredient_id"])

    adjusted_items = []
    surplus_count = 0
    deficit_count = 0
    total_cost_impact = Decimal("0")

    with db.open_session(db_user_for(role)) as s:
        for item in normalized:
            ingredient_id = item["ingredient_id"]
            row = stock_dao.get_ingredient_for_update(s, ingredient_id)
            if row is None:
                raise NotFound("盘点失败：原料 #%d 不存在" % ingredient_id)

            code = row[1]
            name = row[2]
            unit = row[3]
            on_hand = Decimal(str(row[5]))
            moving_avg_cost = Decimal(str(row[8] or 0))
            is_active = bool(row[10])

            if not is_active:
                raise BusinessRuleViolation(
                    "盘点失败：原料「%s（%s）」已停用，禁止通过实盘盘点修改结存"
                    % (name, code)
                )

            delta = item["actual_qty"] - on_hand
            if delta == 0:
                continue

            full_reason = _build_stocktake_remark(
                default_remark_text, item["remark"], name
            )

            try:
                stock_dao.adjust_stock(s, ingredient_id, delta, full_reason, staff_id)
            except DaoError as exc:
                raise BusinessRuleViolation(
                    "原料「%s（%s）」调账失败：%s" % (name, code, exc.message)
                )

            if delta > 0:
                surplus_count += 1
                ledger_type = "PURCHASE_IN"
            else:
                deficit_count += 1
                ledger_type = "LOSS"

            row_cost_impact = delta * moving_avg_cost
            total_cost_impact += row_cost_impact
            adjusted_items.append(
                {
                    "ingredient_id": ingredient_id,
                    "ingredient_code": code,
                    "ingredient_name": name,
                    "unit": unit,
                    "before_qty": on_hand,
                    "actual_qty": item["actual_qty"],
                    "delta": delta,
                    "ledger_type": ledger_type,
                    "cost_impact": row_cost_impact.quantize(Decimal("0.01")),
                    "remark": full_reason,
                }
            )

        if not adjusted_items:
            raise ValidationError("暂无差异项需要提交（录入的实盘数量与当前账面结存一致）")

        s.commit()

    return {
        "adjusted_count": len(adjusted_items),
        "surplus_count": surplus_count,
        "deficit_count": deficit_count,
        "net_cost_impact": total_cost_impact.quantize(Decimal("0.01")),
        "items": adjusted_items,
    }


def _parse_sold_out(value) -> bool:
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ValidationError("沽清状态无效")


def set_sold_out(role: str, ingredient_id, is_sold_out) -> dict:
    """切换原料的手工沽清状态（``is_sold_out``）。"""
    _require_stock(role)
    try:
        ingredient_id = int(ingredient_id)
    except (TypeError, ValueError):
        raise ValidationError("原料无效")
    target = _parse_sold_out(is_sold_out)

    with db.open_session(db_user_for(role)) as s:
        row = stock_dao.get_ingredient(s, ingredient_id)
        if row is None:
            raise NotFound("原料不存在")
        name, is_active = row[2], bool(row[10])
        if target and not is_active:
            raise BusinessRuleViolation("「%s」已停用，无需标记手工沽清" % name)
        stock_dao.set_sold_out(s, ingredient_id, target)
        s.commit()

    return {"ingredient_id": ingredient_id, "ingredient_name": name, "is_sold_out": target}
