"""标准库接口。"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.database import get_db
from app.models.standard import Standard, StandardDiff, StandardVersion
from app.schemas.standard import (
    FileScanRequest,
    StandardCreate,
    StandardDiffOut,
    StandardsImportRequest,
    StandardOut,
    StandardVersionOut,
)
from app.services import file_sync, importer
from app.services.scheduler import run_standards_check_now

router = APIRouter(prefix="/api/standards", tags=["standards"])


@router.get("")
def list_standards(
    category: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    skip: int = 0,
    limit: int = Query(200, le=1000),
    db: Session = Depends(get_db),
):
    q = db.query(Standard)
    if category:
        q = q.filter(Standard.category == category)
    if status:
        q = q.filter(Standard.status == status)
    if keyword:
        kw = f"%{keyword}%"
        q = q.filter(or_(Standard.code.ilike(kw), Standard.name.ilike(kw)))
    total = q.count()
    items = q.order_by(Standard.code).offset(skip).limit(limit).all()
    return {"total": total, "items": [StandardOut.model_validate(i).model_dump() for i in items]}


@router.post("/check")
def trigger_check():
    """立即触发一次标准库检查（异步后台执行）。"""
    return run_standards_check_now()


@router.post("/scan-files")
def scan_files(payload: FileScanRequest | None = None, db: Session = Depends(get_db)):
    """检测数据目录里的标准文件变化，把校验和同步回标准库。

    只读检测，不修改/删除任何文件。返回被替换、新增候选、旧版副本、缺失清单。
    """
    directory = payload.directory if payload and payload.directory else None
    try:
        return file_sync.scan_and_sync(db, directory=directory)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/import-candidates")
def import_candidates(payload: FileScanRequest | None = None, db: Session = Depends(get_db)):
    """把检测到的新文件导入标准库（按编号去重）；codes 为空则导入全部候选。"""
    directory = payload.directory if payload and payload.directory else None
    codes = payload.codes if payload else None
    try:
        return file_sync.import_candidates(db, directory=directory, codes=codes)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/import")
def import_standards(payload: StandardsImportRequest | None = None, db: Session = Depends(get_db)):
    """把一个目录中的标准 PDF 导入标准库（按标准编号幂等去重）。"""
    source = (payload.source_dir if payload and payload.source_dir else None) or str(
        settings.standards_source_dir
    )
    copy_files = payload.copy_files if payload else True
    try:
        return importer.import_directory(source, copy_files=copy_files, db=db)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/{standard_id}/file")
def get_standard_file(standard_id: int, download: bool = False, db: Session = Depends(get_db)):
    """在线预览（默认）或下载标准文件。"""
    std = db.get(Standard, standard_id)
    if not std:
        raise HTTPException(404, "标准不存在")
    if not std.file_path:
        raise HTTPException(404, "该标准未关联本地文件")
    file_path = Path(std.file_path)
    if not file_path.is_absolute():
        file_path = BASE_DIR / file_path
    file_path = file_path.resolve()
    if not file_path.is_file():
        raise HTTPException(404, f"标准文件不存在：{file_path}")
    media_type = "application/pdf" if file_path.suffix.lower() == ".pdf" else "application/octet-stream"
    return FileResponse(
        file_path,
        media_type=media_type,
        filename=file_path.name,
        content_disposition_type="attachment" if download else "inline",
    )


@router.get("/{standard_id}")
def get_standard(standard_id: int, db: Session = Depends(get_db)):
    std = db.get(Standard, standard_id)
    if not std:
        raise HTTPException(404, "标准不存在")
    return StandardOut.model_validate(std).model_dump()


@router.post("", status_code=201)
def create_standard(payload: StandardCreate, db: Session = Depends(get_db)):
    if db.query(Standard).filter(Standard.code == payload.code).first():
        raise HTTPException(409, f"标准 {payload.code} 已存在")
    std = Standard(**payload.model_dump())
    db.add(std)
    db.commit()
    db.refresh(std)
    return StandardOut.model_validate(std).model_dump()


@router.get("/{standard_id}/versions")
def list_versions(standard_id: int, db: Session = Depends(get_db)):
    std = db.get(Standard, standard_id)
    if not std:
        raise HTTPException(404, "标准不存在")
    items = (
        db.query(StandardVersion)
        .filter(StandardVersion.standard_code == std.code)
        .order_by(StandardVersion.created_at.desc())
        .all()
    )
    return {"items": [StandardVersionOut.model_validate(i).model_dump() for i in items]}


@router.get("/{standard_id}/diffs")
def list_diffs(standard_id: int, db: Session = Depends(get_db)):
    std = db.get(Standard, standard_id)
    if not std:
        raise HTTPException(404, "标准不存在")
    items = (
        db.query(StandardDiff)
        .filter(StandardDiff.standard_code == std.code)
        .order_by(StandardDiff.created_at.desc())
        .all()
    )
    return {"items": [StandardDiffOut.model_validate(i).model_dump() for i in items]}
