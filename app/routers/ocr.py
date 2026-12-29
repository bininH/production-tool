"""云端 OCR 授权管理接口（需登录后访问）。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.services import ocr_auth

router = APIRouter(prefix="/api/ocr", tags=["ocr"])


class PollBody(BaseModel):
    code: str = ""
    timeout: int = 120


@router.get("/status")
def get_status():
    """获取当前 OCR 客户端与授权状态（不返回 token）。"""
    return ocr_auth.status()


@router.post("/login-code")
def get_login_code():
    """生成一次性授权链接，供管理员在浏览器完成扫描全能王授权。"""
    try:
        return ocr_auth.login_code()
    except Exception as exc:  # noqa: BLE001
        return {"auth_url": "", "code": "", "message": f"获取授权链接失败：{exc}"}


@router.post("/login-poll")
def poll_login(body: PollBody | None = None):
    """等待授权完成；成功后 token 由 CLI 保存到云端系统密钥链。"""
    body = body or PollBody()
    try:
        return ocr_auth.login_poll(body.code, body.timeout)
    except Exception as exc:  # noqa: BLE001
        st = ocr_auth.status()
        st["message"] = f"等待授权失败：{exc}"
        return st
