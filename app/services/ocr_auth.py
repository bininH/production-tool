"""云端 OCR（扫描全能王 CLI）授权状态与无头授权辅助。

- 不在日志、接口响应或 .env 中暴露 token 明文；token 由 CLI 存在系统密钥链（AES-GCM）。
- 云端 Linux 沙箱使用随包 tools/camscanner-cli；授权通过 auth login-code / login-poll 完成。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
from typing import Any

from app.config import resolve_camscanner_cli

_lock = threading.Lock()


def cli_available() -> bool:
    cli = resolve_camscanner_cli()
    return cli != "camscanner-cli" or bool(shutil.which("camscanner-cli"))


def _run(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    cli = resolve_camscanner_cli()
    return subprocess.run(
        [cli, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _parse_json(text: str) -> dict[str, Any]:
    """CLI JSON 输出容错解析（允许前后带提示文本）。"""
    text = (text or "").strip()
    start = text.find("{")
    if start < 0:
        return {}
    try:
        obj = json.loads(text[start:])
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        return {}


def _find_url(obj: Any) -> str:
    """递归查找授权链接。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                return value
            found = _find_url(value)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_url(item)
            if found:
                return found
    elif isinstance(obj, str) and obj.startswith(("http://", "https://")):
        return obj
    return ""


def _find_code(obj: Any) -> str:
    """递归查找授权码。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key.lower() in {"code", "auth_code", "authcode", "login_code", "session_code"} and isinstance(value, str) and value:
                return value
            found = _find_code(value)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_code(item)
            if found:
                return found
    return ""


def status() -> dict[str, Any]:
    """返回 OCR 客户端与登录状态，剔除 token 字段。"""
    if not cli_available():
        return {
            "cli_available": False,
            "authenticated": False,
            "expires_at": "",
            "source": "",
            "message": "未找到扫描全能王 CLI",
        }
    try:
        proc = _run(["auth", "status", "--json"], timeout=30)
        data = _parse_json(proc.stdout or proc.stderr)
        keychain = data.get("keychain") or {}
        expires_at = keychain.get("expires_at", "") if isinstance(keychain, dict) else ""
        return {
            "cli_available": True,
            "authenticated": bool(data.get("authenticated")),
            "expires_at": expires_at,
            "source": data.get("source", ""),
            "message": "" if data.get("authenticated") else "OCR 尚未授权，请获取授权链接完成一次授权",
        }
    except subprocess.TimeoutExpired:
        return {"cli_available": True, "authenticated": False, "expires_at": "", "source": "", "message": "授权状态查询超时"}
    except Exception as exc:  # noqa: BLE001
        return {"cli_available": True, "authenticated": False, "expires_at": "", "source": "", "message": f"授权状态查询失败：{exc}"}


def login_code() -> dict[str, Any]:
    """获取无头授权链接（立即返回，不阻塞）。"""
    with _lock:
        try:
            proc = _run(["auth", "login-code", "--json"], timeout=30)
            text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
            data = _parse_json(text)
            if data.get("status") == "already_logged_in":
                hours = data.get("remaining_hours", "")
                return {
                    "auth_url": "",
                    "code": "",
                    "message": f"当前已授权，无需重新授权（剩余约 {hours} 小时）；如需更换账号请先取消授权",
                }
            url = _find_url(data) or _find_url(text)
            code = _find_code(data) or code_from_url(url)
            if not url:
                raise RuntimeError(f"未解析到授权链接：{text[:300]}")
            return {"auth_url": url, "code": code, "message": "请在浏览器打开授权链接并确认，然后点击「完成授权」"}
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("获取授权链接超时") from exc


def code_from_url(url: str) -> str:
    """从授权 URL 中兜底提取 code 查询参数。"""
    from urllib.parse import parse_qs, urlparse

    if not url:
        return ""
    qs = parse_qs(urlparse(url).query)
    for key in ("code", "auth_code", "authCode", "session_code", "token"):
        if qs.get(key):
            return qs[key][0]
    return ""


def login_poll(code: str = "", timeout: int = 120) -> dict[str, Any]:
    """等待用户完成浏览器授权并保存 token 到密钥链。"""
    with _lock:
        args = ["auth", "login-poll", "--json", "--timeout", str(max(10, min(300, int(timeout))))]
        if code:
            args += ["--code", code]
        proc = _run(args, timeout=max(30, min(330, int(timeout) + 20)))
        st = status()
        if st["authenticated"]:
            st["message"] = "OCR 授权成功"
            return st
        detail = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()[:300]
        st["message"] = f"授权未完成或已过期，请重新获取授权链接。{detail}"
        return st
