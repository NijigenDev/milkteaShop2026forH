"""工作台用例：接单队列与状态流转。

状态机（week1 §3.1 的 17 步主流程）：待制作 → 制作中 → 待取餐 → 已完成。
已弃取 / 已取消是旁支，不从这里进入。
"""

from dao import db, order_dao
from service.errors import BusinessRuleViolation, ValidationError

NEXT_STATE = {
    "PENDING": "MAKING",
    "MAKING": "READY",
    "READY": "COMPLETED",
}

STATE_LABEL = {
    "PENDING": "待制作",
    "MAKING": "制作中",
    "READY": "待取餐",
    "COMPLETED": "已完成",
    "ABANDONED": "已弃取",
    "CANCELLED": "已取消",
}

STATE_TONE = {
    "PENDING": "secondary",
    "MAKING": "warning",
    "READY": "success",
    "COMPLETED": "dark",
    "ABANDONED": "secondary",
    "CANCELLED": "danger",
}

NEXT_ACTION_LABEL = {
    "PENDING": "开始制作",
    "MAKING": "制作完成",
    "READY": "确认取餐",
}


def _group_queue_rows(rows: list) -> list:
    """把 DAO 返回的扁平明细行按 order_id 折叠为结构化制作工单，保持 FIFO 顺序。"""
    tickets = {}
    order = []
    for row in rows:
        (
            order_id,
            order_no,
            pickup_no,
            order_status,
            order_time,
            amount_paid,
            line_no,
            product_name,
            qty,
            cup_spec,
            sugar_spec,
            ice_spec,
            topping_summary,
        ) = row
        ticket = tickets.get(order_id)
        if ticket is None:
            ticket = tickets[order_id] = {
                "order_id": order_id,
                "order_no": order_no,
                "pickup_no": pickup_no,
                "status": order_status,
                "status_label": STATE_LABEL.get(order_status, order_status),
                "status_tone": STATE_TONE.get(order_status, "secondary"),
                "next_action_label": NEXT_ACTION_LABEL.get(order_status, "推到下一状态"),
                "order_time": order_time,
                "amount_paid": amount_paid,
                "total_cups": 0,
                "items": [],
            }
            order.append(order_id)
        if line_no is not None:
            item_qty = int(qty or 0)
            toppings = (topping_summary or "").strip()
            ticket["items"].append(
                {
                    "line_no": line_no,
                    "product_name": product_name or "",
                    "qty": item_qty,
                    "cup_spec": (cup_spec or "").strip(),
                    "sugar_spec": (sugar_spec or "").strip(),
                    "ice_spec": (ice_spec or "").strip(),
                    "toppings": toppings,
                    "has_toppings": bool(toppings),
                }
            )
            ticket["total_cups"] += item_qty
    return [tickets[oid] for oid in order]


def board(role: str, limit: int = 20) -> list:
    with db.open_session(db_user_for_role(role)) as s:
        rows = order_dao.list_active_queue(s, limit)
    return _group_queue_rows(rows)


def advance(role: str, order_id: int) -> dict:
    with db.open_session(db_user_for_role(role)) as s:
        current = order_dao.get_status(s, order_id)
        if current is None:
            raise ValidationError("订单不存在")
        target = NEXT_STATE.get(current)
        if target is None:
            raise BusinessRuleViolation(
                "当前状态（%s）不能再推进" % STATE_LABEL.get(current, current)
            )
        updated = order_dao.update_status(s, order_id, target, expected_status=current)
        if updated != 1:
            raise BusinessRuleViolation("订单状态已被其他操作改变，请刷新后重试")
        brief = order_dao.get_order_brief(s, order_id)
        order_no = brief[0] if brief else str(order_id)
        pickup_no = brief[1] if brief else None
        s.commit()
    return {
        "order_id": order_id,
        "order_no": order_no,
        "pickup_no": pickup_no,
        "from": current,
        "to": target,
        "to_label": STATE_LABEL[target],
    }


def db_user_for_role(role: str) -> str:
    from config import db_user_for

    return db_user_for(role)
