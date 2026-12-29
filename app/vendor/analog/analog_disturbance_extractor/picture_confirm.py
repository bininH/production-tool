"""缺少附图时的图片补选窗口（Win32 原生对话框）。

当系统/工况未能在插图文件夹自动匹配到趋势图时弹出：逐行列出缺图工况，
每行提供「选择图片」按钮；点击后从插图文件夹中的**全部图片**里挑选，
一键确认后返回 ``{(系统名, 工况索引): 图片路径}`` 供重新排布附图。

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
from pathlib import Path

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
SS_LEFTNOWORDWRAP = 0x000000C0
SS_NOPREFIX = 0x00000080
BS_PUSHBUTTON = 0x00000000
LBS_NOTIFY = 0x00000001
LBN_DBLCLK = 2

WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_SETFONT = 0x0030
WM_VSCROLL = 0x0115
WM_MOUSEWHEEL = 0x020A
LB_ADDSTRING = 0x0180
LB_SETCURSEL = 0x0186
LB_GETCURSEL = 0x0188
LB_GETTEXT = 0x0189

SB_LINEUP, SB_LINEDOWN, SB_PAGEUP, SB_PAGEDOWN, SB_THUMBPOSITION, SB_THUMBTRACK = range(6)
SW_HIDE, SW_SHOW = 0, 5
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
DEFAULT_GUI_FONT = 17
SM_CXSCREEN, SM_CYSCREEN = 0, 1

ID_OK, ID_CANCEL = 1001, 1002
ID_PICK_OK, ID_PICK_CANCEL = 2001, 2002
ID_LIST = 100
ID_PICK_BASE = 3000

HEADER_H = 76
FOOTER_H = 56
ROW_H = 38
WIN_W = 760
MARGIN = 16
COL_LABEL_X, COL_LABEL_W = 16, 380
COL_PICKED_X, COL_PICKED_W = 406, 240
COL_BTN_X, COL_BTN_W = 656, 88

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
LRESULT = ctypes.c_ssize_t  # wintypes 未定义 LRESULT，64 位下用等宽 c_ssize_t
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
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    u.EnableWindow.restype = wintypes.BOOL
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
    u.SetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_void_p]
    u.SetWindowTextW.restype = wintypes.BOOL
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
class MissingPictureRow:
    """一条缺少附图的系统/工况。"""

    system: str
    group_index: int
    start_time: str = ""
    disturbance: str = ""

    @property
    def label(self) -> str:
        """窗口列表中的工况描述。"""
        extras = " ".join(x for x in (self.disturbance, self.start_time) if x)
        return f"{self.system}  {extras}".strip()


def list_picture_files(picture_dir: str | Path) -> list[Path]:
    """返回插图文件夹中的所有图片文件（按文件名排序）。"""
    folder = Path(picture_dir)
    if not folder.is_dir():
        raise FileNotFoundError(f"图片文件夹不存在：{folder}")
    return sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in _IMAGE_EXTS
    )


def confirm_missing_pictures(
    rows: list[MissingPictureRow],
    picture_dir: str | Path,
) -> dict[tuple[str, int], Path] | None:
    """弹出缺图补选窗口，返回 ``{(系统名, 工况索引): 所选图片路径}``。

    点击某行「选择图片」按钮后弹出插图文件夹全部图片的列表窗口；
    主窗口点击「一键确认」提交全部已选图片，取消或关闭返回 ``None``。
    非 Windows 环境或无缺图/无图片时直接返回 ``None``。
    """
    import sys

    if not rows or sys.platform != "win32":
        return None
    files = list_picture_files(picture_dir)
    if not files:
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

    picked: list[str] = [""] * len(rows)
    state: dict[str, object] = {
        "rows": rows,
        "files": files,
        "picked_labels": [],
        "row_controls": [],
        "font": font,
        "offset": 0,
        "max_offset": 0,
        "view_h": 0,
        "footer_y": 0,
        "picking": -1,
        "result": None,
        "quit": False,
        "main_hwnd": None,
        "child_hwnd": None,
        "progress_label": None,
    }

    def _set_text(hwnd: wintypes.HWND, text: str) -> None:
        # 必须保持 c_wchar_p 对象存活至同步调用返回，否则底层缓冲区会被回收
        ref = ctypes.c_wchar_p(text)
        u.SetWindowTextW(hwnd, ctypes.cast(ref, ctypes.c_void_p))

    def _text(hwnd: wintypes.HWND) -> str:
        buf = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, ctypes.c_void_p(ctypes.cast(buf, ctypes.c_void_p).value or 0), 512)
        return buf.value.strip()

    def _layout(hwnd: wintypes.HWND, offset: int) -> None:
        state["offset"] = max(0, min(offset, int(state["max_offset"])))
        off = int(state["offset"])
        u.SetScrollPos(hwnd, 0, off, True)
        footer_y = int(state["footer_y"])
        xs = (COL_LABEL_X, COL_PICKED_X, COL_BTN_X)
        for idx, controls in enumerate(state["row_controls"]):  # type: ignore[index]
            y = HEADER_H + idx * ROW_H - off
            visible = (y + ROW_H > HEADER_H) and (y < footer_y)
            for x, ctrl in zip(xs, controls):
                u.ShowWindow(ctrl, SW_SHOW if visible else SW_HIDE)
                if visible:
                    u.SetWindowPos(ctrl, None, x, y, 0, 0, SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE)

    def _update_progress() -> None:
        done = sum(1 for name in picked if name)
        total = len(rows)
        tip = f"已选 {done}/{total} 项；可继续补选，全部选完后点击「一键确认」结束本步骤。"
        label = state["progress_label"]
        if label:
            _set_text(label, tip)  # type: ignore[arg-type]

    def _close_picker(choice: str | None) -> None:
        """关闭子窗口、回填所选文件名，并保持主窗口原位置与尺寸继续待选。"""
        idx = int(state["picking"])
        if choice and 0 <= idx < len(picked):
            picked[idx] = choice
            _set_text(state["picked_labels"][idx], choice)  # type: ignore[index]
        _update_progress()
        state["picking"] = -1
        child = state["child_hwnd"]
        state["child_hwnd"] = None
        if child:
            u.DestroyWindow(child)  # type: ignore[arg-type]
        main = state["main_hwnd"]
        if main:
            u.EnableWindow(main, True)
            # 关键：必须带 SWP_NOMOVE | SWP_NOSIZE，否则主窗口会被移到 (0,0) 并缩为 0×0
            u.SetWindowPos(
                main, ctypes.c_void_p(0), 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )
            u.SetForegroundWindow(main)  # type: ignore[arg-type]

    def _open_picker(idx: int) -> None:
        """弹出列出插图文件夹全部图片的选择窗口。"""
        if int(state["picking"]) >= 0:
            return
        state["picking"] = idx
        main = state["main_hwnd"]
        if main:
            u.EnableWindow(main, False)
        pw, ph = 560, min(screen_h - 120, 220 + 24 * min(len(files), 16))
        px = max(0, (screen_w - pw) // 2)
        py = max(0, (screen_h - ph) // 2)
        child = u.CreateWindowExW(
            0, "AnalogMissingPicturePicker", f"选择图片 - {rows[idx].system}",
            WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_CLIPCHILDREN,
            px, py, pw + 20, ph + 40, None, None, hinst, None,
        )
        if not child:
            _close_picker(None)
            return
        state["child_hwnd"] = child
        rect = wintypes.RECT()
        u.GetClientRect(child, ctypes.byref(rect))
        list_h = rect.bottom - 96

        def _cchild(cls: str, text: str, x: int, y: int, w: int, h: int,
                    cid: int, style: int) -> wintypes.HWND:
            ctrl = u.CreateWindowExW(
                0, cls, text, WS_CHILD | WS_VISIBLE | style,
                x, y, w, h, child, ctypes.c_void_p(cid), hinst, None,
            )
            u.SendMessageW(ctrl, WM_SETFONT, 0, ctypes.c_void_p(font))
            return ctrl

        _cchild("Static", f"请从插图文件夹的全部 {len(files)} 张图片中选择：",
                16, 12, pw - 32, 24, 10, SS_LEFTNOWORDWRAP)
        listbox = _cchild(
            "ListBox", "", 16, 44, pw - 32, list_h, ID_LIST,
            WS_BORDER | WS_VSCROLL | LBS_NOTIFY,
        )
        text_refs: list[ctypes.c_wchar_p] = []
        for path in files:
            # 列表项内存由 ListBox 复制，但 c_wchar_p 对象须存活至 SendMessageW 完成
            ref = ctypes.c_wchar_p(path.name)
            text_refs.append(ref)
            u.SendMessageW(listbox, LB_ADDSTRING, 0, ctypes.cast(ref, ctypes.c_void_p))
        state["text_refs"] = text_refs
        if picked[idx]:
            sel = next((i for i, p in enumerate(files) if p.name == picked[idx]), -1)
            if sel >= 0:
                u.SendMessageW(listbox, LB_SETCURSEL, sel, None)
        state["listbox"] = listbox
        _cchild("Button", "确定", pw - 180, rect.bottom - 42, 78, 30,
                ID_PICK_OK, BS_PUSHBUTTON)
        _cchild("Button", "取消", pw - 92, rect.bottom - 42, 78, 30,
                ID_PICK_CANCEL, BS_PUSHBUTTON)
        u.ShowWindow(child, SW_SHOW)

    def _picker_wndproc(
        hwnd: wintypes.HWND, msg: wintypes.UINT, wparam: wintypes.WPARAM, lparam: wintypes.LPARAM
    ) -> LRESULT:
        if msg == WM_COMMAND:
            cid = int(wparam) & 0xFFFF
            code = (int(wparam) >> 16) & 0xFFFF
            if cid == ID_PICK_OK or (cid == ID_LIST and code == LBN_DBLCLK):
                listbox = state["listbox"]
                sel = u.SendMessageW(listbox, LB_GETCURSEL, 0, None)
                choice = None
                if sel >= 0:
                    buf = ctypes.create_unicode_buffer(512)
                    u.SendMessageW(
                        listbox, LB_GETTEXT, sel,
                        ctypes.c_void_p(ctypes.cast(buf, ctypes.c_void_p).value or 0),
                    )
                    choice = buf.value.strip()
                _close_picker(choice)
                return 0
            if cid == ID_PICK_CANCEL:
                _close_picker(None)
                return 0
        elif msg == WM_CLOSE:
            _close_picker(None)
            return 0
        elif msg == WM_DESTROY:
            return 0
        return u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _main_wndproc(
        hwnd: wintypes.HWND, msg: wintypes.UINT, wparam: wintypes.WPARAM, lparam: wintypes.LPARAM
    ) -> LRESULT:
        if msg == WM_COMMAND:
            cid = int(wparam) & 0xFFFF
            if cid == ID_OK:
                mapping: dict[tuple[str, int], Path] = {}
                for row, name in zip(rows, picked):
                    if name:
                        mapping[(row.system, row.group_index)] = Path(picture_dir) / name
                state["result"] = mapping
                u.DestroyWindow(hwnd)
                return 0
            if cid == ID_CANCEL:
                state["result"] = None
                u.DestroyWindow(hwnd)
                return 0
            if cid >= ID_PICK_BASE:
                _open_picker(cid - ID_PICK_BASE)
                return 0
        elif msg == WM_CLOSE:
            state["result"] = None
            u.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            if not state["quit"]:
                state["quit"] = True
                u.PostQuitMessage(0)
            return 0
        elif msg == WM_VSCROLL:
            cmd = int(wparam) & 0xFFFF
            off = int(state["offset"])
            page = max(ROW_H, int(state["view_h"]) - ROW_H)
            if cmd == SB_LINEUP:
                off -= ROW_H
            elif cmd == SB_LINEDOWN:
                off += ROW_H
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

    main_ref = WNDPROC(_main_wndproc)
    picker_ref = WNDPROC(_picker_wndproc)  # 保持回调存活，防止被 GC

    def _register(name: str, proc: object) -> None:
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = ctypes.c_void_p(6)  # COLOR_WINDOW
        wc.lpszClassName = name
        u.RegisterClassW(ctypes.byref(wc))

    _register("AnalogMissingPictureConfirmDlg", main_ref)
    _register("AnalogMissingPicturePicker", picker_ref)

    hwnd = u.CreateWindowExW(
        0, "AnalogMissingPictureConfirmDlg", "缺少附图 - 请补选趋势图",
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_VSCROLL | WS_CLIPCHILDREN,
        win_x, win_y, WIN_W + 20, outer_h, None, None, hinst, None,
    )
    if not hwnd:
        raise OSError("无法创建缺少附图补选窗口")
    state["main_hwnd"] = hwnd
    rect = wintypes.RECT()
    u.GetClientRect(hwnd, ctypes.byref(rect))
    footer_y = rect.bottom - FOOTER_H
    state["footer_y"] = footer_y
    state["view_h"] = footer_y - HEADER_H
    state["max_offset"] = max(0, content_h - HEADER_H - int(state["view_h"]))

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

    _child("Static", "以下工况缺少趋势图，请点击「选择图片」从插图文件夹全部图片中补选。",
           MARGIN, 12, WIN_W - 2 * MARGIN - 18, 22, 10, SS_LEFTNOWORDWRAP)
    _child("Static", "缺少附图的系统 / 工况", COL_LABEL_X, 40, COL_LABEL_W, 22, 11, SS_LEFTNOWORDWRAP)
    _child("Static", "已选图片", COL_PICKED_X, 40, COL_PICKED_W, 22, 12, SS_LEFTNOWORDWRAP)
    _child("Static", "操作", COL_BTN_X, 40, COL_BTN_W, 22, 13, SS_LEFTNOWORDWRAP)
    _child("Static", "", MARGIN, 64, WIN_W - 2 * MARGIN - 18, 2, 14,
           SS_LEFTNOWORDWRAP | SS_NOPREFIX, WS_EX_CLIENTEDGE)

    for idx, row in enumerate(rows):
        y = HEADER_H + idx * ROW_H
        lbl = _child("Static", row.label, COL_LABEL_X, y + 7, COL_LABEL_W, 24,
                     400 + idx, SS_LEFTNOWORDWRAP | SS_NOPREFIX)
        picked_lbl = _child("Static", "（未选择）", COL_PICKED_X, y + 7, COL_PICKED_W, 24,
                            600 + idx, SS_LEFTNOWORDWRAP | SS_NOPREFIX)
        btn = _child("Button", "选择图片", COL_BTN_X, y + 4, COL_BTN_W, 28,
                     ID_PICK_BASE + idx, BS_PUSHBUTTON)
        state["picked_labels"].append(picked_lbl)  # type: ignore[union-attr]
        state["row_controls"].append((lbl, picked_lbl, btn))  # type: ignore[union-attr]

    progress = _child("Static", "", MARGIN, footer_y + 16, 536, 24, 21, SS_LEFTNOWORDWRAP)
    state["progress_label"] = progress
    _update_progress()
    _child("Button", "一键确认", WIN_W - 200, footer_y + 10, 86, 32, ID_OK, BS_PUSHBUTTON)
    _child("Button", "取消", WIN_W - 104, footer_y + 10, 72, 32, ID_CANCEL, BS_PUSHBUTTON)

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
