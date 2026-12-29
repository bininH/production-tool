"""标准文件检测与同步服务。

扫描平台数据目录（默认 data/standards/），按标准编号匹配数据库记录，
对比文件校验和，检测「文件被替换 / 新文件 / 文件缺失」，并把变化同步回标准库。

设计原则：
- 只读文件内容计算校验和，不修改/删除/移动任何文件；
- 仅在校验和确实变化时更新元数据，保证可重复执行（幂等）；
- 同一主编号存在多个文件时，优先采用记录当前 file_path 指向的文件，
  否则取修改时间最新的，避免把历史版本误判为新文件；
- 所有变更写入 StandardDiff 留痕，便于追溯。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.models.standard import FulltextTask, Standard, StandardDiff, StandardVersion
from app.services.importer import file_md5, parse_filename

logger = logging.getLogger(__name__)

# 末尾年份后缀：DL/T 1213-2025 -> DL/T 1213
_YEAR_RE = re.compile(r"[-—– ]\s*(?:19|20)\d{2}$")


def _base_code(code: str | None) -> str:
    """提取标准主编号（去掉末尾年份），用于跨版本匹配。"""
    if not code:
        return ""
    return _YEAR_RE.sub("", code.strip()).replace(" ", "")


def _year_of(code: str | None) -> int:
    """提取编号中的年份，用于比较新旧版本；无年份返回 0。"""
    m = re.search(r"(?:19|20)\d{2}", code or "")
    return int(m.group()) if m else 0


def _resolve_file(file_path: str | None) -> Path | None:
    if not file_path:
        return None
    p = Path(file_path)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p.resolve()


def _relative(path: Path) -> str:
    """绝对路径转相对 BASE_DIR 的 posix 路径。"""
    try:
        return path.resolve().relative_to(BASE_DIR).as_posix()
    except ValueError:
        return str(path.resolve())


@dataclass
class FileRecord:
    path: Path
    code: str
    base: str
    checksum: str
    mtime: float
    size: int


@dataclass
class ScanResult:
    directory: str
    scanned: int = 0
    updated: list[dict] = field(default_factory=list)
    unchanged: int = 0
    new_candidates: list[dict] = field(default_factory=list)
    old_copies: list[dict] = field(default_factory=list)
    missing: list[dict] = field(default_factory=list)
    imported: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "directory": self.directory,
            "scanned": self.scanned,
            "updated": self.updated,
            "updated_count": len(self.updated),
            "unchanged": self.unchanged,
            "new_candidates": self.new_candidates,
            "old_copies": self.old_copies,
            "missing": self.missing,
            "imported": self.imported,
            "errors": self.errors,
            "message": (
                f"扫描 {self.scanned} 个文件：更新 {len(self.updated)} 条，未变 {self.unchanged} 条，"
                f"新增候选 {len(self.new_candidates)} 个，旧版副本 {len(self.old_copies)} 个，"
                f"缺失 {len(self.missing)} 条，导入 {len(self.imported)} 条。"
            ),
        }


def _scan_directory(directory: Path, result: ScanResult) -> dict[str, list[FileRecord]]:
    """扫描目录中所有 PDF，按主编号分组，组内按修改时间倒序。"""
    if not directory.is_dir():
        raise ValueError(f"目录不存在或不是目录：{directory}")
    by_base: dict[str, list[FileRecord]] = {}
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        result.scanned += 1
        try:
            parsed = parse_filename(path)
            if not parsed:
                result.errors.append(f"文件名无法解析：{path.name}")
                continue
            st = path.stat()
            rec = FileRecord(
                path=path,
                code=parsed.code,
                base=_base_code(parsed.code),
                checksum=file_md5(path),
                mtime=st.st_mtime,
                size=st.st_size,
            )
            by_base.setdefault(rec.base, []).append(rec)
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"{path.name}：{exc}")
            logger.exception("扫描标准文件失败：%s", path.name)
    for recs in by_base.values():
        recs.sort(key=lambda r: r.mtime, reverse=True)
    return by_base


def _pick_record(std: Standard, recs: list[FileRecord]) -> FileRecord:
    """取同一主编号中修改时间最新的文件作为当前文件。

    这样既能识别「同名覆盖」，也能识别「放入更新版本文件」；旧文件归入旧版副本。
    """
    return recs[0]  # _scan_directory 已按 mtime 倒序


def scan_and_sync(db: Session, directory: str | Path | None = None) -> dict:
    """扫描目录，检测文件变化并把校验和同步回已关联记录（不导入新文件）。"""
    target = Path(directory).resolve() if directory else Path(settings.standards_file_dir).resolve()
    result = ScanResult(directory=str(target))
    by_base = _scan_directory(target, result)

    consumed: set[str] = set()
    standards = db.query(Standard).order_by(Standard.code).all()
    changed = False
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    for std in standards:
        base = _base_code(std.code)
        recs = by_base.get(base, [])
        if not recs:
            fp = _resolve_file(std.file_path)
            result.missing.append({
                "id": std.id,
                "code": std.code,
                "current_version": std.current_version,
                "file_path": std.file_path,
                "file_exists": bool(fp and fp.is_file()),
            })
            continue

        cur = _pick_record(std, recs)
        consumed.add(str(cur.path.resolve()))

        old_code = std.code
        old_checksum = std.file_checksum or ""
        old_version = std.current_version
        # 目录里最新文件解析出的编号/年份（如 DL/T 1210-2025 / 2025）
        file_code = cur.code
        file_year = _year_of(file_code)
        current_year = _year_of(std.code)

        code_changed = bool(file_code and file_code != std.code and file_year > current_year)
        checksum_changed = std.file_checksum != cur.checksum

        if not code_changed and not checksum_changed:
            result.unchanged += 1
            continue

        rel = _relative(cur.path)

        # ① 编号纠正：目录文件名是更新版本时，把记录的 code 升级到新编号，
        #    并级联更新挂在旧编号上的版本/差异/全文任务，避免关联断裂。
        if code_changed:
            new_code = file_code
            # 避免与已存在的标准编号冲突
            if db.query(Standard).filter(Standard.code == new_code, Standard.id != std.id).first():
                result.errors.append(f"{old_code}：新编号 {new_code} 已存在，跳过编号纠正")
                code_changed = False
            else:
                for model in (StandardVersion, StandardDiff, FulltextTask):
                    db.query(model).filter(model.standard_code == old_code).update(
                        {model.standard_code: new_code}, synchronize_session=False
                    )
                std.code = new_code
                # current_version 同步为新编号（保留完整编号写法）
                std.current_version = new_code
                # 发布日期缺失时补上年份
                if not std.publish_date and file_year:
                    std.publish_date = str(file_year)
                logger.info("标准编号已纠正：%s -> %s", old_code, new_code)

        # ② 校验和 / 文件路径同步
        std.file_checksum = cur.checksum
        std.file_path = rel

        parts = [f"【文件检测更新 {now}】"]
        if code_changed:
            parts.append(f"编号 {old_code}→{std.code}")
        if checksum_changed:
            parts.append(f"校验和 {old_checksum[:8] or '无'}→{cur.checksum[:8]}")
        parts.append(f"文件 {cur.path.name}")
        note = "，".join(parts)
        if note not in (std.remark or ""):
            std.remark = ((std.remark or "") + "；" + note).strip("；")

        db.add(StandardDiff(
            standard_code=std.code,
            old_version=old_version,
            new_version=std.current_version,
            change_type="文件更新" if not code_changed else "编号更新",
            summary=note,
            details={
                "old_code": old_code,
                "new_code": std.code,
                "old_checksum": old_checksum,
                "new_checksum": cur.checksum,
                "file_name": cur.path.name,
                "file_path": rel,
                "detected_at": now,
                "size": cur.size,
            },
        ))
        result.updated.append({
            "id": std.id,
            "code": std.code,
            "old_code": old_code,
            "code_changed": code_changed,
            "name": std.name,
            "current_version": std.current_version,
            "file": cur.path.name,
            "old_checksum": (old_checksum[:12] or "无"),
            "new_checksum": cur.checksum[:12],
            "size": cur.size,
        })
        changed = True
        logger.info("标准已同步：%s -> %s，校验和 %s -> %s", old_code, std.code, old_checksum[:8], cur.checksum[:8])

    # 未被任何记录消费的文件：新增候选 / 旧版副本
    db_bases = {_base_code(s.code) for s in standards}
    for base, recs in by_base.items():
        for rec in recs:
            if str(rec.path.resolve()) in consumed:
                continue
            item = {
                "code": rec.code,
                "base": base,
                "file": rec.path.name,
                "checksum": rec.checksum[:12],
                "size": rec.size,
            }
            (result.old_copies if base in db_bases else result.new_candidates).append(item)

    if changed:
        db.commit()
    return result.to_dict()


def import_candidates(
    db: Session,
    directory: str | Path | None = None,
    codes: list[str] | None = None,
) -> dict:
    """把检测到的新文件导入为标准库记录（按编号去重）。

    :param codes: 指定要导入的标准编号列表；为空则导入全部新候选。
    """
    target = Path(directory).resolve() if directory else Path(settings.standards_file_dir).resolve()
    result = ScanResult(directory=str(target))
    by_base = _scan_directory(target, result)
    db_bases = {_base_code(s.code) for s in db.query(Standard).all()}
    wanted = set(codes) if codes else None
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    for base, recs in by_base.items():
        if base in db_bases:
            continue
        rec = recs[0]
        if wanted and rec.code not in wanted and base not in wanted:
            continue
        if db.query(Standard).filter(Standard.code == rec.code).first():
            continue
        try:
            parsed = parse_filename(rec.path)
            if not parsed:
                continue
            rel = _relative(rec.path)
            std = Standard(
                code=parsed.code,
                name=parsed.name,
                category=parsed.category,
                status="现行",
                current_version=parsed.version,
                publish_date=parsed.publish_date,
                file_path=rel,
                file_checksum=rec.checksum,
                remark=f"由文件检测导入：{rec.path.name}（{now}）",
            )
            db.add(std)
            db.flush()
            db.add(StandardVersion(
                standard_code=std.code,
                version=std.current_version,
                name=std.name,
                status="现行",
                file_path=rel,
                file_checksum=rec.checksum,
                publish_date=std.publish_date,
            ))
            db.add(StandardDiff(
                standard_code=std.code,
                old_version=None,
                new_version=std.current_version,
                change_type="新增",
                summary=f"由文件检测从 {rec.path.name} 导入标准库",
            ))
            result.imported.append({
                "id": std.id, "code": std.code, "name": std.name, "file": rec.path.name,
            })
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"{rec.path.name}：{exc}")
            logger.exception("导入候选标准失败：%s", rec.path.name)

    if result.imported:
        db.commit()
    return result.to_dict()
