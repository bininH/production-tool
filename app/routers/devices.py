"""设备库接口：金山文档仪器台账的最新年度设备快照。

提供统计概览、设备列表（筛选/搜索）、手动同步（拉取在线台账最新年份）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import device_service

router = APIRouter(prefix="/api/devices", tags=["devices"])


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    """设备库统计概览（总数、状态/类别/位置分布、最新年份、同步时间）。"""
    return device_service.get_stats(db)


@router.get("")
def list_devices(
    search: str = Query("", description="名称/编码/型号/厂家/位置/类别关键字"),
    status: str = Query("", description="状态筛选：在用/停用/移交"),
    category: str = Query("", description="类别筛选"),
    due_soon_only: bool = Query(False, description="仅显示1个月内待送检设备"),
    limit: int = Query(500, ge=1, le=2000),
    db: Session = Depends(get_db),
):
    """设备列表，支持关键字、状态、类别、待送检筛选；待送检设备优先排前。"""
    items = device_service.query_devices(
        db, search=search, status=status, category=category,
        due_soon_only=due_soon_only, limit=limit,
    )
    return {"items": items, "total": len(items)}


@router.post("/sync")
def sync(db: Session = Depends(get_db)):
    """从金山文档拉取最新年度台账并刷新设备库。

    CLI/Token 不可用时回退到本地缓存，并在响应中标注 fallback。
    """
    try:
        result = device_service.sync_from_kdocs(db)
        result["fallback"] = False
        return result
    except Exception as exc:  # noqa: BLE001 - 任何同步异常都降级到缓存
        cache = device_service.seed_from_cache(db)
        if cache.get("total", 0) == 0:
            raise HTTPException(status_code=502, detail=f"金山文档同步失败且无本地缓存：{exc}")
        return {
            "year": cache.get("year", ""),
            "total": cache.get("total", 0),
            "synced_at": cache.get("synced_at", ""),
            "source": "cache",
            "fallback": True,
            "error": str(exc)[:300],
        }
