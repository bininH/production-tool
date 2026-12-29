"""标准库相关 Pydantic Schema。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class StandardCreate(BaseModel):
    code: str
    name: str
    category: str = "DL/T"
    status: str = "现行"
    current_version: str | None = None
    publish_date: str | None = None
    implement_date: str | None = None
    source_url: str | None = None
    remark: str | None = None


class StandardsImportRequest(BaseModel):
    source_dir: str | None = None  # 留空则使用配置中的默认来源目录
    copy_files: bool = True  # True 复制文件进平台；False 仅记录源文件路径


class FileScanRequest(BaseModel):
    directory: str | None = None  # 留空则使用平台 data/standards 目录
    codes: list[str] | None = None  # import-candidates 用：指定导入的编号，留空导入全部


class StandardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    category: str
    status: str
    current_version: str | None = None
    publish_date: str | None = None
    implement_date: str | None = None
    source_url: str | None = None
    file_path: str | None = None
    file_checksum: str | None = None
    remark: str | None = None
    last_checked_at: datetime | None = None
    next_check_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class StandardVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    standard_code: str
    version: str
    name: str
    status: str
    file_path: str | None = None
    source_url: str | None = None
    publish_date: str | None = None
    implement_date: str | None = None
    created_at: datetime


class StandardDiffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    standard_code: str
    old_version: str | None = None
    new_version: str | None = None
    change_type: str
    summary: str | None = None
    details: dict | None = None
    created_at: datetime
