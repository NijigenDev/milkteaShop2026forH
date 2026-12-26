"""薄荷青与暖茶琥珀双色品牌视觉升级与核心卡片重塑的模板与样式回归测试（无需数据库）。"""

import pathlib
import re
from datetime import datetime
from decimal import Decimal

import pytest

from app import create_app
from config import Config
from service import auth as auth_service
from service import catalog
from service import coupons as coupon_service

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = APP_DIR / "web"
TEMPLATES_DIR = WEB_DIR / "templates"
APP_CSS_PATH = WEB_DIR / "static" / "css" / "app.css"


def test_app_css_defines_dual_tone_brand_tokens():
    css = APP_CSS_PATH.read_text(encoding="utf-8")
    for token in (
        "--brand-amber",
        "--brand-amber-container",
        "--brand-on-amber-container",
        "--brand-cream-surface",
    ):
        assert token in css, f"Missing brand CSS variable {token}"


def test_menu_cards_uses_pill_configurator_and_stepper_without_form_names():
    html = (TEMPLATES_DIR / "_menu_cards.html").read_text(encoding="utf-8")
    config_section = html.split("data-drink-configurator", 1)[1]

    assert "data-config-cup-group" in config_section
    assert "data-config-sugar-group" in config_section
    assert "data-config-ice-group" in config_section
    assert "data-config-qty-minus" in config_section
    assert "data-config-qty-value" in config_section
    assert "data-config-qty-plus" in config_section
    assert "<select" not in config_section
    assert not re.search(r'(?<![-\w])name="', config_section)


def test_staff_templates_preserve_course_defense_copy():
    required_by_template = {
        "manager.html": ("dbo.usp_", "dbo.fn_", "第 10 周", "pay_status"),
        "stocker.html": ("tbl_stock_ledger", "qty_on_hand", "regression.sql", "TC-12", "D5"),
        "maker.html": ("229", "数据库账户"),
        "cashier.html": ("member_id", "v0.1"),
    }
    for filename, required_terms in required_by_template.items():
        text = (TEMPLATES_DIR / filename).read_text(encoding="utf-8")
        for term in required_terms:
            assert term in text, f"{filename} must preserve course defense term {term!r}"


def test_manager_trend_chart_uses_amber_for_orders_series():
    html = (TEMPLATES_DIR / "manager.html").read_text(encoding="utf-8")
    js = (WEB_DIR / "static" / "js" / "manager.js").read_text(encoding="utf-8")
    assert "amber:" in js
    assert "borderColor: C.amber" in js
    assert "pointBorderColor: C.amber" in js
    assert "暖茶琥珀线＝订单数" in html


@pytest.mark.parametrize(
    ("points", "expected_tier"),
    [
        (50, "普通会员"),
        (260, "白银会员"),
        (600, "黄金会员"),
        (1200, "黑金会员"),
    ],
)
def test_member_pages_render_tier_badge_ticket_coupons_and_pickup_vouchers(
    monkeypatch, points, expected_tier
):
    monkeypatch.setattr(
        auth_service,
        "profile",
        lambda member_id: {
            "member": {
                "member_id": 1,
                "member_code": "M001",
                "member_name": "刘洋",
                "member_phone": "13800000001",
                "points_balance": points,
            },
            "points": [],
            "points_denied": False,
            "orders": [],
            "order_views": [],
            "active_orders": [
                {
                    "order_id": 501,
                    "order_no": "ORD202612260001",
                    "pickup_no": "A018",
                    "status": "PENDING",
                    "status_tone": "warning",
                    "status_label": "待制作",
                    "status_hint": "门店已接单，即将开始制作",
                    "amount_paid": Decimal("12.00"),
                    "discount_amount": Decimal("3.00"),
                    "original_amount": Decimal("15.00"),
                    "order_time": "2026-12-26 10:15",
                }
            ],
            "history_orders": [],
        },
    )
    monkeypatch.setattr(
        coupon_service,
        "wallet",
        lambda member_id, role="MEMBER": {
            "available": [
                {
                    "coupon_id": 101,
                    "coupon_code": "CP-5-20",
                    "template_name": "满20减5券",
                    "discount_amount": Decimal("5.00"),
                    "min_order_amount": Decimal("20.00"),
                    "valid_from": datetime(2026, 1, 1),
                    "valid_to": datetime(2026, 12, 31),
                    "status": "UNUSED",
                    "used_time": None,
                }
            ],
            "used": [],
            "expired": [],
            "total": 1,
        },
    )
    monkeypatch.setattr(
        catalog,
        "member_menu_page",
        lambda member_id, role="MEMBER": {
            "cards": {"groups": [], "sold_out": []},
            "options": {"specs": {"CUP": [], "SUGAR": [], "ICE": []}, "toppings": []},
            "my_coupons": [],
        },
    )

    app = create_app(Config)
    app.config.update(TESTING=True)
    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["member"] = {
                "member_id": 1,
                "member_name": "刘洋",
                "member_phone": "13800000001",
            }

        me_resp = client.get("/me")
        assert me_resp.status_code == 200
        me_body = me_resp.get_data(as_text=True)
        assert "member-tier-card" in me_body
        assert expected_tier in me_body

        orders_resp = client.get("/orders")
        assert orders_resp.status_code == 200
        orders_body = orders_resp.get_data(as_text=True)
        assert "pickup-ticket" in orders_body
        assert "pickup-ticket-no" in orders_body
        assert "A018" in orders_body
        assert "取消订单" in orders_body

        coupons_resp = client.get("/coupons")
        assert coupons_resp.status_code == 200
        coupons_body = coupons_resp.get_data(as_text=True)
        assert "coupon-stub" in coupons_body
        assert "coupon-divider" in coupons_body
        assert "去下单使用" in coupons_body
