"""文件系统接口：本机目录浏览/原生弹窗 + 云端浏览器上传文件夹。"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.config import settings
from app.services import fs_service

router = APIRouter(prefix="/api/fs", tags=["fs"])

MAX_TOTAL_BYTES = 300 * 1024 * 1024
MAX_FILE_BYTES = 80 * 1024 * 1024
BLOCKED_EXT = {".exe", ".dll", ".bat", ".cmd", ".sh", ".ps1", ".msi", ".com", ".scr"}


class PickFolderBody(BaseModel):
    """弹出系统文件夹选择窗口的请求体。"""

    initial: str | None = ""


@router.get("/browse")
def browse(path: str = Query("", description="要浏览的文件夹绝对路径；留空返回此电脑视图")):
    """列出本机目录；云端仅允许浏览 data 目录并提示改用上传。"""
    if os.name != "nt" or settings.cloud_mode:
        return {
            "path": "",
            "parent": None,
            "items": [],
            "cloud": True,
            "message": "云端模式不支持浏览服务器目录，请使用「上传文件夹」按钮上传本机文件",
        }
    try:
        return fs_service.browse(path)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except OSError as exc:
        raise HTTPException(400, str(exc))


@router.post("/pick-folder")
def pick_folder(body: PickFolderBody | None = None):
    """在本机弹出系统文件夹选择窗口，返回用户选中的绝对路径。"""
    initial = body.initial if body is not None else ""
    try:
        return fs_service.pick_folder_native(initial)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"弹出文件夹选择窗口失败：{exc}")


@router.post("/upload-folder")
async def upload_folder(
    files: list[UploadFile] = File(...),
    paths: str = Form(""),
):
    """云端模式：浏览器上传整个文件夹/多文件，返回服务端目录供业务流程使用。"""
    try:
        rels = json.loads(paths) if paths else []
    except json.JSONDecodeError:
        rels = []
    if not isinstance(rels, list) or len(rels) != len(files):
        rels = [f.filename or f"file_{i}" for i, f in enumerate(files)]

    batch = settings.data_dir / "cloud_uploads" / uuid.uuid4().hex[:12]
    batch.mkdir(parents=True, exist_ok=True)
    root = batch.resolve()
    total = 0
    saved = 0
    for upload, rel in zip(files, rels):
        rel_norm = str(rel or "").replace("\\", "/").lstrip("/")
        parts = [p for p in rel_norm.split("/") if p and p not in (".", "..")]
        if not parts:
            continue
        target = (batch.joinpath(*parts)).resolve()
        if root not in target.parents and target != root:
            continue
        if target.suffix.lower() in BLOCKED_EXT:
            continue
        content = await upload.read()
        if len(content) > MAX_FILE_BYTES:
            raise HTTPException(413, f"单文件超过 80 MB：{target.name}")
        total += len(content)
        if total > MAX_TOTAL_BYTES:
            raise HTTPException(413, "本次上传总量超过 300 MB，请分批上传")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        saved += 1
    if saved == 0:
        raise HTTPException(400, "未收到可用文件")
    return {
        "native": False,
        "cloud": True,
        "path": str(batch),
        "files": saved,
        "bytes": total,
    }
