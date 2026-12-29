"""新旧标准差异比对服务（骨架占位）。

后续实现：解析 PDF/Word 文本 -> 章节条款对齐 -> 提取新增/删除/修改条款。
"""
import logging

logger = logging.getLogger(__name__)


def compare_standard_versions(old_file_path: str | None, new_file_path: str | None) -> dict:
    """比对新旧标准文件，返回差异明细（占位实现）。"""
    # TODO: 接入 PDF 文本提取（pypdf/pdfplumber）+ 条款级比对。
    return {
        "old_file": old_file_path,
        "new_file": new_file_path,
        "changes": [],
        "message": "差异比对待接入：PDF 文本提取 + 条款级比对。",
    }
