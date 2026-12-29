"""弹出操作系统原生文件夹选择窗口（由 fs_service 以子进程方式调用）。

用法：
    python folder_picker_helper.py [initial_dir]

stdout 输出单行 JSON：
    {"path": "D:\\0 一次调频\\主文件夹" | null, "cancelled": true|false, "error": null|"..."}

说明：
- 独立子进程运行，避免 tkinter 主循环阻塞 FastAPI 服务；
- 设置环境变量 ``PT_FOLDER_PICKER_SELF_TEST=1`` 时只验证 Tk 窗口能创建后立即退出，
  供部署自检使用（常规前端调用不会设置该变量）。
"""
from __future__ import annotations

import json
import os
import sys

_DIALOG_TITLE = "请选择存放各工况子文件夹的主文件夹"


def _emit(payload: dict) -> None:
    """向 stdout 输出一行 JSON（ensure_ascii 保证子进程编码无关）。"""
    print(json.dumps(payload, ensure_ascii=True), flush=True)


def _bring_dialog_to_front(title: str) -> None:
    """把系统文件夹选择对话框提到最前并激活，避免被浏览器窗口遮挡。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = wintypes.HWND
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            # HWND_TOPMOST=-1; SWP_NOSIZE|SWP_NOMOVE|SWP_SHOWWINDOW
            user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
            user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001 - 置顶失败不影响弹窗本身
        pass


def main() -> int:
    """弹出选择窗口并把选择结果打印为 JSON。"""
    initial = sys.argv[1] if len(sys.argv) > 1 else ""
    payload: dict[str, object] = {"path": None, "cancelled": True, "error": None}
    root = None
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.title(_DIALOG_TITLE)
        root.attributes("-topmost", True)
        root.update()

        if os.environ.get("PT_FOLDER_PICKER_SELF_TEST") == "1":
            _emit({"path": None, "cancelled": True, "error": None, "self_test": True})
            return 0

        kwargs: dict[str, object] = {"title": _DIALOG_TITLE, "mustexist": True}
        if initial and os.path.isdir(initial):
            kwargs["initialdir"] = initial
        # 原生选择框为模态循环，定时把窗口提到最前
        root.after(350, lambda: _bring_dialog_to_front(_DIALOG_TITLE))
        chosen = filedialog.askdirectory(parent=root, **kwargs)
        if chosen:
            payload["path"] = os.path.normpath(chosen)
            payload["cancelled"] = False
    except Exception as exc:  # noqa: BLE001 - 返回错误让前端降级为页面内浏览
        payload["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:  # noqa: BLE001
                pass
    _emit(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
