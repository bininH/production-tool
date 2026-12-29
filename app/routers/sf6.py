"""SF6 气体密度继电器校验证书生成接口。

流程：上传 PDF → OCR+解析返回字段预览 → 确认参数并生成 → 下载/删除报告。
"""
from __future__ import annotations

import shutil
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import settings
from app.services import kdocs_auth, sf6_service

router = APIRouter(prefix="/api/sf6", tags=["sf6"])

ALLOWED_EXT = {".pdf"}


def _kdocs_available() -> bool:
    """客户端存在且已完成金山文档授权时启用云登记（云端/本机一致）。"""
    st = kdocs_auth.status()
    return bool(st.get("cli_available") and st.get("authenticated"))


@router.get("/meta")
def get_meta():
    """模板状态、签名名单、云配置、默认参数。"""
    return {
        "template_ready": sf6_service.template_ready(),
        "cloud_available": _kdocs_available(),
        "signatures": sf6_service.scan_signatures(),
        "signature_labels": sf6_service.SIGNATURE_LABELS,
        "cloud": sf6_service.cloud_config(),
        "defaults": {
            "cal_date": date.today().isoformat(),
            "approve_date": date.today().isoformat(),
            "cert_year": str(date.today().year),
            "cert_start": "279",
        },
    }


@router.post("/parse")
async def parse_pdf(file: UploadFile = File(...)):
    """上传 PDF，OCR 识别并解析出记录字段（供前端预览/编辑）。"""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, "仅支持 PDF 文件")
    upload_dir = settings.sf6_upload_dir
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved = upload_dir / f"{uuid.uuid4().hex}{ext}"
    try:
        content = await file.read()
        saved.write_bytes(content)
        md = sf6_service.ocr_pdf(saved)
        records = sf6_service.parse_records(md)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"识别失败：{exc}")
    finally:
        try:
            saved.unlink(missing_ok=True)
        except OSError:
            pass
    return {"records": records, "count": len(records)}


class ParseTextBody(BaseModel):
    """已识别的结构化文本/Markdown。"""

    text: str


@router.post("/parse-text")
def parse_text(body: ParseTextBody):
    """云端无 OCR CLI：直接提交已识别的结构化文本/Markdown，解析 14 项字段。"""
    try:
        records = sf6_service.parse_records(body.text)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"文本解析失败：{exc}")
    return {"records": records, "count": len(records)}


@router.get("/cert-preview")
def cert_preview(year: str, start: str, count: int = 1):
    """预览本次将生成的证书编号。"""
    try:
        return {"numbers": sf6_service.cert_preview(year, start, count)}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/generate")
def generate(payload: dict[str, Any]):
    """按记录与参数生成证书并合并。

    payload: records, cal_date, approve_date, cert_year, cert_start,
             commission, signatures{role:name}, register_cloud, cloud_people.
    """
    records = payload.get("records")
    if not isinstance(records, list) or not records:
        raise HTTPException(422, "记录为空，请先上传 PDF 解析")
    try:
        result = sf6_service.generate(
            records=records,
            cal_iso=payload.get("cal_date", ""),
            approve_iso=payload.get("approve_date", ""),
            cert_year=payload.get("cert_year", ""),
            cert_start=payload.get("cert_start", ""),
            commission=payload.get("commission", ""),
            signatures=payload.get("signatures") or {},
            register_cloud=bool(payload.get("register_cloud", False)),
            cloud_people=payload.get("cloud_people") or {},
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except RuntimeError as exc:
        raise HTTPException(500, str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"生成失败：{exc}")
    return result


@router.get("/reports")
def list_reports():
    """已生成报告列表。"""
    return {"items": sf6_service.list_reports()}


@router.get("/reports/{name}/download")
def download_report(name: str):
    """下载单份报告。"""
    p = sf6_service.report_path(name)
    if p is None:
        raise HTTPException(404, "报告不存在")
    return FileResponse(p, filename=name)


@router.delete("/reports/{name}")
def delete_report(name: str):
    """删除单份报告。"""
    if not sf6_service.delete_report(name):
        raise HTTPException(404, "报告不存在或无法删除")
    return {"ok": True, "name": name}


@router.delete("/reports")
def clear_reports():
    """一键删除全部报告。"""
    ok, fail = sf6_service.clear_reports()
    return {"ok": ok, "fail": fail}


@router.get("/cloud-config")
def get_cloud_config():
    """读取当前云登记配置。"""
    return sf6_service.cloud_config()
