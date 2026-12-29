"""定时任务相关 Pydantic Schema。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ScheduledTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    description: str | None = None
    trigger_type: str
    interval_days: int
    cron_expr: str | None = None
    enabled: bool
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_at: datetime


class TaskRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_code: str
    status: str
    message: str | None = None
    result: dict | None = None
    started_at: datetime
    finished_at: datetime | None = None
