"""本机文件系统辅助服务：文件夹选择（原生弹窗）+ 页面内目录浏览。

用于「火电一次调频」等工具填写服务端本地主文件夹路径：
- ``pick_folder_native()``：以子进程弹出系统原生文件夹选择窗口（tkinter），
  用户选中即返回绝对路径；
- ``browse()``：列出驱动器/常用位置/指定目录的子文件夹，并标注含 ``.tk2``
  的工况目录，作为原生弹窗不可用时的页面内选择降级方案。
"""
from __future__ import annotations

import json
import os
import string
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from app.config import settings

_PICK_LOCK = threading.Lock()
_HELPER_SCRIPT = Path(__file__).resolve().parent / "folder_picker_helper.py"
_PICK_TIMEOUT_SECONDS = 900
# 子文件夹数超过该阈值时不再扫描 .tk2 标记，避免浏览大目录时卡顿
_TK2_HINT_DIR_LIMIT = 200
_TK2_SCAN_BUDGET = 4000


def _norm_user_path(raw: str | None) -> str:
    """清理用户输入/粘贴的路径：去空白、引号，展开环境变量与 ~。"""
    s = (raw or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    if not s:
        return ""
    return os.path.normpath(os.path.expandvars(os.path.expanduser(s)))


def _quick_places() -> list[dict[str, str]]:
    """桌面/文档/下载/用户目录等常用位置（仅返回本机实际存在的）。"""
    home = Path.home()
    candidates = [
        ("桌面", home / "Desktop"),
        ("文档", home / "Documents"),
        ("下载", home / "Downloads"),
    ]
    places: list[dict[str, str]] = []
    for name, path in candidates:
        if path.is_dir():
            places.append({"name": name, "path": str(path)})
    if home.is_dir() and all(os.path.normcase(p["path"]) != os.path.normcase(str(home)) for p in places):
        places.append({"name": "用户目录", "path": str(home)})
    return places


def _list_drives() -> list[dict[str, str]]:
    """列出 Windows 可访问的磁盘盘符（非 Windows 返回根目录）。"""
    if os.name != "nt":
        return [{"name": "/", "short": "/", "path": "/"}]
    drives: list[dict[str, str]] = []
    type_names = {2: "可移动磁盘", 3: "本地磁盘", 4: "网络驱动器", 5: "光驱", 6: "RAM 磁盘"}
    try:
        import ctypes

        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:  # noqa: BLE001 - 极端环境回退常见盘符
        bitmask = 0
        for i, letter in enumerate(string.ascii_uppercase):
            if os.path.isdir(f"{letter}:\\"):
                bitmask |= 1 << i
    for i, letter in enumerate(string.ascii_uppercase):
        if not isinstance(bitmask, int) or not (bitmask & (1 << i)):
            continue
        root = f"{letter}:\\"
        try:
            if not os.path.isdir(root):
                continue
        except OSError:
            continue
        label = ""
        dtype = 0
        try:
            import ctypes

            dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
            buf = ctypes.create_unicode_buffer(261)
            if ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0):
                label = buf.value.strip()
        except Exception:  # noqa: BLE001
            pass
        type_name = type_names.get(dtype, "磁盘")
        display = f"{label} ({letter}:)" if label else f"{type_name} ({letter}:)"
        drives.append({"name": display, "short": f"{letter}:", "path": root})
    return drives


def _contains_tk2(folder: str, max_depth: int = 2, budget: list[int] | None = None) -> bool:
    """判断 folder 自身或向下至多 max_depth 层内是否存在 .tk2 文件。"""
    remaining = budget if budget is not None else [_TK2_SCAN_BUDGET]
    stack: list[tuple[str, int]] = [(folder, 0)]
    while stack:
        current, depth = stack.pop()
        if remaining[0] <= 0:
            return False
        try:
            with os.scandir(current) as it:
                for entry in it:
                    remaining[0] -= 1
                    if remaining[0] <= 0:
                        return False
                    try:
                        if entry.is_file() and entry.name.lower().endswith(".tk2"):
                            return True
                        if depth < max_depth and entry.is_dir():
                            if entry.name.startswith("$") or entry.name == "System Volume Information":
                                continue
                            stack.append((entry.path, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def browse(path: str | None = None) -> dict[str, Any]:
    """浏览指定本机目录；path 为空时返回「此电脑」视图（磁盘盘符 + 常用位置）。

    Raises:
        FileNotFoundError: 路径不存在或不是文件夹。
        PermissionError: 无权限读取目录。
    """
    drives = _list_drives()
    quick = _quick_places()
    raw = _norm_user_path(path)
    if not raw:
        return {
            "path": "",
            "parent": None,
            "name": "此电脑",
            "dirs": [],
            "drives": drives,
            "quick": quick,
            "has_tk2": False,
            "tk2_cases": 0,
            "image_count": 0,
        }

    target = os.path.abspath(raw)
    if not os.path.exists(target):
        raise FileNotFoundError(f"文件夹不存在：{raw}")
    if not os.path.isdir(target):
        raise FileNotFoundError(f"不是文件夹：{raw}")

    try:
        entries = list(os.scandir(target))
    except PermissionError as exc:
        raise PermissionError(f"无权限访问：{raw}") from exc
    except OSError as exc:
        raise OSError(f"无法读取文件夹：{raw}（{exc}）") from exc

    dirs: list[dict[str, Any]] = []
    image_exts = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
    image_count = 0
    for entry in entries:
        name = entry.name
        if name.startswith("$") or name == "System Volume Information":
            continue
        try:
            if not entry.is_dir():
                if os.path.splitext(name)[1].lower() in image_exts:
                    image_count += 1
                continue
        except OSError:
            continue
        dirs.append({"name": name, "path": entry.path, "has_tk2": None})
    dirs.sort(key=lambda item: item["name"].casefold())

    # 仅在子文件夹数量可控的目录上扫描 .tk2 标记，避免浏览系统大目录时耗时
    tk2_cases = 0
    if len(dirs) <= _TK2_HINT_DIR_LIMIT:
        budget = [_TK2_SCAN_BUDGET]
        for item in dirs:
            has = _contains_tk2(item["path"], max_depth=2, budget=budget)
            item["has_tk2"] = has
            if has:
                tk2_cases += 1
            if budget[0] <= 0:
                break

    parent_path = os.path.dirname(target.rstrip("\\/"))
    if parent_path == target or os.path.normcase(parent_path) == os.path.normcase(target):
        parent = None
    else:
        parent = parent_path or None
    name = os.path.basename(target.rstrip("\\/")) or target
    return {
        "path": target,
        "parent": parent,
        "name": name,
        "dirs": dirs,
        "drives": drives,
        "quick": quick,
        "has_tk2": _contains_tk2(target, max_depth=0),
        "tk2_cases": tk2_cases,
        "image_count": image_count,
    }


def _initial_dir_for(initial: str | None) -> str:
    """为原生选择窗口挑选一个存在的起始目录（当前输入 → 父级 → 盘符根）。"""
    raw = _norm_user_path(initial)
    if not raw:
        return ""
    candidates = [raw]
    p = Path(raw)
    if p.parent != p:
        candidates.append(str(p.parent))
    anchor = p.anchor
    if anchor:
        candidates.append(anchor)
    for cand in candidates:
        if cand and os.path.isdir(cand):
            return os.path.abspath(cand)
    return ""


def pick_folder_native(initial: str | None = None) -> dict[str, Any]:
    """弹出系统原生文件夹选择窗口，返回用户选择结果。

    Returns:
        ``{"native": True, "path": 路径或 None, "cancelled": bool, "error": None}``；
        原生窗口不可用时 ``native=False`` 且 ``error`` 说明原因，前端据此降级到页面内浏览。

    Raises:
        RuntimeError: 已有一个选择窗口正在等待用户操作。
    """
    if os.name != "nt" or settings.cloud_mode:
        return {"native": False, "path": None, "cancelled": False, "error": "云端模式不支持原生文件夹选择窗口，请使用浏览器上传文件夹"}
    if not _HELPER_SCRIPT.is_file():
        return {"native": False, "path": None, "cancelled": False, "error": "文件夹选择组件缺失"}
    if not _PICK_LOCK.acquire(blocking=False):
        raise RuntimeError("已有一个选择窗口正在打开，请先完成该窗口的选择")

    try:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            proc = subprocess.run(
                [sys.executable, str(_HELPER_SCRIPT), _initial_dir_for(initial)],
                capture_output=True,
                timeout=_PICK_TIMEOUT_SECONDS,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return {"native": False, "path": None, "cancelled": False, "error": "选择窗口等待超时"}
        except OSError as exc:
            return {"native": False, "path": None, "cancelled": False, "error": f"无法启动选择窗口：{exc}"}
    finally:
        _PICK_LOCK.release()

    stdout = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
    data: dict[str, Any] = {}
    if stdout:
        try:
            parsed = json.loads(stdout.splitlines()[-1])
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = {}
    if data.get("error"):
        return {"native": False, "path": None, "cancelled": False, "error": str(data["error"])}
    if not data and proc.returncode != 0:
        detail = stderr.splitlines()[-1] if stderr else f"退出码 {proc.returncode}"
        return {"native": False, "path": None, "cancelled": False, "error": f"选择窗口异常退出：{detail}"}

    chosen = data.get("path")
    if chosen and isinstance(chosen, str):
        return {"native": True, "path": chosen, "cancelled": False, "error": None}
    return {"native": True, "path": None, "cancelled": True, "error": None}
