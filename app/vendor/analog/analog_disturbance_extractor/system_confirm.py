"""系统名称人工确认窗口（Win32 原生对话框）。

OCR 识别出每组系统名称后弹出，逐组提供文本输入框；用户输入后实时按输入内容
检索作业指导书规则与品质标准并显示在第 4 列；点击「一键确认」后，
以输入框内容为准写回系统名称，相同名称自动归为一组。

64 位 ctypes 铁律：所有 Win32 函数集中声明 argtypes/restype，
凡返回或传递指针的参数一律使用 c_void_p / 对应 wintypes 句柄类型。
"""

from __future__ import annotations

import ctypes
try:
    from ctypes import wintypes
except ImportError:  # 云端 Linux 无 ctypes.wintypes：占位类型仅供模块导入，Win32 弹窗不会执行
    import types as _types

    if not hasattr(ctypes, "WINFUNCTYPE"):
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    wintypes = _types.SimpleNamespace(
        HWND=ctypes.c_void_p, UINT=ctypes.c_uint, WPARAM=ctypes.c_size_t,
        LPARAM=ctypes.c_ssize_t, DWORD=ctypes.c_uint32, BOOL=ctypes.c_int,
        HINSTANCE=ctypes.c_void_p, HICON=ctypes.c_void_p, HBRUSH=ctypes.c_void_p,
        LPCWSTR=ctypes.c_wchar_p, ATOM=ctypes.c_ushort, POINT=_POINT,
        HMODULE=ctypes.c_void_p, LPVOID=ctypes.c_void_p, RECT=_RECT,
    )
from dataclasses import dataclass

try:
    from .system_lookup import lookup_system
except ImportError:  # 允许脚本脱离包目录运行
    lookup_system = None  # type: ignore[assignment]

# ===== Win32 常量 =====
WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_VSCROLL = 0x00200000
WS_CLIPCHILDREN = 0x02000000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_BORDER = 0x00800000
WS_EX_CLIENTEDGE = 0x00000200
ES_AUTOHSCROLL = 0x00000080
SS_LEFT = 0x00000000
SS_LEFTNOWORDWRAP = 0x000000C0
SS_NOPREFIX = 0x00000080
BS_PUSHBUTTON = 0x00000000

WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_SETFONT = 0x0030
WM_SETTEXT = 0x000C
WM_VSCROLL = 0x0115
WM_MOUSEWHEEL = 0x020A
EM_SETLIMITTEXT = 0x00C5
EN_CHANGE = 0x0300

SB_LINEUP, SB_LINEDOWN, SB_PAGEUP, SB_PAGEDOWN, SB_THUMBPOSITION, SB_THUMBTRACK = range(6)
SW_HIDE, SW_SHOW = 0, 5
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
DEFAULT_GUI_FONT = 17
SM_CXSCREEN, SM_CYSCREEN = 0, 1

ID_OK, ID_CANCEL = 1001, 1002
ID_EDIT_BASE = 2000

HEADER_H = 82
FOOTER_H = 56
ROW_H = 44
WIN_W = 1020
MARGIN = 16
COL_INFO_X, COL_INFO_W = 16, 64
COL_ORIG_X, COL_ORIG_W = 86, 180
COL_EDIT_X, COL_EDIT_W = 272, 220
COL_RULE_X, COL_RULE_W = 500, 500

LRESULT = ctypes.c_ssize_t  # 64 位下与 LRESULT 等宽，wintypes 未定义该别名
if not hasattr(ctypes, "WINFUNCTYPE"):  # 云端 Linux 无 Windows 专有回调类型，占位供导入
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


def _setup_win32() -> tuple[ctypes.WinDLL, ctypes.WinDLL, ctypes.WinDLL]:
    """集中声明全部 Win32 函数原型，杜绝 64 位指针截断。"""
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    g = ctypes.WinDLL("gdi32", use_last_error=True)

    g.GetStockObject.argtypes = [ctypes.c_int]
    g.GetStockObject.restype = ctypes.c_void_p
    g.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPCWSTR,
    ]
    g.CreateFontW.restype = ctypes.c_void_p

    k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k.GetModuleHandleW.restype = wintypes.HINSTANCE

    u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    u.RegisterClassW.restype = wintypes.ATOM
    u.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, ctypes.c_void_p, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    u.CreateWindowExW.restype = wintypes.HWND
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.ShowWindow.restype = wintypes.BOOL
    u.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    u.SetWindowPos.restype = wintypes.BOOL
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.GetSystemMetrics.restype = ctypes.c_int
    u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetClientRect.restype = wintypes.BOOL
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]
    u.SendMessageW.restype = LRESULT
    u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_int]
    u.GetWindowTextW.restype = ctypes.c_int
    u.SetScrollRange.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
    u.SetScrollRange.restype = wintypes.BOOL
    u.SetScrollPos.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
    u.SetScrollPos.restype = ctypes.c_int
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.DestroyWindow.restype = wintypes.BOOL
    u.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.GetMessageW.restype = ctypes.c_int
    u.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    u.TranslateMessage.restype = wintypes.BOOL
    u.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    u.DispatchMessageW.restype = LRESULT
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.PostQuitMessage.restype = None
    return u, k, g


@dataclass
class SystemRow:
    """确认窗口中的一行（对应一组扰动记录）。"""

    page: int
    group_no: int
    original: str
    start_time: str = ""
    disturbance: str = ""


def apply_system_name_overrides(records: list[object], names: list[str]) -> list[str]:
    """按用户确认结果写回系统名称，并将相同名称的记录归为一组。

    Args:
        records: ``DisturbanceRecord`` 列表，原地修改。
        names: 与 records 等长的人工确认名称；空串沿用原识别值。

    Returns:
        变更摘要列表（供控制台打印/提醒）。
    """
    changes: list[str] = []
    counters: dict[str, int] = {}
    for rec, new_name in zip(records, names):
        clean = str(new_name).strip()
        original = str(getattr(rec, "system", "")).strip()
        final = clean or original
        if final != original:
            getattr(rec, "warnings", []).append(f"系统名称人工确认：{original or '未识别'} → {final}")
            changes.append(f"{original or '未识别'} → {final}")
            rec.system = final  # type: ignore[attr-defined]
        counters[final] = counters.get(final, 0) + 1
        rec.group_no = counters[final]  # type: ignore[attr-defined]
    return changes


def _lookup_hint(name: str, disturbance_unit: str = "") -> str:
    """按用户输入的系统名称检索指导书规则与品质标准，返回精简提示文本。"""
    if lookup_system is None:
        return "未匹配指导书规则"
    result = lookup_system(name, disturbance_unit=disturbance_unit)
    if result.rule is None:
        return "未匹配指导书规则"
    return f"{result.rule.system}｜{result.rule.standard_text()}"


def lookup_confirmed_systems(records: list[object]) -> list[dict[str, str]]:
    """按用户确认后的系统名称检索规则与试验内容统称，供控制台/过程文件留痕。"""
    if lookup_system is None:
        return []
    seen: set[str] = set()
    results: list[dict[str, str]] = []
    for rec in records:
        name = str(getattr(rec, "system", ""))
        if not name or name in seen:
            continue
        seen.add(name)
        results.append(lookup_system(name).to_dict())
    return results


def confirm_system_names(rows: list[SystemRow]) -> list[str] | None:
    """弹出 Win32 原生确认窗口，返回与 rows 等长的用户确认名称列表。

    点击「一键确认」返回全部输入框当前文本；取消或关闭返回 ``None``。
    非 Windows 环境直接返回 None。
    """
    import sys

    if not rows or sys.platform != "win32":
        return None

    u, k, g = _setup_win32()
    hinst = k.GetModuleHandleW(None)
    font = g.CreateFontW(
        -14, 0, 0, 0, 400, 0, 0, 0, 134, 0, 0, 0, 0, "Microsoft YaHei"
    ) or g.GetStockObject(DEFAULT_GUI_FONT)

    screen_w, screen_h = u.GetSystemMetrics(SM_CXSCREEN), u.GetSystemMetrics(SM_CYSCREEN)
    content_h = HEADER_H + ROW_H * len(rows)
    outer_h = min(screen_h - 80, content_h + FOOTER_H + 60)
    win_x = max(0, (screen_w - WIN_W - 20) // 2)
    win_y = max(0, (screen_h - outer_h) // 2)

    state: dict[str, object] = {
        "rows": rows,
        "edits": [],
        "row_controls": [],
        "rule_labels": [],
        "hint_refs": {},
        "font": font,
        "offset": 0,
        "max_offset": 0,
        "view_h": 0,
        "footer_y": 0,
        "result": None,
    }

    def _text(hwnd: wintypes.HWND) -> str:
        buf = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, buf, 512)
        return buf.value.strip()

    def _refresh_rule_label(idx: int) -> None:
        """用户输入系统名称后实时检索对应指导书规则与品质标准。"""
        labels: list[wintypes.HWND] = state["rule_labels"]  # type: ignore[assignment]
        edits: list[wintypes.HWND] = state["edits"]  # type: ignore[assignment]
        if idx < 0 or idx >= len(labels) or idx >= len(edits):
            return
        hint = _lookup_hint(_text(edits[idx]), rows[idx].disturbance)
        # 保持 c_wchar_p 引用，防止跨 UTF-16 缓冲区传递时中文乱码
        ref = ctypes.c_wchar_p(hint)
        state["hint_refs"][idx] = ref  # type: ignore[index]
        u.SendMessageW(labels[idx], WM_SETTEXT, 0, ctypes.cast(ref, ctypes.c_void_p))

    def _layout(hwnd: wintypes.HWND, offset: int) -> None:
        state["offset"] = max(0, min(offset, int(state["max_offset"])))
        off = int(state["offset"])
        u.SetScrollPos(hwnd, 0, off, True)
        footer_y = int(state["footer_y"])
        xs = (COL_INFO_X, COL_ORIG_X, COL_EDIT_X, COL_RULE_X)
        for idx, controls in enumerate(state["row_controls"]):  # type: ignore[index]
            y = HEADER_H + idx * ROW_H - off
            visible = (y + ROW_H > HEADER_H) and (y < footer_y)
            for x, ctrl in zip(xs, controls):
                u.ShowWindow(ctrl, SW_SHOW if visible else SW_HIDE)
                if visible:
                    u.SetWindowPos(ctrl, None, x, y, 0, 0, SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE)

    def _wndproc(
        hwnd: wintypes.HWND, msg: wintypes.UINT, wparam: wintypes.WPARAM, lparam: wintypes.LPARAM
    ) -> LRESULT:
        if msg == WM_COMMAND:
            cid = int(wparam) & 0xFFFF
            notify_code = (int(wparam) >> 16) & 0xFFFF
            if notify_code == EN_CHANGE and ID_EDIT_BASE <= cid < ID_EDIT_BASE + len(rows):
                _refresh_rule_label(cid - ID_EDIT_BASE)
                return 0
            if cid == ID_OK:
                state["result"] = [_text(h) for h in state["edits"]]  # type: ignore[union-attr]
                u.DestroyWindow(hwnd)
                return 0
            if cid == ID_CANCEL:
                state["result"] = None
                u.DestroyWindow(hwnd)
                return 0
        elif msg == WM_CLOSE:
            state["result"] = None
            u.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            u.PostQuitMessage(0)
            return 0
        elif msg == WM_VSCROLL:
            cmd = int(wparam) & 0xFFFF
            off = int(state["offset"])
            step = ROW_H
            page = max(ROW_H, int(state["view_h"]) - ROW_H)
            if cmd == SB_LINEUP:
                off -= step
            elif cmd == SB_LINEDOWN:
                off += step
            elif cmd == SB_PAGEUP:
                off -= page
            elif cmd == SB_PAGEDOWN:
                off += page
            elif cmd in (SB_THUMBPOSITION, SB_THUMBTRACK):
                off = (int(wparam) >> 16) & 0xFFFF
            _layout(hwnd, off)
            return 0
        elif msg == WM_MOUSEWHEEL:
            delta = ctypes.c_short((int(wparam) >> 16) & 0xFFFF).value
            _layout(hwnd, int(state["offset"]) - (ROW_H * 3 if delta > 0 else -ROW_H * 3))
            return 0
        return u.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_ref = WNDPROC(_wndproc)  # 保持回调存活，防止被 GC
    wc = WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = wndproc_ref
    wc.cbClsExtra = 0
    wc.cbWndExtra = 0
    wc.hInstance = hinst
    wc.hIcon = None
    wc.hCursor = None
    wc.hbrBackground = ctypes.c_void_p(6)  # COLOR_WINDOW
    wc.lpszMenuName = None
    wc.lpszClassName = "AnalogSystemNameConfirmDlg"
    u.RegisterClassW(ctypes.byref(wc))

    hwnd = u.CreateWindowExW(
        0, wc.lpszClassName, "系统名称确认 - 模拟量扰动试验",
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_VSCROLL | WS_CLIPCHILDREN,
        win_x, win_y, WIN_W + 20, outer_h, None, None, hinst, None,
    )
    if not hwnd:
        raise OSError("无法创建系统名称确认窗口")
    rect = wintypes.RECT()
    u.GetClientRect(hwnd, ctypes.byref(rect))
    client_h = rect.bottom
    footer_y = client_h - FOOTER_H
    view_h = footer_y - HEADER_H
    state["footer_y"] = footer_y
    state["view_h"] = view_h
    state["max_offset"] = max(0, content_h - HEADER_H - view_h)

    def _child(
        cls: str, text: str, x: int, y: int, w: int, h: int, cid: int,
        style: int, ex: int = 0,
    ) -> wintypes.HWND:
        ctrl = u.CreateWindowExW(
            ex, cls, text, WS_CHILD | WS_VISIBLE | style,
            x, y, w, h, hwnd, ctypes.c_void_p(cid), hinst, None,
        )
        u.SendMessageW(ctrl, WM_SETFONT, 0, ctypes.c_void_p(font))
        return ctrl

    _child("Static", "请核对/输入每组系统名称，右侧实时检索对应指导书规则与品质标准；相同名称将自动归为一组。",
           MARGIN, 12, WIN_W - 2 * MARGIN - 18, 22, 10, SS_LEFTNOWORDWRAP)
    _child("Static", "位置", COL_INFO_X, 42, COL_INFO_W, 22, 11, SS_LEFTNOWORDWRAP)
    _child("Static", "OCR 识别的系统名称", COL_ORIG_X, 42, COL_ORIG_W, 22, 12, SS_LEFTNOWORDWRAP)
    _child("Static", "确认后的系统名称（以输入为准）", COL_EDIT_X, 42, COL_EDIT_W, 22, 13, SS_LEFTNOWORDWRAP)
    _child("Static", "输入后系统检索（指导书规则｜品质标准）",
           COL_RULE_X, 42, COL_RULE_W, 22, 15, SS_LEFTNOWORDWRAP)
    _child("Static", "", MARGIN, 64, WIN_W - 2 * MARGIN - 18, 2, 14, SS_LEFTNOWORDWRAP | SS_NOPREFIX, WS_EX_CLIENTEDGE)

    for idx, row in enumerate(rows):
        y = HEADER_H + idx * ROW_H
        info = f"P{row.page}-{row.group_no}" if row.page else f"第{row.group_no}组"
        lbl_info = _child("Static", info, COL_INFO_X, y + 6, COL_INFO_W, 24, 100 + idx, SS_LEFTNOWORDWRAP)
        lbl_orig = _child(
            "Static", row.original or "（未识别）",
            COL_ORIG_X, y + 6, COL_ORIG_W, 38, 300 + idx,
            SS_LEFT | SS_NOPREFIX,
        )
        edit = _child(
            "Edit", row.original, COL_EDIT_X, y + 4, COL_EDIT_W, 26,
            ID_EDIT_BASE + idx, ES_AUTOHSCROLL | WS_BORDER, WS_EX_CLIENTEDGE,
        )
        lbl_rule = _child(
            "Static", "", COL_RULE_X, y + 3, COL_RULE_W, 38, 400 + idx,
            SS_LEFT | SS_NOPREFIX,
        )
        u.SendMessageW(edit, EM_SETLIMITTEXT, 200, None)
        state["edits"].append(edit)  # type: ignore[union-attr]
        state["rule_labels"].append(lbl_rule)  # type: ignore[union-attr]
        state["row_controls"].append((lbl_info, lbl_orig, edit, lbl_rule))  # type: ignore[union-attr]
        _refresh_rule_label(idx)

    _child("Static", "修改完成后点击「一键确认」，相同名称自动合并为一组并按确认名称重新检索规则。",
           MARGIN, footer_y + 16, 520, 24, 20, SS_LEFTNOWORDWRAP)
    ok_btn = _child("Button", "一键确认", WIN_W - 200, footer_y + 10, 86, 32, ID_OK, BS_PUSHBUTTON)
    _child("Button", "取消", WIN_W - 104, footer_y + 10, 72, 32, ID_CANCEL, BS_PUSHBUTTON)
    u.SendMessageW(ok_btn, WM_SETFONT, 0, ctypes.c_void_p(font))

    u.SetScrollRange(hwnd, 0, 0, int(state["max_offset"]), False)
    _layout(hwnd, 0)
    u.ShowWindow(hwnd, SW_SHOW)

    msg = MSG()
    while True:
        ret = u.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if ret <= 0:
            break
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))
    return state["result"]  # type: ignore[return-value]
