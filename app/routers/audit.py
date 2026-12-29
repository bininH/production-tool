"""标准状态核查接口（供独立核查页面使用，不影响标准库页）。"""
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.standard import FulltextTask, Standard, StandardDiff, WebhookDelivery
from app.services import change_service, dispatcher, fulltext_task
from app.services.scheduler import run_standards_check_now

router = APIRouter(prefix="/api/audit", tags=["audit"])

CHANGE_TYPES = ("修订", "作废", "新增")


class AssignRequest(BaseModel):
    assignee: str  # workbuddy / deepseek-harness


class CompleteByPathRequest(BaseModel):
    file_path: str  # Agent 下载的 PDF 本地绝对路径


class StatusRequest(BaseModel):
    status: str  # downloading / failed / cancelled
    note: str | None = None


class DispatchAllRequest(BaseModel):
    assignee: str | None = None  # 留空用配置默认值


class WebhookTestRequest(BaseModel):
    webhook_url: str  # 要测试的接收地址


def _task_out(t: FulltextTask) -> dict:
    return {
        "id": t.id,
        "standard_code": t.standard_code,
        "target_code": t.target_code,
        "standard_name": t.standard_name,
        "category": t.category,
        "source_url": t.source_url,
        "diff_id": t.diff_id,
        "status": t.status,
        "assignee": t.assignee,
        "has_prompt": bool(t.task_prompt),
        "note": t.note,
        "file_path": t.file_path,
        "file_checksum": t.file_checksum,
        "created_at": t.created_at,
        "assigned_at": t.assigned_at,
        "completed_at": t.completed_at,
        **fulltext_task.stage_info(t),  # stage / stage_label / stage_index / stage_log
    }


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    """核查页顶部统计：扫描/现行/作废/变更/差异/上次检查。"""
    total = db.query(func.count(Standard.id)).scalar() or 0
    scanned = db.query(func.count(Standard.id)).filter(Standard.last_checked_at.isnot(None)).scalar() or 0
    current = db.query(func.count(Standard.id)).filter(Standard.status == "现行").scalar() or 0
    obsolete = db.query(func.count(Standard.id)).filter(Standard.status == "作废").scalar() or 0
    changed = (
        db.query(func.count(func.distinct(StandardDiff.standard_code)))
        .filter(StandardDiff.change_type.in_(("修订", "作废")))
        .scalar()
        or 0
    )
    diff_total = db.query(func.count(StandardDiff.id)).scalar() or 0
    last_check = db.query(func.max(Standard.last_checked_at)).scalar()
    return {
        "total": total,
        "scanned": scanned,
        "current": current,
        "obsolete": obsolete,
        "changed": changed,
        "diff_total": diff_total,
        "last_check_at": last_check,
    }


@router.get("/results")
def results(status: str | None = None, db: Session = Depends(get_db)):
    """状态检查结果列表：每条标准的最新状态与官方版本。"""
    q = db.query(Standard)
    if status:
        q = q.filter(Standard.status == status)
    items = q.order_by(Standard.code).all()
    return {
        "items": [
            {
                "id": s.id,
                "code": s.code,
                "name": s.name,
                "status": s.status,
                "current_version": s.current_version,
                "publish_date": s.publish_date,
                "implement_date": s.implement_date,
                "source_url": s.source_url,
                "checked": bool(s.last_checked_at),
                "last_checked_at": s.last_checked_at,
            }
            for s in items
        ]
    }


@router.get("/changes")
def changes(db: Session = Depends(get_db)):
    """官方状态变更清单（修订/作废）， newest first。"""
    rows = (
        db.query(StandardDiff)
        .filter(StandardDiff.change_type.in_(("修订", "作废")))
        .order_by(StandardDiff.created_at.desc())
        .all()
    )
    return {
        "items": [
            {
                "id": d.id,
                "standard_code": d.standard_code,
                "old_version": d.old_version,
                "new_version": d.new_version,
                "change_type": d.change_type,
                "summary": d.summary,
                "details": d.details,
                "created_at": d.created_at,
            }
            for d in rows
        ]
    }


class ChangesClearRequest(BaseModel):
    scope: str = "changes"  # changes=仅修订/作废；all=全部差异


@router.post("/changes/dedupe")
def dedupe_changes(db: Session = Depends(get_db)):
    """同步更新差异：去重（同标准保留最新一条）+ 编号同步为库内最新版本。"""
    return change_service.dedupe_and_sync_changes(db)


@router.post("/changes/clear")
def clear_changes(payload: ChangesClearRequest | None = None, db: Session = Depends(get_db)):
    """一键清除差异记录（默认仅清页面显示的修订/作废，scope=all 清全部）。"""
    scope = (payload.scope if payload else "changes") or "changes"
    return change_service.clear_changes(db, scope=scope)


@router.get("/changes/{standard_id}/detail")
def change_detail(standard_id: int, db: Session = Depends(get_db)):
    """条款级差异详情（预留）。

    当前仅有元数据级差异：官方来源链接 + 需人工下载全文的提示。
    待接入授权全文后，diff.py 会把条款级结构写入 details.clauses。
    """
    std = db.get(Standard, standard_id)
    if not std:
        from fastapi import HTTPException
        raise HTTPException(404, "标准不存在")
    rows = (
        db.query(StandardDiff)
        .filter(StandardDiff.standard_code == std.code)
        .order_by(StandardDiff.created_at.desc())
        .all()
    )
    return {
        "standard": {"code": std.code, "name": std.name, "status": std.status},
        "records": [
            {
                "change_type": d.change_type,
                "old_version": d.old_version,
                "new_version": d.new_version,
                "summary": d.summary,
                "details": d.details,
            }
            for d in rows
        ],
        "clause_diff_available": any((d.details or {}).get("clauses") for d in rows),
        "note": "条款级比对需授权全文，当前仅返回元数据级差异与官方来源链接。",
    }


@router.post("/check")
def trigger_check():
    """触发一次官方状态检查（后台执行，前端轮询 stats/results 获取进展）。"""
    return run_standards_check_now()


# ===== 全文下载任务闭环 =====

@router.get("/fulltext-tasks/stages")
def fulltext_task_stages():
    """流程阶段定义（供前端步骤条渲染，单一数据源）。"""
    return {
        "flow": list(fulltext_task.STAGE_FLOW),
        "labels": dict(fulltext_task.STAGE_LABELS),
        "all": list(fulltext_task.ALL_STAGES),
    }


@router.get("/fulltext-tasks/dispatch-progress")
def dispatch_progress():
    """一键派单的后台进度快照（前端轮询用）。"""
    return fulltext_task.get_dispatch_progress()


@router.get("/fulltext-tasks/stats")
def fulltext_task_stats(db: Session = Depends(get_db)):
    """全文下载任务状态统计。含按流程阶段的分布。"""
    result = fulltext_task.task_stats(db)
    rows = (
        db.query(FulltextTask.stage, func.count(FulltextTask.id))
        .group_by(FulltextTask.stage)
        .all()
    )
    result["stage_counts"] = {stage: 0 for stage in fulltext_task.ALL_STAGES}
    for stage, n in rows:
        result["stage_counts"][stage or "pending"] = (
            result["stage_counts"].get(stage or "pending", 0) + n
        )
    return result


@router.get("/fulltext-tasks")
def list_fulltext_tasks(
    status: str | None = None,
    assignee: str | None = None,
    db: Session = Depends(get_db),
):
    """全文下载任务列表，支持按状态/接单方筛选。"""
    q = db.query(FulltextTask)
    if status:
        q = q.filter(FulltextTask.status == status)
    if assignee:
        q = q.filter(FulltextTask.assignee == assignee)
    rows = q.order_by(FulltextTask.id.desc()).all()
    return {"items": [_task_out(t) for t in rows]}


@router.post("/fulltext-tasks/sync")
def sync_fulltext_tasks(db: Session = Depends(get_db)):
    """从『修订』类差异幂等派生下载任务。"""
    return fulltext_task.sync_tasks_from_diffs(db)


@router.post("/fulltext-tasks/clear")
def clear_fulltext_tasks(db: Session = Depends(get_db)):
    """一键清除全部下载任务及关联的 webhook 推送记录。"""
    return change_service.clear_tasks(db)


@router.post("/fulltext-tasks/{task_id}/assign")
def assign_fulltext_task(task_id: int, payload: AssignRequest, db: Session = Depends(get_db)):
    """派单给 workbuddy / deepseek-harness，生成自包含提示词。"""
    try:
        task = fulltext_task.assign_task(db, task_id, payload.assignee)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not task:
        raise HTTPException(404, "任务不存在")
    return _task_out(task)


@router.get("/fulltext-tasks/{task_id}/prompt")
def get_task_prompt(task_id: int, db: Session = Depends(get_db)):
    """获取派单提示词（Markdown 文本），供手动喂给外部 Agent。"""
    task = db.get(FulltextTask, task_id)
    if not task:
        raise HTTPException(404, "任务不存在")
    prompt = task.task_prompt or fulltext_task.build_task_prompt(task)
    return {"task_id": task_id, "target_code": task.target_code, "prompt": prompt}


@router.get("/fulltext-tasks/export")
def export_tasks(assignee: str | None = None, only_pending: bool = True, db: Session = Depends(get_db)):
    """导出一批任务的提示词，拼成可整体喂给 harness 的工单包。"""
    q = db.query(FulltextTask)
    if assignee:
        q = q.filter(FulltextTask.assignee == assignee)
    if only_pending:
        q = q.filter(FulltextTask.status.in_(("pending", "assigned", "downloading")))
    rows = q.order_by(FulltextTask.id).all()
    blocks = [fulltext_task.build_task_prompt(t) for t in rows]
    header = (
        "# 生产工具平台 · 标准全文下载工单包\n\n"
        f"共 {len(rows)} 个任务。每个任务独立执行，完成后按各自提示词中的回填接口交付。\n\n"
        "---\n\n"
    )
    return {"count": len(rows), "content": header + "\n\n---\n\n".join(blocks)}


@router.post("/fulltext-tasks/{task_id}/status")
def set_task_status(task_id: int, payload: StatusRequest, db: Session = Depends(get_db)):
    """Agent 汇报进度：下载中 / 失败 / 取消。"""
    try:
        task = fulltext_task.set_task_status(db, task_id, payload.status, payload.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not task:
        raise HTTPException(404, "任务不存在")
    return _task_out(task)


@router.post("/fulltext-tasks/{task_id}/complete-by-path")
def complete_task_by_path(task_id: int, payload: CompleteByPathRequest, db: Session = Depends(get_db)):
    """回填方式 A：指定 Agent 已下载的 PDF 本地路径。"""
    try:
        task = fulltext_task.complete_task(db, task_id, payload.file_path)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _task_out(task)


@router.post("/fulltext-tasks/{task_id}/complete")
async def complete_task_upload(
    task_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """回填方式 B：上传 PDF 文件。先落临时文件再交给服务层校验入库。"""
    suffix = Path(file.filename or "").suffix.lower() or ".pdf"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            content = await file.read()
            tmp.write(content)
            tmp_path = tmp.name
        task = fulltext_task.complete_task(db, task_id, tmp_path, original_name=file.filename)
        return _task_out(task)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    finally:
        if tmp_path and Path(tmp_path).exists():
            Path(tmp_path).unlink()


# ===== Webhook 自动派单 =====

@router.get("/dispatch/config")
def dispatch_config():
    """查看当前派单配置（webhook 地址、自动开关、默认接单方）。"""
    return {
        "dispatch_auto_enabled": settings.dispatch_auto_enabled,
        "dispatch_default_assignee": settings.dispatch_default_assignee,
        "dispatch_webhook_url": settings.dispatch_webhook_url,
        "webhook_configured": bool(settings.dispatch_webhook_url),
        "webhook_mock_url": settings.webhook_mock_url,
        "dispatch_webhook_timeout": settings.dispatch_webhook_timeout,
    }


@router.post("/fulltext-tasks/dispatch-all")
def dispatch_all(payload: DispatchAllRequest | None = None, db: Session = Depends(get_db)):
    """一键全部派单：后台逐单派发，前端轮询 /dispatch-progress 看逐单阶段跳动。

    保留 legacy=true 查询参数可切回旧的同步派单（返回逐条明细），便于兼容脚本。
    """
    try:
        who = (payload.assignee if payload else None) or settings.dispatch_default_assignee
        return fulltext_task.start_dispatch_all(who)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/fulltext-tasks/{task_id}/dispatch")
def dispatch_one(task_id: int, payload: AssignRequest, db: Session = Depends(get_db)):
    """派单单个任务并立即推送 webhook。"""
    try:
        from app.services.fulltext_task import _assign_and_dispatch
        task = db.get(FulltextTask, task_id)
        if not task:
            raise HTTPException(404, "任务不存在")
        return _assign_and_dispatch(db, task, payload.assignee)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/webhook/deliveries")
def webhook_deliveries(limit: int = 50, db: Session = Depends(get_db)):
    """webhook 推送记录（最近 N 条）。"""
    rows = dispatcher.delivery_history(db, limit=min(limit, 200))
    return {
        "items": [
            {
                "id": r.id,
                "task_id": r.task_id,
                "event": r.event,
                "target_url": r.target_url,
                "status": r.status,
                "http_status": r.http_status,
                "error": r.error,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    }


@router.post("/webhook/test")
def webhook_test(payload: WebhookTestRequest, db: Session = Depends(get_db)):
    """向指定地址推送一条测试事件，验证 webhook 连通性。"""
    task = db.query(FulltextTask).order_by(FulltextTask.id).first()
    if not task:
        # 没有任务时用一条伪任务构造 payload，仅测连通
        from app.models.standard import FulltextTask as FT
        dummy = FT(
            id=0,
            standard_code="TEST-0000",
            target_code="TEST-0000",
            standard_name="Webhook 连通性测试",
            category="TEST",
            source_url=None,
            status="assigned",
            assignee="workbuddy",
            task_prompt="这是一条 webhook 连通性测试事件，无需下载。",
        )
        rec = dispatcher.deliver(db, dummy, event="webhook.test", webhook_url=payload.webhook_url)
    else:
        rec = dispatcher.deliver(db, task, event="webhook.test", webhook_url=payload.webhook_url)
    return {
        "status": rec.status,
        "http_status": rec.http_status,
        "error": rec.error,
        "target_url": rec.target_url,
    }


@router.post("/webhook/mock")
async def webhook_mock(request: Request):
    """内置 mock 接收端：记录收到的 payload 并返回成功，供端到端自测。"""
    body: dict[str, Any] = await request.json()
    return dispatcher.mock_receive(body)


@router.get("/webhook/mock/history")
def webhook_mock_history():
    """查看内置 mock 接收端最近收到的推送。"""
    items = dispatcher.mock_history()
    return {"count": len(items), "items": items}


@router.delete("/webhook/mock/history")
def webhook_mock_clear():
    """清空内置 mock 接收端记录。"""
    dispatcher.clear_mock()
    return {"cleared": True}
