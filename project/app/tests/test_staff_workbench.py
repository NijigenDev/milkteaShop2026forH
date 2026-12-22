"""四个岗位工作台的功能断言 + 三层一致的越权断言。

课程任务⑥要求"至少区分店员和顾客两类角色"，任务⑤要求"增删改查"，
任务⑦要求"分别验证合法写入和越权操作失败"。这里按岗位把这三件事钉住：

* **店长**：商品档案的新建 / 修改 / 下架（下架 = 删除的等价物）；
* **库管员**：按采购单收货、报损 —— 且必须验证"改数量必留流水"（A6 不变量）；
* **收银员**：代客下单，散客单不产生积分；
* **跨岗位**：不该进的页面必须是业务层 403，而不是数据层 229。

每条写操作都自己清理干净：测试不能改变三份基线快照的期望值。
"""

import contextlib
import datetime
import pathlib
import re
from decimal import Decimal

import pytest

from app import create_app
from config import Config
from dao import db, order_dao, product_dao, stock_dao
from service import catalog, maker
from service.errors import BusinessRuleViolation, ValidationError

TEST_CODE = "ZZTEST01"

STAFF = {
    "MANAGER": ("E001", "e001"),
    "CASHIER": ("E002", "e002"),
    "MAKER": ("E003", "e003"),
    "STOCKER": ("E005", "e005"),
}


def _db_ready() -> bool:
    try:
        return bool(db.probe().get("database"))
    except Exception:  # noqa: BLE001
        return False


_DB_AVAILABLE = _db_ready()
requires_db = pytest.mark.skipif(not _DB_AVAILABLE, reason="需要可连通的 milktea_shop 实例")


@pytest.fixture()
def client():
    app = create_app(Config)
    app.config.update(TESTING=True)
    with app.test_client() as c:
        yield c


def login_staff(client, role):
    code, password = STAFF[role]
    return client.post("/staff/login", data={"employee_code": code, "password": password})


def _manager():
    return db.open_session("usr_test_manager")


def _cleanup_product(code=TEST_CODE):
    with _manager() as s:
        for row in product_dao.list_products(s):
            if row[1] == code:
                product_dao.hard_delete(s, row[0])
        s.commit()


def _row_by_code(s, code):
    for row in product_dao.list_products(s):
        if row[1] == code:
            return row
    return None


@pytest.fixture(autouse=True)
def _guard():
    if _DB_AVAILABLE:
        _cleanup_product()
    yield
    if _DB_AVAILABLE:
        _cleanup_product()


# ---------------------------------------------------------------- 角色界面


@requires_db
@pytest.mark.parametrize(
    "role,url",
    [("MANAGER", "/manager"), ("CASHIER", "/cashier"), ("STOCKER", "/stocker"), ("MAKER", "/maker")],
)
def test_each_role_has_its_own_workbench(client, role, url):
    login_staff(client, role)
    assert client.get(url).status_code == 200


@requires_db
@pytest.mark.parametrize(
    "role,url",
    [
        ("CASHIER", "/manager"),
        ("MAKER", "/manager"),
        ("STOCKER", "/cashier"),
        ("MAKER", "/stocker"),
        ("CASHIER", "/stocker"),
        ("STOCKER", "/manager"),
    ],
)
def test_workbench_is_denied_by_business_layer(client, role, url):
    """必须断言文案：数据层 229 翻译后也是 403，只看状态码挡不住回归。"""
    login_staff(client, role)
    response = client.get(url)
    assert response.status_code == 403
    assert "当前岗位无权进入该页面" in response.get_data(as_text=True)


@requires_db
def test_staff_login_lands_on_own_workbench(client):
    for role, path in [
        ("MANAGER", "/manager"),
        ("CASHIER", "/cashier"),
        ("STOCKER", "/stocker"),
        ("MAKER", "/maker"),
    ]:
        response = login_staff(client, role)
        assert response.status_code == 302
        assert response.headers["Location"].endswith(path)


# ------------------------------------------------------------ 商品档案维护


@requires_db
def test_manager_can_create_edit_and_retire_product(client):
    login_staff(client, "MANAGER")
    created = client.post(
        "/manager/product/new",
        data={
            "product_code": TEST_CODE,
            "product_name": "测试新品",
            "category_id": "2",
            "base_price": "12.50",
            "product_status": "ON_SALE",
        },
    )
    assert created.status_code == 302

    with _manager() as s:
        row = _row_by_code(s, TEST_CODE)
    assert row is not None
    assert row[2] == "测试新品"
    assert str(row[4]) == "12.5000"
    assert row[5] == "ON_SALE"
    product_id = row[0]

    edited = client.post(
        "/manager/product/%d/edit" % product_id,
        data={"product_name": "测试新品改", "base_price": "13.00", "product_status": "ON_SALE"},
    )
    assert edited.status_code == 302
    with _manager() as s:
        row = _row_by_code(s, TEST_CODE)
    assert row[2] == "测试新品改"
    assert str(row[4]) == "13.0000"

    retired = client.post("/manager/product/%d/retire" % product_id)
    assert retired.status_code == 302
    with _manager() as s:
        row = _row_by_code(s, TEST_CODE)
    assert row[5] == "OFF_SALE", "下架是删除的等价物"

    # 再下架一次是业务规则不满足，不是 500
    again = client.post("/manager/product/%d/retire" % product_id)
    assert again.status_code == 409


@requires_db
def test_product_maintenance_rejects_bad_input(client):
    login_staff(client, "MANAGER")
    bad_price = client.post(
        "/manager/product/new",
        data={
            "product_code": TEST_CODE,
            "product_name": "负价",
            "category_id": "2",
            "base_price": "-1",
            "product_status": "ON_SALE",
        },
    )
    assert bad_price.status_code == 400

    bad_status = client.post(
        "/manager/product/new",
        data={
            "product_code": TEST_CODE,
            "product_name": "坏状态",
            "category_id": "2",
            "base_price": "1",
            "product_status": "SOLD",
        },
    )
    assert bad_status.status_code == 400


@requires_db
def test_cashier_cannot_maintain_products(client):
    login_staff(client, "CASHIER")
    response = client.post(
        "/manager/product/new",
        data={
            "product_code": TEST_CODE,
            "product_name": "越权",
            "category_id": "2",
            "base_price": "1",
            "product_status": "ON_SALE",
        },
    )
    assert response.status_code == 403
    with _manager() as s:
        assert _row_by_code(s, TEST_CODE) is None


# ---------------------------------------------------------------- 库存调整


def _ingredient_with_stock():
    with _manager() as s:
        for row in stock_dao.list_ingredients(s):
            if float(row[5]) > 10 and row[10]:
                return row
    pytest.skip("没有可用原料")


@requires_db
def test_loss_writes_ledger_and_keeps_invariant(client):
    ingredient = _ingredient_with_stock()
    ingredient_id, name, before = ingredient[0], ingredient[2], float(ingredient[5])
    login_staff(client, "STOCKER")

    response = client.post(
        "/stocker/loss",
        data={"ingredient_id": str(ingredient_id), "qty": "1.500", "remark": "测试报损"},
    )
    assert response.status_code == 302

    try:
        with _manager() as s:
            after = float(stock_dao.get_ingredient(s, ingredient_id)[5])
            assert abs((before - after) - 1.5) < 1e-6, "数量必须正好减 1.5"
            assert stock_dao.ledger_drift(s) == [], "改数量必须同时留流水（A6 不变量）"
            rows = s.query(
                "SELECT TOP 1 ledger_type, ref_type, qty, remark, operator_id "
                "  FROM tbl_stock_ledger WHERE ingredient_id = ? ORDER BY ledger_id DESC",
                (ingredient_id,),
            )
        assert rows[0][0] == "LOSS"
        assert rows[0][1] == "MANUAL"
        assert float(rows[0][2]) == -1.5
        assert rows[0][3] == "测试报损"
        assert rows[0][4] == 5, "操作人要落库管员 E005"
    finally:
        # 断言失败也要把痕迹清掉：测试库不是垃圾桶（用 dbo 清理，非 dbo 角色被触发器禁止删流水）
        with db.open_session() as s:
            s.execute(
                "DELETE FROM tbl_stock_ledger WHERE ledger_id = "
                "(SELECT MAX(ledger_id) FROM tbl_stock_ledger WHERE ingredient_id = ?)",
                (ingredient_id,),
            )
            s.execute(
                "UPDATE tbl_ingredient SET qty_on_hand = qty_on_hand + 1.5 WHERE ingredient_id = ?",
                (ingredient_id,),
            )
            s.commit()
            assert abs(float(stock_dao.get_ingredient(s, ingredient_id)[5]) - before) < 1e-6


@requires_db
def test_loss_requires_reason_and_positive_qty(client):
    ingredient = _ingredient_with_stock()
    login_staff(client, "STOCKER")
    no_reason = client.post(
        "/stocker/loss",
        data={"ingredient_id": str(ingredient[0]), "qty": "1", "remark": "  "},
    )
    assert no_reason.status_code == 400
    negative = client.post(
        "/stocker/loss",
        data={"ingredient_id": str(ingredient[0]), "qty": "0", "remark": "数量为零"},
    )
    assert negative.status_code == 400


@requires_db
def test_over_loss_is_blocked(client):
    """报损量超过结存 → 业务规则不满足（409），不会写出负库存。"""
    ingredient = _ingredient_with_stock()
    login_staff(client, "STOCKER")
    response = client.post(
        "/stocker/loss",
        data={"ingredient_id": str(ingredient[0]), "qty": "999999", "remark": "超量"},
    )
    assert response.status_code == 409
    with _manager() as s:
        assert float(stock_dao.get_ingredient(s, ingredient[0])[5]) == float(ingredient[5])


@requires_db
def test_receive_purchase_line(client):
    with _manager() as s:
        lines = s.query(
            "SELECT TOP 1 d.purchase_order_detail_id, d.purchase_order_id, d.ingredient_id, "
            "       d.qty_ordered - d.qty_received AS remaining, "
            "       o.order_status, o.received_by, o.arrival_date "
            "  FROM tbl_purchase_order_detail d "
            "  JOIN tbl_purchase_order o ON o.purchase_order_id = d.purchase_order_id "
            " WHERE d.qty_ordered > d.qty_received "
            "   AND o.order_status NOT IN ('ACCEPTED', 'CANCELLED') "
            " ORDER BY d.purchase_order_detail_id"
        )
    if not lines:
        pytest.skip("没有待收货明细")
    (
        detail_id,
        purchase_order_id,
        ingredient_id,
        remaining,
        orig_status,
        orig_received_by,
        orig_arrival_date,
    ) = lines[0]
    remaining = float(remaining)

    login_staff(client, "STOCKER")
    response = client.post("/stocker/receive", data={"detail_id": str(detail_id), "qty": "1"})
    assert response.status_code == 302

    try:
        with _manager() as s:
            after = s.query_one(
                "SELECT qty_received, qty_ordered FROM tbl_purchase_order_detail "
                " WHERE purchase_order_detail_id = ?",
                (detail_id,),
            )
            assert float(after[1]) - float(after[0]) == pytest.approx(remaining - 1, abs=1e-6)
            assert stock_dao.ledger_drift(s) == []
            last = s.query_one(
                "SELECT ledger_type, ref_type, qty FROM tbl_stock_ledger "
                " WHERE ingredient_id = ? ORDER BY ledger_id DESC",
                (ingredient_id,),
            )
        assert last[0] == "PURCHASE_IN"
        assert last[1] == "PURCHASE"
        assert float(last[2]) == 1.0
    finally:
        with db.open_session() as s:
            s.execute(
                "UPDATE tbl_purchase_order_detail SET qty_received = qty_received - 1 "
                " WHERE purchase_order_detail_id = ?",
                (detail_id,),
            )
            s.execute(
                "UPDATE tbl_purchase_order "
                "   SET order_status = ?, received_by = ?, arrival_date = ? "
                " WHERE purchase_order_id = ?",
                (orig_status, orig_received_by, orig_arrival_date, purchase_order_id),
            )
            s.execute(
                "DELETE FROM tbl_stock_ledger WHERE ledger_id = "
                "(SELECT MAX(ledger_id) FROM tbl_stock_ledger WHERE ingredient_id = ?)",
                (ingredient_id,),
            )
            s.execute(
                "UPDATE tbl_ingredient SET qty_on_hand = qty_on_hand - 1 WHERE ingredient_id = ?",
                (ingredient_id,),
            )
            s.commit()


@requires_db
def test_receive_more_than_remaining_is_blocked(client):
    with _manager() as s:
        lines = s.query(
            "SELECT TOP 1 purchase_order_detail_id FROM tbl_purchase_order_detail "
            " WHERE qty_ordered > qty_received ORDER BY purchase_order_detail_id"
        )
    if not lines:
        pytest.skip("没有待收货明细")
    login_staff(client, "STOCKER")
    response = client.post(
        "/stocker/receive", data={"detail_id": str(lines[0][0]), "qty": "99999"}
    )
    assert response.status_code == 409


# ---------------------------------------------------------------- 收银台


@requires_db
def test_cashier_creates_guest_order_without_points(client):
    """散客单：``member_id`` 为空、不写积分、库存照扣 —— 这是 A12 的应用侧落地。"""
    with _manager() as s:
        row = s.query_one(
            "SELECT TOP 1 product_id, cup_spec_id, selling_price "
            "  FROM vw_product_stock_availability "
            " WHERE product_status = 'ON_SALE' AND theor_makeable_cups > 0 "
            " ORDER BY product_id"
        )
        sugar = s.query_one(
            "SELECT TOP 1 spec_option_id FROM tbl_spec_option WHERE spec_type = 'SUGAR' "
            " ORDER BY spec_option_id DESC"
        )
        ice = s.query_one(
            "SELECT TOP 1 spec_option_id FROM tbl_spec_option WHERE spec_type = 'ICE' "
            " ORDER BY spec_option_id"
        )
        points_before = s.query_one("SELECT SUM(points_balance) FROM tbl_member")[0]
        ledger_before = s.query_one("SELECT COUNT(*) FROM tbl_stock_ledger")[0]
    product_id, cup_spec_id = row[0], row[1]

    login_staff(client, "CASHIER")
    response = client.post(
        "/cashier/order",
        data={
            "member_phone": "",
            "product_id": str(product_id),
            "cup_spec_id": str(cup_spec_id),
            "sugar_spec_id": str(sugar[0]),
            "ice_spec_id": str(ice[0]),
            "qty": "1",
        },
    )
    assert response.status_code == 302

    order_id = None
    try:
        with _manager() as s:
            header = s.query_one(
                "SELECT TOP 1 order_id, member_id, cashier_id, order_status, amount_paid "
                "  FROM tbl_order_header ORDER BY order_id DESC"
            )
            order_id = header[0]
            assert header[1] is None, "散客单的 member_id 必须为空"
            assert header[3] == "PENDING"
            assert s.query_one(
                "SELECT COUNT(*) FROM tbl_points_ledger WHERE order_id = ?", (order_id,)
            )[0] == 0
            assert s.query_one("SELECT SUM(points_balance) FROM tbl_member")[0] == points_before
            assert s.query_one("SELECT COUNT(*) FROM tbl_stock_ledger")[0] > ledger_before
    finally:
        if order_id is not None:
            with db.open_session() as s:
                # 清理：先删这张单的流水，再按流水重算结存 ——
                # 顺序反了会被 trg_ingredient_qty_audit 记成"未登记结存变更"（ISSUE-027 方案 B）
                ingredient_ids = [
                    row[0]
                    for row in s.query(
                        "SELECT DISTINCT ingredient_id FROM tbl_stock_ledger WHERE order_id = ?",
                        (order_id,),
                    )
                ]
                s.execute("DELETE FROM tbl_stock_ledger WHERE order_id = ?", (order_id,))
                for ingredient_id in ingredient_ids:
                    s.execute(
                        "UPDATE tbl_ingredient SET qty_on_hand = "
                        "(SELECT ISNULL(SUM(qty), 0) FROM tbl_stock_ledger WHERE ingredient_id = ?) "
                        "WHERE ingredient_id = ?",
                        (ingredient_id, ingredient_id),
                    )
                s.execute(
                    "DELETE FROM tbl_order_detail_topping WHERE order_detail_id IN "
                    "(SELECT order_detail_id FROM tbl_order_detail WHERE order_id = ?)",
                    (order_id,),
                )
                s.execute("DELETE FROM tbl_order_detail WHERE order_id = ?", (order_id,))
                s.execute("DELETE FROM tbl_order_header WHERE order_id = ?", (order_id,))
                s.commit()
                assert stock_dao.ledger_drift(s) == []


@requires_db
def test_cashier_rejects_unknown_member_phone(client):
    with _manager() as s:
        row = s.query_one(
            "SELECT TOP 1 product_id, cup_spec_id FROM vw_product_stock_availability "
            " WHERE product_status = 'ON_SALE' AND theor_makeable_cups > 0 ORDER BY product_id"
        )
        sugar = s.query_one(
            "SELECT TOP 1 spec_option_id FROM tbl_spec_option WHERE spec_type = 'SUGAR' "
            " ORDER BY spec_option_id DESC"
        )
        ice = s.query_one(
            "SELECT TOP 1 spec_option_id FROM tbl_spec_option WHERE spec_type = 'ICE' "
            " ORDER BY spec_option_id"
        )
    login_staff(client, "CASHIER")
    response = client.post(
        "/cashier/order",
        data={
            "member_phone": "13900000000",
            "product_id": str(row[0]),
            "cup_spec_id": str(row[1]),
            "sugar_spec_id": str(sugar[0]),
            "ice_spec_id": str(ice[0]),
            "qty": "1",
        },
    )
    assert response.status_code == 400
    assert re.search(r"没有找到该手机号", response.get_data(as_text=True))


# ---------------------------------------------------- 制作台 KDS 轮询/计时/撤回


class _FakeSession:
    def __init__(self):
        self.committed = False

    def commit(self):
        self.committed = True


def _set_staff_session(client, role="MAKER", code="E003", name="李师傅"):
    with client.session_transaction() as sess:
        sess["staff"] = {
            "employee_id": 3,
            "employee_code": code,
            "employee_name": name,
            "role": role,
        }


def _sample_kds_rows():
    now = datetime.datetime(2026, 12, 21, 14, 33, 35)
    return [
        (80, "20261221-080", "A080", "PENDING", now - datetime.timedelta(minutes=11, seconds=25), Decimal("28.00")),
        (81, "20261221-081", "A081", "MAKING", now - datetime.timedelta(minutes=6, seconds=40), Decimal("42.00")),
        (82, "20261221-082", "A082", "READY", now - datetime.timedelta(minutes=3, seconds=18), Decimal("19.00")),
    ]


def test_kds_queue_json_payload_filtering_and_overflow(client, monkeypatch):
    """验证 /maker/queue 返回 JSON 结构、ISO 时间戳、状态筛选、溢出计数与阶段按钮文案。"""
    fake_session = _FakeSession()
    sample_rows = _sample_kds_rows()
    counts = {"PENDING": 8, "MAKING": 9, "READY": 7, "total": 24}

    @contextlib.contextmanager
    def fake_open_session(_db_user=None):
        yield fake_session

    monkeypatch.setattr(db, "open_session", fake_open_session)
    monkeypatch.setattr(
        order_dao,
        "list_active_queue",
        lambda s, limit=20, status=None: [r for r in sample_rows if not status or r[3] == status][:limit],
    )
    monkeypatch.setattr(order_dao, "count_active_queue", lambda s: dict(counts))

    _set_staff_session(client, role="MAKER")
    resp = client.get("/maker/queue")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["total"] == 24
    assert payload["filtered_total"] == 24
    assert payload["overflow"] == 21  # 24 total - 3 returned rows
    assert payload["counts"] == {"PENDING": 8, "MAKING": 9, "READY": 7}
    assert payload["latest_order_id"] == 82
    assert "server_time" in payload
    assert len(payload["rows"]) == 3

    by_status = {row["order_status"]: row for row in payload["rows"]}
    assert by_status["PENDING"]["next_action_label"] == "开始制作"
    assert by_status["PENDING"]["can_recall"] is False
    assert by_status["PENDING"]["can_cancel"] is True
    assert by_status["MAKING"]["next_action_label"] == "制作完成"
    assert by_status["MAKING"]["can_recall"] is True
    assert by_status["MAKING"]["can_cancel"] is False
    assert by_status["READY"]["next_action_label"] == "已取餐"
    assert by_status["READY"]["can_recall"] is True
    assert "T" in by_status["PENDING"]["order_time"]

    # 状态筛选：只取 MAKING
    filtered_resp = client.get("/maker/queue?status=MAKING")
    assert filtered_resp.status_code == 200
    filtered = filtered_resp.get_json()
    assert filtered["status"] == "MAKING"
    assert filtered["filtered_total"] == 9
    assert filtered["overflow"] == 8
    assert [r["order_status"] for r in filtered["rows"]] == ["MAKING"]

    # 非法状态返回 400
    bad_resp = client.get("/maker/queue?status=INVALID", headers={"Accept": "application/json"})
    assert bad_resp.status_code == 400


def test_kds_overflow_count_beyond_20_rows(monkeypatch):
    """超过 20 单时 board() 返回准确的 overflow 溢出数。"""
    fake_session = _FakeSession()
    now = datetime.datetime(2026, 12, 21, 14, 0, 0)
    twenty_rows = [
        (i, "20261221-%03d" % i, "A%03d" % i, "PENDING", now, Decimal("18.00"))
        for i in range(1, 21)
    ]

    @contextlib.contextmanager
    def fake_open_session(_db_user=None):
        yield fake_session

    monkeypatch.setattr(db, "open_session", fake_open_session)
    monkeypatch.setattr(order_dao, "list_active_queue", lambda s, limit=20, status=None: twenty_rows[:limit])
    monkeypatch.setattr(
        order_dao,
        "count_active_queue",
        lambda s: {"PENDING": 10, "MAKING": 8, "READY": 6, "total": 24},
    )

    snapshot = maker.board("MAKER", limit=20)
    assert len(snapshot["rows"]) == 20
    assert snapshot["total"] == 24
    assert snapshot["overflow"] == 4
    assert snapshot["latest_order_id"] == 20


@pytest.mark.parametrize("role", ["CASHIER", "STOCKER"])
def test_kds_queue_and_recall_rbac_denied(client, role):
    """非 MAKER / MANAGER 角色访问 /maker/queue 与 /recall 必须被业务层 403 拒绝。"""
    _set_staff_session(client, role=role, code="E002", name="测试员工")

    q_resp = client.get("/maker/queue")
    assert q_resp.status_code == 403
    assert "当前岗位无权进入该页面" in q_resp.get_data(as_text=True)

    r_resp = client.post("/maker/order/81/recall")
    assert r_resp.status_code == 403
    assert "当前岗位无权进入该页面" in r_resp.get_data(as_text=True)


def test_kds_queue_and_recall_unauthenticated_redirects(client):
    assert client.get("/maker/queue").status_code == 302
    assert client.post("/maker/order/81/recall").status_code == 302


def test_kds_recall_transitions_and_concurrency(client, monkeypatch):
    """验证 MAKING->PENDING、READY->MAKING、不可撤回状态、并发冲突与路由重定向。"""
    status_store = {80: "PENDING", 81: "MAKING", 82: "READY", 83: "COMPLETED"}
    update_calls = []

    @contextlib.contextmanager
    def fake_open_session(_db_user=None):
        yield _FakeSession()

    def fake_get_status(_s, order_id):
        return status_store.get(order_id)

    def fake_update_status(_s, order_id, target, expected_status=None):
        update_calls.append((order_id, target, expected_status))
        if status_store.get(order_id) != expected_status:
            return 0
        status_store[order_id] = target
        return 1

    monkeypatch.setattr(db, "open_session", fake_open_session)
    monkeypatch.setattr(order_dao, "get_status", fake_get_status)
    monkeypatch.setattr(order_dao, "update_status", fake_update_status)

    # MAKING -> PENDING
    res1 = maker.recall("MAKER", 81)
    assert res1 == {"order_id": 81, "from": "MAKING", "to": "PENDING", "to_label": "待制作"}
    assert status_store[81] == "PENDING"
    assert update_calls[-1] == (81, "PENDING", "MAKING")

    # READY -> MAKING
    res2 = maker.recall("MANAGER", 82)
    assert res2 == {"order_id": 82, "from": "READY", "to": "MAKING", "to_label": "制作中"}
    assert status_store[82] == "MAKING"
    assert update_calls[-1] == (82, "MAKING", "READY")

    # PENDING 和 COMPLETED 不能撤回
    with pytest.raises(BusinessRuleViolation):
        maker.recall("MAKER", 80)
    with pytest.raises(BusinessRuleViolation):
        maker.recall("MAKER", 83)

    # 不存在的订单报 ValidationError
    with pytest.raises(ValidationError):
        maker.recall("MAKER", 9999)

    # 并发覆写：update_status 返回 0 必须抛出刷新提示
    monkeypatch.setattr(order_dao, "update_status", lambda _s, _oid, _t, expected_status=None: 0)
    with pytest.raises(BusinessRuleViolation) as exc_info:
        maker.recall("MAKER", 82)
    assert "请刷新后重试" in exc_info.value.message

    # HTTP POST /maker/order/<id>/recall 路由校验
    status_store[82] = "READY"
    monkeypatch.setattr(order_dao, "update_status", fake_update_status)
    _set_staff_session(client, role="MAKER")
    post_resp = client.post("/maker/order/82/recall", data={"status": "READY"})
    assert post_resp.status_code == 302
    assert post_resp.headers["Location"].endswith("/maker?status=READY")
    assert status_store[82] == "MAKING"


def test_kds_board_html_renders_stage_labels_recall_and_controls(client, monkeypatch):
    """验证 /maker 模板渲染阶段按钮、撤回按钮、筛选标签、溢出提示与等待时长标记。"""
    sample_rows = _sample_kds_rows()

    monkeypatch.setattr(
        maker,
        "board",
        lambda role, limit=20, status=None: {
            "rows": sample_rows,
            "total": 24,
            "filtered_total": 24,
            "overflow": 4,
            "counts": {"PENDING": 8, "MAKING": 9, "READY": 7},
            "status": None,
            "limit": 20,
            "latest_order_id": 82,
        },
    )
    monkeypatch.setattr(
        catalog,
        "makeable_cards",
        lambda role: {
            "attention": [],
            "others": [],
            "cup_names": ["中杯", "大杯"],
            "total_products": 0,
            "total_rows": 0,
        },
    )

    _set_staff_session(client, role="MAKER")
    resp = client.get("/maker")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 阶段按钮替代通用文案
    assert "开始制作" in html
    assert "制作完成" in html
    assert "已取餐" in html
    assert ">推到下一状态<" not in html

    # 撤回按钮仅出现在 MAKING (81) 与 READY (82) 行，不出现在 PENDING (80) 行
    assert "/maker/order/81/recall" in html
    assert "/maker/order/82/recall" in html
    assert "/maker/order/80/recall" not in html
    assert "/maker/order/80/cancel" in html

    # 筛选标签、溢出提示、暂停刷新、SLA 计时器
    assert "全部 (" in html
    assert "待制作 (" in html
    assert "制作中 (" in html
    assert "待取餐 (" in html
    assert "还有 4 单未显示" in html
    assert "暂停刷新" in html
    assert "data-order-time=" in html


def test_trigger_sql_allows_one_step_recall_and_preserves_bom():
    """验证数据库状态机触发器放行单步撤回、锁死终态并保留 UTF-8 BOM。"""
    trigger_path = (
        pathlib.Path(__file__).resolve().parent.parent.parent
        / "sql"
        / "09-programmability"
        / "trigger.sql"
    )
    raw = trigger_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "含中文的 SQL 脚本必须保留 UTF-8 BOM"
    text = raw.decode("utf-8-sig")
    assert "d.order_status IN ('COMPLETED', 'CANCELLED', 'ABANDONED')" in text
    assert "THROW 51521" in text
    assert "d.order_status = 'MAKING'  AND i.order_status IN ('READY', 'PENDING')" in text
    assert "d.order_status = 'READY'   AND i.order_status IN ('COMPLETED', 'ABANDONED', 'MAKING')" in text

