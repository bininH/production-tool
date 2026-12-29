"""Markdown 解析器。

将扫描全能王 OCR 输出的结构化 Markdown（含 HTML 表格）解析为
``SF6Record`` 列表。核心是 HTML 表格的 rowspan/colspan 展开与
设定点三值（动作值 / 上切换值 / 下切换值）的定位提取。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .corrections import apply_corrections
from .models import SF6Record

# 页标题：OCR 可能把 "SF6" 识别成 "SF"，故 6 可选
_PAGE_RE = re.compile(r"^#\s*SF\d?\s*气体密度继电器校准记录表", re.MULTILINE)

# 表头字段正则（中文冒号或英文冒号，值保留原始字符）
_HEADER_RE = re.compile(r"^\s*([^\n：:]+)[：:]\s*(.*)$")

# 数值单元格：允许正负号与小数
_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")

# 设定点表格标题关键字 -> 字段名前缀
_SETPOINT_KEYS: tuple[tuple[str, str], ...] = (
    ("报警设定点动作值", "alarm"),
    ("闭锁1设定点动作值", "lock1"),
    ("闭锁2设定点动作值", "lock2"),
)

# 普通字段标题 -> 数据模型字段名
_TEXT_FIELDS: dict[str, str] = {
    "测点位置": "location",
    "制造厂家": "manufacturer",
    "型号规格": "model",
    "出厂编号": "serial_no",
    "额定压力": "rated_pressure",
}


class _TableGrid(HTMLParser):
    """把单个 HTML <table> 展开为二维网格，正确处理 rowspan/colspan。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.grid: list[list[str]] = []
        self._rows: list[list[str | None]] = []
        self._row_idx: int = -1
        self._col_idx: int = 0
        self._in_cell: bool = False
        self._cell_text: list[str] = []
        self._rowspan: int = 1
        self._colspan: int = 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """处理 tr / td / th 起始标签。"""
        a: dict[str, str] = {k: (v or "") for k, v in attrs}
        if tag == "tr":
            self._row_idx += 1
            self._col_idx = 0
            self._rows.append([])
        elif tag in ("td", "th"):
            self._in_cell = True
            self._cell_text = []
            self._rowspan = max(1, int(a.get("rowspan", "1") or 1))
            self._colspan = max(1, int(a.get("colspan", "1") or 1))

    def handle_data(self, data: str) -> None:
        """收集单元格文本。"""
        if self._in_cell:
            self._cell_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        """结束单元格时把文本写入网格及其合并区域。"""
        if tag not in ("td", "th") or not self._in_cell:
            return
        text = re.sub(r"\s+", " ", "".join(self._cell_text)).strip()
        # 找到当前行第一个空槽位
        row = self._rows[self._row_idx]
        while self._col_idx < len(row) and row[self._col_idx] is not None:
            self._col_idx += 1
        start_col = self._col_idx
        for dr in range(self._rowspan):
            r = self._row_idx + dr
            while r >= len(self._rows):
                self._rows.append([])
            target = self._rows[r]
            while len(target) < start_col + self._colspan:
                target.append(None)
            for dc in range(self._colspan):
                # 仅左上角保留文本，其余合并格写空串占位
                target[start_col + dc] = text if (dr == 0 and dc == 0) else ""
        self._col_idx = start_col + self._colspan
        self._in_cell = False

    def result(self) -> list[list[str]]:
        """返回展开后的字符串网格。"""
        return [[cell or "" for cell in row] for row in self._rows]


def _clean(s: str) -> str:
    """去空白与表格标记，保留原始特殊字符。"""
    return re.sub(r"\s+", "", s)


def _extract_header(page_md: str, rec: SF6Record) -> None:
    """提取页头普通字段（测点位置、制造厂家等）。"""
    seen: set[str] = set()
    for line in page_md.splitlines():
        m = _HEADER_RE.match(line)
        if not m:
            continue
        key = _clean(m.group(1))
        value = m.group(2).strip()
        attr = _TEXT_FIELDS.get(key)
        # 只取首次出现：如"出厂编号"在被检设备与校验设备各出现一次，
        # 第一个才是被检设备编号（校验设备的 ZDT-2 不应覆盖）
        if attr and attr not in seen:
            setattr(rec, attr, value)
            seen.add(attr)


def _setpoint_type(table_md: str) -> str | None:
    """判断表格属于哪个设定点，返回字段前缀。"""
    flat = _clean(table_md)
    for keyword, prefix in _SETPOINT_KEYS:
        if keyword in flat:
            return prefix
    return None


def _first_number(column: list[str], skip_rows: int) -> str:
    """从某列中取第一个数值（跳过表头行）。"""
    for cell in column[skip_rows:]:
        if _NUMBER_RE.match(_clean(cell)):
            return _clean(cell)
    return ""


def _extract_setpoints(page_md: str, rec: SF6Record) -> None:
    """定位三个设定点表格，提取动作值 / 上切换值 / 下切换值。"""
    for table_md in re.findall(r"<table\b.*?</table>", page_md, re.DOTALL):
        prefix = _setpoint_type(table_md)
        if prefix is None:
            continue
        parser = _TableGrid()
        parser.feed(table_md)
        grid = parser.result()
        if not grid:
            continue

        # 定位列：动作值列(含"设定点动作值")、上切换列、下切换列
        action_col = up_col = off_col = 0
        header_rows = 0
        for r, row in enumerate(grid):
            flat = [_clean(c) for c in row]
            for c, val in enumerate(flat):
                if "设定点动作值" in val:
                    action_col = c
                elif "上切换值" in val:
                    up_col = c
                elif "下切换值" in val:
                    off_col = c
            if any("切换值" in v or "动作值" in v or "T(℃)" in v for v in flat):
                header_rows = max(header_rows, r + 1)

        def column(idx: int) -> list[str]:
            return [row[idx] if idx < len(row) else "" for row in grid]

        setattr(rec, f"{prefix}_action", _first_number(column(action_col), header_rows))
        setattr(rec, f"{prefix}_up_on", _first_number(column(up_col), header_rows))
        setattr(rec, f"{prefix}_off_on", _first_number(column(off_col), header_rows))


def parse_markdown(md_text: str, source: str = "") -> list[SF6Record]:
    """把结构化 Markdown 解析为记录列表。

    Args:
        md_text: OCR 输出的 Markdown 全文。
        source: 来源文件名，写入每条记录。

    Returns:
        按页顺序排列的 ``SF6Record`` 列表。
    """
    pages = [p for p in _PAGE_RE.split(md_text) if p.strip()]
    records: list[SF6Record] = []
    for page_no, page_md in enumerate(pages, start=1):
        rec = SF6Record(source=source, page=page_no)
        _extract_header(page_md, rec)
        _extract_setpoints(page_md, rec)
        apply_corrections(rec)
        records.append(rec)
    return records


def parse_file(path: str | Path) -> list[SF6Record]:
    """读取 Markdown 文件并解析。

    Args:
        path: Markdown 文件路径。

    Returns:
        记录列表。

    Raises:
        FileNotFoundError: 文件不存在。
        UnicodeDecodeError: 文件非 UTF-8 编码。
    """
    p = Path(path)
    return parse_markdown(p.read_text(encoding="utf-8"), source=p.name)
