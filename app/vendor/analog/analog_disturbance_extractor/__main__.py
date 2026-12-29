"""命令行入口：python -m analog_disturbance_extractor <结构化.md> -o <输出目录>。"""

from __future__ import annotations

import argparse
from pathlib import Path

from .docx_report import build_docx
from .exporter import (
    export_csv,
    export_judgement_csv,
    export_judgement_json,
    export_json,
    export_py,
    export_xlsx,
)
from .guide_rules import load_rules
from .judge import judge_all
from .parser import parse_file
from .system_confirm import (
    SystemRow,
    apply_system_name_overrides,
    confirm_system_names,
    lookup_confirmed_systems,
)


def main() -> None:
    """解析 Markdown、按作业指导书判定（可选）并导出 CSV / JSON / XLSX / DOCX。"""
    parser = argparse.ArgumentParser(description="提取模拟量定值扰动试验数据")
    parser.add_argument("markdown", type=Path, help="扫描全能王 OCR 输出的结构化 Markdown")
    parser.add_argument("-o", "--output-dir", type=Path, default=Path("output"), help="输出目录")
    parser.add_argument("--csv", default="扰动明细.csv", help="CSV 文件名")
    parser.add_argument("--json", default="扰动明细.json", help="JSON 文件名")
    parser.add_argument("--xlsx", default="模拟量扰动数据.xlsx", help="Excel 文件名")
    parser.add_argument("--docx", default="模拟量扰动数据汇总.docx", help="Word 文件名")
    parser.add_argument("--py", default="扰动结果.py", help="Python 数据文件名")
    parser.add_argument("--no-docx", action="store_true", help="不生成 Word 文档")
    parser.add_argument("--judge", action="store_true", help="按作业指导书规则判定合规性")
    parser.add_argument("--guide-rules", type=Path, default=None, help="自定义指导书规则 JSON")
    parser.add_argument(
        "--heater-type", choices=["立式", "卧式"], default="卧式",
        help="加热器型式（默认卧式；立式时显式指定 --heater-type 立式）",
    )
    parser.add_argument(
        "--skip-system-confirm", action="store_true",
        help="跳过系统名称人工确认窗口（默认弹出确认）",
    )
    args = parser.parse_args()

    records, meta = parse_file(args.markdown)
    if not args.skip_system_confirm:
        rows = [
            SystemRow(page=r.page, group_no=r.group_no, original=r.system,
                      start_time=r.start_time, disturbance=r.disturbance)
            for r in records
        ]
        names = confirm_system_names(rows)
        if names is None:
            print("已取消系统名称确认，沿用 OCR 识别值。", flush=True)
        else:
            changes = apply_system_name_overrides(records, names)
            if changes:
                print(f"系统名称人工确认：{len(changes)} 处修改，已按确认名称重新归组。", flush=True)
            else:
                print("系统名称人工确认：全部采用识别值。", flush=True)
            for item in lookup_confirmed_systems(records):
                print(f"  系统检索：{item['系统名称']} -> {item['命中规则']}（{item['品质标准']}）", flush=True)
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    stem = args.markdown.stem

    guide = load_rules(args.guide_rules) if args.judge else None
    judgements = judge_all(records, guide, heater_type=args.heater_type) if guide else None

    confirmed_systems = list(dict.fromkeys(r.system for r in records))
    (out / "系统名称确认.py").write_text(
        "# -*- coding: utf-8 -*-\n"
        '"""系统名称人工确认结果（相同名称已归为一组）。"""\n\n'
        f"CONFIRMED_SYSTEMS = {confirmed_systems!r}\n"
        f"RECORD_SYSTEM_NAMES = {[(r.page, r.group_no, r.system) for r in records]!r}\n"
        f"SYSTEM_LOOKUPS = {lookup_confirmed_systems(records)!r}\n",
        encoding="utf-8",
    )
    export_csv(records, out / args.csv)
    export_json(records, out / args.json, meta)
    export_py(records, out / args.py, meta, judgements)
    export_xlsx(records, out / args.xlsx, judgements)
    if judgements:
        export_judgement_csv(judgements, out / "指导书判定.csv")
        export_judgement_json(judgements, out / "指导书判定.json", guide)
    if not args.no_docx:
        build_docx(
            records, out / args.docx, meta,
            title=f"{stem} 定值扰动试验数据提取汇总",
            judgements=judgements,
            guide_source=guide.source if guide else "",
        )

    print(f"系统数: {len(set(r.system for r in records))}，有效扰动组数: {len(records)}")
    for idx, rec in enumerate(records):
        j = judgements[idx] if judgements else None
        verdict = f" [{j.verdict}{'·' + j.variant if j.variant else ''}]" if j else ""
        print(
            f"  [{rec.page}] {rec.system} 第{rec.group_no}组 {rec.direction}{verdict}: "
            f"{rec.start_time} {rec.start_setpoint} -> {rec.after_setpoint} "
            f"({rec.disturbance})"
        )
        for w in rec.warnings:
            print(f"    ! {w}")
        if j:
            for reason in j.reasons:
                print(f"    * 判定提示: {reason}")
    print(f"输出目录: {out.resolve()}")


if __name__ == "__main__":
    main()
