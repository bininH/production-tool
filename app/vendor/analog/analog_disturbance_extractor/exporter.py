"""结构化导出：CSV / JSON / XLSX。"""

from __future__ import annotations

import csv
import json
import pprint
from collections import OrderedDict
from pathlib import Path

from .models import DisturbanceRecord, FIELD_LABELS, DocumentMeta

_DETAIL_HEADERS = (
    "系统名称", "试验日期", "页", "组别", "扰动方向",
    *(label for _, label in FIELD_LABELS), "核验提示",
)


def group_by_system(records: list[DisturbanceRecord]) -> OrderedDict[str, list[DisturbanceRecord]]:
    """按系统名称分组，保持原件出现顺序。"""
    groups: OrderedDict[str, list[DisturbanceRecord]] = OrderedDict()
    for rec in records:
        groups.setdefault(rec.system, []).append(rec)
    return groups


def build_summary_rows(records: list[DisturbanceRecord]) -> tuple[list[str], list[dict[str, str]]]:
    """构建"一个系统一行、两组扰动并排"的汇总表。

    Returns:
        ``(headers, rows)``，每个系统按扰动组数动态扩展列。
    """
    groups = group_by_system(records)
    max_groups = max((len(v) for v in groups.values()), default=0)
    headers = ["系统名称", "试验日期"]
    for g in range(1, max_groups + 1):
        headers.extend(f"第{g}组·{label}" for _, label in FIELD_LABELS)

    rows: list[dict[str, str]] = []
    for system, items in groups.items():
        row: dict[str, str] = {
            "系统名称": system,
            "试验日期": next((r.test_date for r in items if r.test_date), ""),
        }
        for g, rec in enumerate(items, start=1):
            for _, label in FIELD_LABELS:
                row[f"第{g}组·{label}"] = getattr(rec, _)
        rows.append(row)
    return headers, rows


def export_csv(records: list[DisturbanceRecord], path: str | Path) -> Path:
    """导出扰动明细 CSV（UTF-8-SIG，便于 Excel 直接打开）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_DETAIL_HEADERS, extrasaction="ignore")
        writer.writeheader()
        for rec in records:
            writer.writerow(rec.to_dict())
    return p


def export_json(
    records: list[DisturbanceRecord],
    path: str | Path,
    meta: DocumentMeta | None = None,
) -> Path:
    """导出 JSON（含元信息与逐组明细）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": {
            "source": meta.source if meta else "",
            "project_name": meta.project_name if meta else "",
            "test_date": meta.test_date if meta else "",
            "standard": meta.standard if meta else "",
        },
        "records": [rec.to_dict() for rec in records],
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def export_system_quality_json(qualities: list, path: str | Path, guide=None) -> Path:
    """导出系统级调节品质判定 JSON（稳定时间/衰减率与标准对比）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "guide_source": guide.source if guide else "",
        "systems": [q.to_dict() for q in qualities],
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def export_judgement_csv(judgements: list, path: str | Path) -> Path:
    """导出判定结果 CSV（UTF-8-SIG）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = [j.to_dict() for j in judgements]
    if not rows:
        return export_csv([], p)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return p


def export_judgement_json(judgements: list, path: str | Path, guide=None) -> Path:
    """导出判定结果 JSON（含规则来源）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "guide_source": guide.source if guide else "",
        "guide_edition": guide.edition if guide else "",
        "judgements": [j.to_dict() for j in judgements],
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def export_py(
    records: list[DisturbanceRecord],
    path: str | Path,
    meta: DocumentMeta | None = None,
    judgements: list | None = None,
) -> Path:
    """导出可直接 import 的 Python 数据文件（META / RECORDS / JUDGEMENTS）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    meta_dict = {
        "source": meta.source if meta else "",
        "project_name": meta.project_name if meta else "",
        "test_date": meta.test_date if meta else "",
        "standard": meta.standard if meta else "",
    }
    lines = [
        "# -*- coding: utf-8 -*-",
        '"""模拟量定值扰动试验提取结果（自动生成，可直接 import）。"""',
        "",
        f"META = {pprint.pformat(meta_dict, width=100, sort_dicts=False)}",
        "",
        f"RECORDS = {pprint.pformat([r.to_dict() for r in records], width=120, sort_dicts=False)}",
        "",
    ]
    if judgements:
        lines.append(
            f"JUDGEMENTS = {pprint.pformat([j.to_dict() for j in judgements], width=120, sort_dicts=False)}"
        )
        lines.append("")
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def export_xlsx(
    records: list[DisturbanceRecord],
    path: str | Path,
    judgements: list | None = None,
) -> Path:
    """导出 Excel：工作表"按系统汇总" + "扰动明细"（可选"指导书判定"）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="D9E2F3")
    header_font = Font(bold=True, size=10)

    def _write_sheet(ws, headers: list[str], rows: list[dict[str, str]]) -> None:
        ws.append(headers)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=c)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for row in rows:
            ws.append([row.get(h, "") for h in headers])
        for c, h in enumerate(headers, start=1):
            width = max(11, min(26, len(h) * 2 + 3))
            ws.column_dimensions[get_column_letter(c)].width = width
        ws.freeze_panes = "C2"
        ws.row_dimensions[1].height = 30

    sum_headers, sum_rows = build_summary_rows(records)
    ws1 = wb.active
    ws1.title = "按系统汇总"
    _write_sheet(ws1, sum_headers, sum_rows)

    ws2 = wb.create_sheet("扰动明细")
    _write_sheet(
        ws2,
        list(_DETAIL_HEADERS),
        [{k: str(v) for k, v in rec.to_dict().items()} for rec in records],
    )
    if judgements:
        rows = [j.to_dict() for j in judgements]
        ws3 = wb.create_sheet("指导书判定")
        _write_sheet(ws3, list(rows[0].keys()), [{k: str(v) for k, v in r.items()} for r in rows])
    wb.save(p)
    return p
