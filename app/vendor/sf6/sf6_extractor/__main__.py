"""命令行入口：python -m sf6_extractor <markdown文件> [选项]。"""

from __future__ import annotations

import argparse
from pathlib import Path

from .exporter import export_csv, export_json
from .parser import parse_file


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    ap = argparse.ArgumentParser(
        prog="sf6_extractor",
        description="从 OCR 结构化 Markdown 中提取 SF6 校准记录的 14 个字段",
    )
    ap.add_argument("input", type=Path, help="输入：OCR 输出的 .md 文件")
    ap.add_argument("-o", "--outdir", type=Path, default=Path("output"), help="输出目录")
    ap.add_argument("--csv", dest="csv_name", default="sf6_records.csv", help="CSV 文件名")
    ap.add_argument("--json", dest="json_name", default="sf6_records.json", help="JSON 文件名")
    return ap


def main(argv: list[str] | None = None) -> int:
    """程序主函数。

    Args:
        argv: 参数列表（默认取 sys.argv）。

    Returns:
        退出码，0 表示成功。
    """
    args = build_parser().parse_args(argv)
    records = parse_file(args.input)
    csv_path = export_csv(records, args.outdir / args.csv_name)
    json_path = export_json(records, args.outdir / args.json_name)

    print(f"解析完成：{len(records)} 页记录")
    for rec in records:
        print(
            f"  第{rec.page}页 | {rec.location} | {rec.serial_no} | "
            f"报警 {rec.alarm_action}/{rec.alarm_up_on}/{rec.alarm_off_on}"
        )
    print(f"CSV : {csv_path}")
    print(f"JSON: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
