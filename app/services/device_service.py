"""设备库同步服务。

数据来源：金山文档「热控室仪器台账台账2018-2026」在线表格。
同步流程：kdocs-cli 读取工作表清单 → 自动识别年份最大的工作表（最新一年）
→ 读取该表区域 → 解析为设备记录 → 全量替换本地 SQLite 快照。

当 CLI 不可用 / Token 失效时，回退到本地缓存 devices_2026.json，保证页面始终可展示。
"""
from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import resolve_kdocs_cli, settings
from app.models.device import Device

# 列索引 -> Device 字段名（与台账表头一一对应）
COLUMN_MAP: list[tuple[int, str]] = [
    (0, "seq"), (1, "year"), (2, "destination"), (3, "category"),
    (4, "name"), (5, "owner"), (6, "serial_no"), (7, "model"),
    (8, "asset_no"), (9, "accuracy"), (10, "commission_date"),
    (11, "purchase_price"), (12, "manufacturer"), (13, "dept"),
    (14, "purchase_time"), (15, "amount"), (16, "source"),
    (17, "status"), (19, "cert_no"), (20, "verify_date"),
    (21, "verify_cycle"), (22, "next_verify_date"), (23, "batch"),
    (24, "verify_fee"), (25, "remark"), (26, "location"),
    (29, "old_name"),
]


def _cli() -> list[str]:
    """返回 kdocs-cli 调用前缀（配置优先，其次随包 Linux 客户端 / PATH）。"""
    return [resolve_kdocs_cli()]


def _run_cli(args: list[str]) -> dict:
    """执行一次 kdocs-cli 调用，返回解析出的 JSON（忽略尾部提示行）。

    首次请求可能为 pending，需要携带 task_id 再取一次。
    """
    cmd = _cli() + args
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"kdocs-cli 执行失败: {(proc.stderr or proc.stdout)[:300]}")
    out = (proc.stdout or "").lstrip()
    if not out:
        raise RuntimeError("kdocs-cli 无输出")
    dec = json.JSONDecoder()
    data, _ = dec.raw_decode(out)
    # 表格读取可能是异步任务：pending 时用 task_id 再取一次
    for _ in range(5):
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            raise RuntimeError(f"金山文档接口错误: {data.get('code')} {data.get('message', '')}")
        detail = data.get("detail", {}) if isinstance(data, dict) else {}
        if detail.get("status") == "pending" and detail.get("task_id"):
            task_id = detail["task_id"]
            # 复用原参数，附加 task_id
            data, _ = dec.raw_decode(
                subprocess.run(cmd + ["--task-id", str(task_id)], capture_output=True,
                               text=True, encoding="utf-8", errors="replace").stdout.lstrip()
            )
            continue
        break
    return data


def _latest_year_sheet(sheets_info: dict) -> tuple[str, int, int, int]:
    """从工作表清单中挑出年份最大的数字命名工作表。

    返回 (sheet_name, sheet_id, row_to, col_to)。
    """
    sheets = sheets_info.get("detail", {}).get("sheetsInfo", [])
    year_sheets = []
    for s in sheets:
        name = str(s.get("sheetName", "")).strip()
        if re.fullmatch(r"20\d{2}", name):
            year_sheets.append((int(name), name, s))
    if not year_sheets:
        raise RuntimeError("台账中未找到年份命名的工作表")
    _, name, s = max(year_sheets, key=lambda x: x[0])
    return name, int(s["sheetId"]), int(s.get("rowTo", 98)), int(s.get("colTo", 29))


def _grid_from_rangedata(range_data: list[dict]) -> list[list[str]]:
    """把稀疏单元格列表还原为二维文本网格。"""
    if not range_data:
        return []
    max_r = max(c["rowFrom"] for c in range_data)
    max_c = max(c["colFrom"] for c in range_data)
    grid = [["" for _ in range(max_c + 1)] for _ in range(max_r + 1)]
    for c in range_data:
        v = c.get("cellText", "")
        if v:
            grid[c["rowFrom"]][c["colFrom"]] = str(v).strip()
    return grid


def _records_from_grid(grid: list[list[str]], year: str) -> list[dict]:
    """把网格数据行转换为设备记录字典列表。"""
    records: list[dict] = []
    for r, row in enumerate(grid[1:], start=1):  # 第 0 行是表头
        seq_raw = row[0] if len(row) > 0 else ""
        name = row[4] if len(row) > 4 else ""
        if not seq_raw and not name:
            continue
        try:
            seq = int(float(seq_raw))
        except (ValueError, TypeError):
            seq = r  # 无有效序号时用行号兜底
        rec: dict = {"seq": seq}
        for col, field in COLUMN_MAP:
            if field == "seq":
                continue
            rec[field] = row[col] if col < len(row) else ""
        if not rec.get("year"):
            rec["year"] = year
        rec["synced_at"] = datetime.now()
        records.append(rec)
    return records


def parse_seed_file(path: Path | None = None) -> list[dict]:
    """从本地缓存 JSON 解析设备记录（离线回退用）。"""
    path = path or settings.device_seed_file
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    records = []
    for i, r in enumerate(raw, start=1):
        try:
            seq = int(float(r.get("seq") or i))
        except (ValueError, TypeError):
            seq = i
        rec = {"seq": seq}
        for _, field in COLUMN_MAP:
            rec[field] = r.get(field, "")
        if not rec.get("year"):
            rec["year"] = "2026"
        rec["synced_at"] = datetime.now()
        records.append(rec)
    return records


def sync_from_kdocs(db: Session) -> dict:
    """从金山文档拉取最新年度台账并全量替换本地快照。

    成功返回统计信息；失败抛出 RuntimeError（由路由层决定回退策略）。
    """
    sheets = _run_cli(["sheet", "get_sheets_info", "--file-id", settings.device_doc_file_id])
    year_name, sheet_id, row_to, col_to = _latest_year_sheet(sheets)
    rangedata = _run_cli([
        "sheet", "get_range_data",
        "--file-id", settings.device_doc_file_id,
        "--args", json.dumps({
            "file_id": settings.device_doc_file_id,
            "worksheet_id": sheet_id,
            "range": {"rowFrom": 0, "rowTo": row_to, "colFrom": 0, "colTo": col_to},
        }, ensure_ascii=False),
    ])
    grid = _grid_from_rangedata(rangedata.get("detail", {}).get("rangeData", []))
    records = _records_from_grid(grid, year_name)
    if not records:
        raise RuntimeError("解析到的设备记录为空")

    # 全量替换：先删后插，保证与在线台账一致
    db.execute(delete(Device))
    db.bulk_save_objects([Device(**r) for r in records])
    db.commit()

    # 同步刷新本地缓存，供后续离线回退使用
    try:
        cache = [{k: v for k, v in r.items() if k != "synced_at"} for r in records]
        settings.device_seed_file.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    return {
        "year": year_name,
        "sheet_name": year_name,
        "total": len(records),
        "synced_at": datetime.now().isoformat(timespec="seconds"),
        "source": "kdocs",
    }


def seed_from_cache(db: Session) -> dict:
    """用本地缓存初始化设备库（仅当库为空时调用）。"""
    if db.query(Device).count() > 0:
        return {"skipped": True, "total": db.query(Device).count()}
    records = parse_seed_file()
    if not records:
        return {"skipped": True, "total": 0}
    db.bulk_save_objects([Device(**r) for r in records])
    db.commit()
    years = {r.get("year", "") for r in records}
    return {
        "skipped": False,
        "total": len(records),
        "year": max(years) if years else "",
        "source": "cache",
        "synced_at": datetime.now().isoformat(timespec="seconds"),
    }


def _parse_date(value: str) -> date | None:
    """解析台账中的日期文本（支持 / - . 分隔），失败返回 None。"""
    value = (value or "").strip()
    if not value:
        return None
    for sep in ("/", "-", "."):
        parts = value.split(sep)
        if len(parts) == 3:
            try:
                return date(int(parts[0]), int(parts[1]), int(parts[2]))
            except ValueError:
                pass
    return None


def is_due_soon(device: Device, today: date | None = None) -> bool:
    """判定是否为「1 个月内待送检」设备。

    口径（用户确认）：状态=在用，且下次检定日期 ≤ 今天+1个月（含已逾期）。
    下次检定日期为空的设备不计入——无可判定基准。
    """
    if device.status != "在用":
        return False
    next_date = _parse_date(device.next_verify_date)
    if next_date is None:
        return False
    today = today or date.today()
    return next_date <= today + timedelta(days=30)


def get_stats(db: Session) -> dict:
    """设备库统计概览。"""
    devices = db.query(Device).all()
    status_counter = Counter(d.status or "未标注" for d in devices)
    category_counter = Counter(d.category or "未分类" for d in devices)
    location_counter = Counter(d.location or "未标注" for d in devices)
    years = sorted({d.year for d in devices if d.year})
    synced = max((d.synced_at for d in devices if d.synced_at), default=None)
    due_soon = sum(1 for d in devices if is_due_soon(d))
    return {
        "total": len(devices),
        "in_use": status_counter.get("在用", 0),
        "disabled": status_counter.get("停用", 0),
        "transferred": status_counter.get("移交", 0),
        "due_soon": due_soon,
        "due_soon_note": "状态=在用 且 下次检定日期≤1个月内（含已逾期）",
        "status": dict(status_counter.most_common()),
        "categories": [{"name": k, "count": v} for k, v in category_counter.most_common()],
        "locations": [{"name": k, "count": v} for k, v in location_counter.most_common()],
        "years": years,
        "latest_year": years[-1] if years else "",
        "synced_at": synced.isoformat(timespec="seconds") if synced else "",
        "source_url": settings.device_doc_url,
    }


def query_devices(db: Session, search: str = "", status: str = "", category: str = "",
                  due_soon_only: bool = False, limit: int = 500) -> list[dict]:
    """按关键字/状态/类别/待送检筛选设备，返回字典列表（待送检优先排前）。"""
    q = db.query(Device)
    if search:
        kw = f"%{search}%"
        q = q.filter(
            Device.name.like(kw) | Device.serial_no.like(kw) | Device.model.like(kw)
            | Device.manufacturer.like(kw) | Device.location.like(kw) | Device.category.like(kw)
            | Device.asset_no.like(kw)
        )
    if status:
        q = q.filter(Device.status == status)
    if category:
        q = q.filter(Device.category == category)
    rows = q.order_by(Device.seq).all()
    cols = [c.name for c in Device.__table__.columns]
    items = []
    for row in rows:
        item = {c: getattr(row, c) for c in cols}
        item["due_soon"] = is_due_soon(row)
        # 是否逾期，用于前端区分「已过期」与「1个月内到期」
        nd = _parse_date(row.next_verify_date)
        item["overdue"] = bool(nd and nd < date.today())
        items.append(item)
    # 待送检设备优先排前，组内保持台账 seq 顺序
    items.sort(key=lambda x: (not x["due_soon"], x["seq"]))
    if due_soon_only:
        items = [x for x in items if x["due_soon"]]
    return items[:limit]
