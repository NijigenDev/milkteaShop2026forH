"""库管员工作台：库存查询、补货预警、手工沽清、按单收货、报损、实盘盘点。

库管员的对象权限里没有 ``tbl_product``（商品档案不归他管），
所以这个页面不出现商品 —— 岗位边界在页面上也看得见。
"""

from decimal import Decimal
import logging

from flask import Blueprint, flash, redirect, render_template, request, url_for

from service import stock
from service.errors import BusinessRuleViolation, NotFound, ValidationError
from web.security import current_staff, staff_required

log = logging.getLogger(__name__)
bp = Blueprint("stocker", __name__)

VALID_TABS = ("receive", "alerts", "inventory", "stocktake")


def _resolve_tab(raw_tab, default_tab: str) -> str:
    if raw_tab in VALID_TABS:
        return raw_tab
    return default_tab


def _fmt_qty(value) -> str:
    d = Decimal(str(value))
    text = format(d.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _fmt_signed_money(value) -> str:
    d = Decimal(str(value)).quantize(Decimal("0.01"))
    if d > 0:
        return "+¥%.2f" % d
    if d < 0:
        return "-¥%.2f" % abs(d)
    return "¥0.00"


@bp.route("/stocker")
@staff_required("STOCKER", "MANAGER")
def index():
    staff = current_staff()
    ledger_ingredient_id = request.args.get("ledger_ingredient_id", "").strip()
    ledger_type = request.args.get("ledger_type", "").strip()
    if ledger_ingredient_id or ledger_type:
        data = stock.overview(
            staff["role"],
            ledger_ingredient_id=ledger_ingredient_id,
            ledger_type=ledger_type,
        )
    else:
        data = stock.overview(staff["role"])
    for msg in data.get("ledger_filter_warnings", ()):
        flash(msg, "warning")
    if data["open_lines"]:
        default_tab = "receive"
    elif data["low_stock_alerts"] or data["manual_sold_out"]:
        default_tab = "alerts"
    else:
        default_tab = "inventory"
    active_tab = _resolve_tab(request.args.get("tab"), default_tab)
    ledger_expanded = bool(
        ledger_ingredient_id
        or ledger_type
        or request.args.get("show_ledger") == "1"
    )
    return render_template(
        "stocker.html",
        staff=staff,
        active_tab=active_tab,
        ledger_expanded=ledger_expanded,
        **data,
    )


@bp.route("/stocker/receive", methods=["POST"])
@staff_required("STOCKER", "MANAGER")
def receive():
    staff = current_staff()
    tab = _resolve_tab(request.form.get("tab"), "receive")
    try:
        result = stock.receive(
            staff["role"],
            staff["employee_id"],
            request.form.get("detail_id"),
            request.form.get("qty"),
        )
    except (ValidationError, BusinessRuleViolation) as exc:
        flash(exc.message, "danger")
        return redirect(url_for("stocker.index", tab=tab))
    log.info("收货入库 detail=%s qty=%s", request.form.get("detail_id"), result["qty"])
    flash(
        "已收货：%s +%s%s%s"
        % (
            result["ingredient_name"],
            _fmt_qty(result["qty"]),
            result["unit"],
            "（该采购单已收满结案）" if result["order_closed"] else "",
        ),
        "success",
    )
    return redirect(url_for("stocker.index", tab=tab))


@bp.route("/stocker/loss", methods=["POST"])
@staff_required("STOCKER", "MANAGER")
def report_loss():
    staff = current_staff()
    tab = _resolve_tab(request.form.get("tab"), "inventory")
    try:
        result = stock.loss(
            staff["role"],
            staff["employee_id"],
            request.form.get("ingredient_id"),
            request.form.get("qty"),
            request.form.get("remark"),
        )
    except (ValidationError, BusinessRuleViolation) as exc:
        flash(exc.message, "danger")
        return redirect(url_for("stocker.index", tab=tab))
    log.info("报损 ingredient=%s qty=%s", request.form.get("ingredient_id"), result["qty"])
    flash(
        "已登记报损：%s −%s%s（%s）"
        % (
            result["ingredient_name"],
            _fmt_qty(result["qty"]),
            result["unit"],
            result["remark"],
        ),
        "success",
    )
    return redirect(url_for("stocker.index", tab=tab))


@bp.route("/stocker/sold-out", methods=["POST"])
@staff_required("STOCKER", "MANAGER")
def toggle_sold_out():
    staff = current_staff()
    tab = _resolve_tab(request.form.get("tab"), "alerts")
    try:
        result = stock.set_sold_out(
            staff["role"],
            request.form.get("ingredient_id"),
            request.form.get("is_sold_out"),
        )
    except (ValidationError, BusinessRuleViolation, NotFound) as exc:
        flash(exc.message, "danger")
        return redirect(url_for("stocker.index", tab=tab))
    log.info(
        "切换手工沽清 ingredient=%s is_sold_out=%s",
        result["ingredient_id"],
        result["is_sold_out"],
    )
    flash(
        "%s：%s"
        % ("已标记手工沽清" if result["is_sold_out"] else "已取消手工沽清", result["ingredient_name"]),
        "success",
    )
    return redirect(url_for("stocker.index", tab=tab))


@bp.route("/stocker/stocktake", methods=["POST"])
@staff_required("STOCKER", "MANAGER")
def submit_stocktake():
    staff = current_staff()
    tab = _resolve_tab(request.form.get("tab"), "stocktake")
    default_remark = request.form.get("default_remark", "")

    raw_ids = request.form.getlist("ingredient_ids")
    if not raw_ids:
        raw_ids = [
            key[len("actual_qty_"):]
            for key in request.form.keys()
            if key.startswith("actual_qty_")
        ]

    items = []
    for iid in raw_ids:
        raw_qty = request.form.get("actual_qty_%s" % iid)
        if raw_qty is None or str(raw_qty).strip() == "":
            continue
        items.append(
            {
                "ingredient_id": iid,
                "actual_qty": raw_qty,
                "remark": request.form.get("remark_%s" % iid, ""),
            }
        )

    try:
        result = stock.stocktake(
            staff["role"],
            staff["employee_id"],
            items,
            default_remark=default_remark,
        )
    except (ValidationError, BusinessRuleViolation, NotFound) as exc:
        flash(exc.message, "danger")
        return redirect(url_for("stocker.index", tab=tab))

    log.info(
        "实盘盘点提交 adjusted=%d surplus=%d deficit=%d net_cost=%s",
        result["adjusted_count"],
        result["surplus_count"],
        result["deficit_count"],
        result["net_cost_impact"],
    )
    flash(
        "实盘盘点已提交：共调整 %d 项（盘盈 %d 项，盘亏 %d 项），估算成本净影响 %s"
        % (
            result["adjusted_count"],
            result["surplus_count"],
            result["deficit_count"],
            _fmt_signed_money(result["net_cost_impact"]),
        ),
        "success",
    )
    return redirect(url_for("stocker.index", tab=tab))
