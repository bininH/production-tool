"""官方状态变更差异的去重 / 编号同步 / 一键清除服务。

背景：
- 标准状态核查（crawler.check_standards）每次重查都会对「修订/作废」标准
  追加一条 StandardDiff，导致同一标准累积多条重复差异（前端差异表重复显示）。
- 差异记录写入时用的是检查瞬间的 std.code（可能是旧编号，如 GB/T 30370-2013），
  而标准库 current_version 已是新编号（GB/T 30370-2022），差异表编号未同步。

本服务提供三个幂等操作：
- dedupe_and_sync_changes：按标准主编号（去年份）分组，保留最新一条差异，
  删除重复并把差异编号同步为库内最新编号；删除重复时把引用它们的工单
  diff_id 重定向到保留记录，避免关联断裂。
- clear_changes：一键清除差异（默认仅页面显示的「修订/作废」，可选全部）。
- clear_tasks：一键清除全文任务及关联的 webhook 推送记录。

所有操作只改数据库元数据，不动标准 PDF 文件。
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict

from sqlalchemy.orm import Session

from app.models.standard import FulltextTask, Standard, StandardDiff, WebhookDelivery

logger = logging.getLogger(__name__)

# 末尾年份后缀：DL/T 1213-2025 -> DL/T 1213
_YEAR_RE = re.compile(r"[-—– ]\s*(?:19|20)\d{2}$")
# 编号中的年份（用于取最新版本）
_YEAR_ANY_RE = re.compile(r"(?:19|20)\d{2}")


def base_code(code: str | None) -> str:
    """提取标准主编号（去掉末尾年份 + 去空格 + 大写），用于跨版本分组。"""
    if not code:
        return ""
    return _YEAR_RE.sub("", code.strip()).replace(" ", "").upper()


def _year(code: str | None) -> int:
    m = _YEAR_ANY_RE.search(code or "")
    return int(m.group()) if m else 0


def _latest_code_for(db: Session, base: str, fallback: str) -> str:
    """在标准库中找主编号匹配的最新完整编号（优先 current_version）。"""
    candidates: list[str] = []
    for s in db.query(Standard).all():
        if base_code(s.code) != base:
            continue
        for cand in (s.current_version, s.code):
            if cand and base_code(cand) == base:
                candidates.append(cand)
    if not candidates:
        return fallback
    # 取年份最大；同年取字符串最大（稳定）
    return max(set(candidates), key=lambda c: (_year(c), c))


def dedupe_and_sync_changes(db: Session) -> dict:
    """对「修订/作废」差异去重，并把差异编号同步为库内最新编号。幂等。

    Returns:
        dict: groups / removed / synced / redirected / remaining
    """
    rows = (
        db.query(StandardDiff)
        .filter(StandardDiff.change_type.in_(("修订", "作废")))
        .order_by(StandardDiff.id)
        .all()
    )
    groups: dict[str, list[StandardDiff]] = defaultdict(list)
    for d in rows:
        groups[base_code(d.standard_code)].append(d)

    removed = synced = redirected = 0
    for base, items in groups.items():
        if not base:
            continue
        # 保留 id 最大的一条（最新登记）
        keep = max(items, key=lambda d: d.id)
        latest = _latest_code_for(db, base, keep.standard_code)

        dup_ids = [d.id for d in items if d.id != keep.id]
        if dup_ids:
            # 把引用被删差异的工单重定向到保留记录，避免 diff_id 悬空
            for task in (
                db.query(FulltextTask)
                .filter(FulltextTask.diff_id.in_(dup_ids))
                .all()
            ):
                task.diff_id = keep.id
                redirected += 1
            for d in items:
                if d.id in dup_ids:
                    db.delete(d)
                    removed += 1

        if keep.standard_code != latest:
            old_code = keep.standard_code
            keep.standard_code = latest
            # details 里同步保留官方编号线索
            details = dict(keep.details or {})
            details["synced_from_code"] = old_code
            keep.details = details
            synced += 1
            logger.info("差异编号同步：%s -> %s", old_code, latest)

    db.commit()
    remaining = (
        db.query(StandardDiff)
        .filter(StandardDiff.change_type.in_(("修订", "作废")))
        .count()
    )
    result = {
        "groups": len(groups),
        "removed": removed,
        "synced": synced,
        "redirected": redirected,
        "remaining": remaining,
        "message": f"差异已同步：合并 {removed} 条重复，同步 {synced} 个编号，当前 {remaining} 条变更记录。",
    }
    logger.info("差异去重同步完成：%s", result)
    return result


def clear_changes(db: Session, scope: str = "changes") -> dict:
    """一键清除差异。scope='changes' 仅清页面显示的修订/作废；'all' 清空全部。"""
    q = db.query(StandardDiff)
    if scope != "all":
        q = q.filter(StandardDiff.change_type.in_(("修订", "作废")))
    rows = q.all()
    ids = [d.id for d in rows]
    if ids:
        # 清除后把工单 diff_id 置空，避免悬空引用
        (
            db.query(FulltextTask)
            .filter(FulltextTask.diff_id.in_(ids))
            .update({FulltextTask.diff_id: None}, synchronize_session=False)
        )
        for d in rows:
            db.delete(d)
    db.commit()
    return {
        "cleared": len(rows),
        "scope": scope,
        "message": f"已清除 {len(rows)} 条差异记录。",
    }


def clear_tasks(db: Session) -> dict:
    """一键清除全文任务及关联的 webhook 推送记录。"""
    tasks = db.query(FulltextTask).all()
    ids = [t.id for t in tasks]
    deliveries = 0
    if ids:
        deliveries = (
            db.query(WebhookDelivery)
            .filter(WebhookDelivery.task_id.in_(ids))
            .delete(synchronize_session=False)
        )
    for t in tasks:
        db.delete(t)
    db.commit()
    # 同步清掉进程内 mock 回显（如有）
    try:
        from app.services import dispatcher

        dispatcher.clear_mock()
    except Exception:  # noqa: BLE001
        pass
    return {
        "cleared_tasks": len(tasks),
        "cleared_deliveries": deliveries,
        "message": f"已清除 {len(tasks)} 条工单、{deliveries} 条推送记录。",
    }
