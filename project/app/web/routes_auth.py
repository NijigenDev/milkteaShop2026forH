"""登录 / 登出。会员与员工两条入口，互不干扰。"""

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from service import auth
from web.form_recovery import LOGIN_RECOVERABLE_ERRORS, pop_draft, recover_form_error

bp = Blueprint("auth", __name__)

#: 岗位 → 登录后落到哪个工作台。四个岗位各有一个入口，
#: 与 ``ck_employee_position`` 的四个取值严格一一对应（顾客不是岗位，没有第五条）。
WORKBENCH = {
    "CASHIER": "cashier.index",
    "MAKER": "maker.board",
    "STOCKER": "stocker.index",
    "MANAGER": "manager.index",
}


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        phone = request.form.get("phone", "")
        password = request.form.get("password", "")
        try:
            member = auth.login(phone, password)
        except LOGIN_RECOVERABLE_ERRORS as exc:
            return recover_form_error(
                exc,
                "auth.login",
                draft_key="auth.login",
                draft_data={"phone": phone.strip()},
            )
        session.clear()
        session.permanent = True
        session["member"] = member
        return redirect(url_for("member.menu"))
    return render_template("login.html", draft=pop_draft("auth.login"))


@bp.route("/staff/login", methods=["GET", "POST"])
def staff_login():
    if request.method == "POST":
        code = request.form.get("employee_code", "")
        password = request.form.get("password", "")
        try:
            staff = auth.login_employee(code, password)
        except LOGIN_RECOVERABLE_ERRORS as exc:
            return recover_form_error(
                exc,
                "auth.staff_login",
                draft_key="auth.staff_login",
                draft_data={"employee_code": code.strip()},
            )
        session.clear()
        session.permanent = True
        session["staff"] = staff
        endpoint = WORKBENCH.get(staff["role"])
        if endpoint:
            return redirect(url_for(endpoint))
        # 岗位存在但界面还没做：明确告知，而不是跳到别的岗位拿一个 403
        flash("当前岗位（%s）暂未开通工作台。" % staff["role"], "error")
        return redirect(url_for("auth.staff_login"))
    return render_template("staff_login.html", draft=pop_draft("auth.staff_login"))


@bp.route("/logout", methods=["POST"])
def logout():
    was_staff = bool(session.get("staff"))
    session.clear()
    return redirect(url_for("auth.staff_login" if was_staff else "auth.login"))
