"""导出模块：CSV / JSON / Excel。

统一以 14 个目标字段为核心输出，附带 source/page 元信息。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .models import FIELD_LABELS, SF6Record, TARGET_FIELDS

# CSV / Excel 表头：元信息 + 14 个中文字段名
_HEADERS: list[str] = ["来源文件", "页码"] + [FIELD_LABELS[f] for f in TARGET_FIELDS]


def _rows(records: list[SF6Record]) -> list[list[str]]:
    """把记录转成导出用的行列表。"""
    return [[r.source, str(r.page)] + r.to_row() for r in records]


def export_csv(records: list[SF6Record], path: str | Path) -> Path:
    """导出为 CSV（UTF-8 BOM，Excel 可直接打开中文不乱码）。

    Args:
        records: 记录列表。
        path: 输出路径。

    Returns:
        实际写入的路径。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(_HEADERS)
        writer.writerows(_rows(records))
    return p


def export_json(records: list[SF6Record], path: str | Path) -> Path:
    """导出为 JSON（ensure_ascii=False，保留特殊字符原样）。

    Args:
        records: 记录列表。
        path: 输出路径。

    Returns:
        实际写入的路径。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        json.dump([r.to_dict() for r in records], fh, ensure_ascii=False, indent=2)
    return p


def export_excel(records: list[SF6Record], path: str | Path) -> Path:
    """导出为 .xlsx（需要 openpyxl，未安装时抛 ImportError）。

    Args:
        records: 记录列表。
        path: 输出路径。

    Returns:
        实际写入的路径。

    Raises:
        ImportError: 未安装 openpyxl。
    """
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - 依赖提示
        raise ImportError("导出 Excel 需要 openpyxl，请先安装：pip install openpyxl") from exc

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "SF6记录"
    ws.append(_HEADERS)
    for row in _rows(records):
        ws.append(row)
    # 简单列宽，提升可读性
    for idx, header in enumerate(_HEADERS, start=1):
        max_len = max(
            [len(header)] + [len(row[idx - 1]) for row in _rows(records)] or [len(header)]
        )
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = min(max_len + 4, 28)
    wb.save(p)
    return p
