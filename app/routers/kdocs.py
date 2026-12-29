"""云端金山文档授权管理接口（需登录后访问）。"""
from __future__ import annotations

from fastapi import APIRouter

from app.services import kdocs_auth

router = APIRouter(prefix="/api/kdocs", tags=["kdocs"])


@router.get("/status")
def get_status():
    """获取 kdocs-cli 客户端与授权状态（不返回 token）。"""
    return kdocs_auth.status()


@router.post("/login")
def start_login():
    """启动浏览器授权，返回一次性授权链接；token 由 CLI 保存在服务端密钥链。"""
    return kdocs_auth.login_start()
