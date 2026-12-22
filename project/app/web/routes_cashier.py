"""收银员工作台：代客点单收银。

会员与散客的区别只体现在一个手机号上：填了 = 认出会员、累积分；留空 = 散客单。
"""

import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for

from service import cashier
from web.form_recovery import (
    RECOVERABLE_ERRORS,
    build_cart_draft,
    clear_draft,
    pop_draft,
    recover_form_error,
)
from web.routes_member import _parse_items
from web.security import current_staff, staff_required

log = logging.getLogger(__name__)
bp = Blueprint("cashier", __name__)


@bp.route("/cashier")
@staff_required("CASHIER", "MANAGER")
def index():
    staff = current_staff()
    data = cashier.menu_data(staff["role"])
    return render_template("cashier.html", staff=staff, draft=pop_draft("cashier.index"), **data)


@bp.route("/cashier/order", methods=["POST"])
@staff_required("CASHIER", "MANAGER")
def place_order():
    staff = current_staff()
    member_phone = (request.form.get("member_phone") or "").strip()
    items = []
    try:
        items = _parse_items(request.form)
        result = cashier.place(staff["role"], member_phone, items)
    except RECOVERABLE_ERRORS as exc:
        return recover_form_error(
            exc,
            "cashier.index",
            draft_key="cashier.index",
            draft_data={"member_phone": member_phone, "items": build_cart_draft(items)},
        )
    clear_draft("cashier.index")
    who = result["member"]["member_name"] if result["member"] else "散客"
    log.info("收银下单 order_no=%s member=%s", result["order_no"], who)
    flash(
        "收银成功（%s）：单号 %s，取餐号 %d，实付 %s 元%s"
        % (
            who,
            result["order_no"],
            result["pickup_no"],
            result["amount_paid"],
            "，累计 %d 积分" % result["earned_points"] if result["earned_points"] else "",
        ),
        "success",
    )
    return redirect(url_for("cashier.index"))
