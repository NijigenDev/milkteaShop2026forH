"""Regression tests for surface container hierarchy, table decoupling,
column-level wrapping, unified modals, and numeric/currency/status formatting.
"""

from datetime import date, datetime
from decimal import Decimal
import pathlib
import re

import pytest

from app import create_app
from config import Config
from service import auth, crm, stock

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
APP_CSS_PATH = APP_DIR / "web" / "static" / "css" / "app.css"


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _css_blocks(css: str) -> list[tuple[str, str]]:
    cleaned = _strip_css_comments(css)
    return [
        (" ".join(sel.split()), body)
        for sel, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", cleaned)
    ]


@pytest.fixture()
def app():
    instance = create_app(Config)
    instance.config.update(TESTING=True)
    return instance


@pytest.fixture()
def client(app):
    with app.test_client() as c:
        yield c


def test_css_surface_ladder_table_decoupling_and_wrapping_utilities():
    css = APP_CSS_PATH.read_text(encoding="utf-8")
    blocks = _css_blocks(css)

    # 1. Surface radius tokens defined in :root (allowing alias to --radius-* scale)
    assert "--radius-xl: 16px" in css and "--md-radius-card: var(--radius-xl)" in css
    assert "--radius-lg: 12px" in css and "--md-radius-sub: var(--radius-lg)" in css
    assert "--radius-2xl: 24px" in css and "--md-radius-modal: var(--radius-2xl)" in css

    # 2. .table-responsive is decoupled from card visuals (no border, radius, box-shadow, background)
    tr_bodies = [body for sel, body in blocks if sel == ".table-responsive"]
    assert len(tr_bodies) == 1
    tr_body = tr_bodies[0]
    assert "border:" not in tr_body
    assert "border-radius:" not in tr_body
    assert "box-shadow:" not in tr_body
    assert "background-color:" not in tr_body
    assert "overflow-x" in tr_body

    # 3. No global unconditional white-space: nowrap on .table > tbody > tr > *
    global_nowrap = [
        body for sel, body in blocks if sel == ".table > tbody > tr > *" and "nowrap" in body
    ]
    assert not global_nowrap, "Global .table > tbody > tr > * white-space: nowrap must be removed"

    # 4. Semantic column utilities and surface classes exist
    selectors = {sel for sel, _ in blocks}
    assert ".surface-card" in selectors
    assert ".surface-sub" in selectors
    assert ".table-flush" in selectors
    assert ".cell-nowrap" in selectors
    assert ".cell-wrap" in selectors


def test_stocker_inventory_table_compact_modal_and_flush_ledger(client, monkeypatch):
    monkeypatch.setattr(
        stock,
        "overview",
        lambda _role, **_kw: {
            "ingredients": [
                (19, "I019", "布丁粉", "g", "1kg/袋", Decimal("260.000"), Decimal("1000.000"), Decimal("4000.000"), Decimal("0.0300"), False, True),
                (60, "I060", "老款糖浆", "ml", "2L/瓶", Decimal("0.000"), Decimal("500.000"), Decimal("2000.000"), Decimal("0.0150"), False, False),
            ],
            "alerts": [],
            "low_stock_alerts": [],
            "manual_sold_out": [],
            "open_lines": [],
            "drift": [],
            "ledger_history": [
                (1, datetime(2026, 9, 23, 14, 22), 19, "I019", "布丁粉", "g", "LOSS", Decimal("-20.000"), None, None, None, "LS20260923001", 5, "陈静", "受潮结块"),
            ],
            "ledger_filters": {"ingredient_id": None, "ledger_type": ""},
            "ledger_type_labels": {"PURCHASE_IN": "采购入库", "SALES_USE": "销售扣料", "LOSS": "报损出库", "CANCEL_BACK": "取消回冲"},
            "ledger_filter_warnings": [],
        },
    )
    with client.session_transaction() as sess:
        sess["staff"] = {"employee_id": 5, "employee_name": "陈静", "role": "STOCKER"}

    resp = client.get("/stocker?tab=inventory&show_ledger=1")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 7-column inventory table with stacked code+spec, ¥ cost, and modal trigger button
    inv_table = re.search(r'<table class="table align-middle stocker-inventory-table">(.*?)</table>', html, re.S)
    assert inv_table
    inv_headers = re.findall(r"<th[^>]*>(.*?)</th>", inv_table.group(1))
    assert len(inv_headers) == 7
    assert "¥0.03" in inv_table.group(1)
    assert "data-loss-trigger" in inv_table.group(1)
    assert 'name="remark"' not in inv_table.group(1)
    assert 'data-ingredient-row' in inv_table.group(1)

    # Loss and stocktake modals use neutral .staff-modal variant without redundant .subsection-title
    loss_modal = re.search(r'id="lossConfirmModal".*?id="lossModalForm".*?action="/stocker/loss"', html, re.S)
    assert loss_modal
    assert 'class="modal-content drink-modal staff-modal"' in html
    assert 'class="modal-title subsection-title"' not in html
    assert 'data-loss-qty' in html
    assert 'data-loss-remark' in html

    # Ledger table inside card uses .table-flush
    assert '<div class="table-responsive table-flush">' in html


def test_manager_crm_flush_tables_compact_columns_and_drink_modal(client, monkeypatch):
    monkeypatch.setattr(
        crm,
        "workspace",
        lambda _role, **_kw: {
            "members": [
                {
                    "member_id": 1,
                    "member_code": "M10001",
                    "member_name": "林晓雪",
                    "member_phone_masked": "138****0001",
                    "member_tier": "黄金会员",
                    "activity_level": "高频活跃",
                    "total_orders": 6,
                    "total_spent": Decimal("268.00"),
                    "avg_order_spent": Decimal("44.67"),
                    "points_balance": 268,
                    "last_order_time": datetime(2026, 11, 2, 15, 30),
                },
            ],
            "templates": [
                {
                    "template_id": 1,
                    "template_code": "TPL_CAMP_5",
                    "template_name": "活动5元无门槛",
                    "source": "CAMPAIGN",
                    "source_label": "活动发券",
                    "discount_amount": Decimal("5.00"),
                    "min_order_amount": Decimal("0.00"),
                    "is_active": True,
                },
            ],
            "active_templates": [
                {
                    "template_id": 1,
                    "template_code": "TPL_CAMP_5",
                    "template_name": "活动5元无门槛",
                },
            ],
            "filters": {"member_tier": "", "activity_level": "", "q": ""},
            "tiers": ["黑金会员", "黄金会员", "白银会员", "普通会员"],
            "activity_levels": ["高频活跃", "中频稳定", "低频尝鲜", "沉睡新客"],
            "sources": {"CAMPAIGN": "活动发券", "POINTS_EXCHANGE": "积分兑换"},
        },
    )
    with client.session_transaction() as sess:
        sess["staff"] = {"employee_id": 1, "employee_name": "王店长", "role": "MANAGER"}

    resp = client.get("/manager/crm")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Both member table and template table use .table-flush
    assert 'class="table-responsive table-flush crm-inner-table crm-member-table"' in html
    assert 'class="table-responsive table-flush crm-inner-table"' in html

    # Member table has 6 columns (no 10-column overflow) and preserves all data points
    member_block = re.search(r'crm-member-table">(.*?)</table>', html, re.S)
    assert member_block
    member_headers = re.findall(r"<th[^>]*>(.*?)</th>", member_block.group(1))
    assert len(member_headers) == 6
    assert "138****0001" in member_block.group(1)
    assert "均¥44.67" in member_block.group(1)
    assert "268分" in member_block.group(1)

    # #newTemplateModal uses neutral .staff-modal variant without redundant .subsection-title
    tpl_modal = re.search(r'id="newTemplateModal".*?<div class="modal-content drink-modal staff-modal">', html, re.S)
    assert tpl_modal
    assert 'class="modal-title subsection-title"' not in html


def test_orders_currency_prefix_and_chinese_pay_status_badges(client, monkeypatch):
    raw_rows = [
        (1, "ORD20261226001", date(2026, 12, 26), "A001", Decimal("15.00"), Decimal("3.00"), Decimal("15.00"), "SUCCESS", "PENDING", datetime(2026, 12, 26, 10, 15)),
        (2, "ORD20261225002", date(2026, 12, 25), "A002", Decimal("18.00"), Decimal("5.00"), Decimal("18.00"), "SUCCESS", "COMPLETED", datetime(2026, 12, 25, 14, 30)),
        (3, "ORD20261224003", date(2026, 12, 24), "A003", Decimal("22.00"), Decimal("0.00"), Decimal("0.00"), "FAILED", "CANCELLED", datetime(2026, 12, 24, 16, 0)),
    ]
    views = auth._order_views(raw_rows)
    monkeypatch.setattr(
        auth,
        "profile",
        lambda _mid: {
            "member": {"member_id": 1, "member_name": "林晓雪", "member_phone": "13800000001"},
            "active_orders": [v for v in views if v["is_active"]],
            "history_orders": [v for v in views if not v["is_active"]],
        },
    )

    with client.session_transaction() as sess:
        sess["member"] = {"member_id": 1, "member_name": "林晓雪", "member_phone": "13800000001"}

    resp = client.get("/orders")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Currency ¥ prefix on paid and .price-was original amounts
    assert "¥15.00" in html
    assert '<span class="price-was">¥18.00</span>' in html
    assert "¥18.00" in html
    assert '<span class="price-was">¥23.00</span>' in html

    # Chinese semantic pay-status badges, no raw SUCCESS/FAILED cells
    assert '<span class="badge bg-success">已支付</span>' in html
    assert '<span class="badge bg-danger">支付失败</span>' in html
    assert "<td>SUCCESS</td>" not in html
    assert "<td>FAILED</td>" not in html


def test_me_page_member_code_flush_points_table_and_order_status_badges(client, monkeypatch):
    raw_rows = [
        (1, "ORD20261226001", date(2026, 12, 26), "A001", Decimal("15.00"), Decimal("0.00"), Decimal("15.00"), "SUCCESS", "PENDING", datetime(2026, 12, 26, 10, 15)),
        (2, "ORD20261225002", date(2026, 12, 25), "A002", Decimal("18.00"), Decimal("0.00"), Decimal("18.00"), "SUCCESS", "COMPLETED", datetime(2026, 12, 25, 14, 30)),
    ]
    views = auth._order_views(raw_rows)
    monkeypatch.setattr(
        auth,
        "profile",
        lambda _mid: {
            "member": {
                "member_id": 1,
                "member_code": "M10001",
                "member_name": "林晓雪",
                "member_phone": "13800000001",
                "points_balance": 268,
            },
            "points": [
                {"type_label": "下单积点", "point_change": 15, "change_time": datetime(2026, 12, 26, 10, 15)},
            ],
            "points_denied": False,
            "order_views": views,
        },
    )

    with client.session_transaction() as sess:
        sess["member"] = {"member_id": 1, "member_name": "林晓雪", "member_phone": "13800000001"}

    resp = client.get("/me")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert '<code class="tabular-nums">M10001</code>' in html
    assert '<div class="table-responsive table-flush">' in html
    assert '<span class="badge bg-primary">待制作</span>' in html
    assert '<span class="badge bg-secondary">已完成</span>' in html
