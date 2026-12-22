"""可恢复表单错误的统一回退：Flask flash 提示 + 紧凑会话草稿。

所有页面层 POST 表单入口对可恢复业务异常（输入校验、业务规则、约束冲突，
以及登录页的认证失败）不再跳到整页 error.html，而是：
  1. 若调用方明确要求 JSON（Accept: application/json），原样重抛给 app.py 返回 JSON；
  2. 否则把提交字段或已选购物车以紧凑结构暂存到 session 草稿，flash 错误消息并
     重定向回原页面，由 GET 渲染时回填表单控件并在消费/成功后清理。
"""

import logging

from flask import flash, g, redirect, request, session, url_for

from service.errors import (
    AppError,
    BusinessRuleViolation,
    ConstraintConflict,
    Unauthenticated,
    ValidationError,
)

log = logging.getLogger("app")

RECOVERABLE_ERRORS = (ValidationError, BusinessRuleViolation, ConstraintConflict)
LOGIN_RECOVERABLE_ERRORS = RECOVERABLE_ERRORS + (Unauthenticated,)

DRAFT_SESSION_KEY = "_form_drafts"


def wants_json() -> bool:
    """判断当前请求是否期望 JSON 错误载荷（与 app.py:_handle_app_error 保持一致）。"""
    return request.accept_mimetypes.best == "application/json"


def save_draft(key: str, data: dict) -> None:
    """仅保留当前出错表单的一份紧凑草稿，避免签名 Cookie 膨胀。"""
    session[DRAFT_SESSION_KEY] = {key: data}
    session.modified = True


def pop_draft(key: str) -> dict:
    """在 GET 渲染时取出并消费对应页面的草稿；不存在则返回空字典。"""
    drafts = session.get(DRAFT_SESSION_KEY)
    if not isinstance(drafts, dict) or key not in drafts:
        return {}
    data = drafts.pop(key)
    if drafts:
        session[DRAFT_SESSION_KEY] = drafts
    else:
        session.pop(DRAFT_SESSION_KEY, None)
    session.modified = True
    return data if isinstance(data, dict) else {}


def clear_draft(key: str) -> None:
    """提交成功后清除对应草稿。"""
    drafts = session.get(DRAFT_SESSION_KEY)
    if not isinstance(drafts, dict) or key not in drafts:
        return
    drafts.pop(key, None)
    if drafts:
        session[DRAFT_SESSION_KEY] = drafts
    else:
        session.pop(DRAFT_SESSION_KEY, None)
    session.modified = True


def build_cart_draft(items: list) -> dict:
    """把 _parse_items() 的结果压缩成按 product_id 索引的紧凑草稿，节省 Cookie 体积。"""
    compact = {}
    for item in items:
        pid = str(item["product_id"])
        compact[pid] = {
            "c": int(item["cup_spec_id"]),
            "s": int(item["sugar_spec_id"]),
            "i": int(item["ice_spec_id"]),
            "q": int(item["qty"]),
            "t": [int(t["topping_id"]) for t in item.get("toppings") or []],
        }
    return compact


def recover_form_error(
    exc: AppError,
    redirect_endpoint: str,
    *,
    draft_key: str = None,
    draft_data: dict = None,
    **redirect_values,
):
    """处理表单 POST 中的可恢复异常：JSON 调用方重抛，浏览器请求写草稿 + flash + 重定向。"""
    if wants_json():
        raise exc
    log.warning(
        "%s",
        exc.detail or exc.message,
        extra={
            "request_id": g.get("request_id", "-"),
            "operation": "%s %s" % (request.method, request.path),
            "role": g.get("current_role") or "-",
            "code": exc.code,
            "result": "error",
        },
    )
    if draft_key and draft_data is not None:
        save_draft(draft_key, draft_data)
    flash(exc.message, "error")
    return redirect(url_for(redirect_endpoint, **redirect_values))
