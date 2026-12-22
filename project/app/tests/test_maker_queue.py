"""制作工作台队列增强的单元测试（无需实时数据库连接即可执行）。

覆盖范围：
  1. order_dao.list_active_queue SQL 仅访问 role_maker 授权表，不含 SET NOCOUNT ON
  2. maker.board 按 order_id 保持 FIFO 顺序折叠多杯明细、规格与加料，并映射状态徽章与阶段按钮
  3. maker.advance 保留乐观并发校验并返回 order_no 与 pickup_no
  4. catalog.makeable_cards 的折叠区计数与实际渲染的 others 完全一致
  5. /maker 页面渲染行内饮品明细、差异化徽章、阶段按钮、仅 PENDING 可取消及准确折叠计数
  6. POST /maker/order/<id>/next 的 flash 提示展示可见 order_no 而非内部 order_id
"""

import contextlib
import re
import sys
import types
from datetime import datetime
from decimal import Decimal

import pytest

# 在未安装 pyodbc 的纯单测环境下允许导入应用模块（不修改生产代码）
if "pyodbc" not in sys.modules:
    try:
        import pyodbc  # noqa: F401
    except ImportError:
        sys.modules["pyodbc"] = types.SimpleNamespace(
            Error=Exception,
            DatabaseError=Exception,
            IntegrityError=Exception,
            ProgrammingError=Exception,
            OperationalError=Exception,
        )

from app import create_app
from config import Config
from dao import db, order_dao
from service import catalog, maker
from service.errors import BusinessRuleViolation


class _RecordingSession:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []
        self.committed = False

    def query(self, sql, params=()):
        self.calls.append((sql, params))
        return self.rows

    def query_one(self, sql, params=()):
        self.calls.append((sql, params))
        return self.rows[0] if self.rows else None

    def commit(self):
        self.committed = True


def test_list_active_queue_sql_respects_maker_role_permissions():
    sess = _RecordingSession(rows=[])
    order_dao.list_active_queue(sess, limit=15)

    assert len(sess.calls) == 1
    sql, params = sess.calls[0]
    assert params == (15,)
    assert "SET NOCOUNT ON" not in sql.upper()

    referenced = set(re.findall(r"\b(?:tbl|vw)_[a-z_]+\b", sql, flags=re.IGNORECASE))
    allowed = {
        "tbl_order_header",
        "tbl_order_detail",
        "tbl_order_detail_topping",
        "tbl_product",
        "tbl_spec_option",
        "tbl_topping",
    }
    forbidden = {
        "tbl_member",
        "tbl_employee",
        "tbl_ingredient",
        "vw_order_detail_full",
    }
    assert referenced <= allowed, "查询了超出 role_maker 授权范围的对象：%s" % sorted(referenced - allowed)
    assert not (referenced & forbidden)
    assert {"tbl_order_header", "tbl_order_detail", "tbl_product", "tbl_spec_option", "tbl_topping"} <= referenced


def test_board_groups_items_fifo_and_maps_stage_controls(monkeypatch):
    t1 = datetime(2026, 11, 9, 10, 15, 0)
    t2 = datetime(2026, 11, 9, 10, 18, 0)
    t3 = datetime(2026, 11, 9, 10, 20, 0)
    raw_rows = [
        (101, "20261109-0001", 1, "PENDING", t1, Decimal("32.00"), 1, "珍珠奶茶", 2, "大杯", "半糖", "少冰", "珍珠×2、椰果"),
        (101, "20261109-0001", 1, "PENDING", t1, Decimal("32.00"), 2, "四季春茶", 1, "中杯", "无糖", "去冰", None),
        (102, "20261109-0002", 2, "MAKING", t2, Decimal("16.00"), 1, "芋泥波波奶茶", 1, "大杯", "微糖", "热饮", "波波"),
        (103, "20261109-0003", 3, "READY", t3, Decimal("14.00"), 1, "芝士绿茶", 1, "中杯", "七分糖", "正常冰", None),
    ]

    @contextlib.contextmanager
    def _fake_session(_db_user=None):
        yield _RecordingSession(raw_rows)

    monkeypatch.setattr(db, "open_session", _fake_session)
    monkeypatch.setattr(order_dao, "list_active_queue", lambda s, limit=20: raw_rows)

    tickets = maker.board("MAKER", limit=20)
    assert [t["order_id"] for t in tickets] == [101, 102, 103]

    first = tickets[0]
    assert first["order_no"] == "20261109-0001"
    assert first["pickup_no"] == 1
    assert first["status"] == "PENDING"
    assert first["status_label"] == "待制作"
    assert first["next_action_label"] == "开始制作"
    assert first["total_cups"] == 3
    assert len(first["items"]) == 2
    assert first["items"][0]["product_name"] == "珍珠奶茶"
    assert first["items"][0]["qty"] == 2
    assert first["items"][0]["toppings"] == "珍珠×2、椰果"
    assert first["items"][0]["has_toppings"] is True
    assert first["items"][1]["has_toppings"] is False

    # 三个进行中状态应有互不相同的徽章色与阶段按钮文案
    tones = [t["status_tone"] for t in tickets]
    assert len(set(tones)) == 3
    assert [t["next_action_label"] for t in tickets] == ["开始制作", "制作完成", "确认取餐"]


def test_advance_returns_order_no_and_pickup_no_with_cas(monkeypatch):
    sess = _RecordingSession()

    @contextlib.contextmanager
    def _fake_session(_db_user=None):
        yield sess

    monkeypatch.setattr(db, "open_session", _fake_session)
    monkeypatch.setattr(order_dao, "get_status", lambda s, oid: "PENDING")
    monkeypatch.setattr(order_dao, "update_status", lambda s, oid, target, expected_status=None: 1)
    monkeypatch.setattr(order_dao, "get_order_brief", lambda s, oid: ("20261109-0008", 8))

    res = maker.advance("MAKER", 99)
    assert sess.committed is True
    assert res == {
        "order_id": 99,
        "order_no": "20261109-0008",
        "pickup_no": 8,
        "from": "PENDING",
        "to": "MAKING",
        "to_label": "制作中",
    }

    # 并发冲突时不得提交
    sess2 = _RecordingSession()

    @contextlib.contextmanager
    def _fake_session2(_db_user=None):
        yield sess2

    monkeypatch.setattr(db, "open_session", _fake_session2)
    monkeypatch.setattr(order_dao, "update_status", lambda s, oid, target, expected_status=None: 0)
    with pytest.raises(BusinessRuleViolation, match="订单状态已被其他操作改变"):
        maker.advance("MAKER", 99)
    assert sess2.committed is False


def test_makeable_cards_counts_match_others(monkeypatch):
    monkeypatch.setattr(
        catalog,
        "makeable",
        lambda role="MAKER": [
            ("P001", "珍珠奶茶", "中杯", 50, 0, "充足在售"),
            ("P001", "珍珠奶茶", "大杯", 40, 0, "充足在售"),
            ("P002", "四季春茶", "中杯", 30, 0, "充足在售"),
            ("P022", "杨枝甘露", "中杯", 0, 1, "临时沽清"),
        ],
    )
    monkeypatch.setattr(
        catalog,
        "options",
        lambda role="MAKER": {
            "specs": {"CUP": [{"spec_name": "中杯"}, {"spec_name": "大杯"}]},
            "toppings": [],
        },
    )

    cards = catalog.makeable_cards("MAKER")
    assert len(cards["attention"]) == 1
    assert len(cards["others"]) == 2
    assert cards["total_products"] == 3
    assert cards["total_rows"] == 4
    assert cards["others_products"] == 2
    assert cards["others_rows"] == 2


@pytest.fixture()
def maker_client():
    app = create_app(Config)
    app.config.update(TESTING=True)
    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["staff"] = {
                "employee_id": 3,
                "employee_code": "E003",
                "employee_name": "王强",
                "role": "MAKER",
            }
        yield client


def _sample_cards():
    return {
        "cup_names": ["中杯", "大杯"],
        "attention": [
            {
                "product_code": "P022",
                "product_name": "杨枝甘露",
                "cells": {
                    "中杯": {"makeable": 0, "status": "临时沽清", "ingredient_out": True},
                    "大杯": {"makeable": 0, "status": "临时沽清", "ingredient_out": True},
                },
                "status_label": "临时沽清",
                "status_tone": "danger",
            }
        ],
        "others": [
            {
                "product_code": "P001",
                "product_name": "珍珠奶茶",
                "cells": {
                    "中杯": {"makeable": 42, "status": "充足在售", "ingredient_out": False},
                    "大杯": {"makeable": 30, "status": "充足在售", "ingredient_out": False},
                },
                "status_label": "充足在售",
                "status_tone": "success",
            },
            {
                "product_code": "P002",
                "product_name": "四季春茶",
                "cells": {
                    "中杯": {"makeable": 55, "status": "充足在售", "ingredient_out": False},
                },
                "status_label": "充足在售",
                "status_tone": "success",
            },
        ],
        "total_products": 3,
        "total_rows": 5,
        "others_products": 2,
        "others_rows": 2,
    }


def test_maker_board_renders_inline_drinks_badges_buttons_and_fold_count(maker_client, monkeypatch):
    t1 = datetime(2026, 11, 9, 10, 15, 0)
    tickets = [
        {
            "order_id": 101,
            "order_no": "20261109-0001",
            "pickup_no": 1,
            "status": "PENDING",
            "status_label": "待制作",
            "status_tone": "secondary",
            "next_action_label": "开始制作",
            "order_time": t1,
            "amount_paid": Decimal("32.00"),
            "total_cups": 3,
            "items": [
                {
                    "line_no": 1,
                    "product_name": "珍珠奶茶",
                    "qty": 2,
                    "cup_spec": "大杯",
                    "sugar_spec": "半糖",
                    "ice_spec": "少冰",
                    "toppings": "珍珠×2、椰果",
                    "has_toppings": True,
                },
                {
                    "line_no": 2,
                    "product_name": "四季春茶",
                    "qty": 1,
                    "cup_spec": "中杯",
                    "sugar_spec": "无糖",
                    "ice_spec": "去冰",
                    "toppings": "",
                    "has_toppings": False,
                },
            ],
        },
        {
            "order_id": 102,
            "order_no": "20261109-0002",
            "pickup_no": 2,
            "status": "MAKING",
            "status_label": "制作中",
            "status_tone": "warning",
            "next_action_label": "制作完成",
            "order_time": t1,
            "amount_paid": Decimal("16.00"),
            "total_cups": 1,
            "items": [
                {
                    "line_no": 1,
                    "product_name": "芋泥波波奶茶",
                    "qty": 1,
                    "cup_spec": "大杯",
                    "sugar_spec": "微糖",
                    "ice_spec": "热饮",
                    "toppings": "波波",
                    "has_toppings": True,
                }
            ],
        },
        {
            "order_id": 103,
            "order_no": "20261109-0003",
            "pickup_no": 3,
            "status": "READY",
            "status_label": "待取餐",
            "status_tone": "success",
            "next_action_label": "确认取餐",
            "order_time": t1,
            "amount_paid": Decimal("14.00"),
            "total_cups": 1,
            "items": [
                {
                    "line_no": 1,
                    "product_name": "芝士绿茶",
                    "qty": 1,
                    "cup_spec": "中杯",
                    "sugar_spec": "七分糖",
                    "ice_spec": "正常冰",
                    "toppings": "",
                    "has_toppings": False,
                }
            ],
        },
    ]

    monkeypatch.setattr(maker, "board", lambda role: tickets)
    monkeypatch.setattr(catalog, "makeable_cards", lambda role: _sample_cards())

    resp = maker_client.get("/maker")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 行内饮品明细
    assert "饮品明细" in html
    assert "珍珠奶茶" in html
    assert "×2" in html
    assert "大杯 · 半糖 · 少冰" in html
    assert "加料：珍珠×2、椰果" in html
    assert "四季春茶" in html
    assert "无加料" in html

    # 状态徽章与阶段按钮
    assert 'badge bg-secondary">待制作' in html
    assert 'badge bg-warning">制作中' in html
    assert 'badge bg-success">待取餐' in html
    assert "开始制作" in html
    assert "制作完成" in html
    assert "确认取餐" in html
    assert "推到下一状态" not in html

    # 仅 PENDING 暴露取消按钮
    assert "/maker/order/101/cancel" in html
    assert "/maker/order/102/cancel" not in html
    assert "/maker/order/103/cancel" not in html

    # 折叠区计数与表格行数严格一致（2 个饮品 · 2 行）
    assert "2 个饮品 · 2 行" in html
    assert "3 个饮品 · 5 行" not in html


def test_maker_advance_route_flashes_order_no_not_order_id(maker_client, monkeypatch):
    monkeypatch.setattr(
        maker,
        "advance",
        lambda role, oid: {
            "order_id": oid,
            "order_no": "20261109-0001",
            "pickup_no": 1,
            "from": "PENDING",
            "to": "MAKING",
            "to_label": "制作中",
        },
    )
    monkeypatch.setattr(maker, "board", lambda role: [])
    monkeypatch.setattr(catalog, "makeable_cards", lambda role: _sample_cards())

    resp = maker_client.post("/maker/order/9876/next", follow_redirects=True)
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "订单 20261109-0001 已推进到「制作中」" in html
    assert "订单 9876" not in html
