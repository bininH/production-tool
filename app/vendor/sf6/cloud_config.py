"""金山文档台账目标配置：持久化“当前填写的云表格”，支持更换并设为默认。

设计要点：
- 配置存为程序目录（源码/便携版 exe 同目录）下的 cloud_config.json。
- 首次运行或文件缺失时回退到内置默认（用户 2026-12-20 提供的台账）。
- 更换工具（更换金山文档.py）写入本配置；cloud_log 每次读取，实现“更换后设为默认”。
- 只依赖标准库， portable 不可用（源码直跑）时回退到脚本目录。
"""
from __future__ import annotations

import json
from pathlib import Path

# 内置默认（用户最初提供的《热工仪表校验报告编号记录（2026）》）
DEFAULT_CONFIG: dict = {
    "doc_url": "https://www.kdocs.cn/l/cqE3WQOoAvEG",
    "file_id": "Hnr4mxoFfxMxHRGH4aMn1xvWjzrDR254A",
    "worksheet_id": 1,
    "first_data_row": 2,
    "last_data_row": 38,
    "sheet_name": "热工仪表校验(2026)",
    "updated_at": "",
}

CONFIG_NAME = "cloud_config.json"


def app_dir() -> Path:
    """返回程序所在目录：优先 portable.app_dir()，否则脚本目录。"""
    try:
        from portable import app_dir as _app_dir
        return _app_dir()
    except Exception:
        return Path(__file__).resolve().parent


def config_path() -> Path:
    """返回配置文件路径（程序目录下的 cloud_config.json）。"""
    return app_dir() / CONFIG_NAME


def load_config() -> dict:
    """读取当前配置；缺失或损坏时返回内置默认的副本。

    Returns:
        至少包含 DEFAULT_CONFIG 全部键的字典。
    """
    cfg = dict(DEFAULT_CONFIG)
    path = config_path()
    if not path.is_file():
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return cfg
    if isinstance(data, dict):
        cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    return cfg


def save_config(
    *,
    doc_url: str,
    file_id: str,
    worksheet_id: int,
    first_data_row: int,
    last_data_row: int,
    sheet_name: str = "",
) -> dict:
    """写入并设为默认配置，返回写入后的配置字典。

    Args:
        doc_url: 分享链接（get-share-info 返回的 url）。
        file_id: 解析出的文件 ID。
        worksheet_id: 目标工作表 sheetId。
        first_data_row: 首个数据行（0-based）。
        last_data_row: 末个数据行（0-based）。
        sheet_name: 工作表名称，仅用于展示。
    Returns:
        写入后的完整配置字典。
    """
    from datetime import datetime

    cfg = {
        "doc_url": doc_url.strip(),
        "file_id": file_id.strip(),
        "worksheet_id": int(worksheet_id),
        "first_data_row": int(first_data_row),
        "last_data_row": int(last_data_row),
        "sheet_name": sheet_name.strip(),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    path = config_path()
    path.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return cfg


def reset_default() -> dict:
    """恢复内置默认配置并落盘，返回默认配置。"""
    cfg = dict(DEFAULT_CONFIG)
    config_path().write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return cfg
