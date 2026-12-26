"""Offline regression tests for unified empty states, loading guards, and motion system."""

import pathlib
import re
import types
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = APP_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
CSS_PATH = WEB_DIR / "static" / "css" / "app.css"
JS_DIR = WEB_DIR / "static" / "js"


def _make_jinja_env() -> Environment:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    env.globals["url_for"] = lambda endpoint, **kwargs: f"/{endpoint.replace('.', '/')}"
    env.globals["home_url"] = lambda: "/"
    env.globals["csrf_token"] = lambda: "test-csrf-token"
    env.globals["get_flashed_messages"] = lambda with_categories=False: []
    env.globals["request"] = SimpleNamespace(endpoint="member.menu")
    env.globals["g"] = SimpleNamespace(member=None, staff=None, current_role=None)
    env.filters["dtminute"] = lambda v: str(v or "")
    env.filters["fmtqty"] = lambda v: str(v)
    env.filters["fmtprice"] = lambda v: f"{float(v):.2f}"
    return env


def test_empty_state_macro_variants():
    env = _make_jinja_env()
    tpl = env.from_string(
        '{% from "_empty_state.html" import empty_state %}'
        '{{ empty_state(icon="bi-cup-straw", title="主标题", subtitle="副标题", action_label="去点单", action_href="/menu") }}'
        '{{ empty_state(icon="bi-search", title="紧凑态", action_label="清空", action_attrs="data-clear", variant="compact") }}'
        '{{ empty_state(icon="bi-graph-up", title="图表态", variant="chart") }}'
    )
    html = tpl.render()
    assert 'class="empty-state"' in html
    assert 'class="empty-state empty-state--compact"' in html
    assert 'class="empty-state empty-state--chart"' in html
    assert 'bi-cup-straw' in html
    assert 'href="/menu"' in html
    assert 'data-clear' in html


def test_menu_cards_empty_menu_and_search_clear():
    env = _make_jinja_env()
    html = env.get_template("_menu_cards.html").render(
        cards={"groups": [], "sold_out": []},
        options={"specs": {"CUP": [], "SUGAR": [], "ICE": []}, "toppings": []},
    )
    assert "今日菜单暂未上架饮品" in html
    assert 'class="empty-state"' in html
    assert "data-menu-empty" in html
    assert "data-menu-search-clear" in html


def test_cart_shell_uses_empty_state_macro():
    env = _make_jinja_env()
    html = env.get_template("_cart_shell.html").render()
    assert "data-cart-empty" in html
    assert "empty-state--compact" in html
    assert "购物车还是空的" in html
    assert 'data-bs-dismiss="offcanvas"' in html


def test_member_templates_render_empty_states():
    env = _make_jinja_env()
    env.globals["g"] = SimpleNamespace(
        member=SimpleNamespace(member_name="测试会员", member_phone="13800138000"),
        staff=None,
        current_role=None,
    )

    me_html = env.get_template("me.html").render(
        member=SimpleNamespace(points_balance=0, member_code="M001"),
        points_denied=False,
        points=[],
        orders=[],
        states={},
    )
    assert me_html.count("empty-state--compact") >= 2
    assert "暂无积分流水" in me_html
    assert "暂无订单记录" in me_html

    orders_html = env.get_template("orders.html").render(
        active_orders=[],
        history_orders=[],
    )
    assert 'class="empty-state"' in orders_html
    assert "当前没有进行中的订单" in orders_html
    assert "去点一杯" in orders_html

    coupons_html = env.get_template("coupons.html").render(
        wallet=SimpleNamespace(available=[], used=[], expired=[]),
    )
    assert 'class="empty-state"' in coupons_html
    assert "现在没有可用的券" in coupons_html
    assert "返回菜单点单" in coupons_html


def test_staff_templates_render_empty_states():
    env = _make_jinja_env()
    staff = {"role": "MANAGER", "employee_name": "店长", "employee_code": "E001"}
    env.globals["g"] = SimpleNamespace(
        member=None,
        staff=SimpleNamespace(**staff),
        current_role="MANAGER",
    )

    maker_html = env.get_template("maker.html").render(
        staff=SimpleNamespace(**staff),
        queue=[],
        cards=SimpleNamespace(attention=[], others=[], cup_names=["中杯", "大杯"], total_products=0, total_rows=0),
    )
    assert "当前没有待处理订单。" in maker_html
    assert "全部饮品的原料都够" in maker_html
    assert "暂无其他饮品可做量记录" in maker_html

    stocker_html = env.get_template("stocker.html").render(
        staff=staff,
        drift=[],
        active_tab="receive",
        open_lines=[],
        low_stock_alerts=[],
        manual_sold_out=[],
        ingredients=[],
        ledger_history=[],
        ledger_filters={"ingredient_id": None, "ledger_type": ""},
    )
    assert stocker_html.count("empty-state") >= 5
    assert "没有待收货的采购明细" in stocker_html
    assert "所有原料都在补货点之上" in stocker_html
    assert "当前没有人工沽清的原料" in stocker_html
    assert "没有符合条件的原料" in stocker_html
    assert "没有符合条件的库存流水记录" in stocker_html
    assert 'data-switch-tab="inventory"' in stocker_html
    assert "data-inventory-reset" in stocker_html

    crm_html = env.get_template("manager_crm.html").render(
        members=[],
        templates=[],
        active_templates=[],
        tiers=["黑金会员"],
        activity_levels=["高频活跃"],
        filters={"member_tier": "黑金会员", "activity_level": "", "q": ""},
        sources={"ACTIVITY": "活动发券"},
        issue_token="tok",
        default_valid_from="2026-01-01",
        default_valid_to="2026-01-31",
        max_batch_size=50,
    )
    assert "当前筛选条件下暂无匹配会员" in crm_html
    assert "暂无优惠券模板" in crm_html
    assert 'data-bs-target="#newTemplateModal"' in crm_html

    manager_html = env.get_template("manager.html").render(
        charts={"trend": {"labels": [], "net": [], "orders": []}, "top": {"labels": [], "cups": [], "amount": []}},
        summary=None,
        daily=[],
        top_products=[],
        products=[],
        recipe_meta={},
        missing_recipe_count=0,
        categories=[],
        editor_ref={"cups": [], "sugars": [], "ingredients": []},
    )
    assert 'id="trendChart" hidden' in manager_html
    assert 'id="topChart" hidden' in manager_html
    assert 'data-chart-empty="trend"' in manager_html
    assert 'data-chart-empty="top"' in manager_html
    assert "empty-state--chart" in manager_html
    assert "最近 7 天暂无经营日报" in manager_html
    assert "暂无商品销量数据" in manager_html
    assert "暂无商品档案" in manager_html
    assert 'id="product-archive-search-empty"' in manager_html
    assert "data-archive-search-clear" in manager_html


def test_app_css_motion_tokens_keyframes_micro_interactions_and_reduced_motion():
    css = CSS_PATH.read_text(encoding="utf-8")
    for token in (
        "--motion-fast",
        "--motion-base",
        "--motion-slow",
        "--ease-standard",
        "--ease-decelerate",
    ):
        assert token in css, f"Missing motion token {token}"

    for kf in ("spin", "skeleton-shimmer", "fade-in-up", "badge-pop"):
        assert re.search(rf"@keyframes\s+{re.escape(kf)}\b", css), f"Missing @keyframes {kf}"

    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "scroll-behavior: smooth" in css
    assert "scroll-behavior: auto" in css

    btn_dark_match = re.search(r"\.btn-dark\s*\{([^}]*)\}", css)
    assert btn_dark_match, "Missing .btn-dark rule"
    btn_dark_body = btn_dark_match.group(1)
    assert "--bs-btn-hover-bg: var(--md-on-surface)" not in btn_dark_body
    assert "--bs-btn-active-bg: var(--md-on-surface)" not in btn_dark_body

    drink_card_match = re.search(r"\.drink-card\s*\{([^}]*)\}", css)
    assert drink_card_match and "transform" in drink_card_match.group(1)

    chip_match = re.search(r"\.chip\s*\{([^}]*)\}", css)
    assert chip_match and "transition:" in chip_match.group(1)

    cart_bar_match = re.search(r"\.cart-bar\s*\{([^}]*)\}", css)
    assert cart_bar_match and "transition:" in cart_bar_match.group(1)


def test_js_loading_and_guard_hooks_present():
    base_html = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    assert "js/ui_feedback.js" in base_html
    assert "js/form_guard.js" in base_html
    assert base_html.index("bootstrap.bundle.min.js") < base_html.index("js/ui_feedback.js") < base_html.index("js/form_guard.js")
    assert 'id="globalConfirmModal"' in base_html
    assert 'class="modal-content drink-modal"' in base_html

    feedback_js = (JS_DIR / "ui_feedback.js").read_text(encoding="utf-8")
    assert "setButtonLoading" in feedback_js
    assert "showConfirmModal" in feedback_js
    assert "btn-spinner" in feedback_js
    assert "aria-busy" in feedback_js
    assert "has-global-confirm-modal" in feedback_js

    menu_js = (JS_DIR / "menu.js").read_text(encoding="utf-8")
    assert "data-page-submit" in menu_js
    assert "setButtonLoading" in menu_js
    assert "is-popping" in menu_js
    assert "pageshow" in menu_js
    assert "data-menu-search-clear" in menu_js

    stocker_js = (JS_DIR / "stocker.js").read_text(encoding="utf-8")
    assert "setButtonLoading" in stocker_js
    assert "正在提交盘点..." in stocker_js
    assert "正在提交盘点…" not in stocker_js
    assert "pageshow" in stocker_js
    assert "data-inventory-reset" in stocker_js
    assert "data-stocktake-reset" in stocker_js
    assert "data-switch-tab" in stocker_js

    drawer_js = (JS_DIR / "manager_recipe_drawer.js").read_text(encoding="utf-8")
    assert "skeleton-bar" in drawer_js
    assert "aria-busy" in drawer_js
    assert "setButtonLoading" in drawer_js
    assert "showConfirmModal" in drawer_js
    assert "empty-state--compact" in drawer_js
    assert "保存中..." in drawer_js
    assert "product-archive-search-empty" in drawer_js

    guard_js = (JS_DIR / "form_guard.js").read_text(encoding="utf-8")
    assert "data-submitter-proxy" in guard_js
    assert "pageshow" in guard_js
    assert "setButtonLoading" in guard_js
    assert "showConfirmModal" in guard_js
    assert "confirmMessage" in guard_js


def test_zero_native_confirm_and_unified_feedback_contracts():
    for path in list(TEMPLATES_DIR.rglob("*.html")) + list(JS_DIR.rglob("*.js")):
        content = path.read_text(encoding="utf-8")
        assert "confirm(" not in content, f"Native confirm() found in {path}"

    orders_html = (TEMPLATES_DIR / "orders.html").read_text(encoding="utf-8")
    assert "data-confirm-message" in orders_html
    assert "data-confirm-title" in orders_html
    assert "onsubmit=" not in orders_html

    maker_html = (TEMPLATES_DIR / "maker.html").read_text(encoding="utf-8")
    assert "data-confirm-message" in maker_html
    assert "data-confirm-title" in maker_html
    assert "onsubmit=" not in maker_html

    crm_html = (TEMPLATES_DIR / "manager_crm.html").read_text(encoding="utf-8")
    assert 'id="issueCouponsForm" data-no-submit-guard="1"' in crm_html
    assert "bi-hourglass-split" not in crm_html
    assert "setButtonLoading" in crm_html

    stocker_html = (TEMPLATES_DIR / "stocker.html").read_text(encoding="utf-8")
    assert "data-stocktake-reset" in stocker_html

    css = CSS_PATH.read_text(encoding="utf-8")
    drawer_z = re.search(r"--z-drawer:\s*(\d+)", css)
    confirm_bd_z = re.search(r"--z-confirm-backdrop:\s*(\d+)", css)
    confirm_z = re.search(r"--z-confirm-modal:\s*(\d+)", css)
    assert drawer_z and confirm_bd_z and confirm_z
    assert int(confirm_bd_z.group(1)) > int(drawer_z.group(1))
    assert int(confirm_z.group(1)) > int(confirm_bd_z.group(1))
