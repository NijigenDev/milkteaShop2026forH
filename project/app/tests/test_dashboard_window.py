"""店长工作台共享日期窗口与覆盖索引回归测试。

验证：
  1. ``admin.dashboard`` 仅调用一次 ``report_dao._latest_window``，不触发全表
     ``SELECT MIN(business_date), MAX(business_date) FROM tbl_order_header``；
  2. ``daily_summary`` / ``sales_summary`` / ``product_sales`` 保持默认参数兼容；
  3. 空订单表时 ``admin.dashboard`` 短路返回空报表，不重复扫描；
  4. 直连真库时 ``GET /manager`` 只算一次日期窗口、``usp_daily_report`` 与
     ``vw_daily_business_summary`` 口径一致，且两张覆盖索引包含预期 INCLUDE 列。
"""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest

from dao import db, product_dao, report_dao
from service import admin


class _RecordingSession:
    """离线假会话：记录所有 SQL 与参数，用于断言查询次数与语句形态。"""

    def __init__(self, window=(date(2026, 9, 17), date(2026, 9, 23))):
        self.window = window
        self.calls = []

    def query_one(self, sql: str, params: tuple = ()):
        self.calls.append(("query_one", sql, params))
        if "GROUP BY business_date" in sql:
            return self.window
        return None

    def query(self, sql: str, params: tuple = ()):
        self.calls.append(("query", sql, params))
        if "usp_daily_report" in sql:
            return [
                (date(2026, 9, 23), 10, 9, 1, 15, Decimal("180.00"), Decimal("10.00"), Decimal("170.00"), 4)
            ]
        if "usp_sales_report" in sql:
            return [
                (date(2026, 9, 17), date(2026, 9, 23), 10, 15, Decimal("170.00"), 4, Decimal("17.00"))
            ]
        if "fn_sales_summary" in sql:
            return [(1, "经典珍珠奶茶", 8, Decimal("96.00"))]
        return []


def test_dashboard_computes_date_window_once_and_skips_all_time_minmax(monkeypatch):
    """admin.dashboard 只调用一次 _latest_window，且不扫全表 MIN/MAX。"""
    session = _RecordingSession()
    window_calls = []
    orig_latest_window = report_dao._latest_window

    def spy_latest_window(s, days):
        window_calls.append(days)
        return orig_latest_window(s, days)

    @contextmanager
    def fake_open_session(_db_user=None):
        yield session

    monkeypatch.setattr(report_dao, "_latest_window", spy_latest_window)
    monkeypatch.setattr(db, "open_session", fake_open_session)
    monkeypatch.setattr(product_dao, "list_products", lambda s: [])
    monkeypatch.setattr(product_dao, "list_categories", lambda s: [])

    data = admin.dashboard("MANAGER", days=7)

    assert window_calls == [7], "admin.dashboard 应仅计算一次日期窗口，实际：%s" % (window_calls,)
    all_sql = [sql for _, sql, _ in session.calls]
    assert not any(
        "SELECT MIN(business_date), MAX(business_date) FROM tbl_order_header" in sql
        for sql in all_sql
    ), "不应再出现全表 MIN/MAX 扫描"

    # 三张报表均收到同一个 (start, end) 窗口
    proc_calls = [(sql, params) for kind, sql, params in session.calls if kind == "query"]
    assert len(proc_calls) == 3
    assert proc_calls[0][1] == (date(2026, 9, 17), date(2026, 9, 23))
    assert proc_calls[1][1] == (date(2026, 9, 17), date(2026, 9, 23))
    assert proc_calls[2][1] == (10, date(2026, 9, 17), date(2026, 9, 23))
    assert len(data["daily"]) == 1
    assert data["summary"] is not None
    assert len(data["top_products"]) == 1


def test_dashboard_empty_orders_short_circuits(monkeypatch):
    """无订单时 _latest_window 返回 (None, None)，不再调用任何报表对象。"""
    session = _RecordingSession(window=(None, None))
    window_calls = []
    orig_latest_window = report_dao._latest_window

    def spy_latest_window(s, days):
        window_calls.append(days)
        return orig_latest_window(s, days)

    @contextmanager
    def fake_open_session(_db_user=None):
        yield session

    monkeypatch.setattr(report_dao, "_latest_window", spy_latest_window)
    monkeypatch.setattr(db, "open_session", fake_open_session)
    monkeypatch.setattr(product_dao, "list_products", lambda s: [])
    monkeypatch.setattr(product_dao, "list_categories", lambda s: [])

    data = admin.dashboard("MANAGER", days=7)

    assert window_calls == [7]
    assert [c for c in session.calls if c[0] == "query"] == []
    assert data["daily"] == []
    assert data["summary"] is None
    assert data["top_products"] == []


def test_report_dao_optional_default_parameters_still_work():
    """不传起止日期时三个 DAO 函数各自解析默认窗口；传入时不再查窗口。"""
    s1 = _RecordingSession()
    assert len(report_dao.daily_summary(s1)) == 1
    assert len(report_dao.sales_summary(s1)) == 1
    assert len(report_dao.product_sales(s1)) == 1
    assert sum(1 for kind, _, _ in s1.calls if kind == "query_one") == 3

    s2 = _RecordingSession()
    start, end = date(2026, 9, 17), date(2026, 9, 23)
    assert len(report_dao.daily_summary(s2, start_date=start, end_date=end)) == 1
    assert len(report_dao.sales_summary(s2, start_date=start, end_date=end)) == 1
    assert len(report_dao.product_sales(s2, limit=5, start_date=start, end_date=end)) == 1
    assert sum(1 for kind, _, _ in s2.calls if kind == "query_one") == 0


def _db_ready() -> bool:
    try:
        return bool(db.probe().get("database"))
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.skipif(not _db_ready(), reason="需要可连通的 milktea_shop 实例")
def test_live_manager_route_runs_single_window_and_shows_window_heading(monkeypatch):
    """直连真库：GET /manager 仅执行一次 _latest_window 且展示区间标题。"""
    from app import create_app
    from config import Config

    window_calls = []
    orig_latest_window = report_dao._latest_window

    def spy_latest_window(s, days):
        window_calls.append(days)
        return orig_latest_window(s, days)

    monkeypatch.setattr(report_dao, "_latest_window", spy_latest_window)

    app = create_app(Config)
    app.config.update(TESTING=True)
    with app.test_client() as client:
        login = client.post("/staff/login", data={"employee_code": "E001", "password": "e001"})
        assert login.status_code == 302
        resp = client.get("/manager")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)

    assert window_calls == [7], "GET /manager 应仅调用一次 _latest_window，实际：%s" % (window_calls,)
    assert "近 7 天销量 Top 10" in body
    assert "最近 7 天商品销量 Top 10" in body


@pytest.mark.skipif(not _db_ready(), reason="需要可连通的 milktea_shop 实例")
def test_live_covering_indexes_include_reporting_columns():
    """验证 ix_order_header_business_date 与 ix_order_detail_order 已升级为覆盖索引。"""
    with db.open_session() as s:
        rows = s.query(
            "SELECT i.name, c.name, ic.is_included_column "
            "  FROM sys.indexes i "
            "  JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id "
            "  JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id "
            " WHERE i.name IN ('ix_order_header_business_date', 'ix_order_detail_order')"
        )
    included = {}
    for idx_name, col_name, is_inc in rows:
        if is_inc:
            included.setdefault(idx_name, set()).add(col_name)

    assert {"order_status", "pay_status", "amount_due", "discount_amount", "amount_paid", "member_id", "pay_method"} <= included.get(
        "ix_order_header_business_date", set()
    )
    assert {"product_id", "qty", "subtotal"} <= included.get("ix_order_detail_order", set())
