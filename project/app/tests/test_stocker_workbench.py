"""库管员工作台页签化、格式化过滤器、手工沽清切换与内联错误恢复单元测试。

不依赖实时 SQL Server，通过 mock 数据访问层验证：
  1. Jinja 过滤器 fmtqty / fmtprice 的边界精度与去尾零规则；
  2. stock.overview 将预警拆分为 low_stock_alerts（< 4）与 manual_sold_out（== 4）；
  3. stock.set_sold_out 的权限、参数校验、停用拦截与正常提交；
  4. /stocker 三页签渲染、默认页签选择、无 <details> 折叠块、HTML5 数值约束与确认弹窗；
  5. /stocker/receive、/stocker/loss、/stocker/sold-out 的内联闪现错误恢复、页签保持、
     CSRF 保护与岗位权限拦截。
"""

import contextlib
from decimal import Decimal
import re

import pytest

from app import create_app
from config import Config
from dao import db, purchase_dao, stock_dao
from dao.errors import DaoError
from service import stock
from service.errors import BusinessRuleViolation, NotFound, PermissionDenied, ValidationError


def _sample_ingredients():
    return [
        # (id, code, name, unit, spec, qty_on_hand, reorder_point, target_level, cost, is_sold_out, is_active)
        (19, "I019", "布丁粉", "g", "1kg/袋", Decimal("260.000"), Decimal("1000.000"), Decimal("4000.000"), Decimal("0.0300"), False, True),
        (31, "I031", "芒果", "g", "5kg/箱", Decimal("15463.200"), Decimal("7500.000"), Decimal("37500.000"), Decimal("0.0180"), True, True),
        (54, "I054", "纯净水", "ml", "18.9L/桶", Decimal("37640.000"), Decimal("50000.000"), Decimal("200000.000"), Decimal("0.0020"), False, True),
        (60, "I060", "老款糖浆", "ml", "2L/瓶", Decimal("0.000"), Decimal("500.000"), Decimal("2000.000"), Decimal("0.0150"), False, False),
    ]


def _sample_alerts():
    return [
        # (id, code, name, unit, spec, qty_on_hand, reorder_point, target_level, suggested, alert_level, alert_priority)
        (19, "I019", "布丁粉", "g", "1kg/袋", Decimal("260.000"), Decimal("1000.000"), Decimal("4000.000"), Decimal("3740.000"), "严重不足", 2),
        (54, "I054", "纯净水", "ml", "18.9L/桶", Decimal("37640.000"), Decimal("50000.000"), Decimal("200000.000"), Decimal("162360.000"), "触及补货点", 3),
        (31, "I031", "芒果", "g", "5kg/箱", Decimal("15463.200"), Decimal("7500.000"), Decimal("37500.000"), Decimal("22036.800"), "人工沽清", 4),
    ]


def _sample_open_lines():
    return [
        # (detail_id, po_id, po_no, status, ing_id, code, name, unit, ordered, received, remaining, unit_price)
        (1, 10, "PO20260919001", "PARTIAL", 55, "I055", "椰浆", "ml", Decimal("3120.000"), Decimal("2829.400"), Decimal("290.600"), Decimal("0.0300")),
        (2, 11, "PO20260923008", "ORDERED", 54, "I054", "纯净水", "ml", Decimal("162360.000"), Decimal("0.000"), Decimal("162360.000"), Decimal("0.0020")),
    ]


class _FakeSession:
    def __init__(self):
        self.committed = False
        self.rolled_back = False

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


@pytest.fixture()
def app():
    instance = create_app(Config)
    instance.config.update(TESTING=True)
    return instance


@pytest.fixture()
def client(app):
    with app.test_client() as c:
        yield c


def _set_staff_session(client, role="STOCKER", employee_id=5, name="陈静"):
    with client.session_transaction() as sess:
        sess["staff"] = {"employee_id": employee_id, "employee_name": name, "role": role}


# ---------------------------------------------------------------- Jinja 格式化过滤器


@pytest.mark.parametrize(
    "raw,expected",
    [
        (Decimal("162360.000"), "162360"),
        (Decimal("0.000"), "0"),
        (Decimal("290.600"), "290.6"),
        (Decimal("15463.200"), "15463.2"),
        (Decimal("1.500"), "1.5"),
        (Decimal("0.125"), "0.125"),
        (None, ""),
    ],
)
def test_fmtqty_filter(app, raw, expected):
    fmtqty = app.jinja_env.filters["fmtqty"]
    assert fmtqty(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        (Decimal("0.0300"), "0.03"),
        (Decimal("0.0200"), "0.02"),
        (Decimal("12.5000"), "12.50"),
        (Decimal("0.0000"), "0.00"),
        (Decimal("0.0020"), "0.002"),
        (Decimal("0.0015"), "0.0015"),
        (Decimal("0.0008"), "0.0008"),
        (None, ""),
    ],
)
def test_fmtprice_filter(app, raw, expected):
    fmtprice = app.jinja_env.filters["fmtprice"]
    assert fmtprice(raw) == expected


# ---------------------------------------------------------------- Service 层逻辑


def test_overview_splits_low_stock_and_manual_sold_out(monkeypatch):
    fake_session = _FakeSession()

    @contextlib.contextmanager
    def _open_session(_user=None):
        yield fake_session

    monkeypatch.setattr(db, "open_session", _open_session)
    monkeypatch.setattr(stock_dao, "list_ingredients", lambda _s: _sample_ingredients())
    monkeypatch.setattr(stock_dao, "list_alerts", lambda _s: _sample_alerts())
    monkeypatch.setattr(purchase_dao, "list_open_lines", lambda _s: _sample_open_lines())
    monkeypatch.setattr(stock_dao, "ledger_drift", lambda _s: [])
    monkeypatch.setattr(stock_dao, "list_ledger_history", lambda _s, **_kw: [])

    data = stock.overview("STOCKER")
    assert [a[1] for a in data["low_stock_alerts"]] == ["I019", "I054"]
    assert [a[1] for a in data["manual_sold_out"]] == ["I031"]
    assert len(data["alerts"]) == 3


def test_set_sold_out_updates_and_validates(monkeypatch):
    fake_session = _FakeSession()
    calls = []

    @contextlib.contextmanager
    def _open_session(_user=None):
        yield fake_session

    monkeypatch.setattr(db, "open_session", _open_session)
    monkeypatch.setattr(
        stock_dao,
        "get_ingredient",
        lambda _s, iid: {
            31: _sample_ingredients()[1],
            60: _sample_ingredients()[3],
        }.get(iid),
    )
    monkeypatch.setattr(
        stock_dao,
        "set_sold_out",
        lambda _s, iid, val: calls.append((iid, val)) or 1,
    )

    res = stock.set_sold_out("STOCKER", "31", "0")
    assert res == {"ingredient_id": 31, "ingredient_name": "芒果", "is_sold_out": False}
    assert calls == [(31, False)]
    assert fake_session.committed is True

    with pytest.raises(PermissionDenied):
        stock.set_sold_out("CASHIER", "31", "0")
    with pytest.raises(ValidationError):
        stock.set_sold_out("STOCKER", "abc", "0")
    with pytest.raises(ValidationError):
        stock.set_sold_out("STOCKER", "31", "maybe")
    with pytest.raises(NotFound):
        stock.set_sold_out("STOCKER", "999", "1")
    with pytest.raises(BusinessRuleViolation):
        stock.set_sold_out("STOCKER", "60", "1")


# ---------------------------------------------------------------- Web 路由与模板渲染


def _patch_overview(monkeypatch, open_lines=None):
    lines = _sample_open_lines() if open_lines is None else open_lines
    monkeypatch.setattr(
        stock,
        "overview",
        lambda _role: {
            "ingredients": _sample_ingredients(),
            "alerts": _sample_alerts(),
            "low_stock_alerts": [a for a in _sample_alerts() if a[10] < 4],
            "manual_sold_out": [a for a in _sample_alerts() if a[10] == 4],
            "open_lines": lines,
            "drift": [],
        },
    )


def test_stocker_page_renders_tabs_formatting_bounds_and_modal(client, monkeypatch):
    _patch_overview(monkeypatch)
    _set_staff_session(client, "STOCKER")

    resp = client.get("/stocker")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 无折叠 <details>
    assert "<details" not in html
    # 三页签与计数
    assert 'id="tab-receive"' in html
    assert 'id="tab-alerts"' in html
    assert 'id="tab-inventory"' in html
    assert 'id="pane-receive"' in html
    # 有待收货时默认选中 receive
    assert re.search(r'id="tab-receive"[^>]*aria-selected="true"', html)
    # 格式化：无多余尾零，小额单价不显示成 0.00
    assert "162360.000" not in html
    assert "162360 ml" in html
    assert ">0.002<" in html
    # 低库存与人工沽清分离且有恢复在售入口
    assert "低于补货点的原料（2 条）" in html
    assert "人工沽清的原料（1 条）" in html
    assert "/stocker/sold-out" in html
    assert "恢复在售" in html
    # HTML5 数值边界与确认弹窗
    assert 'type="number"' in html
    assert 'min="0.001"' in html
    assert 'step="0.001"' in html
    assert 'id="lossConfirmModal"' in html
    assert "stocker.js" in html


def test_stocker_page_respects_tab_query_and_empty_receive_default(client, monkeypatch):
    _patch_overview(monkeypatch, open_lines=[])
    _set_staff_session(client, "STOCKER")

    # 无待收货时默认落在 alerts 页签
    resp_default = client.get("/stocker")
    assert resp_default.status_code == 200
    assert re.search(r'id="tab-alerts"[^>]*aria-selected="true"', resp_default.get_data(as_text=True))

    # 显式 ?tab=inventory 停留在 inventory 页签
    resp_inv = client.get("/stocker?tab=inventory")
    assert resp_inv.status_code == 200
    assert re.search(r'id="tab-inventory"[^>]*aria-selected="true"', resp_inv.get_data(as_text=True))


def test_stocker_post_routes_flash_inline_errors_and_preserve_tab(client, monkeypatch):
    _patch_overview(monkeypatch)
    _set_staff_session(client, "STOCKER")

    def _fail_receive(*_args):
        raise BusinessRuleViolation("「椰浆」本单还差 290.6ml，不能收 999ml")

    def _fail_loss(*_args):
        raise ValidationError("报损必须填写原因")

    def _fail_sold_out(*_args):
        raise BusinessRuleViolation("「老款糖浆」已停用，无需标记手工沽清")

    monkeypatch.setattr(stock, "receive", _fail_receive)
    monkeypatch.setattr(stock, "loss", _fail_loss)
    monkeypatch.setattr(stock, "set_sold_out", _fail_sold_out)

    r1 = client.post("/stocker/receive", data={"detail_id": "1", "qty": "999", "tab": "receive"})
    assert r1.status_code == 302
    assert r1.headers["Location"].endswith("/stocker?tab=receive")
    p1 = client.get(r1.headers["Location"]).get_data(as_text=True)
    assert "alert-danger" in p1
    assert "不能收 999ml" in p1

    r2 = client.post("/stocker/loss", data={"ingredient_id": "19", "qty": "1", "remark": "", "tab": "inventory"})
    assert r2.status_code == 302
    assert r2.headers["Location"].endswith("/stocker?tab=inventory")
    p2 = client.get(r2.headers["Location"]).get_data(as_text=True)
    assert "alert-danger" in p2
    assert "报损必须填写原因" in p2

    r3 = client.post("/stocker/sold-out", data={"ingredient_id": "60", "is_sold_out": "1", "tab": "alerts"})
    assert r3.status_code == 302
    assert r3.headers["Location"].endswith("/stocker?tab=alerts")
    p3 = client.get(r3.headers["Location"]).get_data(as_text=True)
    assert "alert-danger" in p3
    assert "无需标记手工沽清" in p3


def test_sold_out_route_enforces_role_and_csrf(monkeypatch):
    _patch_overview(monkeypatch)
    monkeypatch.setattr(
        stock,
        "set_sold_out",
        lambda _r, iid, val: {"ingredient_id": int(iid), "ingredient_name": "芒果", "is_sold_out": val == "1"},
    )

    instance = create_app(Config)
    instance.config.update(TESTING=True, CSRF_TEST_ENFORCE=True)
    with instance.test_client() as c:
        # 1. 缺 CSRF 被拒绝（403）
        _set_staff_session(c, "STOCKER")
        no_csrf = c.post("/stocker/sold-out", data={"ingredient_id": "31", "is_sold_out": "0"})
        assert no_csrf.status_code == 403

        # 2. 带有效 CSRF 成功切换并跳回原页签
        page = c.get("/stocker?tab=alerts").get_data(as_text=True)
        token = re.search(r'name="csrf_token"\s+value="([^"]+)"', page).group(1)
        ok = c.post(
            "/stocker/sold-out",
            data={"csrf_token": token, "ingredient_id": "31", "is_sold_out": "0", "tab": "alerts"},
        )
        assert ok.status_code == 302
        assert ok.headers["Location"].endswith("/stocker?tab=alerts")

        # 3. 非库管/店长岗位被业务层 403 拦截
        _set_staff_session(c, "CASHIER", employee_id=2, name="王芳")
        denied = c.post(
            "/stocker/sold-out",
            data={"csrf_token": token, "ingredient_id": "31", "is_sold_out": "0"},
        )
        assert denied.status_code == 403


# ---------------------------------------------------------------- 实盘盘点（第四页签）


def _sample_ingredients_with_zero_active():
    return _sample_ingredients() + [
        (55, "I055", "椰浆", "ml", "1L/盒", Decimal("0.000"), Decimal("2000.000"), Decimal("8000.000"), Decimal("0.0300"), False, True),
    ]


def test_stocktake_service_mixed_surplus_deficit_and_zero_stock_recount(monkeypatch):
    fake_session = _FakeSession()
    adjust_calls = []
    rows_by_id = {r[0]: r for r in _sample_ingredients_with_zero_active()}

    @contextlib.contextmanager
    def _open_session(_user=None):
        try:
            yield fake_session
        except BaseException:
            fake_session.rollback()
            raise

    monkeypatch.setattr(db, "open_session", _open_session)
    monkeypatch.setattr(stock_dao, "get_ingredient_for_update", lambda _s, iid: rows_by_id.get(iid))
    monkeypatch.setattr(
        stock_dao,
        "adjust_stock",
        lambda _s, iid, delta, reason, op_id: adjust_calls.append((iid, delta, reason, op_id)),
    )

    result = stock.stocktake(
        "STOCKER",
        5,
        [
            {"ingredient_id": "19", "actual_qty": "260", "remark": ""},           # 无差异，跳过
            {"ingredient_id": "31", "actual_qty": "14200", "remark": "切果损耗"},  # 盘亏 -1263.2
            {"ingredient_id": "55", "actual_qty": "500", "remark": "货架底找回"},  # 零库存复盘 +500
        ],
        default_remark="12月24日闭店日盘",
    )

    assert fake_session.committed is True
    assert fake_session.rolled_back is False
    assert result["adjusted_count"] == 2
    assert result["surplus_count"] == 1
    assert result["deficit_count"] == 1
    # -1263.2 * 0.018 + 500 * 0.030 = -22.7376 + 15.0 = -7.7376 -> -7.74
    assert result["net_cost_impact"] == Decimal("-7.74")

    assert len(adjust_calls) == 2
    assert adjust_calls[0] == (
        31,
        Decimal("-1263.200"),
        "[实盘盘点] 12月24日闭店日盘；切果损耗",
        5,
    )
    assert adjust_calls[1] == (
        55,
        Decimal("500.000"),
        "[实盘盘点] 12月24日闭店日盘；货架底找回",
        5,
    )


def test_stocktake_service_validation_inactive_and_role_guards(monkeypatch):
    rows_by_id = {r[0]: r for r in _sample_ingredients_with_zero_active()}
    fake_session = _FakeSession()

    @contextlib.contextmanager
    def _open_session(_user=None):
        try:
            yield fake_session
        except BaseException:
            fake_session.rollback()
            raise

    monkeypatch.setattr(db, "open_session", _open_session)
    monkeypatch.setattr(stock_dao, "get_ingredient_for_update", lambda _s, iid: rows_by_id.get(iid))
    monkeypatch.setattr(stock_dao, "adjust_stock", lambda *_a: None)

    with pytest.raises(PermissionDenied):
        stock.stocktake("CASHIER", 2, [{"ingredient_id": 19, "actual_qty": "300"}], "日盘")

    with pytest.raises(PermissionDenied):
        stock.stocktake("MAKER", 3, [{"ingredient_id": 19, "actual_qty": "300"}], "日盘")

    with pytest.raises(ValidationError, match="暂无差异项"):
        stock.stocktake("STOCKER", 5, [], "日盘")

    # 仅录入与账面结存一致的数量 -> 拒绝空提交
    with pytest.raises(ValidationError, match="暂无差异项"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 19, "actual_qty": "260"}], "日盘")
    assert fake_session.committed is False

    # 负数、超 3 位小数、重复原料
    with pytest.raises(ValidationError, match="不能小于 0"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 19, "actual_qty": "-1"}], "日盘")
    with pytest.raises(ValidationError, match="3 位小数"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 19, "actual_qty": "1.1234"}], "日盘")
    with pytest.raises(ValidationError, match="重复原料"):
        stock.stocktake(
            "STOCKER",
            5,
            [
                {"ingredient_id": 19, "actual_qty": "300"},
                {"ingredient_id": 19, "actual_qty": "310"},
            ],
            "日盘",
        )

    # 停用原料拦截
    with pytest.raises(BusinessRuleViolation, match="已停用"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 60, "actual_qty": "100"}], "日盘")

    # 原料不存在
    with pytest.raises(NotFound, match="不存在"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 999, "actual_qty": "100"}], "日盘")

    # 缺少盘点原因
    with pytest.raises(ValidationError, match="缺少盘点原因"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 19, "actual_qty": "300"}], "")

    # 原因超 200 字符
    with pytest.raises(ValidationError, match="200"):
        stock.stocktake("STOCKER", 5, [{"ingredient_id": 19, "actual_qty": "300"}], "长" * 195)


def test_stocktake_service_rolls_back_whole_batch_on_dao_error(monkeypatch):
    rows_by_id = {r[0]: r for r in _sample_ingredients_with_zero_active()}
    fake_session = _FakeSession()
    calls = []

    @contextlib.contextmanager
    def _open_session(_user=None):
        try:
            yield fake_session
        except BaseException:
            fake_session.rollback()
            raise

    def _adjust_fail_on_second(_s, iid, delta, reason, op_id):
        calls.append((iid, delta))
        if iid == 31:
            raise DaoError("DB_ERROR", "库存调整：会变成负库存", native=51415)

    monkeypatch.setattr(db, "open_session", _open_session)
    monkeypatch.setattr(stock_dao, "get_ingredient_for_update", lambda _s, iid: rows_by_id.get(iid))
    monkeypatch.setattr(stock_dao, "adjust_stock", _adjust_fail_on_second)

    with pytest.raises(BusinessRuleViolation, match="芒果（I031）"):
        stock.stocktake(
            "MANAGER",
            1,
            [
                {"ingredient_id": 19, "actual_qty": "320"},
                {"ingredient_id": 31, "actual_qty": "0"},
            ],
            default_remark="闭店复盘",
        )

    assert len(calls) == 2
    assert fake_session.committed is False
    assert fake_session.rolled_back is True


def test_stocker_stocktake_tab_renders_controls_zero_stock_and_disabled_inactive(client, monkeypatch):
    monkeypatch.setattr(
        stock,
        "overview",
        lambda _role: {
            "ingredients": _sample_ingredients_with_zero_active(),
            "alerts": _sample_alerts(),
            "low_stock_alerts": [a for a in _sample_alerts() if a[10] < 4],
            "manual_sold_out": [a for a in _sample_alerts() if a[10] == 4],
            "open_lines": _sample_open_lines(),
            "drift": [],
        },
    )
    _set_staff_session(client, "STOCKER")

    resp = client.get("/stocker?tab=stocktake")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert "<details" not in html
    assert "没有假入口" not in html
    assert "dbo.usp_stock_adjust" in html
    assert re.search(r'id="tab-stocktake"[^>]*aria-selected="true"', html)
    assert 'id="pane-stocktake"' in html
    assert 'id="stocktakeForm"' in html
    assert 'id="stocktake-search"' in html
    assert 'id="stocktake-diff-only"' in html
    assert 'id="stocktake-clear-btn"' in html
    assert 'id="stocktake-review-btn"' in html
    assert 'id="stocktakeConfirmModal"' in html
    assert "零库存可复盘" in html
    assert 'name="actual_qty_55"' in html
    assert 'min="0"' in html
    # 停用原料 I060 在盘点表内禁用
    assert re.search(r'name="actual_qty_60"[^>]*disabled', html)


def test_stocktake_route_submits_flashes_and_enforces_role_and_csrf(monkeypatch):
    _patch_overview(monkeypatch)
    captured = {}

    def _fake_stocktake(role, staff_id, items, default_remark=""):
        captured["args"] = (role, staff_id, items, default_remark)
        return {
            "adjusted_count": 2,
            "surplus_count": 1,
            "deficit_count": 1,
            "net_cost_impact": Decimal("-7.74"),
            "items": [],
        }

    monkeypatch.setattr(stock, "stocktake", _fake_stocktake)

    instance = create_app(Config)
    instance.config.update(TESTING=True, CSRF_TEST_ENFORCE=True)
    with instance.test_client() as c:
        _set_staff_session(c, "STOCKER", employee_id=5, name="陈静")

        # 1. 缺 CSRF 返回 403
        no_csrf = c.post(
            "/stocker/stocktake",
            data={"ingredient_ids": ["19"], "actual_qty_19": "320", "default_remark": "日盘"},
        )
        assert no_csrf.status_code == 403

        # 2. 带有效 CSRF 成功提交，重定向回 stocktake 页签并闪现净影响
        page = c.get("/stocker?tab=stocktake").get_data(as_text=True)
        token = re.search(r'name="csrf_token"\s+value="([^"]+)"', page).group(1)
        ok = c.post(
            "/stocker/stocktake",
            data={
                "csrf_token": token,
                "tab": "stocktake",
                "default_remark": "12月24日闭店日盘",
                "ingredient_ids": ["19", "31"],
                "actual_qty_19": "320",
                "remark_19": "",
                "actual_qty_31": "",
                "remark_31": "",
            },
        )
        assert ok.status_code == 302
        assert ok.headers["Location"].endswith("/stocker?tab=stocktake")
        assert captured["args"] == (
            "STOCKER",
            5,
            [{"ingredient_id": "19", "actual_qty": "320", "remark": ""}],
            "12月24日闭店日盘",
        )
        follow = c.get(ok.headers["Location"]).get_data(as_text=True)
        assert "alert-success" in follow
        assert "共调整 2 项（盘盈 1 项，盘亏 1 项），估算成本净影响 -¥7.74" in follow

        # 3. 业务异常时闪现错误并停留在 stocktake 页签
        monkeypatch.setattr(
            stock,
            "stocktake",
            lambda *_a, **_kw: (_ for _ in ()).throw(BusinessRuleViolation("原料「芒果（I031）」调账失败：负库存")),
        )
        err = c.post(
            "/stocker/stocktake",
            data={
                "csrf_token": token,
                "tab": "stocktake",
                "default_remark": "日盘",
                "ingredient_ids": ["31"],
                "actual_qty_31": "0",
            },
        )
        assert err.status_code == 302
        assert err.headers["Location"].endswith("/stocker?tab=stocktake")
        err_page = c.get(err.headers["Location"]).get_data(as_text=True)
        assert "alert-danger" in err_page
        assert "原料「芒果（I031）」调账失败" in err_page

        # 4. 非库管/店长岗位被拦截（CASHIER / MAKER）
        for role, eid in (("CASHIER", 2), ("MAKER", 3)):
            _set_staff_session(c, role, employee_id=eid, name="测试员")
            denied = c.post(
                "/stocker/stocktake",
                data={"csrf_token": token, "ingredient_ids": ["19"], "actual_qty_19": "320"},
            )
            assert denied.status_code == 403


def test_stocktake_design_system_alignment_and_mobile_rules(client, monkeypatch):
    import pathlib

    _patch_overview(monkeypatch)
    _set_staff_session(client, "STOCKER")

    html = client.get("/stocker?tab=stocktake").get_data(as_text=True)
    app_dir = pathlib.Path(__file__).resolve().parent.parent
    css = (app_dir / "web" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    js = (app_dir / "web" / "static" / "js" / "stocker.js").read_text(encoding="utf-8")

    # 1. 容器统一复用 .surface-card，不再使用独立 .stocktake-table-card；工具栏绑定 --md-radius-card
    assert "stocktake-table-card" not in html
    assert ".stocktake-table-card" not in css
    assert re.search(
        r'<div class="table-responsive surface-card">\s*<table class="table align-middle mb-0 stocktake-table">',
        html,
    )
    toolbar_rule = re.search(r"\.stocktake-toolbar\s*\{([^}]*)\}", css)
    assert toolbar_rule and "border-radius: var(--md-radius-card)" in toolbar_rule.group(1)

    # 2. 移除 .stocktake-table thead th 非标覆写，徽章与确认弹窗表格使用全站字阶 Token
    assert ".stocktake-table thead th" not in css
    for cls in (r"\.stocktake-badge-zero", r"\.stocktake-badge-inactive", r"\.stocktake-confirm-table th"):
        m = re.search(cls + r"\s*\{([^}]*)\}", css)
        assert m and "font-size: var(--font-size-xs)" in m.group(1)
    confirm_td = re.search(r"\.stocktake-confirm-table td\s*\{([^}]*)\}", css)
    assert confirm_td and "font-size: var(--font-size-md)" in confirm_td.group(1)

    # 3. 无未加载字重 fw-semibold
    assert "fw-semibold" not in html
    assert "fw-semibold" not in js

    # 4. 空态复用 empty_state compact 宏并带 data-stocktake-reset
    empty_block = re.search(r"<tr data-stocktake-empty[^>]*>(.*?)</tr>", html, re.S)
    assert empty_block
    assert "empty-state--compact" in empty_block.group(1)
    assert "bi-funnel" in empty_block.group(1)
    assert "data-stocktake-reset" in empty_block.group(1)
    assert "data-stocktake-reset" in js

    # 5. 盘盈徽章使用全站成功色 Token；默认差异徽章为中性色；JS 支持动态切换
    surplus_pill = re.search(r"\.stocktake-pill-surplus\s*\{([^}]*)\}", css)
    assert surplus_pill
    assert "var(--md-success-container)" in surplus_pill.group(1)
    assert "var(--md-on-success-container)" in surplus_pill.group(1)
    assert re.search(
        r'class="stocktake-pill stocktake-pill-neutral tabular-nums" id="stocktake-stat-variance"',
        html,
    )
    assert "variancePillClass" in js

    # 6. 确认弹窗流水方向映射为中文标签
    assert 'PURCHASE_IN: "采购入库"' in js
    assert 'LOSS: "报损出库"' in js

    # 7 & 8. 移动端 767.98px 断点包含盘点工具栏全宽与横向页签右侧渐隐提示
    mobile_block = re.search(r"@media \(max-width:\s*767\.98px\)\s*\{(.*?)\n\}\s*\n\s*@media", css, re.S)
    assert mobile_block
    mobile_css = mobile_block.group(1)
    for selector in (
        ".stocktake-toolbar-left",
        ".stocktake-toolbar-right",
        ".stocktake-search",
        ".stocktake-default-remark",
        ".stocker-tabs",
        ".menu-tabs",
    ):
        assert selector in mobile_css

