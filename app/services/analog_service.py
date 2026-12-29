"""模拟量扰动试验模块服务层。

移植自桌面包「模拟量扰动试验工具包.zip」（OCR 提取 + 指导书判定 + 模板填报告 + 趋势图附录），
核心算法 vendored 在 ``app/vendor/analog/``：

- ``analog_disturbance_extractor/``：结构化 Markdown 解析与校正、指导书规则判定、
  系统名称检索、Excel/JSON/DOCX 导出（原 ``模拟量扰动数据提取.py`` 的包形态）；
- ``report_filler.py``：按模板净版填写报告正文/表格/结论并插入趋势图附录
  （原 ``填充模拟量扰动试验报告.py``，仅增加 ``manual_figures`` 参数供 Web 端补选附图）。

桌面包有 3 个 Win32 弹窗（选 PDF、系统名称确认、缺图补选），Web 平台分别改为：
1. 上传文件（页面内）；
2. 系统名称确认表 + 实时规则检索（页面内）；
3. 趋势图匹配预览 + 缺图下拉补选（页面内）。

耗时步骤（PDF OCR、报告生成）走后台线程任务，接口返回 ``job_id`` 供前端轮询日志与状态。
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import resolve_camscanner_cli, settings

_VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor" / "analog"
if str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

from analog_disturbance_extractor import (  # noqa: E402
    apply_system_name_overrides,
    export_csv,
    export_json,
    export_system_quality_json,
    export_xlsx,
    judge_all,
    judge_system_quality,
    load_rules,
    lookup_confirmed_systems,
    lookup_system,
    parse_file,
)
from analog_disturbance_extractor import exporter as _exporter  # noqa: E402
from analog_disturbance_extractor.docx_report import build_docx  # noqa: E402
from analog_disturbance_extractor.models import DocumentMeta, DisturbanceRecord  # noqa: E402
import report_filler as _rf  # noqa: E402

_ALLOWED_UPLOAD_EXTS = {".pdf", ".md", ".markdown", ".txt"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
_ALLOWED_DOWNLOAD_EXTS = {
    ".docx", ".doc", ".xlsx", ".csv", ".json", ".py", ".md", ".txt",
}
_MAX_UPLOAD_BYTES = 80 * 1024 * 1024
_OCR_TIMEOUT_SECONDS = 600
_HEATER_TYPES = ("卧式", "立式")
_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{8,32}$")
_RUN_ID_RE = re.compile(r"^\d{8}_\d{6}_[0-9a-f]{4}$")
_VALUE_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*(.*)$")
_UPLOAD_TTL_SECONDS = 2 * 24 * 3600

_RUN_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_MAX_LOGS = 1200


# --------------------------------------------------------------------------- #
# 基础配置与辅助
# --------------------------------------------------------------------------- #


def meta() -> dict[str, Any]:
    """模块元信息：模板状态、默认参数与作业指导书规则来源。"""
    guide = load_rules()
    tpl = settings.analog_template_file
    return {
        "template_ready": tpl.is_file(),
        "template_name": tpl.name,
        "default_unit": settings.analog_default_unit,
        "heater_types": list(_HEATER_TYPES),
        "default_heater_type": "卧式",
        "rule_source": guide.source,
        "rule_edition": guide.edition,
        "rule_count": len(guide.rules),
    }


def _disturbance_unit(text: str) -> str:
    """从扰动量文本（如 ``+30mm``、``-5℃``）提取单位。"""
    s = str(text or "").strip().replace("℃", " ℃")
    m = _VALUE_RE.match(" ".join(s.split()))
    return m.group(2).strip() if m else ""


def _norm_heater(value: Any) -> str:
    """规范化加热器型式，非法值回退「卧式」。"""
    v = str(value or "").strip()
    return v if v in _HEATER_TYPES else "卧式"


def _norm_unit(value: Any) -> str:
    """规范化机组名称，留空使用平台默认值。"""
    v = str(value or "").strip()
    return v or settings.analog_default_unit


def _upload_dir(upload_id: str) -> Path:
    """解析并校验上传批次目录。"""
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.match(upload_id):
        raise ValueError("上传批次标识不合法，请重新上传原始记录")
    d = settings.analog_upload_dir / upload_id
    if not d.is_dir():
        raise ValueError("上传批次不存在或已过期，请重新上传原始记录")
    return d


def _read_upload_info(upload_id: str) -> dict[str, Any]:
    """读取上传批次元信息（原始文件名、大小等）。"""
    d = _upload_dir(upload_id)
    info_path = d / "upload.json"
    if not info_path.is_file():
        raise ValueError("上传批次信息缺失，请重新上传原始记录")
    return json.loads(info_path.read_text(encoding="utf-8"))


def _source_md(upload_id: str) -> Path:
    """返回上传批次对应的结构化 Markdown 路径。"""
    md = _upload_dir(upload_id) / "source.md"
    if not md.is_file() or md.stat().st_size == 0:
        raise ValueError("该批次尚未完成解析，请先上传并完成 OCR 识别")
    return md


def _state_path(upload_id: str) -> Path:
    return _upload_dir(upload_id) / "state.json"


def _load_state(upload_id: str) -> dict[str, Any]:
    p = _state_path(upload_id)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def _save_state(upload_id: str, names: list[str], heater_type: str, unit: str) -> None:
    payload = {
        "names": names,
        "heater_type": heater_type,
        "unit": unit,
        "saved_at": time.time(),
    }
    _state_path(upload_id).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
    )


def cleanup_old_uploads() -> None:
    """清理超过 2 天的上传批次目录，避免临时文件堆积。"""
    base = settings.analog_upload_dir
    if not base.is_dir():
        return
    now = time.time()
    for d in base.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > _UPLOAD_TTL_SECONDS:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def _camscanner_cli() -> str:
    """扫描全能王 CLI：配置优先，其次随包 Linux 客户端，最后 PATH。"""
    cli = resolve_camscanner_cli()
    if cli != "camscanner-cli" or shutil.which("camscanner-cli"):
        return cli
    raise RuntimeError("未找到扫描全能王 CLI（camscanner-cli），无法识别 PDF；可上传结构化 Markdown 代替")


def _child_env() -> dict[str, str]:
    """构造子进程环境：剔除宿主注入的沙箱/代理变量。

    平台可能由带沙箱的宿主进程启动。把 ``SANDBOX_*`` / ``CODEBUDDY_*`` /
    ``HTTP(S)_PROXY`` 等变量原样传给 OCR CLI 或 PowerShell 时，子进程可能尝试
    走宿主通道而失败（例如 OCR CLI 无输出退出）；这里仅保留系统常规变量，
    并移除 PATH 中的宿主安全垫片目录。
    """
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper.startswith(("SANDBOX_", "CODEBUDDY_", "WORKBUDDY_", "CLAUDE_", "GENIE_")):
            continue
        # 云端沙箱出网可能需要代理；本机则剔除宿主注入的代理通道
        if not settings.cloud_mode and upper in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}:
            continue
        env[key] = value
    for path_key in ("PATH", "Path"):
        if path_key in env:
            parts = [
                p for p in env[path_key].split(os.pathsep)
                if "sandbox-center-runtime-kit" not in p.lower()
                and "\\shim\\safe-bin" not in p.lower()
            ]
            env[path_key] = os.pathsep.join(parts)
    return env


def _new_job(**extra: Any) -> str:
    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "id": job_id,
        "status": "running",
        "logs": [],
        "result": None,
        "error": None,
        "started_at": time.time(),
        "finished_at": None,
    }
    job.update(extra)
    with _JOBS_LOCK:
        _JOBS[job_id] = job
        if len(_JOBS) > 40:
            for old_id in sorted(_JOBS, key=lambda k: _JOBS[k]["started_at"])[
                : len(_JOBS) - 40
            ]:
                if _JOBS[old_id]["status"] != "running":
                    _JOBS.pop(old_id, None)
    return job_id


def job_status(job_id: str) -> dict[str, Any] | None:
    """查询后台任务状态、日志与结果快照。"""
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        return {
            "id": job["id"],
            "kind": job.get("kind", ""),
            "status": job["status"],
            "logs": list(job["logs"][-500:]),
            "result": job["result"],
            "error": job["error"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
        }


def _sink_for(job: dict[str, Any]):
    logs: list[str] = job["logs"]

    def sink(message: str) -> None:
        if len(logs) < _MAX_LOGS:
            logs.append(str(message))

    return sink


# --------------------------------------------------------------------------- #
# 步骤①：上传与解析（PDF → 扫描全能王 OCR → 结构化 Markdown → 扰动记录）
# --------------------------------------------------------------------------- #


def start_parse(filename: str, content: bytes) -> dict[str, Any]:
    """保存上传文件并启动后台解析任务。

    Args:
        filename: 原始文件名（用于判断类型与展示）。
        content: 文件字节内容。

    Returns:
        ``{"job_id", "upload_id", "status"}``。

    Raises:
        ValueError: 文件类型不支持、内容为空或超过大小限制。
    """
    display_name = Path(str(filename or "").strip()).name
    ext = Path(display_name).suffix.lower()
    if ext not in _ALLOWED_UPLOAD_EXTS:
        raise ValueError("仅支持扫描 PDF（.pdf）或结构化 Markdown（.md / .markdown / .txt）")
    if not content:
        raise ValueError("上传文件为空")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise ValueError("文件超过 80 MB 限制，请拆分后再上传")

    cleanup_old_uploads()
    upload_dir = settings.analog_upload_dir / uuid.uuid4().hex[:12]
    upload_dir.mkdir(parents=True, exist_ok=True)
    is_pdf = ext == ".pdf"
    source_path = upload_dir / ("source.pdf" if is_pdf else "source.md")
    source_path.write_bytes(content)
    (upload_dir / "upload.json").write_text(
        json.dumps(
            {"name": display_name, "ext": ext, "size": len(content), "is_pdf": is_pdf},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    upload_id = upload_dir.name
    job_id = _new_job(kind="parse", upload_id=upload_id)
    threading.Thread(
        target=_run_parse_job, args=(job_id, upload_id, display_name, is_pdf),
        name=f"analog-parse-{job_id}", daemon=True,
    ).start()
    return {"job_id": job_id, "upload_id": upload_id, "status": "running"}


def _run_parse_job(job_id: str, upload_id: str, display_name: str, is_pdf: bool) -> None:
    """后台线程：执行 OCR（如需）与结构化解析，产出 parsed.json。"""
    job = _JOBS[job_id]
    sink = _sink_for(job)
    upload_dir = settings.analog_upload_dir / upload_id
    try:
        md_path = upload_dir / "source.md"
        if is_pdf:
            sink(f"开始 OCR 识别：{display_name}（扫描全能王）…")
            started = time.time()
            _convert_pdf_to_md(upload_dir / "source.pdf", md_path, sink)
            sink(f"OCR 完成，用时 {time.time() - started:.1f}s")
        else:
            sink(f"读取结构化 Markdown：{display_name}")

        records, doc_meta = parse_file(md_path)
        if not records:
            raise ValueError("未从文件中解析到有效扰动记录，请确认上传的是模拟量扰动试验原始记录")
        doc_meta.source = display_name

        guide = load_rules()
        views = [
            _record_view(idx, rec, guide)
            for idx, rec in enumerate(records)
        ]
        systems: list[dict[str, Any]] = []
        seen: set[str] = set()
        for rec, view in zip(records, views):
            if rec.system in seen:
                continue
            seen.add(rec.system)
            systems.append({
                "name": rec.system,
                "count": sum(1 for r in records if r.system == rec.system),
                "lookup": view["lookup"],
            })
        parsed = {
            "upload_id": upload_id,
            "source_name": display_name,
            "test_date": doc_meta.test_date,
            "meta": {
                "source": doc_meta.source,
                "project_name": doc_meta.project_name,
                "test_date": doc_meta.test_date,
                "standard": doc_meta.standard,
            },
            "count": len(records),
            "system_count": len(seen),
            "records": views,
            "systems": systems,
        }
        (upload_dir / "parsed.json").write_text(
            json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        sink(f"解析完成：{len(records)} 组有效扰动，{len(seen)} 个系统")

        summary = {
            "upload_id": upload_id,
            "source_name": display_name,
            "count": len(records),
            "system_count": len(seen),
            "test_date": doc_meta.test_date,
            "meta": parsed["meta"],
            "records": views,
            "systems": systems,
        }
        job["result"] = summary
        job["status"] = "done"
    except Exception as exc:  # noqa: BLE001 - 线程内异常必须落进任务状态
        job["error"] = str(exc)
        job["status"] = "failed"
    finally:
        job["finished_at"] = time.time()


def _convert_pdf_to_md(pdf_path: Path, md_path: Path, sink) -> None:
    """调用扫描全能王 CLI 将扫描 PDF 转为结构化 Markdown。"""
    cmd = [
        _camscanner_cli(), "pdf", "convert", str(pdf_path),
        "--format", "md", "-o", str(md_path), "--human",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_OCR_TIMEOUT_SECONDS, env=_child_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"PDF 识别超时（超过 {_OCR_TIMEOUT_SECONDS} 秒）") from exc
    if proc.returncode != 0 or not md_path.is_file() or md_path.stat().st_size == 0:
        detail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-400:]
        sink(f"OCR 命令输出：rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}")
        raise RuntimeError(f"PDF 识别失败（退出码 {proc.returncode}）：{detail or '未生成识别结果'}")


def _record_view(index: int, rec: DisturbanceRecord, guide) -> dict[str, Any]:
    """把单条扰动记录转换为前端/JSON 友好的视图。"""
    unit = _disturbance_unit(rec.disturbance)
    lookup = lookup_system(rec.system, disturbance_unit=unit, guide=guide).to_dict()
    return {
        "index": index,
        "page": rec.page,
        "group_no": rec.group_no,
        "system": rec.system,
        "direction": rec.direction,
        "start_time": rec.start_time,
        "stable_time": rec.stable_time,
        "start_setpoint": rec.start_setpoint,
        "after_setpoint": rec.after_setpoint,
        "disturbance": rec.disturbance,
        "unit": unit,
        "steady_deviation": rec.steady_deviation,
        "max_overshoot": rec.max_overshoot,
        "peak_time": rec.peak_time,
        "decay_ratio": rec.decay_ratio,
        "warnings": list(rec.warnings),
        "lookup": lookup,
    }


# --------------------------------------------------------------------------- #
# 步骤②：系统名称确认与指导书判定
# --------------------------------------------------------------------------- #


def _reparse(upload_id: str) -> tuple[list[DisturbanceRecord], DocumentMeta]:
    """从已保存的结构化 Markdown 重新解析记录（轻量、确定）。"""
    md = _source_md(upload_id)
    records, doc_meta = parse_file(md)
    info = _read_upload_info(upload_id)
    doc_meta.source = info.get("name") or doc_meta.source
    return records, doc_meta


def _prepare_records(
    upload_id: str,
    names: list[str] | None = None,
    heater_type: Any = None,
    unit: Any = None,
) -> tuple[list[DisturbanceRecord], DocumentMeta, str, str, list[str]]:
    """解析记录并应用人工确认的系统名称与参数，同时写回 state.json。

    Args:
        upload_id: 上传批次标识。
        names: 人工确认名称列表（与记录等长）；None 时沿用已保存确认结果。
        heater_type: 加热器型式（立式/卧式）。
        unit: 机组名称。

    Returns:
        ``(records, doc_meta, heater_type, unit, changes)``。

    Raises:
        ValueError: 批次不存在、记录解析失败或名称数量不匹配。
    """
    records, doc_meta = _reparse(upload_id)
    if not records:
        raise ValueError("该批次未解析到有效扰动记录，请重新上传原始记录")
    state = _load_state(upload_id)
    heater = _norm_heater(heater_type if heater_type is not None else state.get("heater_type"))
    unit_val = _norm_unit(unit if unit is not None else state.get("unit"))

    changes: list[str] = []
    if names is not None:
        if not isinstance(names, list) or len(names) != len(records):
            raise ValueError(
                f"系统名称数量（{len(names) if isinstance(names, list) else '无效'}）"
                f"与识别记录数（{len(records)}）不一致，请刷新后重试"
            )
        clean_names = [str(n or "").strip() for n in names]
        changes = apply_system_name_overrides(records, clean_names)
    elif state.get("names") and len(state["names"]) == len(records):
        changes = apply_system_name_overrides(records, [str(n) for n in state["names"]])

    final_names = [r.system for r in records]
    _save_state(upload_id, final_names, heater, unit_val)
    return records, doc_meta, heater, unit_val, changes


def lookup_name(name: str, unit: str = "") -> dict[str, Any]:
    """按用户输入的系统名称检索指导书规则、品质标准与试验内容统称。"""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("请输入系统名称")
    guide = load_rules()
    result = lookup_system(clean, disturbance_unit=str(unit or "").strip(), guide=guide)
    out = result.to_dict()
    out["规则来源"] = guide.source
    return out


def confirm(
    upload_id: str,
    names: list[str] | None = None,
    heater_type: str = "卧式",
    unit: str | None = None,
) -> dict[str, Any]:
    """确认系统名称并返回规则判定预览（指导书逐组判定 + 系统调节品质判定）。"""
    records, doc_meta, heater, unit_val, changes = _prepare_records(
        upload_id, names, heater_type, unit,
    )
    guide = load_rules()
    judgements = judge_all(records, guide, heater_type=heater)
    qualities = judge_system_quality(records, guide, heater_type=heater)

    views: list[dict[str, Any]] = []
    for idx, (rec, j) in enumerate(zip(records, judgements)):
        view = _record_view(idx, rec, guide)
        view["judgement"] = j.to_dict()
        view["verdict"] = j.verdict
        view["variant"] = j.variant
        views.append(view)

    verdict_counts: dict[str, int] = {}
    for j in judgements:
        verdict_counts[j.verdict] = verdict_counts.get(j.verdict, 0) + 1
    poor = [q.system for q in qualities if q.poor]
    grouped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rec in records:
        if rec.system in seen:
            continue
        seen.add(rec.system)
        grouped.append({
            "system": rec.system,
            "count": sum(1 for r in records if r.system == rec.system),
        })

    return {
        "upload_id": upload_id,
        "source_name": doc_meta.source,
        "test_date": doc_meta.test_date,
        "meta": {
            "source": doc_meta.source,
            "project_name": doc_meta.project_name,
            "test_date": doc_meta.test_date,
            "standard": doc_meta.standard,
        },
        "unit": unit_val,
        "heater_type": heater,
        "records": views,
        "lookups": lookup_confirmed_systems(records),
        "qualities": [q.to_dict() for q in qualities],
        "changed": changes,
        "summary": {
            "count": len(records),
            "system_count": len(grouped),
            "verdicts": verdict_counts,
            "poor_systems": poor,
            "groups": grouped,
        },
    }


# --------------------------------------------------------------------------- #
# 步骤③：趋势图匹配预览与缺图补选
# --------------------------------------------------------------------------- #


def _require_dir(picture_dir: Any) -> Path:
    raw = str(picture_dir or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("请选择趋势图文件夹")
    folder = Path(raw)
    if not folder.is_dir():
        raise ValueError(f"趋势图文件夹不存在：{raw}")
    return folder.resolve()


def _picture_status(matched_system: str, method: str) -> str:
    if not matched_system:
        return "未匹配"
    if method == "模糊识别":
        return "待确认"
    if method in ("人工确认", "人工补选"):
        return "已确认"
    return "自动匹配"


def _manual_map(
    manual_figures: list[dict[str, Any]] | None, folder: Path | None,
) -> dict[tuple[str, int], Path] | None:
    """把前端提交的缺图补选列表转换为 ``{(系统名, 工况索引): 图片路径}``。"""
    if not manual_figures or folder is None:
        return None
    out: dict[tuple[str, int], Path] = {}
    base = folder.resolve()
    for item in manual_figures:
        if not isinstance(item, dict):
            continue
        system = str(item.get("system") or "").strip()
        fname = Path(str(item.get("file") or "")).name
        if not system or not fname:
            continue
        try:
            idx = int(item.get("group_index"))
        except (TypeError, ValueError):
            continue
        p = (base / fname).resolve()
        if p.parent == base and p.is_file() and p.suffix.lower() in _IMAGE_EXTS:
            out[(system, idx)] = p
    return out or None


def picture_files(picture_dir: str) -> dict[str, Any]:
    """列出趋势图文件夹内的全部图片文件名。"""
    folder = _require_dir(picture_dir)
    images = sorted(
        p.name for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in _IMAGE_EXTS
    )
    return {"dir": str(folder), "count": len(images), "images": images}


def match_preview(
    upload_id: str,
    picture_dir: str,
    *,
    names: list[str] | None = None,
    heater_type: str = "卧式",
    unit: str | None = None,
    manual_figures: list[dict[str, Any]] | None = None,
    picture_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """趋势图自动匹配预览：识别清单、附图计划、缺图工况与提醒。"""
    folder = _require_dir(picture_dir)
    records, _meta, heater, unit_val, _ = _prepare_records(
        upload_id, names, heater_type, unit,
    )
    groups = _rf._group_by_system([r.to_dict() for r in records])
    manual = _manual_map(manual_figures, folder)
    pictures, figures, warnings = _rf.match_pictures(
        groups, folder, picture_map or None, manual_figures=manual,
    )
    missing = _rf.find_missing_pictures(groups, figures)
    images = sorted(
        p.name for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in _IMAGE_EXTS
    )
    return {
        "upload_id": upload_id,
        "unit": unit_val,
        "heater_type": heater,
        "picture_dir": str(folder),
        "image_files": images,
        "pictures": [
            {
                "file": p.path.name,
                "hint": p.hint,
                "dist": f"{p.sign}{p.magnitude:g}{p.unit}".strip(),
                "matched_system": p.matched_system,
                "method": p.method,
                "score": round(float(p.score), 2) if p.score else 0,
                "status": _picture_status(p.matched_system, p.method),
                "note": p.note,
            }
            for p in pictures
        ],
        "figures": [
            {
                "number": f.number,
                "caption": f.caption,
                "system": f.system,
                "group_indices": list(f.group_indices),
                "source_name": f.source_name or f.path.name,
            }
            for f in figures
        ],
        "missing": [
            {
                "system": m.system,
                "group_index": m.group_index,
                "start_time": m.start_time,
                "disturbance": m.disturbance,
                "label": m.label,
            }
            for m in missing
        ],
        "warnings": warnings,
        "counts": {
            "images": len(pictures),
            "figures": len(figures),
            "missing": len(missing),
        },
    }


# --------------------------------------------------------------------------- #
# 步骤④：后台生成报告与过程文件
# --------------------------------------------------------------------------- #


def _export_doc_copy(docx_path: Path, sink) -> Path | None:
    """用 Word COM 另存一份 .doc（保持与模板同格式）；失败不影响主产物。"""
    if os.name != "nt":
        return None
    doc_path = docx_path.with_suffix(".doc")
    src_ps = str(docx_path.resolve()).replace("'", "''")
    dst_ps = str(doc_path.resolve()).replace("'", "''")
    ps = (
        "$word = New-Object -ComObject Word.Application; "
        "$word.Visible = $false; $word.DisplayAlerts = 0; "
        f"try {{ $d = $word.Documents.Open('{src_ps}', $false, $true); "
        f"$d.SaveAs2('{dst_ps}', 0); $d.Close(0) }} finally {{ $word.Quit() }}"
    )
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=150, check=False, env=_child_env(),
        )
        if proc.returncode == 0 and doc_path.is_file() and doc_path.stat().st_size > 0:
            sink(f"已导出 .doc 副本：{doc_path.name}")
            return doc_path
        detail = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()[:200]
        sink(f"提示：.doc 副本未导出（可直接使用 .docx）：{detail or 'Word 不可用'}")
    except Exception as exc:  # noqa: BLE001 - 导出副本属增强项，不影响主产物
        sink(f"提示：.doc 副本导出跳过：{exc}")
    return None


def start_generate(payload: dict[str, Any]) -> dict[str, Any]:
    """校验参数并启动后台报告生成任务。

    Args:
        payload: 前端提交的生成配置：``upload_id``、``names``、``unit``、
            ``heater_type``、``use_pictures``、``picture_dir``、``manual_figures``、``picture_map``。

    Returns:
        ``{"job_id", "run_id", "status"}``。

    Raises:
        ValueError: 批次/模板/文件夹/名称不合法。
    """
    upload_id = str(payload.get("upload_id") or "").strip()
    if not settings.analog_template_file.is_file():
        raise ValueError(f"报告模板缺失：{settings.analog_template_file.name}")
    records, _meta, heater, unit_val, _ = _prepare_records(
        upload_id, payload.get("names"), payload.get("heater_type"), payload.get("unit"),
    )

    picture_dir = str(payload.get("picture_dir") or "").strip()
    use_pictures = bool(payload.get("use_pictures", bool(picture_dir)))
    folder: Path | None = None
    if use_pictures:
        if not picture_dir:
            raise ValueError("启用趋势图附图时请选择趋势图文件夹")
        folder = _require_dir(picture_dir)

    manual_figures: list[dict[str, Any]] = []
    if isinstance(payload.get("manual_figures"), list):
        for item in payload["manual_figures"]:
            if not isinstance(item, dict):
                continue
            system = str(item.get("system") or "").strip()
            fname = Path(str(item.get("file") or "")).name
            try:
                idx = int(item.get("group_index"))
            except (TypeError, ValueError):
                continue
            if system and fname:
                manual_figures.append({"system": system, "group_index": idx, "file": fname})
    picture_map = payload.get("picture_map") if isinstance(payload.get("picture_map"), dict) else None

    job_id = _new_job(kind="generate")
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
    cfg = {
        "upload_id": upload_id,
        "run_id": run_id,
        "names": [r.system for r in records],
        "unit": unit_val,
        "heater_type": heater,
        "picture_dir": str(folder) if folder else "",
        "manual_figures": manual_figures,
        "picture_map": picture_map,
    }
    threading.Thread(
        target=_run_generate_job, args=(job_id, cfg),
        name=f"analog-gen-{job_id}", daemon=True,
    ).start()
    return {"job_id": job_id, "run_id": run_id, "status": "running"}


def _run_generate_job(job_id: str, cfg: dict[str, Any]) -> None:
    """后台线程：串行执行导出、模板填报告、趋势图附录与 .doc 副本。"""
    job = _JOBS[job_id]
    sink = _sink_for(job)
    run_id = cfg["run_id"]
    run_dir = settings.analog_report_dir / run_id
    try:
        with _RUN_LOCK:
            run_dir.mkdir(parents=True, exist_ok=True)
            proc_dir = run_dir / "过程文件"
            proc_dir.mkdir(parents=True, exist_ok=True)

            upload_dir = _upload_dir(cfg["upload_id"])
            records, meta, heater, unit_val, _ = _prepare_records(
                cfg["upload_id"], cfg["names"], cfg["heater_type"], cfg["unit"],
            )
            display_name = _read_upload_info(cfg["upload_id"]).get("name") or meta.source
            meta.source = display_name
            guide = load_rules()
            judgements = judge_all(records, guide, heater_type=heater)
            qualities = judge_system_quality(records, guide, heater_type=heater)
            sink(f"解析完成：{len(records)} 组扰动、{len({r.system for r in records})} 个系统（{heater}加热器）")

            confirmed_systems = list(dict.fromkeys(r.system for r in records))
            (proc_dir / "系统名称确认.py").write_text(
                "# -*- coding: utf-8 -*-\n"
                '"""系统名称人工确认结果（相同名称已归为一组）。"""\n\n'
                f"CONFIRMED_SYSTEMS = {confirmed_systems!r}\n"
                f"RECORD_SYSTEM_NAMES = {[(r.page, r.group_no, r.system) for r in records]!r}\n"
                f"SYSTEM_LOOKUPS = {lookup_confirmed_systems(records)!r}\n",
                encoding="utf-8",
            )
            export_csv(records, proc_dir / "扰动明细.csv")
            export_json(records, proc_dir / "扰动明细.json", meta)
            _exporter.export_py(records, proc_dir / "扰动结果.py", meta, judgements)
            export_xlsx(records, proc_dir / "模拟量扰动数据.xlsx", judgements)
            _exporter.export_judgement_csv(judgements, proc_dir / "指导书判定.csv")
            _exporter.export_judgement_json(judgements, proc_dir / "指导书判定.json", guide)
            export_system_quality_json(qualities, proc_dir / "系统调节品质判定.json", guide)
            build_docx(
                records, proc_dir / "模拟量扰动数据汇总.docx", meta,
                title=f"{Path(display_name).stem} 定值扰动试验数据提取汇总",
                judgements=judgements,
                guide_source=guide.source,
            )
            shutil.copy2(upload_dir / "source.md", proc_dir / "OCR结构化文本.md")
            sink("过程文件已导出：扰动明细 CSV/JSON、Excel、指导书判定、数据汇总 Word")

            picture_dir = cfg["picture_dir"]
            folder = Path(picture_dir) if picture_dir else None
            manual = _manual_map(cfg.get("manual_figures"), folder) if folder else None
            report_path = run_dir / "模拟量扰动试验报告.docx"
            _out, figures, pic_warnings = _rf.fill_report(
                proc_dir / "扰动明细.json",
                settings.analog_template_file,
                report_path,
                unit=unit_val,
                blank_decay="1",
                picture_dir=folder if folder else None,
                picture_map=cfg.get("picture_map") or None,
                confirm_csv=(proc_dir / "图片匹配确认清单.csv" if folder else None),
                confirm_missing=False,
                manual_figures=manual,
            )
            sink(f"正式报告已生成：{report_path.name}（附图 {len(figures)} 张）")
            doc_path = _export_doc_copy(report_path, sink)

            verdicts: dict[str, int] = {}
            for j in judgements:
                verdicts[j.verdict] = verdicts.get(j.verdict, 0) + 1
            poor_systems = [q.system for q in qualities if q.poor]
            manifest = {
                "run_id": run_id,
                "source_name": display_name,
                "unit": unit_val,
                "heater_type": heater,
                "created_at": time.time(),
                "created_text": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "record_count": len(records),
                "system_count": len(confirmed_systems),
                "verdicts": verdicts,
                "poor_systems": poor_systems,
                "picture_dir": str(folder) if folder else "",
                "figure_count": len(figures),
                "figures": [
                    {"number": f.number, "caption": f.caption, "source_name": f.source_name or f.path.name}
                    for f in figures
                ],
                "warnings": list(pic_warnings),
                "has_doc": bool(doc_path),
                "judgements": [j.to_dict() for j in judgements],
            }
            (run_dir / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            job["result"] = {
                "run_id": run_id,
                "docx": report_path.name,
                "has_doc": bool(doc_path),
                "record_count": len(records),
                "system_count": len(confirmed_systems),
                "figure_count": len(figures),
                "verdicts": verdicts,
                "poor_systems": poor_systems,
                "warnings": list(pic_warnings),
            }
            job["status"] = "done"
            sink("全部文件已生成，可在下方「已生成报告」中下载。")
    except Exception as exc:  # noqa: BLE001 - 线程内异常必须落进任务状态
        job["error"] = str(exc)
        job["status"] = "failed"
        shutil.rmtree(run_dir, ignore_errors=True)
    finally:
        job["finished_at"] = time.time()


# --------------------------------------------------------------------------- #
# 历史报告管理：列表 / 文件 / 下载 / 打包 / 删除
# --------------------------------------------------------------------------- #


def _run_dir(run_id: str) -> Path:
    if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
        raise ValueError("报告编号不合法")
    d = settings.analog_report_dir / run_id
    if not d.is_dir():
        raise ValueError("报告不存在或已删除")
    return d


def _label_for(rel: str) -> str:
    name = Path(rel).name
    mapping = {
        "模拟量扰动试验报告.docx": "试验报告（Word）",
        "模拟量扰动试验报告.doc": "试验报告（.doc 副本）",
        "模拟量扰动数据汇总.docx": "数据提取汇总（Word）",
        "模拟量扰动数据.xlsx": "扰动数据表（Excel）",
        "扰动明细.csv": "扰动明细（CSV）",
        "扰动明细.json": "扰动明细（JSON）",
        "扰动结果.py": "扰动结果（Python）",
        "指导书判定.csv": "指导书判定（CSV）",
        "指导书判定.json": "指导书判定（JSON）",
        "系统调节品质判定.json": "调节品质判定（JSON）",
        "系统名称确认.py": "系统名称确认（Python）",
        "图片匹配确认清单.csv": "图片匹配确认清单（CSV）",
        "OCR结构化文本.md": "OCR 结构化文本（Markdown）",
    }
    if name in mapping:
        return mapping[name]
    return Path(rel).stem


def list_runs() -> list[dict[str, Any]]:
    """已生成报告列表（按生成时间倒序）。"""
    report_dir = settings.analog_report_dir
    report_dir.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for d in report_dir.iterdir():
        if not d.is_dir() or not _RUN_ID_RE.match(d.name):
            continue
        mf = d / "manifest.json"
        if not mf.is_file():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        main = d / "模拟量扰动试验报告.docx"
        items.append({
            "id": d.name,
            "run_id": d.name,
            "source_name": m.get("source_name", ""),
            "unit": m.get("unit", ""),
            "heater_type": m.get("heater_type", ""),
            "created_at": m.get("created_at", mf.stat().st_mtime),
            "created_text": m.get("created_text", ""),
            "record_count": m.get("record_count", 0),
            "system_count": m.get("system_count", 0),
            "verdicts": m.get("verdicts", {}),
            "poor_systems": m.get("poor_systems", []),
            "figure_count": m.get("figure_count", 0),
            "has_doc": (d / "模拟量扰动试验报告.doc").is_file(),
            "main_size": main.stat().st_size if main.is_file() else 0,
        })
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items


def run_files(run_id: str) -> list[dict[str, Any]]:
    """列出某次报告的全部产物（正式报告优先，其余按过程文件顺序）。"""
    base = _run_dir(run_id)
    priority = {
        "模拟量扰动试验报告.docx": 0,
        "模拟量扰动试验报告.doc": 1,
        "过程文件/模拟量扰动数据汇总.docx": 2,
        "过程文件/模拟量扰动数据.xlsx": 3,
    }
    entries: list[dict[str, Any]] = []
    for p in base.rglob("*"):
        if not p.is_file() or p.name == "manifest.json":
            continue
        if p.suffix.lower() not in _ALLOWED_DOWNLOAD_EXTS:
            continue
        rel = p.relative_to(base).as_posix()
        entries.append({
            "path": rel,
            "name": p.name,
            "label": _label_for(rel),
            "process": rel.startswith("过程文件/"),
            "size": p.stat().st_size,
            "priority": priority.get(rel, 4 if rel.startswith("过程文件/") else 3),
        })
    entries.sort(key=lambda x: (x["priority"], x["path"]))
    return entries


def file_path(run_id: str, rel: str) -> Path | None:
    """安全解析报告目录内的文件路径；越界或类型不允许返回 None。"""
    try:
        base = _run_dir(run_id).resolve()
    except ValueError:
        return None
    rel_clean = str(rel or "").replace("\\", "/").lstrip("/")
    if not rel_clean:
        return None
    try:
        cand = (base / rel_clean).resolve()
    except (OSError, ValueError):
        return None
    if base not in cand.parents or not cand.is_file():
        return None
    if cand.suffix.lower() not in _ALLOWED_DOWNLOAD_EXTS:
        return None
    return cand


def zip_bytes(run_id: str) -> bytes:
    """把一次报告的全部产物打包为 zip 字节流。"""
    base = _run_dir(run_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.name == "manifest.json":
                continue
            if p.suffix.lower() not in _ALLOWED_DOWNLOAD_EXTS:
                continue
            rel = p.relative_to(base).as_posix()
            zf.write(p, arcname=f"{run_id}/{rel}")
    return buf.getvalue()


def delete_run(run_id: str) -> bool:
    """删除一次报告的全部文件。"""
    try:
        base = _run_dir(run_id)
    except ValueError:
        return False
    shutil.rmtree(base, ignore_errors=True)
    return not base.exists()


def clear_runs() -> tuple[int, int]:
    """删除全部已生成报告，返回 (成功数, 失败数)。"""
    report_dir = settings.analog_report_dir
    ok = fail = 0
    if not report_dir.is_dir():
        return ok, fail
    for d in list(report_dir.iterdir()):
        if not d.is_dir() or not _RUN_ID_RE.match(d.name):
            continue
        shutil.rmtree(d, ignore_errors=True)
        if d.exists():
            fail += 1
        else:
            ok += 1
    return ok, fail
