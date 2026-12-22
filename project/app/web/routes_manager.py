"""店长工作台：经营日报 + 商品档案维护。

店长是唯一同时拥有"看"与"改"商品档案权限的岗位，所以工作台分两块：
上面是当天经营快照（``vw_daily_business_summary``，只读），
下面是商品档案的增 / 改 / 下架。
"""

import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for

from service import admin
from web.form_recovery import RECOVERABLE_ERRORS, clear_draft, pop_draft, recover_form_error
from web.security import current_staff, staff_required

log = logging.getLogger(__name__)
bp = Blueprint("manager", __name__)


@bp.route("/manager")
@staff_required("MANAGER")
def index():
    staff = current_staff("MANAGER")
    data = admin.dashboard(staff["role"])
    return render_template(
        "manager.html",
        staff=staff,
        statuses=admin.STATUS_LABEL,
        draft=pop_draft("manager.index"),
        **data,
    )


@bp.route("/manager/product/new", methods=["POST"])
@staff_required("MANAGER")
def create_product():
    staff = current_staff("MANAGER")
    product_code = (request.form.get("product_code") or "").strip()
    product_name = (request.form.get("product_name") or "").strip()
    category_id = (request.form.get("category_id") or "").strip()
    base_price = (request.form.get("base_price") or "").strip()
    product_status = (request.form.get("product_status") or "").strip()
    try:
        product_id = admin.create(
            staff["role"],
            product_code,
            product_name,
            category_id,
            base_price,
            product_status,
        )
    except RECOVERABLE_ERRORS as exc:
        return recover_form_error(
            exc,
            "manager.index",
            draft_key="manager.index",
            draft_data={
                "create": {
                    "product_code": product_code,
                    "product_name": product_name,
                    "category_id": category_id,
                    "base_price": base_price,
                    "product_status": product_status,
                }
            },
        )
    clear_draft("manager.index")
    log.info("新建商品 product_id=%s", product_id)
    flash("商品已新建（编号 %d）" % product_id, "success")
    return redirect(url_for("manager.index"))


@bp.route("/manager/product/<int:product_id>/edit", methods=["POST"])
@staff_required("MANAGER")
def edit_product(product_id: int):
    staff = current_staff("MANAGER")
    product_name = (request.form.get("product_name") or "").strip()
    base_price = (request.form.get("base_price") or "").strip()
    product_status = (request.form.get("product_status") or "").strip()
    try:
        admin.update(
            staff["role"],
            product_id,
            product_name,
            base_price,
            product_status,
        )
    except RECOVERABLE_ERRORS as exc:
        return recover_form_error(
            exc,
            "manager.index",
            draft_key="manager.index",
            draft_data={
                "edit": {
                    "product_id": str(product_id),
                    "product_name": product_name,
                    "base_price": base_price,
                    "product_status": product_status,
                }
            },
        )
    clear_draft("manager.index")
    log.info("修改商品 product_id=%s", product_id)
    flash("商品 %d 已更新" % product_id, "success")
    return redirect(url_for("manager.index"))


@bp.route("/manager/product/<int:product_id>/retire", methods=["POST"])
@staff_required("MANAGER")
def retire_product(product_id: int):
    """删除的等价物：下架。历史订单仍指向这个商品。"""
    staff = current_staff("MANAGER")
    try:
        admin.retire(staff["role"], product_id)
    except RECOVERABLE_ERRORS as exc:
        return recover_form_error(exc, "manager.index")
    clear_draft("manager.index")
    log.info("下架商品 product_id=%s", product_id)
    flash("商品 %d 已下架" % product_id, "success")
    return redirect(url_for("manager.index"))
