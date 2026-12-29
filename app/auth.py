"""生产工具平台登录鉴权（班组共用会话，支持多人同时在线）。"""
from __future__ import annotations

import hmac
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

USERNAME = "ZSSRK2026"
PASSWORD = "hubin2026"
COOKIE_NAME = "pt_session"
SESSION_TTL = 24 * 3600  # 24 小时，避免班组使用中频繁掉线

_sessions: dict[str, float] = {}
_lock = threading.Lock()


def _prune() -> None:
    now = time.time()
    for token, exp in list(_sessions.items()):
        if exp <= now:
            _sessions.pop(token, None)


def is_authenticated(request: Request) -> bool:
    token = request.cookies.get(COOKIE_NAME) or ""
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if not token:
        return False
    with _lock:
        _prune()
        exp = _sessions.get(token)
        return bool(exp and exp > time.time())


def revoke(request: Request) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        with _lock:
            _sessions.pop(token, None)


def is_callback_request(request: Request) -> bool:
    """全文工单回填/状态回调：凭 PT_CALLBACK_TOKEN 免浏览器登录。"""
    from app.config import settings

    token = settings.callback_token
    if not token or request.method != "POST":
        return False
    supplied = request.headers.get("x-platform-key", "")
    if not hmac.compare_digest(supplied, token):
        return False
    path = request.url.path
    return path.startswith("/api/audit/fulltext-tasks/") and (
        path.endswith("/complete")
        or path.endswith("/complete-by-path")
        or path.endswith("/status")
    )


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(body: dict):
    username = str(body.get("username") or "")
    password = str(body.get("password") or "")
    if not (
        hmac.compare_digest(username, USERNAME)
        and hmac.compare_digest(password, PASSWORD)
    ):
        raise HTTPException(status_code=401, detail="账号或密码错误，请重新输入")
    token = secrets.token_urlsafe(32)
    with _lock:
        _prune()
        _sessions[token] = time.time() + SESSION_TTL
    resp = JSONResponse({"ok": True, "username": USERNAME})
    resp.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL,
        path="/",
        httponly=True,
        samesite="lax",
    )
    return resp


@router.post("/logout")
def logout(request: Request):
    revoke(request)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@router.get("/me")
def me(request: Request):
    return {"authenticated": is_authenticated(request)}
