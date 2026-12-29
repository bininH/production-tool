"""定时任务接口。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.task import ScheduledTask, TaskRun
from app.schemas.task import ScheduledTaskOut, TaskRunOut
from app.services import scheduler as scheduler_service

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.get("")
def list_tasks(db: Session = Depends(get_db)):
    tasks = db.query(ScheduledTask).all()
    out = []
    for t in tasks:
        d = ScheduledTaskOut.model_validate(t).model_dump()
        if t.code == scheduler_service.TASK_CODE_STANDARDS_CHECK:
            d["next_run_at"] = scheduler_service.get_next_run()
        out.append(d)
    return {"items": out}


@router.post("/{code}/run")
def run_task(code: str, db: Session = Depends(get_db)):
    task = db.query(ScheduledTask).filter(ScheduledTask.code == code).first()
    if not task:
        raise HTTPException(404, "任务不存在")
    if code == scheduler_service.TASK_CODE_STANDARDS_CHECK:
        return scheduler_service.run_standards_check_now()
    raise HTTPException(400, f"任务 {code} 暂不支持手动触发")


@router.get("/{code}/runs")
def list_runs(code: str, db: Session = Depends(get_db)):
    items = (
        db.query(TaskRun)
        .filter(TaskRun.task_code == code)
        .order_by(TaskRun.started_at.desc())
        .limit(50)
        .all()
    )
    return {"items": [TaskRunOut.model_validate(i).model_dump() for i in items]}
