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

PREV_STATE = {
    "MAKING": "PENDING",
    "READY": "MAKING",
}

NEXT_ACTION_LABEL = {
    "PENDING": "开始制作",
    "MAKING": "制作完成",
    "READY": "已取餐",
}

ACTIVE_STATUSES = ("PENDING", "MAKING", "READY")

STATE_LABEL = {
    "PENDING": "待制作",
    "MAKING": "制作中",
    "READY": "待取餐",
    "COMPLETED": "已完成",
    "ABANDONED": "已弃取",
    "CANCELLED": "已取消",
}


def board(role: str, limit: int = 20, status: str = None) -> dict:
    normalized_status = None
    if status is not None:
        cleaned = str(status).strip().upper()
        if cleaned and cleaned != "ALL":
            if cleaned not in ACTIVE_STATUSES:
                raise ValidationError("不支持的订单状态筛选")
            normalized_status = cleaned

    with db.open_session(db_user_for_role(role)) as s:
        rows = order_dao.list_active_queue(s, limit=limit, status=normalized_status)
        counts = order_dao.count_active_queue(s)

    status_counts = {
        "PENDING": counts.get("PENDING", 0),
        "MAKING": counts.get("MAKING", 0),
        "READY": counts.get("READY", 0),
    }
    total = counts.get("total", sum(status_counts.values()))
    filtered_total = status_counts[normalized_status] if normalized_status else total
    overflow = max(0, filtered_total - len(rows))
    latest_order_id = max((int(row[0]) for row in rows), default=0)

    return {
        "rows": rows,
        "total": total,
        "filtered_total": filtered_total,
        "overflow": overflow,
        "counts": status_counts,
        "status": normalized_status,
        "limit": limit,
        "latest_order_id": latest_order_id,
    }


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
        s.commit()
    return {"order_id": order_id, "from": current, "to": target, "to_label": STATE_LABEL[target]}


def recall(role: str, order_id: int) -> dict:
    with db.open_session(db_user_for_role(role)) as s:
        current = order_dao.get_status(s, order_id)
        if current is None:
            raise ValidationError("订单不存在")
        target = PREV_STATE.get(current)
        if target is None:
            raise BusinessRuleViolation(
                "当前状态（%s）不能撤回" % STATE_LABEL.get(current, current)
            )
        updated = order_dao.update_status(s, order_id, target, expected_status=current)
        if updated != 1:
            raise BusinessRuleViolation("订单状态已被其他操作改变，请刷新后重试")
        s.commit()
    return {"order_id": order_id, "from": current, "to": target, "to_label": STATE_LABEL[target]}


def db_user_for_role(role: str) -> str:
    from config import db_user_for

    return db_user_for(role)
