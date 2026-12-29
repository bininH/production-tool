"""仪表盘聚合接口。"""
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.standard import Standard
from app.models.task import ScheduledTask, TaskRun
from app.models.tool import Tool
from app.schemas.task import TaskRunOut

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    standards_total = db.query(func.count(Standard.id)).scalar() or 0
    standards_current = (
        db.query(func.count(Standard.id)).filter(Standard.status == "现行").scalar() or 0
    )
    standards_obsolete = (
        db.query(func.count(Standard.id)).filter(Standard.status == "作废").scalar() or 0
    )
    tools_total = db.query(func.count(Tool.id)).scalar() or 0
    tools_available = (
        db.query(func.count(Tool.id)).filter(Tool.status == "available").scalar() or 0
    )
    tasks_total = db.query(func.count(ScheduledTask.id)).scalar() or 0

    recent_runs = db.query(TaskRun).order_by(TaskRun.started_at.desc()).limit(8).all()
    return {
        "standards": {
            "total": standards_total,
            "current": standards_current,
            "obsolete": standards_obsolete,
        },
        "tools": {"total": tools_total, "available": tools_available},
        "tasks": {"total": tasks_total},
        "recent_runs": [TaskRunOut.model_validate(r).model_dump() for r in recent_runs],
    }
