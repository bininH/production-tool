"""把生成的 SF6 报告登记到金山文档《热工仪表校验报告编号记录（2026）》。

独立于报告生成逻辑：只要拿到委托单位、编号、日期、人员，就能往云表追加一行。
底层调用 kdocs-cli（本机已安装并登录），不引入第三方依赖。

写入规则（用户 2026-12-20 确认）：
    单位       <- 委托单位
    项目       <- 固定 "SF6密度继电器校验"
    编号范围   <- 本次报告证书编号首到尾，如 RY-2026-Z279—RY-2026-Z280
    报告时间   <- 校准日期，点分隔格式 YYYY.MM.DD
    报告情况   <- 固定 "已出"
    报告人     <- 校准人员、审核人员（顿号连接）
    位置       <- 第一个空白数据行（单位列为空的首行）；序号列已预填，不动
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

# 目标云表格：改为从 cloud_config 动态读取（更换后设为默认）。
# 以下默认值仅作兼容占位；实际每次调用都以 load_config() 为准。
from cloud_config import load_config as _load_config  # noqa: E402

DOC_URL = "https://www.kdocs.cn/l/cqE3WQOoAvEG"
FILE_ID = "Hnr4mxoFfxMxHRGH4aMn1xvWjzrDR254A"
WORKSHEET_ID = 1
FIRST_DATA_ROW = 2   # 行2 = 序号1（0-based）
LAST_DATA_ROW = 38   # 行38 = 序号36（0-based，get_sheets_info 的 rowTo）

PROJECT_TEXT = "SF6密度继电器校验"
STATUS_TEXT = "已出"


def _target() -> dict:
    """返回当前目标文档配置（每次调用都读盘，确保更换后立即生效）。"""
    return _load_config()


# 平台注入的 CLI 路径解析器（云端 Linux 使用随包二进制）
_cli_override = None


def _cli() -> str:
    """定位 kdocs-cli：平台注入 -> 便携 resources -> LOCALAPPDATA -> PATH。"""
    if _cli_override is not None:
        return _cli_override()
    try:
        from portable import cli as _res_cli
        return str(_res_cli("kdocs-cli.exe", "kdocs-cli.exe", "kdocs-cli"))
    except ImportError:
        pass
    base = os.environ.get("LOCALAPPDATA", "")
    if base:
        p = Path(base) / "kdocs-cli" / "kdocs-cli.exe"
        if p.is_file():
            return str(p)
    return "kdocs-cli"


def _call(service: str, action: str, params: dict) -> dict:
    """调用 kdocs-cli，返回解析后的 JSON。"""
    cmd = [_cli(), service, action, json.dumps(params, ensure_ascii=True)]
    done = subprocess.run(
        cmd, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    if done.returncode != 0:
        raise RuntimeError(f"金山文档调用失败：{(done.stderr or done.stdout).strip()}")
    out = (done.stdout or "").strip()
    # 成功时 stdout 为单行 JSON（可能带升级提示等非 JSON 尾行），取首个 JSON 对象
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        # 写入类工具（如 range-data-batch-update）成功时返回空对象 {}
        if not data:
            return data
        if data.get("result") == "ok" or data.get("code") == 0:
            return data
        raise RuntimeError(f"金山文档返回错误：{data}")
    raise RuntimeError(f"金山文档返回无法解析：{out[:200]}")


def dot_date(iso: str) -> str:
    """ISO 日期 YYYY-MM-DD -> 表格格式 YYYY.MM.DD。"""
    y, m, d = iso.strip().replace("/", "-").split("-")[:3]
    return f"{y}.{int(m):02d}.{int(d):02d}"


def find_first_empty_row() -> int:
    """返回第一个空白数据行索引：单位列(col1)为空、且序号列已有序号的行。"""
    cfg = _target()
    params = {
        "file_id": cfg["file_id"],
        "worksheet_id": cfg["worksheet_id"],
        "range": {
            "rowFrom": cfg["first_data_row"], "rowTo": cfg["last_data_row"],
            "colFrom": 0, "colTo": 6,
        },
    }
    data = _call("sheet", "get-range-data", params)
    filled_units: set[int] = set()
    serial_rows: set[int] = set()
    for cell in data.get("detail", {}).get("rangeData", []):
        row = cell["rowFrom"]
        text = str(cell.get("cellText", "")).strip()
        if not text:
            continue
        if cell["colFrom"] == 0:
            # 序号列必须是纯数字才算数据行，排除标题行（如"热工仪表校验"）
            # 和表头行（如"序号"），否则合并标题行会被误判为空白数据行。
            if text.isdigit():
                serial_rows.add(row)
        elif cell["colFrom"] == 1:
            filled_units.add(row)  # 单位列有值（已登记）
    for row in range(cfg["first_data_row"], cfg["last_data_row"] + 1):
        if row in serial_rows and row not in filled_units:
            return row
    raise RuntimeError("云表格已无空白数据行，请人工确认")


def append_report(
    *,
    unit: str,
    number_range: str,
    cal_iso: str,
    calibrator: str = "",
    reviewer: str = "",
    approver: str = "",
) -> int:
    """往云表追加一行登记，返回写入的行索引（0-based）。

    Args:
        unit: 委托单位（填入「单位」列）。
        number_range: 编号范围，如 RY-2026-Z279—RY-2026-Z280。
        cal_iso: 校准日期 ISO YYYY-MM-DD（填入「报告时间」，点分隔）。
        calibrator/reviewer/approver: 选择的人员；报告人取校准+审核。
    """
    row = find_first_empty_row()
    reporter = "、".join(p for p in (calibrator, reviewer) if p)
    values = [
        unit.strip(), PROJECT_TEXT, number_range.strip(),
        dot_date(cal_iso), STATUS_TEXT, reporter,
    ]
    range_data = []
    for offset, value in enumerate(values):
        col = 1 + offset  # 单位=col1 ... 报告人=col6
        range_data.append({
            "op_type": "cell_operation_type_formula",
            "row_from": row, "row_to": row,
            "col_from": col, "col_to": col,
            "formula": value,
        })
    cfg = _target()
    _call("sheet", "range-data-batch-update", {
        "file_id": cfg["file_id"],
        "worksheet_id": cfg["worksheet_id"],
        "range_data": range_data,
    })
    return row


def verify_row(row: int) -> dict[str, str]:
    """回读指定行 B-G 列，用于写入后核验。"""
    cfg = _target()
    data = _call("sheet", "get-range-data", {
        "file_id": cfg["file_id"],
        "worksheet_id": cfg["worksheet_id"],
        "range": {
            "rowFrom": row, "rowTo": row,
            "colFrom": 0, "colTo": 6,
        },
    })
    cols = {0: "序号", 1: "单位", 2: "项目", 3: "编号范围",
            4: "报告时间", 5: "报告情况", 6: "报告人"}
    result: dict[str, str] = {}
    for cell in data.get("detail", {}).get("rangeData", []):
        name = cols.get(cell["colFrom"])
        if name:
            result[name] = str(cell.get("cellText", ""))
    return result
