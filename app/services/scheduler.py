"""定时任务调度（APScheduler）。"""
import logging
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.database import SessionLocal
from app.models.task import ScheduledTask, TaskRun
from app.services.crawler import check_standards

logger = logging.getLogger(__name__)

TASK_CODE_STANDARDS_CHECK = "standards_check"
JOB_ID_STANDARDS_CHECK = "standards_check"

scheduler = BackgroundScheduler(timezone=ZoneInfo(settings.timezone))


def _record_run_start(db, task_code: str) -> int:
    run = TaskRun(task_code=task_code, status="running", started_at=datetime.now())
    db.add(run)
    task = db.query(ScheduledTask).filter_by(code=task_code).first()
    if task:
        task.last_run_at = datetime.now()
    db.commit()
    return run.id


def _finish_run(run_id: int, status: str, message: str, result: dict | None = None) -> None:
    db = SessionLocal()
    try:
        run = db.get(TaskRun, run_id)
        if run:
            run.status = status
            run.message = message
            run.result = result
            run.finished_at = datetime.now()
            db.commit()
    finally:
        db.close()


def _run_standards_check() -> None:
    db = SessionLocal()
    run_id = _record_run_start(db, TASK_CODE_STANDARDS_CHECK)
    db.close()
    try:
        result = check_standards()
        _finish_run(
            run_id,
            "success",
            f"检查完成：共 {result.get('total', 0)} 项，变更 {result.get('changed', 0)} 项。",
            result,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("标准库定期检查失败")
        _finish_run(run_id, "failed", f"检查失败：{exc}")


def start_scheduler() -> None:
    if not settings.scheduler_enabled:
        logger.info("调度器未启用（PT_SCHEDULER_ENABLED=false）")
        return
    if scheduler.running:
        return
    scheduler.add_job(
        _run_standards_check,
        IntervalTrigger(days=settings.standards_check_interval_days),
        id=JOB_ID_STANDARDS_CHECK,
        name="标准库定期检查",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("调度器已启动：标准库检查每 %d 天执行一次", settings.standards_check_interval_days)


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


def run_standards_check_now() -> dict:
    threading.Thread(target=_run_standards_check, daemon=True).start()
    return {"status": "started", "message": "已触发标准库检查"}


def get_next_run(job_id: str = JOB_ID_STANDARDS_CHECK):
    job = scheduler.get_job(job_id)
    if job and job.next_run_time:
        return job.next_run_time
    return None
