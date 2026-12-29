"""模拟量扰动试验接口。

流程：上传原始记录（PDF/MD）→ 后台 OCR/解析 → 系统名称确认与规则判定 →
趋势图匹配预览/补选 → 后台生成报告 → 下载/删除报告。
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from app.services import analog_service

router = APIRouter(prefix="/api/analog", tags=["analog"])


class ConfirmBody(BaseModel):
    """系统名称确认与判定参数。"""

    upload_id: str
    names: list[str] | None = None
    heater_type: str = "卧式"
    unit: str | None = None


class MatchBody(BaseModel):
    """趋势图匹配预览参数。"""

    upload_id: str
    picture_dir: str
    names: list[str] | None = None
    heater_type: str = "卧式"
    unit: str | None = None
    manual_figures: list[dict[str, Any]] | None = None
    picture_map: dict[str, Any] | None = None


class GenerateBody(BaseModel):
    """报告生成参数。"""

    upload_id: str
    names: list[str] | None = None
    heater_type: str = "卧式"
    unit: str | None = None
    use_pictures: bool = True
    picture_dir: str | None = None
    manual_figures: list[dict[str, Any]] | None = None
    picture_map: dict[str, Any] | None = None


@router.get("/meta")
def get_meta():
    """模板状态、默认机组与加热器型式、作业指导书规则来源。"""
    return analog_service.meta()


@router.post("/parse")
async def parse_record(file: UploadFile = File(...)):
    """上传原始记录（PDF 或结构化 Markdown），后台执行 OCR 与解析。"""
    content = await file.read()
    try:
        return analog_service.start_parse(file.filename or "", content)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    """轮询后台任务（解析/生成）状态与日志。"""
    job = analog_service.job_status(job_id)
    if job is None:
        raise HTTPException(404, "任务不存在或已过期")
    return job


@router.get("/lookup")
def lookup(
    name: str = Query(..., description="系统名称"),
    unit: str = Query("", description="扰动量单位（用于 t/h 统称判定）"),
):
    """按系统名称实时检索规则与品质标准。"""
    try:
        return analog_service.lookup_name(name, unit)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/confirm")
def confirm(body: ConfirmBody):
    """确认系统名称并返回指导书判定与调节品质预览。"""
    try:
        return analog_service.confirm(
            body.upload_id, body.names, body.heater_type, body.unit,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/pictures")
def list_pictures(dir: str = Query(..., description="趋势图文件夹绝对路径")):
    """列出趋势图文件夹内的图片文件名。"""
    try:
        return analog_service.picture_files(dir)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/match")
def match(body: MatchBody):
    """趋势图自动匹配预览（识别清单、附图计划、缺图工况）。"""
    try:
        return analog_service.match_preview(
            body.upload_id,
            body.picture_dir,
            names=body.names,
            heater_type=body.heater_type,
            unit=body.unit,
            manual_figures=body.manual_figures,
            picture_map=body.picture_map,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/generate")
def generate(body: GenerateBody):
    """启动后台报告生成任务。"""
    try:
        return analog_service.start_generate(body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/runs")
def list_runs():
    """已生成报告列表。"""
    return {"items": analog_service.list_runs()}


@router.get("/runs/{run_id}/files")
def list_run_files(run_id: str):
    """某次报告的全部产物文件。"""
    try:
        return {"run_id": run_id, "files": analog_service.run_files(run_id)}
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get("/runs/{run_id}/download")
def download_run_file(run_id: str, path: str = Query(..., description="产物相对路径")):
    """下载某次报告的单个产物文件。"""
    target = analog_service.file_path(run_id, path)
    if target is None:
        raise HTTPException(404, "文件不存在")
    return FileResponse(target, filename=target.name)


@router.get("/runs/{run_id}/zip")
def download_run_zip(run_id: str):
    """把某次报告的全部产物打包为 zip 下载。"""
    try:
        data = analog_service.zip_bytes(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    fname = f"模拟量扰动报告_{run_id}.zip"
    headers = {
        "Content-Disposition": (
            f"attachment; filename=analog_report_{run_id}.zip; "
            f"filename*=UTF-8''{quote(fname)}"
        )
    }
    return Response(content=data, media_type="application/zip", headers=headers)


@router.delete("/runs/{run_id}")
def delete_run(run_id: str):
    """删除单次报告。"""
    if not analog_service.delete_run(run_id):
        raise HTTPException(404, "报告不存在或无法删除")
    return {"ok": True, "run_id": run_id}


@router.delete("/runs")
def clear_runs():
    """一键删除全部报告。"""
    ok, fail = analog_service.clear_runs()
    return {"ok": ok, "fail": fail}
