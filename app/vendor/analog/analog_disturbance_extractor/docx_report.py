"""生成 Word 汇总报告（按系统汇总 + 扰动明细 + 核验说明）。"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .exporter import group_by_system
from .models import DisturbanceRecord, DocumentMeta, FIELD_LABELS

_FONT_CN = "微软雅黑"
_FONT_EN = "Calibri"
_HEADER_BG = "D9E2F3"
_SUBHEADER_BG = "F2F5FA"


def _set_font(run, size_pt: float, bold: bool = False, color: RGBColor | None = None) -> None:
    """统一设置中英文字体、字号与粗细。"""
    run.font.name = _FONT_EN
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), _FONT_CN)


def _shade_cell(cell, fill: str) -> None:
    """设置单元格底纹。"""
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def _repeat_header(row) -> None:
    """跨页表格重复表头。"""
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def _set_cell_text(cell, text: str, *, size: float = 9, bold: bool = False, center: bool = False) -> None:
    """写入单元格文本并设置格式。"""
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    _set_font(p.add_run(text), size, bold)


def _configure_document(doc: Document) -> None:
    """配置默认样式与页边距。"""
    normal = doc.styles["Normal"]
    normal.font.name = _FONT_EN
    normal.font.size = Pt(10.5)
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), _FONT_CN)
    section = doc.sections[0]
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.0)
    section.right_margin = Cm(2.0)


def _add_heading(doc: Document, text: str, level: int, *, page_break_before: bool = False) -> None:
    """添加中文标题并设置字体。"""
    p = doc.add_heading(text, level=level)
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.page_break_before = page_break_before
    for run in p.runs:
        _set_font(run, 14 if level == 1 else 11.5, bold=True, color=RGBColor(0x1F, 0x38, 0x64))


def _build_system_table(doc: Document, items: list[DisturbanceRecord]) -> None:
    """为单个系统生成"字段 × 两组扰动"对照表。"""
    cols = 1 + len(items)
    table = doc.add_table(rows=1 + len(FIELD_LABELS), cols=cols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    widths = [3.6] + [5.8] * (cols - 1)
    for c, w in enumerate(widths):
        table.columns[c].width = Cm(w)
        for row in table.rows:
            row.cells[c].width = Cm(w)

    header = table.rows[0]
    _set_cell_text(header.cells[0], "项目", size=9.5, bold=True, center=True)
    _shade_cell(header.cells[0], _HEADER_BG)
    for i, rec in enumerate(items, start=1):
        label = f"第{i}组（{rec.direction or '未标方向'}）" if rec.direction else f"第{i}组"
        _set_cell_text(header.cells[i], label, size=9.5, bold=True, center=True)
        _shade_cell(header.cells[i], _HEADER_BG)
    _repeat_header(header)

    for r, (_, label) in enumerate(FIELD_LABELS, start=1):
        row = table.rows[r]
        _set_cell_text(row.cells[0], label, size=9, bold=True, center=True)
        _shade_cell(row.cells[0], _SUBHEADER_BG)
        for i, rec in enumerate(items, start=1):
            _set_cell_text(row.cells[i], getattr(rec, _), size=9, center=True)

    # 让单个系统的标题与整张表保持在同一页，避免小表被拆页
    for r in range(len(table.rows) - 1):
        for cell in table.rows[r].cells:
            for para in cell.paragraphs:
                para.paragraph_format.keep_with_next = True


def _build_detail_table(doc: Document, records: list[DisturbanceRecord]) -> None:
    """生成横向页面的逐组明细表。"""
    headers = ["系统名称", "试验日期", "页", "组别", "扰动方向", *(l for _, l in FIELD_LABELS)]
    table = doc.add_table(rows=1 + len(records), cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    widths = [3.0, 1.9, 0.7, 0.8, 1.3] + [2.2, 2.0, 1.8, 1.5, 2.2, 4.0, 1.5, 1.8, 1.3]
    for c, w in enumerate(widths):
        table.columns[c].width = Cm(w)
        for row in table.rows:
            row.cells[c].width = Cm(w)

    header = table.rows[0]
    for c, text in enumerate(headers):
        _set_cell_text(header.cells[c], text, size=8, bold=True, center=True)
        _shade_cell(header.cells[c], _HEADER_BG)
    _repeat_header(header)

    for r, rec in enumerate(records, start=1):
        values = [
            rec.system, rec.test_date, str(rec.page), str(rec.group_no), rec.direction,
            *(getattr(rec, attr) for attr, _ in FIELD_LABELS),
        ]
        for c, val in enumerate(values):
            _set_cell_text(table.rows[r].cells[c], val, size=8, center=(c >= 2))


def _build_judgement_table(doc: Document, judgements: list) -> None:
    """生成作业指导书判定表（横向页面）。"""
    headers = [
        "系统名称", "组", "适用规则", "型式", "判定",
        "扰动量核查", "稳态偏差核查", "衰减率核查", "稳定时间核查", "说明",
    ]
    table = doc.add_table(rows=1 + len(judgements), cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    widths = [2.6, 0.7, 3.2, 1.0, 1.4, 3.0, 3.2, 3.0, 3.0, 4.5]
    for c, w in enumerate(widths):
        table.columns[c].width = Cm(w)
        for row in table.rows:
            row.cells[c].width = Cm(w)

    header = table.rows[0]
    for c, text in enumerate(headers):
        _set_cell_text(header.cells[c], text, size=8, bold=True, center=True)
        _shade_cell(header.cells[c], _HEADER_BG)
    _repeat_header(header)

    for r, j in enumerate(judgements, start=1):
        d = j.to_dict()
        values = [
            d["系统名称"], str(d["组别"]), d["适用规则"], d["型式"], d["判定"],
            d["扰动量核查"], d["稳态偏差核查"], d["衰减率核查"], d["稳定时间核查"], d["说明"],
        ]
        for c, val in enumerate(values):
            _set_cell_text(table.rows[r].cells[c], val, size=7.5, center=(c in (1, 3, 4)))


def build_docx(
    records: list[DisturbanceRecord],
    path: str | Path,
    meta: DocumentMeta | None = None,
    title: str = "模拟量定值扰动试验数据提取汇总",
    judgements: list | None = None,
    guide_source: str = "",
) -> Path:
    """生成 Word 汇总报告。

    Args:
        records: 已解析并校正的扰动记录。
        path: 输出 .docx 路径。
        meta: 页眉元信息。
        title: 文档标题。

    Returns:
        生成的 .docx 路径。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    _configure_document(doc)

    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_font(t.add_run(title), 16, bold=True, color=RGBColor(0x1F, 0x38, 0x64))

    groups = group_by_system(records)
    info_lines = [
        f"来源文件：{meta.source if meta and meta.source else '—'}",
        f"测试日期：{meta.test_date if meta and meta.test_date else '—'}",
        f"共 {len(groups)} 个系统、{len(records)} 组有效扰动数据",
    ]
    info = doc.add_paragraph()
    info.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_font(info.add_run("　|　".join(info_lines)), 9, color=RGBColor(0x55, 0x55, 0x55))

    _add_heading(doc, "一、按系统汇总（两组扰动对照）", 1)
    for system, items in groups.items():
        _add_heading(doc, system, 2)
        _build_system_table(doc, items)
        doc.add_paragraph()

    # 明细表列数较多，单独使用横向节
    landscape = doc.add_section(WD_SECTION.NEW_PAGE)
    landscape.orientation = WD_ORIENT.LANDSCAPE
    landscape.page_width, landscape.page_height = Cm(29.7), Cm(21.0)
    landscape.top_margin = Cm(1.5)
    landscape.bottom_margin = Cm(1.5)
    landscape.left_margin = Cm(1.4)
    landscape.right_margin = Cm(1.4)
    _add_heading(doc, "二、扰动明细表", 1)
    _build_detail_table(doc, records)

    _add_heading(doc, "三、数据核验说明", 1)
    notes: list[str] = []
    for rec in records:
        for w in rec.warnings:
            notes.append(f"{rec.system}（第{rec.group_no}组，{rec.direction}）：{w}")
    under_two = [name for name, items in groups.items() if len(items) < 2]
    if under_two:
        notes.append(
            "以下系统在原件中仅填写了 1 组扰动，其余为空白模板："
            + "、".join(under_two)
        )
    notes.append(
        "表中“—”表示原件以横杠标注“无/不适用”；空白单元格表示原件未填写。"
    )
    notes.append(
        "数据由扫描全能王 OCR 结构化 Markdown 提取，并与 PDF 原件逐页图像核验；"
        "手写内容以原件为准，标注项建议人工复核。"
    )
    for note in notes:
        para = doc.add_paragraph(style="List Bullet")
        _set_font(para.add_run(note), 9.5)

    if judgements:
        _add_heading(doc, "四、按作业指导书判定", 1, page_break_before=True)
        src = doc.add_paragraph()
        _set_font(src.add_run(f"判定依据：{guide_source}（规则可在 guide_rules.json 中调整）"), 9, color=RGBColor(0x55, 0x55, 0x55))
        policy = doc.add_paragraph()
        _set_font(
            policy.add_run("判定口径：加热器水位默认按卧式（扰动 ±30mm、稳态 ±10mm）判定，仅显式选择立式时按立式；衰减率原件未填按 ψ=1（非周期衰减）计，视为符合。"),
            9, color=RGBColor(0x55, 0x55, 0x55),
        )
        _build_judgement_table(doc, judgements)

    doc.save(p)
    return p
