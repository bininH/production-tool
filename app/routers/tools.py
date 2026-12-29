"""生产工具接口。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.tool import Tool
from app.schemas.tool import ToolOut

router = APIRouter(prefix="/api/tools", tags=["tools"])


@router.get("")
def list_tools(db: Session = Depends(get_db)):
    items = db.query(Tool).order_by(Tool.sort_order).all()
    return {"items": [ToolOut.model_validate(i).model_dump() for i in items]}


@router.get("/{code}")
def get_tool(code: str, db: Session = Depends(get_db)):
    tool = db.query(Tool).filter(Tool.code == code).first()
    if not tool:
        raise HTTPException(404, "工具不存在")
    return ToolOut.model_validate(tool).model_dump()
