"""可恢复表单错误回退、会话草稿回填与角色感知导航测试（不依赖实时数据库）。

覆盖范围：
  1. 共享角色首页解析器（CASHIER / MAKER / STOCKE / MANAGER / MEMBER / 匿名 / 未知岗位）
  2. 导航栏品牌链接与 error.html 主恢复按钮对各岗位指向各自工作台
  3. 员工退出跳转 /staff/login，会员退出跳转 /login
  4. 会员与员工登录失败：回退原页、显示 danger alert、仅保留手机号/工号、绝不存密码
  5. 顾客菜单与收银台下单可恢复错误：保留多杯饮品、杯型/糖度/冰量、加料、优惠券与手机号；成功后清草稿
  6. 库管员收货/报损、制作员推进/取消、店长新建/编辑/下架、会员取消订单的可恢复错误回退与草稿回填
  7. 不可恢复异常（PermissionDenied / NotFound / ConnectionFailed / TransactionFailed / 500）仍走 error.html
  8. Accept: application/json 调用方继续从 app.py 收到 JSON 错误载荷与对应状态码
  9. 多杯购物车草稿在签名 Cookie 中保持紧凑体积
"""

import datetime
import pathlib
import sys
import types

import pytest
from werkzeug.datastructures import MultiDict

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

if "pyodbc" not in sys.modules:
    try:
        import pyodbc  # noqa: F401
    except ImportError:
        _stub = types.ModuleType("pyodbc")
        _stub.Error = Exception
        sys.modules["pyodbc"] = _stub

from app import create_app  # noqa: E402
from config import Config  # noqa: E402
from service import admin, auth, cashier, catalog, coupons, maker, ordering, stock  # noqa: E402
from service.errors import (  # noqa: E402
    BusinessRuleViolation,
    ConnectionFailed,
    ConstraintConflict,
    NotFound,
    PermissionDenied,
    TransactionFailed,
    Unauthenticated,
    ValidationError,
)
from web.form_recovery import DRAFT_SESSION_KEY  # noqa: E402
from web.security import home_endpoint, home_url  # noqa: E402


SAMPLE_CARDS = {
    "groups": [
        {
            "category_name": "鲜奶茶",
            "cards": [
                {
                    "product_id": 101,
                    "product_code": "P101",
                    "product_name": "幽兰拿铁",
                    "category_name": "鲜奶茶",
                    "price_min": 16.0,
                    "price_max": 19.0,
                    "cups": [
                        {"cup_spec_id": 1, "cup_spec_name": "中杯", "price": 16.0, "sold_out": False},
                        {"cup_spec_id": 2, "cup_spec_name": "大杯", "price": 19.0, "sold_out": False},
                    ],
                },
                {
                    "product_id": 102,
                    "product_code": "P102",
                    "product_name": "声声乌龙",
                    "category_name": "鲜奶茶",
                    "price_min": 15.0,
                    "price_max": 18.0,
                    "cups": [
                        {"cup_spec_id": 1, "cup_spec_name": "中杯", "price": 15.0, "sold_out": False},
                        {"cup_spec_id": 2, "cup_spec_name": "大杯", "price": 18.0, "sold_out": False},
                    ],
                },
            ],
        }
    ],
    "sold_out": [],
}

SAMPLE_OPTIONS = {
    "specs": {
        "SUGAR": [
            {"spec_option_id": 11, "spec_name": "标准糖"},
            {"spec_option_id": 12, "spec_name": "半糖"},
        ],
        "ICE": [
            {"spec_option_id": 21, "spec_name": "正常冰"},
            {"spec_option_id": 22, "spec_name": "去冰"},
        ],
    },
    "toppings": [
        {"topping_id": 31, "topping_name": "珍珠", "extra_price": 2.0},
        {"topping_id": 32, "topping_name": "椰果", "extra_price": 1.5},
    ],
}

SAMPLE_COUPONS = [
    {
        "coupon_id": 501,
        "template_name": "满30减5",
        "min_order_amount": 30.0,
        "discount_amount": 5.0,
        "valid_to": datetime.datetime(2026, 12, 31),
    },
    {
        "coupon_id": 502,
        "template_name": "满50减10",
        "min_order_amount": 50.0,
        "discount_amount": 10.0,
        "valid_to": datetime.datetime(2026, 12, 31),
    },
]


@pytest.fixture()
def app():
    application = create_app(Config)
    application.config.update(TESTING=True)
    return application


@pytest.fixture()
def client(app):
    with app.test_client() as c:
        yield c


def _set_member(client):
    with client.session_transaction() as sess:
        sess["member"] = {
            "member_id": 1,
            "member_name": "刘洋",
            "member_phone": "13800000001",
        }


def _set_staff(client, role: str):
    with client.session_transaction() as sess:
        sess["staff"] = {
            "employee_id": 5,
            "employee_code": "E005",
            "employee_name": "测试员工",
            "role": role,
        }


def _multi_cup_form(extra=None) -> MultiDict:
    pairs = [
        ("product_id", "101"),
        ("cup_spec_id", "2"),
        ("sugar_spec_id", "12"),
        ("ice_spec_id", "22"),
        ("qty", "2"),
        ("topping_id_0", "31"),
        ("topping_id_0", "32"),
        ("product_id", "102"),
        ("cup_spec_id", "1"),
        ("sugar_spec_id", "11"),
        ("ice_spec_id", "22"),
        ("qty", "1"),
        ("topping_id_1", "32"),
    ]
    if extra:
        pairs.extend(extra)
    return MultiDict(pairs)


# ------------------------------------------------ 1. 角色首页解析与导航


@pytest.mark.parametrize(
    "role,expected_endpoint,expected_path",
    [
        ("CASHIER", "cashier.index", "/cashier"),
        ("MAKER", "maker.board", "/maker"),
        ("STOCKER", "stocker.index", "/stocker"),
        ("MANAGER", "manager.index", "/manager"),
        ("UNKNOWN_ROLE", "auth.staff_login", "/staff/login"),
    ],
)
def test_role_home_resolver_for_staff_roles(app, role, expected_endpoint, expected_path):
    with app.test_request_context("/"):
        from flask import g

        g.staff = {"role": role}
        g.member = None
        assert home_endpoint() == expected_endpoint
        assert home_url() == expected_path


def test_role_home_resolver_for_member_and_anonymous(app):
    with app.test_request_context("/"):
        from flask import g

        g.staff = None
        g.member = {"member_id": 1}
        assert home_endpoint() == "member.menu"
        assert home_url() == "/"

        g.member = None
        assert home_endpoint() == "auth.login"
        assert home_url() == "/login"


@pytest.mark.parametrize(
    "role,expected_path,forbidden_path",
    [
        ("CASHIER", "/cashier", "/manager"),
        ("MAKER", "/maker", "/manager"),
        ("STOCKER", "/stocker", "/maker"),
        ("MANAGER", "/manager", "/nonexistent-404-page"),
    ],
)
def test_navbar_brand_and_error_page_link_to_staff_workbench(
    client, role, expected_path, forbidden_path
):
    _set_staff(client, role)
    resp = client.get(forbidden_path)
    assert resp.status_code in (403, 404)
    html = resp.get_data(as_text=True)
    assert '<a class="navbar-brand" href="%s">' % expected_path in html
    assert '<a class="btn btn-primary" href="%s">回到工作台</a>' % expected_path in html
    assert 'href="/login"' not in html


def test_logout_redirects_staff_to_staff_login_and_member_to_login(client):
    _set_staff(client, "STOCKER")
    resp_staff = client.post("/logout", follow_redirects=False)
    assert resp_staff.status_code == 302
    assert resp_staff.headers["Location"].endswith("/staff/login")

    _set_member(client)
    resp_member = client.post("/logout", follow_redirects=False)
    assert resp_member.status_code == 302
    assert resp_member.headers["Location"].endswith("/login")


# ------------------------------------------------ 2. 登录可恢复错误（绝不存密码）


def test_member_login_error_preserves_phone_never_password(client, monkeypatch):
    def _fail(phone, password):
        raise Unauthenticated("手机号或密码不正确")

    monkeypatch.setattr(auth, "login", _fail)

    resp = client.post(
        "/login",
        data={"phone": "13800000001", "password": "secret-password-123"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")

    with client.session_transaction() as sess:
        draft = sess.get(DRAFT_SESSION_KEY, {}).get("auth.login", {})
        assert draft == {"phone": "13800000001"}
        assert "password" not in draft
        assert "secret-password-123" not in str(sess)

    page = client.get("/login")
    html = page.get_data(as_text=True)
    assert "alert-danger" in html
    assert "手机号或密码不正确" in html
    assert 'value="13800000001"' in html
    assert "secret-password-123" not in html


def test_staff_login_error_preserves_employee_code_never_password(client, monkeypatch):
    def _fail(code, password):
        raise Unauthenticated("工号或密码不正确")

    monkeypatch.setattr(auth, "login_employee", _fail)

    resp = client.post(
        "/staff/login",
        data={"employee_code": "E005", "password": "staff-secret-pw"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/staff/login")

    with client.session_transaction() as sess:
        draft = sess.get(DRAFT_SESSION_KEY, {}).get("auth.staff_login", {})
        assert draft == {"employee_code": "E005"}
        assert "password" not in draft
        assert "staff-secret-pw" not in str(sess)

    page = client.get("/staff/login")
    html = page.get_data(as_text=True)
    assert "alert-danger" in html
    assert "工号或密码不正确" in html
    assert 'value="E005"' in html
    assert "staff-secret-pw" not in html


# ------------------------------------------------ 3. 顾客菜单 & 收银台多杯购物车恢复


@pytest.mark.parametrize(
    "exc_cls,msg",
    [
        (BusinessRuleViolation, "未满 50 元，暂不可使用该优惠券"),
        (ValidationError, "请至少选择一个商品"),
        (ConstraintConflict, "库存并发冲突，请重试"),
    ],
)
def test_member_place_order_recovers_and_hydrates_multi_cup_cart_and_coupon(
    client, monkeypatch, exc_cls, msg
):
    _set_member(client)
    monkeypatch.setattr(catalog, "menu_cards", lambda role: SAMPLE_CARDS)
    monkeypatch.setattr(catalog, "options", lambda role: SAMPLE_OPTIONS)
    monkeypatch.setattr(coupons, "available", lambda mid: SAMPLE_COUPONS)

    def _fail(*args, **kwargs):
        raise exc_cls(msg)

    monkeypatch.setattr(ordering, "place_order", _fail)

    resp = client.post(
        "/order",
        data=_multi_cup_form([("coupon_id", "502")]),
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")

    # 确认签名 Cookie 紧凑
    set_cookie = " ".join(resp.headers.getlist("Set-Cookie"))
    assert len(set_cookie) < 2048

    page = client.get("/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "alert-danger" in html
    assert msg in html
    # 优惠券保持选中
    assert '<option value="502" selected>' in html
    # 第一杯：product 101，大杯(2)、半糖(12)、去冰(22)、2 杯、加料 31 和 32
    assert '<option value="2" data-price="19.0"' in html
    assert '<option value="12" selected>半糖</option>' in html
    assert '<option value="22" selected>去冰</option>' in html
    assert '<option value="2" selected>2 杯</option>' in html
    assert 'name="topping_id_0" value="31"' in html
    assert 'name="topping_id_0" value="32"' in html
    assert html.count("checked") == 3  # 饮品0两份加料 + 饮品1一份加料

    # 再次刷新后草稿已消费，不再残留
    page2 = client.get("/")
    html2 = page2.get_data(as_text=True)
    assert '<option value="2" selected>2 杯</option>' not in html2


def test_member_place_order_clears_draft_on_success(client, monkeypatch):
    _set_member(client)
    with client.session_transaction() as sess:
        sess[DRAFT_SESSION_KEY] = {"member.menu": {"coupon_id": "502", "items": {}}}

    monkeypatch.setattr(
        ordering,
        "place_order",
        lambda *a, **kw: {
            "order_no": "20261221-0001",
            "pickup_no": 8,
            "amount_paid": 38.0,
            "discount": 0,
            "earned_points": 38,
            "coupon_id": None,
        },
    )

    resp = client.post("/order", data=_multi_cup_form(), follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/orders")
    with client.session_transaction() as sess:
        assert DRAFT_SESSION_KEY not in sess


def test_cashier_place_order_recovers_phone_and_multi_cup_cart(client, monkeypatch):
    _set_staff(client, "CASHIER")
    monkeypatch.setattr(
        cashier,
        "menu_data",
        lambda role: {"cards": SAMPLE_CARDS, "options": SAMPLE_OPTIONS},
    )
    monkeypatch.setattr(
        cashier,
        "place",
        lambda *a, **kw: (_ for _ in ()).throw(ValidationError("手机号必须是 11 位数字")),
    )

    resp = client.post(
        "/cashier/order",
        data=_multi_cup_form([("member_phone", "1380000")]),
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/cashier")

    page = client.get("/cashier")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "alert-danger" in html
    assert "手机号必须是 11 位数字" in html
    assert 'value="1380000"' in html
    assert '<option value="2" selected>2 杯</option>' in html
    assert html.count("checked") == 3


# ------------------------------------------------ 4. 库管 / 制作 / 店长 / 会员取消回退


def test_stocker_receive_and_loss_errors_preserve_inputs(client, monkeypatch):
    _set_staff(client, "STOCKER")
    monkeypatch.setattr(
        stock,
        "overview",
        lambda role: {
            "drift": [],
            "open_lines": [(10, 1, "PO-001", "2026-12-21", 1, "ING01", "牛奶", "ml", 100, 20, 80, 1.5)],
            "alerts": [],
            "ingredients": [(7, "ING01", "牛奶", "ml", "1L/盒", 500, 100, 1000, 0.015, False, True)],
        },
    )
    monkeypatch.setattr(
        stock,
        "receive",
        lambda *a, **kw: (_ for _ in ()).throw(BusinessRuleViolation("本次收货超出未收数量")),
    )
    resp_recv = client.post(
        "/stocker/receive", data={"detail_id": "10", "qty": "999"}, follow_redirects=True
    )
    assert resp_recv.status_code == 200
    html_recv = resp_recv.get_data(as_text=True)
    assert "alert-danger" in html_recv
    assert "本次收货超出未收数量" in html_recv
    assert 'value="999"' in html_recv

    monkeypatch.setattr(
        stock,
        "loss",
        lambda *a, **kw: (_ for _ in ()).throw(ValidationError("报损必须填写原因")),
    )
    resp_loss = client.post(
        "/stocker/loss",
        data={"ingredient_id": "7", "qty": "12.5", "remark": "打翻"},
        follow_redirects=True,
    )
    assert resp_loss.status_code == 200
    html_loss = resp_loss.get_data(as_text=True)
    assert "alert-danger" in html_loss
    assert "报损必须填写原因" in html_loss
    assert '<details class="fold-block" open>' in html_loss
    assert 'value="12.5"' in html_loss
    assert 'value="打翻"' in html_loss


def test_maker_and_member_cancel_recoverable_errors_redirect_with_flash(client, monkeypatch):
    _set_staff(client, "MAKER")
    monkeypatch.setattr(maker, "board", lambda role: [])
    monkeypatch.setattr(
        catalog,
        "makeable_cards",
        lambda role: {"attention": [], "others": [], "cup_names": [], "total_products": 0, "total_rows": 0},
    )
    monkeypatch.setattr(
        maker,
        "advance",
        lambda *a, **kw: (_ for _ in ()).throw(BusinessRuleViolation("订单状态已被其他操作改变")),
    )
    resp_adv = client.post("/maker/order/9/next", follow_redirects=True)
    assert resp_adv.status_code == 200
    assert "alert-danger" in resp_adv.get_data(as_text=True)
    assert "订单状态已被其他操作改变" in resp_adv.get_data(as_text=True)

    monkeypatch.setattr(
        ordering,
        "cancel_order",
        lambda *a, **kw: (_ for _ in ()).throw(BusinessRuleViolation("只有「待制作」的订单可以取消")),
    )
    resp_mc = client.post("/maker/order/9/cancel", follow_redirects=True)
    assert resp_mc.status_code == 200
    assert "只有「待制作」的订单可以取消" in resp_mc.get_data(as_text=True)

    _set_member(client)
    monkeypatch.setattr(
        auth,
        "profile",
        lambda mid: {
            "member": {"member_id": 1, "member_name": "刘洋", "member_phone": "13800000001"},
            "active_orders": [],
            "history_orders": [],
        },
    )
    resp_uc = client.post("/orders/9/cancel", follow_redirects=True)
    assert resp_uc.status_code == 200
    assert "alert-danger" in resp_uc.get_data(as_text=True)
    assert "只有「待制作」的订单可以取消" in resp_uc.get_data(as_text=True)


def test_manager_create_edit_and_retire_errors_preserve_inputs(client, monkeypatch):
    _set_staff(client, "MANAGER")
    monkeypatch.setattr(
        admin,
        "dashboard",
        lambda role: {
            "summary": None,
            "daily": [],
            "top_products": [],
            "products": [(1, "P001", "原味奶茶", "鲜奶茶", 15.0, "ON_SALE")],
            "categories": [(2, "C02", "鲜奶茶"), (3, "C03", "果茶")],
            "charts": {"trend": {"labels": [], "net": [], "orders": []}, "top": {"labels": [], "cups": [], "amount": []}},
        },
    )
    monkeypatch.setattr(
        admin,
        "create",
        lambda *a, **kw: (_ for _ in ()).throw(ValidationError("价格不能为负")),
    )
    resp_new = client.post(
        "/manager/product/new",
        data={
            "product_code": "P999",
            "product_name": "新品测试",
            "category_id": "3",
            "base_price": "-5",
            "product_status": "OFF_SALE",
        },
        follow_redirects=True,
    )
    assert resp_new.status_code == 200
    html_new = resp_new.get_data(as_text=True)
    assert "alert-danger" in html_new
    assert "价格不能为负" in html_new
    assert 'value="P999"' in html_new
    assert 'value="新品测试"' in html_new
    assert '<option value="3" selected>果茶</option>' in html_new
    assert 'value="-5"' in html_new

    monkeypatch.setattr(
        admin,
        "update",
        lambda *a, **kw: (_ for _ in ()).throw(ValidationError("价格必须是数字")),
    )
    resp_edit = client.post(
        "/manager/product/1/edit",
        data={"product_name": "改名测试", "base_price": "abc", "product_status": "OFF_SALE"},
        follow_redirects=True,
    )
    assert resp_edit.status_code == 200
    html_edit = resp_edit.get_data(as_text=True)
    assert "alert-danger" in html_edit
    assert "价格必须是数字" in html_edit
    assert 'value="改名测试"' in html_edit
    assert 'value="abc"' in html_edit

    monkeypatch.setattr(
        admin,
        "retire",
        lambda *a, **kw: (_ for _ in ()).throw(BusinessRuleViolation("该商品已经是下架状态")),
    )
    resp_retire = client.post("/manager/product/1/retire", follow_redirects=True)
    assert resp_retire.status_code == 200
    assert "该商品已经是下架状态" in resp_retire.get_data(as_text=True)


# ------------------------------------------------ 5. 不可恢复异常仍走 error.html & JSON 契约


@pytest.mark.parametrize(
    "exc,expected_status,expected_code",
    [
        (PermissionDenied("无权操作"), 403, "PERMISSION_DENIED"),
        (NotFound("商品不存在"), 404, "NOT_FOUND"),
        (ConnectionFailed("数据库连接失败"), 503, "DB_CONNECTION_FAILED"),
        (TransactionFailed("事务回滚"), 500, "TRANSACTION_FAILED"),
    ],
)
def test_non_recoverable_errors_still_render_error_page(client, monkeypatch, exc, expected_status, expected_code):
    _set_staff(client, "STOCKER")
    monkeypatch.setattr(stock, "receive", lambda *a, **kw: (_ for _ in ()).throw(exc))

    resp = client.post("/stocker/receive", data={"detail_id": "1", "qty": "1"})
    assert resp.status_code == expected_status
    html = resp.get_data(as_text=True)
    assert expected_code in html
    assert '<a class="btn btn-primary" href="/stocker">回到工作台</a>' in html


def test_json_api_callers_continue_receiving_json_error_payloads(client, monkeypatch):
    _set_member(client)
    monkeypatch.setattr(
        ordering,
        "place_order",
        lambda *a, **kw: (_ for _ in ()).throw(BusinessRuleViolation("未满 50 元")),
    )
    resp = client.post(
        "/order",
        data=_multi_cup_form(),
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 409
    data = resp.get_json()
    assert data["code"] == "BUSINESS_RULE_VIOLATION"
    assert data["message"] == "未满 50 元"
    assert "request_id" in data

    monkeypatch.setattr(
        auth,
        "login",
        lambda *a, **kw: (_ for _ in ()).throw(Unauthenticated("手机号或密码不正确")),
    )
    resp_login = client.post(
        "/login",
        data={"phone": "13800000001", "password": "bad"},
        headers={"Accept": "application/json"},
    )
    assert resp_login.status_code == 401
    assert resp_login.get_json()["code"] == "UNAUTHENTICATED"
