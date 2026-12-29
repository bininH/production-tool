"""生产工具相关 Pydantic Schema。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ToolOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    category: str
    description: str | None = None
    icon: str | None = None
    version: str
    status: str
    sort_order: int
    created_at: datetime
    updated_at: datetime


class ToolCreate(BaseModel):
    code: str
    name: str
    category: str
    description: str | None = None
    icon: str | None = None
    sort_order: int = 0
