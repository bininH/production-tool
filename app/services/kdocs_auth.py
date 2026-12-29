"""云端金山文档（kdocs-cli）授权状态与授权入口。

- token 由 CLI 保存在系统密钥链（或官方环境变量兜底），本模块不记录、不回显 token 明文。
- CLI 的 `auth login` 会先打印授权链接再阻塞等待浏览器确认（最长 5 分钟），
  因此放在后台线程执行，接口先返回授权链接，前端轮询 status 等待授权完成。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from typing import Any

from app.config import resolve_kdocs_cli

_lock = threading.Lock()
_state: dict[str, Any] = {"waiting": False, "auth_url": "", "message": ""}
_AUTH_URL_RE = re.compile(r"https://mcp-center\.wps\.cn/kdocs-auth/auth-guide\?auth_code=[^\s\"']+")


def cli_available() -> bool:
    cli = resolve_kdocs_cli()
    return cli != "kdocs-cli" or bool(shutil.which("kdocs-cli"))


def _parse_json(text: str) -> dict[str, Any]:
    start = (text or "").find("{")
    if start < 0:
        return {}
    try:
        obj = json.loads(text[start:])
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        return {}


def status() -> dict[str, Any]:
    """返回金山文档客户端与登录状态（剔除 token 字段）。"""
    with _lock:
        extra = dict(_state)
    if not cli_available():
        return {
            "cli_available": False,
            "authenticated": False,
            "source": "",
            "message": "未找到 kdocs-cli",
            **extra,
        }
    try:
        proc = subprocess.run(
            [resolve_kdocs_cli(), "auth", "status"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        data = _parse_json(proc.stdout or proc.stderr)
        authenticated = bool(data.get("authenticated"))
        return {
            "cli_available": True,
            "authenticated": authenticated,
            "source": data.get("source", ""),
            "message": "" if authenticated else "金山文档尚未授权，请点击「获取授权链接」完成一次授权",
            **extra,
        }
    except subprocess.TimeoutExpired:
        return {"cli_available": True, "authenticated": False, "source": "", "message": "授权状态查询超时", **extra}
    except Exception as exc:  # noqa: BLE001
        return {"cli_available": True, "authenticated": False, "source": "", "message": f"授权状态查询失败：{exc}", **extra}


def login_start() -> dict[str, Any]:
    """后台启动 `kdocs-cli auth login`，尽快返回授权链接。"""
    with _lock:
        if _state.get("waiting"):
            return dict(_state)

    cli = resolve_kdocs_cli()

    def _worker() -> None:
        with _lock:
            _state.update(waiting=True, auth_url="", message="正在获取授权链接…")
        try:
            proc = subprocess.Popen(
                [cli, "auth", "login"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            assert proc.stdout is not None
            # 仅提取授权链接，绝不记录命令行其余输出（可能含 token 明文）
            for line in proc.stdout:
                m = _AUTH_URL_RE.search(line)
                if m:
                    with _lock:
                        _state["auth_url"] = m.group(0)
                        _state["message"] = "请在浏览器打开授权链接并确认，确认后页面会自动完成授权"
            proc.wait(timeout=360)
        except Exception as exc:  # noqa: BLE001
            with _lock:
                _state["message"] = f"授权进程异常：{type(exc).__name__}"
        st = status()
        with _lock:
            _state["waiting"] = False
            _state["message"] = "金山文档授权成功" if st.get("authenticated") else "授权未完成或已过期，请重新获取授权链接"

    threading.Thread(target=_worker, name="kdocs-auth-login", daemon=True).start()

    # 等待最多 8 秒让 CLI 打印出授权链接（通常为瞬时输出）
    for _ in range(40):
        with _lock:
            if _state.get("auth_url") or not _state.get("waiting"):
                return dict(_state)
        time.sleep(0.2)
    return dict(_state)
