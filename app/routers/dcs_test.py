"""DCS 性能试验接口（SOE 性能测试为首个子模块）。"""
from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.config import settings
from app.services import soe_report

router = APIRouter(prefix="/api/dcs", tags=["dcs-test"])

# 允许上传的图片扩展名
ALLOWED_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff"}


@router.get("/soe/template")
def soe_template():
    """SOE 模板信息：分类规则、附图尺寸、原试验时间。"""
    return soe_report.template_info()


@router.post("/soe/classify-preview")
async def classify_preview(files: list[UploadFile] = File(...)):
    """仅上传并预览图片分类结果，不生成报告。"""
    saved = _save_uploads(files)
    try:
        classified = soe_report.classify_images(saved)
        return {
            "total": len(saved),
            "groups": {
                key: [
                    {"name": p.name, "size": p.stat().st_size}
                    for p in paths
                ]
                for key, paths in classified.items()
            },
            "counts": {key: len(paths) for key, paths in classified.items()},
        }
    finally:
        # 预览用的临时文件在生成时无需保留；这里不删，由生成接口复用同一批上传
        pass


@router.post("/soe/generate")
async def generate_soe_report(
    files: list[UploadFile] = File(...),
    test_date: str = Form(""),
    output_name: str = Form(""),
):
    """上传图片 + 试验日期，生成 SOE 报告并入库（落盘）。"""
    if not files:
        raise HTTPException(400, "请至少上传一张图片")
    if not test_date:
        raise HTTPException(400, "请选择试验日期")

    saved = _save_uploads(files)
    try:
        classified = soe_report.classify_images(saved)
        result = soe_report.generate_report(
            images=classified,
            test_date=test_date,
            output_name=output_name or None,
        )
        result["uploaded"] = [
            {"name": p.name, "size": p.stat().st_size} for p in saved
        ]
        result["classification"] = {
            key: [p.name for p in paths] for key, paths in classified.items()
        }
        return result
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"生成报告失败：{e}")


def _cleanup_old_uploads(upload_dir: Path, max_age_seconds: int = 86400) -> None:
    """清理超过 1 天的上传临时批次目录，避免失败请求长期堆积。"""
    now = time.time()
    if not upload_dir.exists():
        return
    for d in upload_dir.iterdir():
        if not d.is_dir():
            continue
        try:
            if now - d.stat().st_mtime > max_age_seconds:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _save_uploads(files: list[UploadFile]) -> list[Path]:
    """把上传文件保存到临时目录，返回路径列表（文件名保留，冲突加短前缀）。"""
    upload_dir = settings.dcs_upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_old_uploads(upload_dir)
    # 每次上传用独立子目录，避免同名覆盖与串批
    batch = upload_dir / uuid.uuid4().hex[:8]
    batch.mkdir(parents=True, exist_ok=True)
    saved = []
    for f in files:
        name = Path(f.filename or "upload").name
        if Path(name).suffix.lower() not in ALLOWED_EXT:
            continue  # 忽略非图片文件
        target = batch / name
        with target.open("wb") as out:
            shutil.copyfileobj(f.file, out)
        saved.append(target)
    if not saved:
        raise HTTPException(400, "上传文件中没有可识别的图片（png/jpg/jpeg/bmp/gif/tif）")
    return saved


@router.get("/soe/reports")
def list_soe_reports():
    """已生成的 SOE 报告列表。"""
    report_dir = settings.dcs_report_dir
    report_dir.mkdir(parents=True, exist_ok=True)
    items = []
    for p in sorted(report_dir.glob("*.docx"), key=lambda x: x.stat().st_mtime, reverse=True):
        st = p.stat()
        items.append({
            "name": p.name,
            "size": st.st_size,
            "modified": st.st_mtime,
        })
    return {"items": items}


@router.get("/soe/reports/{name}/download")
def download_soe_report(name: str):
    """下载指定 SOE 报告。"""
    report_dir = settings.dcs_report_dir.resolve()
    target = (report_dir / name).resolve()
    if not str(target).startswith(str(report_dir)) or not target.is_file():
        raise HTTPException(404, "报告不存在")
    return FileResponse(
        str(target),
        filename=name,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@router.delete("/soe/reports/{name}")
def delete_soe_report(name: str):
    report_dir = settings.dcs_report_dir.resolve()
    target = (report_dir / name).resolve()
    if not str(target).startswith(str(report_dir)) or not target.is_file():
        raise HTTPException(404, "报告不存在")
    target.unlink()
    return {"deleted": name}
