"""火电一次调频全流程接口。

流程：提交运行配置（multipart：JSON payload + 可选模板/死区图片）
→ 后台任务执行（TK2 -> data/图 -> 指标 -> Word 报告）
→ 轮询任务状态/日志 → 下载或删除报告文件。
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.config import settings
from app.services import frequency_service

router = APIRouter(prefix="/api/frequency", tags=["frequency"])

TEMPLATE_EXT = {".docx"}
IMAGE_EXT = {".bmp", ".png", ".jpg", ".jpeg"}


@router.get("/defaults")
def get_defaults():
    """默认参数、可选控制方式、死区档位、7 类检索词与模板状态。"""
    return frequency_service.defaults()


async def _save_upload(file: UploadFile, allowed_ext: set[str], label: str) -> Path:
    """把上传的可选文件保存到独立批次目录，返回落盘路径。"""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in allowed_ext:
        raise HTTPException(400, f"{label}格式不支持：{ext or '无后缀'}")
    batch = settings.frequency_upload_dir / uuid.uuid4().hex[:8]
    batch.mkdir(parents=True, exist_ok=True)
    target = batch / Path(file.filename or f"upload{ext}").name
    content = await file.read()
    if not content:
        raise HTTPException(400, f"{label}内容为空")
    target.write_bytes(content)
    return target


@router.post("/run")
async def start_run(
    payload: str = Form(...),
    template: UploadFile | None = File(None),
    deadzone_pic: UploadFile | None = File(None),
):
    """提交全流程运行任务，立即返回 job_id，前端轮询 /jobs/{job_id}。"""
    try:
        cfg = json.loads(payload)
    except json.JSONDecodeError:
        raise HTTPException(422, "运行参数不是有效 JSON")
    if not isinstance(cfg, dict):
        raise HTTPException(422, "运行参数格式错误")

    frequency_service.cleanup_old_uploads()
    template_path = None
    dz_path = None
    try:
        if template is not None and template.filename:
            template_path = await _save_upload(template, TEMPLATE_EXT, "Word 模板")
        if deadzone_pic is not None and deadzone_pic.filename:
            dz_path = await _save_upload(deadzone_pic, IMAGE_EXT, "死区验证附图")
        return frequency_service.start_run(
            cfg, template_path=template_path, deadzone_pic_path=dz_path,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"启动失败：{exc}")


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    """查询任务状态、实时日志与结果摘要。"""
    job = frequency_service.job_status(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在或已过期")
    return job


@router.get("/reports")
def list_reports():
    """已生成报告文件列表（docx/xlsx）。"""
    return {"items": frequency_service.list_reports()}


@router.get("/reports/{name}/download")
def download_report(name: str):
    """下载指定报告文件。"""
    target = frequency_service.report_path(name)
    if target is None:
        raise HTTPException(404, "报告不存在")
    return FileResponse(str(target), filename=name)


@router.delete("/reports")
def clear_reports():
    """一键删除全部报告文件。"""
    ok, fail = frequency_service.clear_reports()
    return {"ok": ok, "fail": fail}


@router.delete("/reports/{name}")
def delete_report(name: str):
    """删除单份报告文件。"""
    if not frequency_service.delete_report(name):
        raise HTTPException(404, "报告不存在或无法删除")
    return {"deleted": name}
