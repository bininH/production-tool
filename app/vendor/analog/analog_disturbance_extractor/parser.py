"""调节系统扰动试验记录 Markdown 解析器。

输入为扫描全能王 OCR 输出的结构化 Markdown（含 HTML 表格），
逐块提取系统名称、试验日期与 9 项扰动数据，自动跳过空白模板块。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from .corrections import apply_corrections
from .models import DisturbanceRecord, DocumentMeta, FIELD_LABELS

_TABLE_RE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_PAGE_MARKER = "FJZSS/JL"
_DATE_RE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_HEADER_FIRST = ("开始时间", "开始时设定值", "开始时间设定值")
_HEADER_SECOND = ("稳态偏差", "最大超调", "峰值时间", "衰减率")

# 表单固定文字，不能作为系统名称
_BOILERPLATE = (
    "系统定值扰动试验数据",
    "调节系统扰动试验记录",
    "项目名称",
    "试验依据",
    "测试日期",
    "校核",
    "记录",
    "年月日",
    "FJZSS",
    "DL/T",
    "火力发电厂",
)


class _TableGrid(HTMLParser):
    """把单个 HTML <table> 展开为二维网格，正确处理 rowspan/colspan。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._rows: list[list[str | None]] = []
        self._row_idx: int = -1
        self._col_idx: int = 0
        self._in_cell: bool = False
        self._cell_text: list[str] = []
        self._rowspan: int = 1
        self._colspan: int = 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """处理 tr / td / th 起始标签。"""
        a = {k: (v or "") for k, v in attrs}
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
        """结束单元格时把文本写入网格及合并区域。"""
        if tag not in ("td", "th") or not self._in_cell:
            return
        text = re.sub(r"\s+", " ", "".join(self._cell_text)).strip()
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
                target[start_col + dc] = text if (dr == 0 and dc == 0) else ""
        self._col_idx = start_col + self._colspan
        self._in_cell = False

    def result(self) -> list[list[str]]:
        """返回展开后的字符串网格。"""
        return [[cell or "" for cell in row] for row in self._rows]


def _grid(table_html: str) -> list[list[str]]:
    """解析 HTML 表格为字符串网格。"""
    p = _TableGrid()
    p.feed(table_html)
    return p.result()


def _is_data_table(grid: list[list[str]]) -> bool:
    """判断是否为 5 列 × 4 行的扰动数据表。"""
    if len(grid) < 4:
        return False
    first = [re.sub(r"\s+", "", c) for c in grid[0]]
    third = [re.sub(r"\s+", "", c) for c in grid[2]]
    return (
        any(k in first for k in _HEADER_FIRST)
        and "开始时间" in first
        and "稳态偏差" in third
        and "衰减率" in third
    )


def _flat_context(context: str) -> str:
    """把上下文中的标签、下划线、换行归一化为便于匹配的字符串。"""
    s = re.sub(r"<br\s*/?>", " ", context, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"_{3,}", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _candidate_system_lines(context: str) -> list[str]:
    """从表格上方上下文提取可能的系统名称。"""
    # 下划线手写线、<u>标签、普通段落、表内 colspan 行都可能承载系统名
    s = re.sub(r"<br\s*/?>", "\n", context, flags=re.IGNORECASE)
    s = re.sub(r"</?(u|td|tr|table)[^>]*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    lines: list[str] = []
    for raw in s.splitlines():
        line = raw.strip(" \t：:　_—-")
        if not line or re.fullmatch(r"[\s_—\-]+", line):
            continue
        if any(k in line for k in _BOILERPLATE):
            continue
        if re.fullmatch(r"[年月日时分秒\s]+", line):
            continue
        if re.search(r"[0-9]{2,4}\s*年|[0-9]{1,2}\s*月|[0-9]{1,2}\s*日", line):
            continue
        if not re.search(r"[\u4e00-\u9fff]", line):
            continue
        if len(line) > 40:
            continue
        lines.append(line)
    return lines


# 手写体 OCR 常见误识（按去水印/6号机记录实测补充）
_SYSTEM_NAME_FIXES = (
    ("他加", "低加"),
    ("仇加", "低加"),
    ("唐煤机", "磨煤机"),
    ("煤煤机", "磨煤机"),
    ("产生制", "控制"),
    ("饭式", "屏式"),
    ("式式", "屏式"),
    ("乃出口温度", "A出口温度"),
    ("出温度制", "出口温度控制"),
    ("水化控制", "水位控制"),
    ("磨煤机A口温度", "磨煤机A出口温度"),
    ("磨煤机A温度", "磨煤机A出口温度"),
)

# <u>煤煤机A</u>温度 这类换行拆分：末行仅为泛化后缀时与上一行拼接
_GENERIC_SUFFIXES = ("温度", "水位", "压力", "流量", "控制")


def _extract_system(context: str) -> str:
    """取紧邻数据表之前最后一个有效系统名称，并修正常见手写 OCR 误识。"""
    lines = _candidate_system_lines(context)
    name = lines[-1] if lines else ""
    if name in _GENERIC_SUFFIXES and len(lines) >= 2:
        prev = lines[-2]
        if len(prev) <= 16 and any(k in prev for k in ("磨煤机", "煤煤机", "煤机", "号", "过热器", "再热器")):
            name = prev + name
    for bad, good in _SYSTEM_NAME_FIXES:
        name = name.replace(bad, good)
    return name


def _extract_date(context: str) -> str:
    """从上下文提取试验日期并归一化为 YYYY-MM-DD。

    OCR 常把日期拆成多行（如 ``2026 / 年 / 11 / 20 / 月 / 日``），
    因此先尝试整体日期，再退化为年 + 两位月/日数字组合。
    """
    flat = _flat_context(context)
    m = _DATE_RE.search(flat)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    ym = re.search(r"\b(20\d{2})\b", flat)
    if ym:
        year = int(ym.group(1))
        nums = [int(n) for n in re.findall(r"(?<!\d)(\d{2})(?!\d)", flat[ym.end():])]
        months = [n for n in nums if 1 <= n <= 12]
        days = [n for n in nums if 1 <= n <= 31]
        if months and days:
            return f"{year:04d}-{months[0]:02d}-{days[-1]:02d}"
    return ""


def _cell(grid: list[list[str]], row: int, col: int) -> str:
    """安全读取网格单元格。"""
    if row < len(grid) and col < len(grid[row]):
        return grid[row][col]
    return ""


def parse_document_meta(md_text: str, source: str = "") -> DocumentMeta:
    """提取表单页眉（项目名称、测试日期、试验依据）。"""
    meta = DocumentMeta(source=source)
    for m in _TABLE_RE.finditer(md_text):
        grid = _grid(m.group(0))
        for row in grid:
            for i, cell in enumerate(row):
                key = re.sub(r"\s+", "", cell)
                if key == "项目名称" and i + 1 < len(row):
                    meta.project_name = _flat_context(row[i + 1])
                elif key == "测试日期" and i + 1 < len(row):
                    meta.test_date = _flat_context(row[i + 1])
                elif key == "试验依据" and i + 1 < len(row):
                    meta.standard = _flat_context(row[i + 1])
        if meta.project_name:
            break
    return meta


def parse_markdown(md_text: str, source: str = "") -> tuple[list[DisturbanceRecord], DocumentMeta]:
    """解析结构化 Markdown，返回记录列表与页眉元信息。

    Args:
        md_text: 扫描全能王 OCR 输出的 Markdown 全文。
        source: 来源文件名，写入每条记录。

    Returns:
        ``(records, meta)``：按出现顺序排列的非空扰动记录及表单元信息。
    """
    meta = parse_document_meta(md_text, source)
    matches = list(_TABLE_RE.finditer(md_text))
    records: list[DisturbanceRecord] = []
    prev_end = 0
    system_groups: dict[str, int] = {}

    for m in matches:
        grid = _grid(m.group(0))
        if not _is_data_table(grid):
            continue
        context = md_text[prev_end:m.start()]
        data = [_cell(grid, 1, c) for c in range(5)] + [_cell(grid, 3, c) for c in range(4)]
        # 空白模板块：所有数据格均为空
        if not any(v.strip() for v in data):
            prev_end = m.end()
            continue

        system = _extract_system(context)
        rec = DisturbanceRecord(
            system=system,
            test_date=_extract_date(context),
            page=max(1, md_text[: m.start()].count(_PAGE_MARKER)),
            source=source,
        )
        for (attr, _), value in zip(FIELD_LABELS, data):
            setattr(rec, attr, value)
        apply_corrections(rec)

        if not rec.system:
            rec.warnings.append("系统名称未识别，请核对原件")
        else:
            system_groups[rec.system] = system_groups.get(rec.system, 0) + 1
            rec.group_no = system_groups[rec.system]
        records.append(rec)
        prev_end = m.end()

    # 同系统内衰减率一致性：原件手写竖线/斜线表示"无"，OCR 有时漏识笔画导致空白
    by_system: dict[str, list[DisturbanceRecord]] = {}
    for rec in records:
        by_system.setdefault(rec.system, []).append(rec)
    for items in by_system.values():
        if any(r.decay_ratio == "—" for r in items):
            for rec in items:
                if rec.decay_ratio == "" and (rec.max_overshoot or rec.peak_time):
                    rec.decay_ratio = "—"
                    rec.warnings.append("衰减率原件为竖线标记、OCR 漏识笔画，按同系统其余组统一为“—”")

    return records, meta


def parse_file(path: str | Path) -> tuple[list[DisturbanceRecord], DocumentMeta]:
    """读取 Markdown 文件并解析。

    Args:
        path: Markdown 文件路径（UTF-8）。

    Returns:
        ``(records, meta)``。

    Raises:
        FileNotFoundError: 文件不存在。
        UnicodeDecodeError: 文件非 UTF-8 编码。
    """
    p = Path(path)
    return parse_markdown(p.read_text(encoding="utf-8"), source=p.name)
