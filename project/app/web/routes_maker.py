"""制作员 / 店员工作台：接单与状态流转、可做杯数。

页面层只做取数、渲染和跳转；队列查询与状态机都在业务层，
以哪儿个数据库身份读库也由业务层决定（`config.db_user_for`）。
"""

import datetime
import logging

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from service import catalog, maker, ordering
from web.security import current_staff, staff_required

log = logging.getLogger(__name__)
bp = Blueprint("maker", __name__)


def _serialize_order_row(row) -> dict:
    order_id, order_no, pickup_no, order_status, order_time, amount_paid = row
    if hasattr(order_time, "isoformat"):
        order_time_iso = order_time.isoformat()
        order_time_display = order_time.strftime("%H:%M:%S")
    else:
        raw = str(order_time or "")
        order_time_iso = raw
        order_time_display = raw[11:19] if len(raw) >= 19 else raw
    return {
        "order_id": int(order_id),
        "order_no": order_no,
        "pickup_no": pickup_no,
        "order_status": order_status,
        "status_label": maker.STATE_LABEL.get(order_status, order_status),
        "order_time": order_time_iso,
        "order_time_display": order_time_display,
        "amount_paid": float(amount_paid),
        "next_action_label": maker.NEXT_ACTION_LABEL.get(order_status),
        "can_recall": order_status in maker.PREV_STATE,
        "can_cancel": order_status == "PENDING",
        "next_url": url_for("maker.advance", order_id=order_id),
        "recall_url": url_for("maker.recall", order_id=order_id),
        "cancel_url": url_for("maker.cancel_order", order_id=order_id),
    }


def _board_redirect_url():
    status = (request.form.get("status") or "").strip().upper()
    if status in maker.ACTIVE_STATUSES:
        return url_for("maker.board", status=status)
    return url_for("maker.board")


@bp.route("/maker")
@staff_required("MAKER", "MANAGER")
def board():
    staff = current_staff()
    role = staff["role"]
    status = request.args.get("status") or None
    snapshot = maker.board(role, status=status)
    return render_template(
        "maker.html",
        staff=staff,
        queue=snapshot["rows"],
        snapshot=snapshot,
        active_status=snapshot["status"] or "ALL",
        total_count=snapshot["total"],
        overflow_count=snapshot["overflow"],
        status_counts=snapshot["counts"],
        latest_order_id=snapshot["latest_order_id"],
        server_time=datetime.datetime.now().isoformat(),
        states=maker.STATE_LABEL,
        action_labels=maker.NEXT_ACTION_LABEL,
        prev_states=maker.PREV_STATE,
        cards=catalog.makeable_cards(role),
    )


@bp.route("/maker/queue")
@staff_required("MAKER", "MANAGER")
def queue_snapshot():
    staff = current_staff()
    role = staff["role"]
    status = request.args.get("status") or None
    limit_raw = request.args.get("limit")
    limit = 20
    if limit_raw is not None:
        try:
            limit = max(1, min(100, int(limit_raw)))
        except ValueError:
            limit = 20
    snapshot = maker.board(role, limit=limit, status=status)
    return jsonify(
        {
            "rows": [_serialize_order_row(r) for r in snapshot["rows"]],
            "total": snapshot["total"],
            "filtered_total": snapshot["filtered_total"],
            "overflow": snapshot["overflow"],
            "counts": snapshot["counts"],
            "status": snapshot["status"],
            "latest_order_id": snapshot["latest_order_id"],
            "server_time": datetime.datetime.now().isoformat(),
        }
    )


@bp.route("/maker/order/<int:order_id>/next", methods=["POST"])
@staff_required("MAKER", "MANAGER")
def advance(order_id: int):
    staff = current_staff()
    result = maker.advance(staff["role"], order_id)
    log.info(
        "订单状态推进 order_id=%s %s -> %s",
        order_id,
        result["from"],
        result["to"],
    )
    flash("订单 %d 已推进到「%s」" % (order_id, result["to_label"]), "success")
    return redirect(_board_redirect_url())


@bp.route("/maker/order/<int:order_id>/recall", methods=["POST"])
@staff_required("MAKER", "MANAGER")
def recall(order_id: int):
    staff = current_staff()
    result = maker.recall(staff["role"], order_id)
    log.info(
        "订单状态撤回 order_id=%s %s -> %s",
        order_id,
        result["from"],
        result["to"],
    )
    flash("订单 %d 已撤回到「%s」" % (order_id, result["to_label"]), "success")
    return redirect(_board_redirect_url())


@bp.route("/maker/order/<int:order_id>/cancel", methods=["POST"])
@staff_required("MAKER", "MANAGER")
def cancel_order(order_id: int):
    """店员代取消 —— 散客单没有会员账号，只能由这里撤掉。"""
    staff = current_staff()
    result = ordering.cancel_order(order_id, role=staff["role"])
    log.info(
        "订单取消（店员） order_id=%s order_no=%s by=%s",
        order_id,
        result["order_no"],
        staff["employee_code"],
    )
    flash(
        "订单 %s 已取消：回冲 %d 种原料%s%s"
        % (
            result["order_no"],
            result["restored_ingredients"],
            "，扣回 %d 积分" % result["points_revoked"] if result["points_revoked"] else "",
            "，券已退回" if result.get("coupon_released") else "",
        ),
        "success",
    )
    return redirect(_board_redirect_url())

