"""标准文件导入服务。

职责：
1. 从杂乱的文件名中解析出规范的标准编号、名称、类别、年份；
2. 把源 PDF 复制进平台数据目录（平台自包含，不依赖源目录常驻）；
3. 幂等写入 Standard / StandardVersion / StandardDiff，并给出导入统计。
"""
from __future__ import annotations

import hashlib
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.database import SessionLocal
from app.models.standard import Standard, StandardDiff, StandardVersion

logger = logging.getLogger(__name__)

# 把全角/特殊字符归一，便于统一解析（∕ ／ － – — 〔〕 （） 全角空格 等）
_TRANSLATION = str.maketrans(
    {
        "∕": "/", "／": "/", "∖": "/",
        "－": "-", "﹣": "-", "–": "-", "—": "-", "―": "-", "‐": "-",
        "〔": "[", "〕": "]", "［": "[", "］": "]",
        "（": "(", "）": ")",
        "\u3000": " ",
    }
)

# 标准/规程编号：DL/T 774-2015、DLT 655-2017、DL_T 1012 2006、
# GB/T 31461-2015、GBT40594-2021、JJG52-2013、JJF 1059.1-2012、DRZ_T 01-2004 …
_STD_RE = re.compile(
    r"(?P<prefix>DL|GB|JJG|JJF|DRZ)"
    r"\s*[_/\-Tt]*\s*T?"
    r"\s*(?P<num>\d+(?:\.\d+)?)\s*"
    r"[-_ ]\s*(?P<year>(?:19|20)\d{2})"
)

# 政策/通知文号：国能安全[2014]161号、华东监能市场[2020]147号
_DOC_RE = re.compile(
    r"(?P<prefix>国能安全|华东监能市场|国家能源局|电监市场)"
    r"\s*\[\s*(?P<year>(?:19|20)\d{2})\s*\]\s*(?P<num>\d+)\s*号"
)

# Windows 文件名非法字符
_ILLEGAL = re.compile(r'[<>:"/\\|?*]')


@dataclass
class ParsedStandard:
    code: str
    name: str
    category: str
    version: str
    publish_date: str


def parse_filename(path: str | Path) -> ParsedStandard | None:
    """解析单个文件名；无法识别时返回 None（如 Thumbs.db、Word 临时文件）。"""
    text = Path(path).stem
    # 去掉常见前导序号，如 "10 DLT 655-2017 …"（JJG52-2013 无空格故不受影响）
    text = re.sub(r"^\s*\d+\s+", "", text)
    text = text.translate(_TRANSLATION).strip()
    if not text:
        return None

    m = _STD_RE.search(text)
    if m:
        prefix = m.group("prefix").upper()
        num = m.group("num")
        year = m.group("year")
        before_num = m.group(0)[: m.start("num") - m.start()]
        has_t = "T" in before_num.upper()
        if prefix in {"DL", "GB", "DRZ"} and has_t:
            code = f"{prefix}/T {num}-{year}"
            category = f"{prefix}/T"
        elif prefix in {"DL", "GB", "DRZ"}:
            code = f"{prefix} {num}-{year}"
            category = prefix
        else:  # JJG / JJF 计量规程，编号写作 "JJG 52-2013"
            code = f"{prefix} {num}-{year}"
            category = prefix
    else:
        m = _DOC_RE.search(text)
        if not m:
            return None
        prefix = m.group("prefix")
        year = m.group("year")
        num = m.group("num")
        code = f"{prefix}〔{year}〕{num}号"
        category = "政策文件"

    name = (text[: m.start()] + text[m.end() :]).strip()
    name = re.sub(r"^[\s\-_/\[\]]+", "", name).strip()
    name = name or code
    # 源文件名中的明显录入笔误
    name = name.replace("水电广", "水电厂")
    return ParsedStandard(
        code=code,
        name=name,
        category=category,
        version=year,
        publish_date=year,
    )


def file_md5(path: str | Path, chunk_size: int = 1 << 20) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk_size), b""):
            h.update(block)
    return h.hexdigest()


def _safe_filename(code: str) -> str:
    return _ILLEGAL.sub("_", code) + ".pdf"


def import_directory(
    source_dir: str | Path,
    *,
    copy_files: bool = True,
    target_dir: str | Path | None = None,
    db: Session | None = None,
) -> dict:
    """把一个目录中的标准 PDF 导入平台标准库（按标准编号幂等去重）。

    :param source_dir: 源目录
    :param copy_files: True 复制文件到平台 data/standards；False 仅记录源文件绝对路径
    :param target_dir: 文件落盘目录，默认 settings.standards_file_dir
    :param db: 可复用外部会话；不传则自建会话
    """
    src = Path(source_dir)
    if not src.is_dir():
        raise ValueError(f"来源目录不存在或不是目录：{src}")

    target = Path(target_dir or settings.standards_file_dir)
    if copy_files:
        target.mkdir(parents=True, exist_ok=True)

    stats = {
        "scanned": 0,
        "imported": 0,
        "duplicates": 0,
        "skipped": 0,
        "failed": 0,
        "errors": [],
    }

    own_db = db is None
    db = db or SessionLocal()
    try:
        files = sorted(p for p in src.iterdir() if p.is_file())
        stats["scanned"] = len(files)

        for path in files:
            if path.suffix.lower() != ".pdf":
                stats["skipped"] += 1
                continue

            parsed = parse_filename(path)
            if not parsed:
                stats["skipped"] += 1
                stats["errors"].append(f"文件名无法解析：{path.name}")
                continue

            existing = db.query(Standard).filter(Standard.code == parsed.code).first()
            if existing:
                stats["duplicates"] += 1
                # 同一标准存在多个文件时保留首份，把另一份记入备注便于核对
                extra = f"；另有同源文件：{path.name}"
                if extra not in (existing.remark or ""):
                    existing.remark = (existing.remark or "") + extra
                continue

            try:
                checksum = file_md5(path)
                if copy_files:
                    dest = target / _safe_filename(parsed.code)
                    if dest.exists() and file_md5(dest) != checksum:
                        i = 1
                        while (target / f"{dest.stem}_{i}.pdf").exists():
                            i += 1
                        dest = target / f"{dest.stem}_{i}.pdf"
                    if not dest.exists():
                        shutil.copy2(path, dest)
                    stored = dest.relative_to(BASE_DIR).as_posix()
                else:
                    stored = str(path.resolve())

                std = Standard(
                    code=parsed.code,
                    name=parsed.name,
                    category=parsed.category,
                    status="现行",
                    current_version=parsed.version,
                    publish_date=parsed.publish_date,
                    file_path=stored,
                    file_checksum=checksum,
                    remark=f"来源文件：{path.name}",
                )
                db.add(std)
                db.flush()

                db.add(
                    StandardVersion(
                        standard_code=std.code,
                        version=std.current_version,
                        name=std.name,
                        status="现行",
                        file_path=std.file_path,
                        file_checksum=std.file_checksum,
                        publish_date=std.publish_date,
                    )
                )
                db.add(
                    StandardDiff(
                        standard_code=std.code,
                        old_version=None,
                        new_version=std.current_version,
                        change_type="新增",
                        summary=f"由文件「{path.name}」导入标准库",
                    )
                )
                stats["imported"] += 1
            except Exception as exc:  # noqa: BLE001
                stats["failed"] += 1
                stats["errors"].append(f"{path.name}：{exc}")
                logger.exception("导入标准失败：%s", path.name)

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        if own_db:
            db.close()

    stats["message"] = (
        f"扫描 {stats['scanned']} 个文件，导入 {stats['imported']} 条，"
        f"重复 {stats['duplicates']} 条，跳过 {stats['skipped']} 条，失败 {stats['failed']} 条。"
    )
    logger.info("标准库导入完成：%s", stats["message"])
    return stats
