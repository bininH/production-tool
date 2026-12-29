"""火电一次调频全流程服务层（TK2 -> data/图 -> 指标 -> Word 模板报告）。

移植自桌面包「一次调频全流程工具_项目打包.zip」，核心脚本 vendored 在
``app/vendor/freq_flow/``：

- ``tk2_reader`` / ``tk2_export``：解析同控 TK2 原生文件，输出曲线图(BMP)与 data(xlsx)
- ``tk2_pipeline``：批量扫描工况、按 7 类检索词匹配通道、死区验证
- ``tk2_analysis``：17 项指标计算（阶跃识别/幅值比/超调/振荡/稳定/滞后/60s贡献...）
- ``flow_pipeline``：串联全流程 + Word 模板填表（单工况 / 多工况汇总）

运行较慢（每份 tk2 数十 MB），接口采用任务模式：
``start_run()`` 启后台线程 -> 轮询 ``job_status(job_id)`` 取日志/结果。
管线内部依赖全局日志回调与目录重命名，因此同一时刻只串行执行一个运行任务。
"""
from __future__ import annotations

import json
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import settings


def default_template_path() -> Path:
    """默认 Word 模板：优先桌面「一次调频」目录下的模板，缺失时回退平台内置副本。"""
    preferred = settings.frequency_default_template_file
    if preferred.is_file():
        return preferred
    return settings.frequency_template_file


_VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor" / "freq_flow"
if str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

import flow_pipeline as flow  # noqa: E402
import tk2_analysis as az  # noqa: E402
import tk2_export as tke  # noqa: E402
import tk2_pipeline as pipe  # noqa: E402

# vendor 模块默认路径指向平台 data 目录；默认模板优先使用桌面模板文件
flow.DEFAULT_TEMPLATE = default_template_path()
pipe.KEYWORDS_FILE = settings.frequency_keywords_file
tke.KEYWORDS_FILE = settings.frequency_keywords_file

_RUN_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_MAX_LOGS = 3000
_REPORT_SUFFIXES = (".docx", ".xlsx")


def _clean_groups(raw: Any) -> dict[str, list[str]]:
    """把检索词整理为 {类别: [词...]}，保持默认类别顺序在前。

    Args:
        raw: 前端提交的 {类别: [词...]} 或 {类别: "词1、词2"}；非法输入回退默认。

    Returns:
        清理后的检索词字典；结果为空时返回默认配置。
    """
    if not isinstance(raw, dict):
        return load_groups()
    out: dict[str, list[str]] = {}
    for cat, words in raw.items():
        if isinstance(words, str):
            words = pipe.parse_keywords(words)
        if not isinstance(words, list):
            continue
        clean = [str(w).strip() for w in words if str(w).strip()]
        if clean:
            out[str(cat)] = clean
    if not out:
        return load_groups()
    ordered = {c: out[c] for c in pipe.GROUP_ORDER if c in out}
    for c, w in out.items():
        if c not in ordered:
            ordered[c] = w
    return ordered


def load_groups() -> dict[str, list[str]]:
    """读取平台检索词配置；文件缺失或损坏时回退 vendor 内置默认值。"""
    path = settings.frequency_keywords_file
    if path.is_file():
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            groups = obj.get("groups") if isinstance(obj, dict) else None
            if isinstance(groups, dict):
                clean = _clean_groups(groups)
                if clean:
                    return clean
        except (OSError, json.JSONDecodeError):
            pass
    return {k: list(v) for k, v in pipe.DEFAULT_GROUPS.items()}


def defaults() -> dict[str, Any]:
    """前端表单默认参数与可选配置。"""
    p = az.DEFAULT_PARAMS
    th = az.TH
    tpl = default_template_path()
    return {
        "params": {
            "pn": p["pn"],
            "n0": p["n0"],
            "droop_pct": p["droop_pct"],
            "deadband": th["deadband"],
            "pss_start": th["win_pss"][0],
            "pss_end": th["win_pss"][1],
            "test_name": "试验1",
            "suffix": "_C",
        },
        "modes": list(flow.CONTROL_MODES),
        "default_mode": flow.DEFAULT_MODE,
        "deadzone_pcts": [str(x) for x in pipe.DEADZONE_PCTS],
        "groups": load_groups(),
        "group_order": list(pipe.GROUP_ORDER),
        "template_ready": tpl.is_file(),
        "template_name": tpl.name,
        "template_path": str(tpl),
        "template_source": "preferred" if tpl == settings.frequency_default_template_file else "builtin",
    }


def _number(payload: dict[str, Any], key: str, default: float, *, positive: bool = True) -> float:
    """从 payload 取数值参数并校验范围。"""
    raw = payload.get(key)
    if raw is None or str(raw).strip() == "":
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"参数 {key} 必须是数字：{raw!r}") from exc
    if positive and val <= 0:
        raise ValueError(f"参数 {key} 必须大于 0：{raw!r}")
    if not positive and val < 0:
        raise ValueError(f"参数 {key} 不能小于 0：{raw!r}")
    return val


def cleanup_old_uploads(max_age_seconds: int = 86400) -> None:
    """清理超过 1 天的上传批次目录，避免临时文件堆积。"""
    upload_dir = settings.frequency_upload_dir
    if not upload_dir.is_dir():
        return
    now = time.time()
    for d in upload_dir.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > max_age_seconds:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def start_run(payload: dict[str, Any], *, template_path: str | Path | None = None,
              deadzone_pic_path: str | Path | None = None) -> dict[str, Any]:
    """校验参数并启动后台全流程运行任务。

    Args:
        payload: 前端提交的运行配置（root/pn/n0/droop_pct/deadband/win_pss/
            mode/groups/combined/deadzone_* 等）。
        template_path: 可选自定义 Word 模板路径；空则用平台默认模板。
        deadzone_pic_path: 可选死区验证附图路径；空则按主文件夹死区 tk2 分析。

    Returns:
        {"job_id", "run_id", "status"}。

    Raises:
        ValueError: 主文件夹不存在、参数非法、模板缺失等。
    """
    root_raw = str(payload.get("root", "") or "").strip()
    root = Path(root_raw)
    if not root_raw or not root.is_dir():
        raise ValueError(f"主文件夹不存在：{root_raw or '（未填写）'}")

    pn = _number(payload, "pn", az.DEFAULT_PARAMS["pn"])
    n0 = _number(payload, "n0", az.DEFAULT_PARAMS["n0"])
    droop_pct = _number(payload, "droop_pct", az.DEFAULT_PARAMS["droop_pct"])
    deadband = _number(payload, "deadband", az.TH["deadband"], positive=False)
    pss_start = _number(payload, "pss_start", az.TH["win_pss"][0], positive=False)
    pss_end = _number(payload, "pss_end", az.TH["win_pss"][1], positive=False)
    if pss_end <= pss_start:
        raise ValueError("稳态负荷取数时段终点必须大于起点")

    suffix = str(payload.get("suffix", "_C") or "").strip()
    if not suffix or any(ch in suffix for ch in '\\/:*?"<>|'):
        raise ValueError(f"输出后缀不合法：{suffix!r}")

    template = Path(template_path) if template_path else default_template_path()
    if not template.is_file():
        raise ValueError(f"Word 模板不存在：{template}")

    deadzone_pic = ""
    if deadzone_pic_path and Path(deadzone_pic_path).is_file():
        deadzone_pic = str(Path(deadzone_pic_path))

    cfg = {
        "root": str(root),
        "pn": pn,
        "n0": n0,
        "droop_pct": droop_pct,
        "deadband": deadband,
        "win_pss": (pss_start, pss_end),
        "template": str(template),
        "case": str(payload.get("case", "") or "").strip(),
        "pct": str(payload.get("pct", "") or "").strip(),
        "test_name": str(payload.get("test_name", "") or "试验1").strip() or "试验1",
        "suffix": suffix,
        "skip_tk2": bool(payload.get("skip_tk2", False)),
        "groups": _clean_groups(payload.get("groups")),
        "mode": flow.normalize_mode(str(payload.get("mode", "") or "")),
        "combined": bool(payload.get("combined", True)),
        "deadzone_enabled": bool(payload.get("deadzone_enabled", True)),
        "deadzone_pct": str(payload.get("deadzone_pct", "") or "").strip(),
        "deadzone_pic": deadzone_pic,
    }

    job_id = uuid.uuid4().hex[:12]
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
    job: dict[str, Any] = {
        "id": job_id,
        "run_id": run_id,
        "status": "running",
        "logs": [],
        "result": None,
        "error": None,
        "started_at": time.time(),
        "finished_at": None,
        "root": str(root),
    }
    with _JOBS_LOCK:
        _JOBS[job_id] = job
        # 仅保留最近 40 个任务记录，避免内存无限增长
        if len(_JOBS) > 40:
            for old_id in sorted(_JOBS, key=lambda k: _JOBS[k]["started_at"])[:len(_JOBS) - 40]:
                if _JOBS[old_id]["status"] != "running":
                    _JOBS.pop(old_id, None)

    threading.Thread(
        target=_run_job, args=(job_id, run_id, cfg),
        name=f"freq-run-{job_id}", daemon=True,
    ).start()
    return {"job_id": job_id, "run_id": run_id, "status": "running"}


def _collect_outputs(run_id: str, tmp_dir: Path, root: Path, done: int,
                     started: float) -> list[str]:
    """把本次产物的 docx/xlsx 收进平台报告目录（文件名前置 run_id 防覆盖）。"""
    report_dir = settings.frequency_report_dir
    report_dir.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    # 单工况/汇总 docx 输出在临时 out 目录
    if tmp_dir.is_dir():
        for p in sorted(tmp_dir.iterdir()):
            if p.is_file() and p.suffix.lower() == ".docx":
                dst = report_dir / f"{run_id}__{p.name}"
                shutil.move(str(p), str(dst))
                files.append(dst.name)
    # 各工况文件夹内的「<工况>_指标分析结果.xlsx」复制一份（保留原位置原件）
    if done:
        for p in sorted(root.rglob("*_指标分析结果.xlsx")):
            try:
                if not p.is_file() or p.stat().st_mtime < started - 2:
                    continue
                dst = report_dir / f"{run_id}__{p.name}"
                if dst.exists():
                    continue
                shutil.copy2(p, dst)
                files.append(dst.name)
            except OSError:
                continue
    return files


def _run_job(job_id: str, run_id: str, cfg: dict[str, Any]) -> None:
    """后台线程：串行执行全流程，捕获日志并整理产物。"""
    job = _JOBS[job_id]
    logs: list[str] = job["logs"]

    def sink(message: str) -> None:
        if len(logs) < _MAX_LOGS:
            logs.append(str(message))

    started = time.time()
    tmp_dir = settings.frequency_report_dir / f".tmp_{run_id}"
    try:
        with _RUN_LOCK:
            flow._LOG_SINK = sink
            try:
                tmp_dir.mkdir(parents=True, exist_ok=True)
                res = flow.run_pipeline(**cfg, out=str(tmp_dir))
            finally:
                flow._LOG_SINK = None

        files = _collect_outputs(run_id, tmp_dir, Path(cfg["root"]),
                                 int(res.get("done") or 0), started)
        job["result"] = {
            "done": res.get("done", 0),
            "cases": res.get("cases", 0),
            "tk2_ok": res.get("tk2_ok", 0),
            "tk2_fail": res.get("tk2_fail", 0),
            "warnings": list(res.get("warnings") or []),
            "combined": bool(res.get("combined_docx")),
            "files": files,
        }
        job["status"] = "done" if res.get("done") else "failed"
        if job["status"] == "failed" and not job["error"]:
            job["error"] = "未成功处理任何工况，请查看运行日志"
    except Exception as exc:  # noqa: BLE001 - 线程内异常必须落进任务状态
        job["error"] = str(exc)
        job["status"] = "failed"
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        job["finished_at"] = time.time()


def job_status(job_id: str) -> dict[str, Any] | None:
    """查询任务状态与日志快照；不存在返回 None。"""
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        return {
            "id": job["id"],
            "run_id": job["run_id"],
            "status": job["status"],
            "logs": list(job["logs"][-800:]),
            "result": job["result"],
            "error": job["error"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
        }


def list_reports() -> list[dict[str, Any]]:
    """已生成的报告文件列表（docx/xlsx，按修改时间倒序）。"""
    report_dir = settings.frequency_report_dir
    report_dir.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for p in report_dir.iterdir():
        if not p.is_file() or p.suffix.lower() not in _REPORT_SUFFIXES:
            continue
        st = p.stat()
        items.append({"name": p.name, "size": st.st_size, "modified": st.st_mtime})
    items.sort(key=lambda x: x["modified"], reverse=True)
    return items


def report_path(name: str) -> Path | None:
    """安全解析报告文件路径（仅允许报告目录下的 docx/xlsx）。"""
    base = settings.frequency_report_dir.resolve()
    try:
        target = (base / name).resolve()
    except (OSError, ValueError):
        return None
    if target.parent != base or not target.is_file():
        return None
    if target.suffix.lower() not in _REPORT_SUFFIXES:
        return None
    return target


def delete_report(name: str) -> bool:
    """删除单份报告。"""
    target = report_path(name)
    if target is None:
        return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


def clear_reports() -> tuple[int, int]:
    """清空全部报告，返回 (成功数, 失败数)。"""
    report_dir = settings.frequency_report_dir
    ok = fail = 0
    if not report_dir.is_dir():
        return ok, fail
    for p in list(report_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in _REPORT_SUFFIXES:
            try:
                p.unlink()
                ok += 1
            except OSError:
                fail += 1
    return ok, fail
