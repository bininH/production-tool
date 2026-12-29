"""全文下载任务闭环服务。

链路：状态核查发现修订 → 幂等生成下载任务 → 派单给外部 Agent
（workbuddy / deepseek harness）→ Agent 下载全文 → 回填更新标准库。

设计要点：
- 只处理「修订」类差异（作废无需下载全文）；
- 任务按 (standard_code, target_code) 幂等去重，重复同步不产生新任务；
- 回填时复用 importer 的规范文件名与 MD5 计算，避免与新版本文件名冲突；
- 回填落盘后同步更新 Standard / StandardVersion / StandardDiff，保证标准库一致。
"""
from __future__ import annotations

import logging
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.database import SessionLocal
from app.models.standard import FulltextTask, Standard, StandardDiff, StandardVersion
from app.services.importer import file_md5, _safe_filename

logger = logging.getLogger(__name__)

# 合法状态与流转（业务状态，向后兼容）
STATUSES = ("pending", "assigned", "downloading", "completed", "failed", "cancelled")
ACTIVE_STATUSES = ("pending", "assigned", "downloading")
ASSIGNEES = ("workbuddy", "deepseek-harness")

# ===== 流程阶段（前端步骤条可视化）=====
# 用户视角的 4 个主阶段：派单中 → 获取标准中 → 回填数据库中 → 已完成
STAGE_FLOW = ("dispatching", "fetching", "backfilling", "done")
STAGE_LABELS = {
    "pending": "待派单",
    "dispatching": "派单中",
    "fetching": "获取标准中",
    "backfilling": "回填数据库中",
    "done": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}
ALL_STAGES = ("pending",) + STAGE_FLOW + ("failed", "cancelled")
# 阶段 → 业务状态映射（保持旧前端筛选/统计兼容）
STAGE_TO_STATUS = {
    "pending": "pending",
    "dispatching": "assigned",
    "fetching": "downloading",
    "backfilling": "downloading",
    "done": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
}
# 业务状态 → 阶段（用于旧数据推断与状态汇报接口）
STATUS_TO_STAGE = {
    "pending": "pending",
    "assigned": "dispatching",
    "downloading": "fetching",
    "completed": "done",
    "failed": "failed",
    "cancelled": "cancelled",
}

# 一键派单的进程内进度（供前端轮询；reload=False 单进程下稳定）
_dispatch_progress: dict = {
    "running": False,
    "total": 0,
    "done": 0,
    "current": None,
    "assignee": None,
    "started_at": None,
    "finished_at": None,
}
_progress_lock = threading.Lock()

# 逐单推进的可视化间隔（秒）：让前端轮询能捕捉到「派单中」这一瞬阶段
DISPATCH_STEP_DELAY = 0.6

from app.config import api_base as _api_base


def _stamp_stage(task: FulltextTask, stage: str, when: datetime | None = None) -> None:
    """在任务对象上推进流程阶段并记录时间戳（不提交，由调用方决定提交时机）。

    用 setdefault 保证同一阶段的时间戳是「首次进入」时间，重复推进不会覆盖。
    同时同步业务 status，让旧前端/筛选逻辑继续工作。
    """
    if stage not in ALL_STAGES:
        raise ValueError(f"非法流程阶段：{stage}")
    ts = (when or datetime.now()).isoformat(timespec="seconds")
    log = dict(task.stage_log or {})
    log.setdefault(stage, ts)
    task.stage_log = log
    task.stage = stage
    task.status = STAGE_TO_STATUS.get(stage, task.status)


def stage_info(task: FulltextTask) -> dict:
    """返回单个任务的阶段视图，供 API 序列化。"""
    stage = task.stage or "pending"
    try:
        idx = STAGE_FLOW.index(stage)  # 主流程阶段序号 0..3；失败/取消为 -1
    except ValueError:
        idx = -1
    return {
        "stage": stage,
        "stage_label": STAGE_LABELS.get(stage, stage),
        "stage_index": idx,
        "stage_log": dict(task.stage_log or {}),
    }


def _target_code_of(diff: StandardDiff) -> str | None:
    """从差异记录取官方最新编号，优先 new_version，其次 details.official_code。"""
    code = (diff.new_version or "").strip()
    if not code and isinstance(diff.details, dict):
        code = (diff.details.get("official_code") or "").strip()
    return code or None


def _code_variants(code: str) -> list[str]:
    """生成标准号的常见写法变体，供 Agent 全网检索时提高命中率。

    官方平台常用 `DL/T 774-2015`，但全网资料里也常见 `DLT774-2015`、`DL/T774-2015`、
    `DL∕T 774-2015`、`DL_T 774-2015` 等写法。返回去重后的若干写法（最多 5 个）。
    """
    if not code:
        return []
    variants = [code]
    # 斜杠/分隔符变体
    for old, new in (("/", ""), ("/", "_"), ("/", "∕"), ("∕", "/"), ("∕", ""), ("_", "/"), ("_", "")):
        if old in code:
            v = code.replace(old, new)
            if v not in variants:
                variants.append(v)
    # 去空格变体（如 "DL/T 774-2015" → "DL/T774-2015"）
    nospace = code.replace(" ", "")
    if nospace not in variants:
        variants.append(nospace)
    # 空格规范化变体（如 "DL/T774-2015" → "DL/T 774-2015"）
    import re
    spaced = re.sub(r"([A-Za-z]+/\d+)(\d)", r"\1 \2", code)
    if spaced != code and spaced not in variants:
        variants.append(spaced)
    return variants[:5]


def build_task_prompt(task: FulltextTask) -> str:
    """生成派单给外部 Agent 的自包含提示词。

    子 Agent 看不到当前对话，因此把目标、来源、交付路径、验收契约全部写进去。

    Args:
        task: 已持久化的全文下载任务。

    Returns:
        可直接喂给 workbuddy / deepseek harness 的 Markdown 提示词。
    """
    API_BASE = _api_base()
    title = task.standard_name or task.standard_code
    # 标准号的常见写法变体：全网检索时用多种写法可提高命中率（∕、_、空格、无空格等）
    code_variants = _code_variants(task.target_code)
    variants_text = " / ".join(code_variants)
    return f"""# 任务：全网检索标准全文并回填生产工具平台

## 目标
- 标准编号：{task.target_code}
- 标准名称：{title}
- 原库内编号：{task.standard_code}（回填后由平台更新，无需干预）
- 官方详情页（仅作线索，**不要只盯官方站**）：{task.source_url or '未提供'}

## 你要做的事（全网范围检索，不限于官方渠道）
1. **全网搜索**：用标准号 + 名称在公开互联网广泛检索该标准的现行全文 PDF，不要用 WebFetch 抓取单个官方页面后就放弃。官方站常只给元数据、不提供全文下载，全文多散落在其他公开渠道。
2. **多写法检索**：同一标准号有多种写法，逐一尝试以提高命中率：{variants_text}。配合关键词如「PDF 下载 / 全文 / 现行 / 标准」。
3. **搜索渠道**（按优先级，先官方备案平台）：
   - ★ **行业标准备案信息公共服务平台**（DL/T 等行标命中率最高）：WebSearch `site:hbba.sacinfo.org.cn/stdDetail {task.target_code}` 拿 64 位 pk；或 POST `https://hbba.sacinfo.org.cn/stdQueryList`（参数 `current=1&size=5&key=<标准号>&ministry=&industry=&pubdate=&date=&status=`）从 `records[].pk` 取 id；再 GET `https://hbba.sacinfo.org.cn/portal/download/<pk>`，校验文件头为 `%PDF`。实测 8 个 DL/T 均有完整官方 PDF 直链。
   - ★ **国家标准全文公开系统**（GB/T 国标）：`openstd.samr.gov.cn/bzgk/gb/newGbInfo?hcno=`，在线预览图片化，下载需 SAC 实名登录+验证码；无账号则如实标记 failed，不要用积分墙文库代替。
   - 其余写法变体（{variants_text}）配合搜索引擎 `filetype:pdf` 精确匹配，仅作补充；官方详情页只作版本/标准号核对线索。
4. **版本核对**：拿到 PDF 后核对首页标准号与名称与本任务目标（{task.target_code}）一致，确认现行版本；文件须可正常打开、非空白/非占位页、**页数为完整正式版**（警惕报批稿节选，如 DL/T 5294 官方平台仅 10 页 vs 正式 166 页）。
5. **合规底线**：只取官方公开全文；遇到付费墙/积分墙/授权墙不要破解、不要绕过；确实找不到合法公开全文时，调用状态接口标记 failed 并在备注写清尝试过的渠道与墙类型。

## 交付与回填（二选一）
**方式 A · 本地路径回填**（Agent 与平台在同一台机器）：
```bash
curl -s -X POST "{API_BASE}/api/audit/fulltext-tasks/{task.id}/complete-by-path" \\
  -H "Content-Type: application/json" \\
  -d '{{"file_path": "<你下载到的 PDF 绝对路径>"}}'
```

**方式 B · 文件上传回填**（任意环境）：
```bash
curl -s -X POST "{API_BASE}/api/audit/fulltext-tasks/{task.id}/complete" \\
  -F "file=@<你下载到的 PDF 路径>"
```

回填接口会自动把文件复制进平台 `data/standards/`，计算校验和，更新标准库的版本、文件路径与版本历史。
若平台启用了登录门禁，回调请求需附 `-H "X-Platform-Key: <平台回调令牌>"`（由平台 .env 中 PT_CALLBACK_TOKEN 配置）。

## 输出契约（完成后向调用方汇报）
- 任务 ID：{task.id}
- 回填结果：成功 / 失败
- 落盘文件名与标准编号、全文来源渠道（哪个站点/页面找到的）
- 若失败：具体原因（全网无公开全文 / 需付费授权 / 版本不符 / 文件损坏）与已尝试的检索渠道

## 硬约束
- 全网检索但不限于官方站；官方详情页只作版本/标准号核对线索，不当作唯一来源；
- 不修改平台数据库，不绕过回填接口直接写文件到标准库目录；
- 不得下载与本任务无关的标准；不破解、不绕过付费墙；
- 完成后必须通过上面的回填接口交付，否则平台无法更新标准库。
"""


def sync_tasks_from_diffs(db: Session) -> dict:
    """从「修订」类差异幂等生成全文下载任务。

    Args:
        db: 数据库会话。

    Returns:
        统计 dict：scanned / created / skipped / total。
    """
    diffs = (
        db.query(StandardDiff)
        .filter(StandardDiff.change_type == "修订")
        .order_by(StandardDiff.id)
        .all()
    )
    created = 0
    skipped = 0
    new_tasks: list[FulltextTask] = []
    for diff in diffs:
        target_code = _target_code_of(diff)
        if not target_code:
            skipped += 1
            continue
        exists = (
            db.query(FulltextTask.id)
            .filter(
                FulltextTask.standard_code == diff.standard_code,
                FulltextTask.target_code == target_code,
            )
            .first()
        )
        if exists:
            skipped += 1
            continue

        std = db.query(Standard).filter(Standard.code == diff.standard_code).first()
        task = FulltextTask(
            standard_code=diff.standard_code,
            target_code=target_code,
            standard_name=std.name if std else None,
            category=std.category if std else None,
            source_url=(diff.details or {}).get("source_url"),
            diff_id=diff.id,
            status="pending",
        )
        db.add(task)
        new_tasks.append(task)
        created += 1

    if created:
        db.commit()
        for t in new_tasks:
            db.refresh(t)

    # 新建任务后按配置自动派单 + 推送 webhook（关闭或失败不影响同步结果）
    auto_result = {"enabled": False, "assigned": 0}
    if created:
        try:
            auto_result = auto_dispatch_new(db, new_tasks)
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动派单失败（不影响任务生成）：%s", exc)
            auto_result = {"enabled": True, "assigned": 0, "error": str(exc)}

    stats = task_stats(db)
    auto_note = ""
    if auto_result.get("assigned"):
        auto_note = f" 已自动派单 {auto_result['assigned']} 个给 {auto_result.get('assignee')}。"
    return {
        "scanned": len(diffs),
        "created": created,
        "skipped": skipped,
        "total": stats["total"],
        "auto_dispatch": auto_result,
        "message": f"扫描 {len(diffs)} 条修订差异，新建 {created} 个下载任务，跳过 {skipped} 条（已存在或无编号），当前共 {stats['total']} 个任务。{auto_note}",
    }


def task_stats(db: Session) -> dict:
    """按状态统计任务数量。"""
    rows = db.query(FulltextTask.status, func.count(FulltextTask.id)).group_by(FulltextTask.status).all()
    counts = {status: 0 for status in STATUSES}
    for status, n in rows:
        counts[status] = counts.get(status, 0) + n
    total = sum(counts.values())
    return {
        "total": total,
        **counts,
        "pending_work": sum(counts.get(s, 0) for s in ACTIVE_STATUSES),
        "completion_rate": round(counts.get("completed", 0) / total * 100, 1) if total else 0.0,
    }


def assign_task(db: Session, task_id: int, assignee: str) -> FulltextTask | None:
    """派单给指定 Agent，生成自包含提示词。

    Args:
        db: 数据库会话。
        task_id: 任务 id。
        assignee: 'workbuddy' 或 'deepseek-harness'。

    Returns:
        更新后的任务；任务不存在返回 None。
    """
    task = db.get(FulltextTask, task_id)
    if not task:
        return None
    if assignee not in ASSIGNEES:
        raise ValueError(f"不支持的接单方：{assignee}，可选 {ASSIGNEES}")
    now = datetime.now()
    task.assignee = assignee
    # 派单瞬间：派单中 → 获取标准中（工单已投递，等待 Agent 下载全文）
    _stamp_stage(task, "dispatching", now)
    _stamp_stage(task, "fetching", now)
    task.assigned_at = now
    task.task_prompt = build_task_prompt(task)
    db.commit()
    db.refresh(task)
    return task


def _validate_pdf(path: Path) -> None:
    """校验文件存在、非空且为 PDF（按扩展名与文件头）。"""
    if not path.is_file():
        raise ValueError(f"文件不存在：{path}")
    if path.stat().st_size == 0:
        raise ValueError("文件为空")
    if path.suffix.lower() != ".pdf":
        raise ValueError(f"不是 PDF 文件：{path.name}")
    with path.open("rb") as f:
        head = f.read(5)
    if not head.startswith(b"%PDF"):
        raise ValueError("文件头不是 PDF（可能被损坏或伪装）")


def complete_task(db: Session, task_id: int, source_file: str | Path, original_name: str | None = None) -> FulltextTask:
    """回填全文：文件落盘、更新标准库、任务置完成。

    Args:
        db: 数据库会话。
        task_id: 任务 id。
        source_file: Agent 下载的 PDF 路径（本地路径，会被复制进平台）。
        original_name: 原始文件名，仅用于备注。

    Returns:
        更新后的任务。

    Raises:
        ValueError: 任务不存在、状态不允许或文件校验失败。
    """
    task = db.get(FulltextTask, task_id)
    if not task:
        raise ValueError(f"任务不存在：{task_id}")
    if task.status == "completed":
        raise ValueError("该任务已完成，无需重复回填")

    src = Path(source_file)
    _validate_pdf(src)

    # 进入「回填数据库中」阶段并立即提交，让前端轮询能捕捉到该瞬阶段
    _stamp_stage(task, "backfilling")
    db.commit()

    checksum = file_md5(src)
    target_dir = Path(settings.standards_file_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    # 用官方最新编号生成规范文件名，避免与旧版本文件冲突
    dest = target_dir / _safe_filename(task.target_code)
    if dest.exists() and file_md5(dest) != checksum:
        i = 1
        while (target_dir / f"{dest.stem}_{i}.pdf").exists():
            i += 1
        dest = target_dir / f"{dest.stem}_{i}.pdf"
    if not dest.exists() or file_md5(dest) != checksum:
        shutil.copy2(src, dest)
    stored = dest.relative_to(BASE_DIR).as_posix()

    # 更新标准主记录
    std = db.query(Standard).filter(Standard.code == task.standard_code).first()
    if not std:
        std = Standard(
            code=task.standard_code,
            name=task.standard_name or task.target_code,
            category=task.category or "未分类",
            status="现行",
        )
        db.add(std)
    std.current_version = task.target_code
    std.status = "现行"
    std.file_path = stored
    std.file_checksum = checksum
    if task.source_url:
        std.source_url = task.source_url
    std.remark = ((std.remark or "") + f"；全文已回填：{original_name or src.name}").strip("；")

    db.flush()
    # 版本历史：避免重复写入同一 target_code
    ver_exists = (
        db.query(StandardVersion.id)
        .filter(
            StandardVersion.standard_code == task.standard_code,
            StandardVersion.version == task.target_code,
        )
        .first()
    )
    if not ver_exists:
        db.add(
            StandardVersion(
                standard_code=task.standard_code,
                version=task.target_code,
                name=std.name,
                status="现行",
                file_path=stored,
                file_checksum=checksum,
                source_url=task.source_url,
                publish_date=std.publish_date,
            )
        )

    # 更新来源差异记录：标记全文已到位
    if task.diff_id:
        diff = db.get(StandardDiff, task.diff_id)
        if diff:
            details = dict(diff.details or {})
            details.update(
                fulltext_downloaded=True,
                downloaded_at=datetime.now().isoformat(timespec="seconds"),
                local_file=stored,
                assignee=task.assignee,
            )
            diff.details = details
            diff.summary = (diff.summary or "") + "；全文已下载回填，可执行条款级比对。"

    # 回填落库完成 → 已完成
    _stamp_stage(task, "done")
    task.file_path = stored
    task.file_checksum = checksum
    task.completed_at = datetime.now()
    task.note = ((task.note or "") + f" 回填文件：{original_name or src.name}").strip()
    db.commit()
    db.refresh(task)
    logger.info("全文回填完成：任务 %s -> %s", task.id, stored)
    return task


def set_task_status(db: Session, task_id: int, status: str, note: str | None = None) -> FulltextTask | None:
    """更新任务状态（下载中 / 失败 / 取消），供 Agent 汇报进度。

    Args:
        db: 数据库会话。
        task_id: 任务 id。
        status: 目标状态，须在 STATUSES 内。
        note: 备注/失败原因。

    Returns:
        更新后的任务；不存在返回 None。
    """
    if status not in STATUSES:
        raise ValueError(f"非法状态：{status}")
    task = db.get(FulltextTask, task_id)
    if not task:
        return None
    task.status = status
    # 状态汇报同步流程阶段；下载中仍停留在 fetching
    stage = STATUS_TO_STAGE.get(status)
    if stage:
        _stamp_stage(task, stage)
    if note:
        task.note = ((task.note or "") + f" [{status}] {note}").strip()
    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task_id: int) -> bool:
    """删除单个任务（用于清理误生成/重复任务）。返回是否删除成功。"""
    task = db.get(FulltextTask, task_id)
    if not task:
        return False
    db.delete(task)
    db.commit()
    return True


def _assign_and_dispatch(db: Session, task: FulltextTask, assignee: str) -> dict:
    """派单单个任务并推送 webhook，返回该任务的交付结果。

    复用 assign_task 生成自包含提示词，再由 dispatcher 尽力推送；
    推送失败只留痕，不影响任务已派单的事实。
    """
    from app.services import dispatcher

    updated = assign_task(db, task.id, assignee)
    delivery = dispatcher.deliver(db, updated, event=dispatcher.EVENT_ASSIGNED)
    return {
        "task_id": task.id,
        "target_code": task.target_code,
        "assignee": assignee,
        "status": updated.status,
        "delivery": delivery.status,
        "delivery_error": delivery.error,
    }


def dispatch_pending(db: Session, assignee: str | None = None) -> dict:
    """一键全部派单：把所有 pending 任务派给指定接单方并推送 webhook。

    Args:
        db: 数据库会话。
        assignee: 接单方，None 用配置默认值。

    Returns:
        统计 dict 与逐条结果明细。
    """
    from app.config import settings

    who = assignee or settings.dispatch_default_assignee
    if who not in ASSIGNEES:
        raise ValueError(f"不支持的接单方：{who}，可选 {ASSIGNEES}")

    pending = db.query(FulltextTask).filter(FulltextTask.status == "pending").order_by(FulltextTask.id).all()
    details = [_assign_and_dispatch(db, t, who) for t in pending]
    delivered = sum(1 for d in details if d["delivery"] == "success")
    return {
        "assigned": len(details),
        "webhook_success": delivered,
        "webhook_failed": sum(1 for d in details if d["delivery"] == "failed"),
        "webhook_skipped": sum(1 for d in details if d["delivery"] == "skipped"),
        "assignee": who,
        "items": details,
        "message": f"已派单 {len(details)} 个任务给 {who}；webhook 推送成功 {delivered}，失败 {sum(1 for d in details if d['delivery']=='failed')}，跳过 {sum(1 for d in details if d['delivery']=='skipped')}。",
    }


def auto_dispatch_new(db: Session, tasks: list[FulltextTask]) -> dict:
    """任务生成后的自动派单（受 settings.dispatch_auto_enabled 控制）。

    Args:
        db: 数据库会话。
        tasks: 本次新建的任务列表。

    Returns:
        统计 dict；关闭时返回 enabled=False 不派单。
    """
    from app.config import settings

    if not settings.dispatch_auto_enabled:
        return {"enabled": False, "assigned": 0, "reason": "自动派单已关闭"}
    if not tasks:
        return {"enabled": True, "assigned": 0}
    who = settings.dispatch_default_assignee
    if who not in ASSIGNEES:
        return {"enabled": True, "assigned": 0, "reason": f"默认接单方非法：{who}"}
    details = [_assign_and_dispatch(db, t, who) for t in tasks]
    return {
        "enabled": True,
        "assigned": len(details),
        "assignee": who,
        "webhook_success": sum(1 for d in details if d["delivery"] == "success"),
        "items": details,
    }


# ===== 后台派单 + 进度追踪（让前端能看到逐单阶段跳动）=====

def get_dispatch_progress() -> dict:
    """返回一键派单的当前进度快照（供前端轮询）。"""
    with _progress_lock:
        return dict(_dispatch_progress)


def _dispatch_worker(assignee: str) -> None:
    """后台线程：逐单派单，每单先标记为「派单中」停留片刻，再推进到「获取标准中」。

    使用独立 Session（后台线程不能复用请求级 db）。瞬时阶段用短暂 sleep 暴露给前端轮询。
    """
    from app.services import dispatcher

    db = SessionLocal()
    try:
        pending = (
            db.query(FulltextTask)
            .filter(FulltextTask.status == "pending")
            .order_by(FulltextTask.id)
            .all()
        )
        with _progress_lock:
            _dispatch_progress.update(
                running=True, total=len(pending), done=0, assignee=assignee,
                current=None, started_at=datetime.now().isoformat(timespec="seconds"),
                finished_at=None,
            )

        for task in pending:
            with _progress_lock:
                _dispatch_progress["current"] = {
                    "id": task.id,
                    "target_code": task.target_code,
                    "stage": "dispatching",
                }
            # 阶段 1：派单中——单独提交并停留，前端轮询可捕捉
            _stamp_stage(task, "dispatching")
            db.commit()
            time.sleep(DISPATCH_STEP_DELAY)

            # 阶段 2：获取标准中（assign_task 内 setdefault 不覆盖刚写入的 dispatching 时间）
            updated = assign_task(db, task.id, assignee)
            dispatcher.deliver(db, updated, event=dispatcher.EVENT_ASSIGNED)

            with _progress_lock:
                _dispatch_progress["done"] += 1
                _dispatch_progress["current"] = {
                    "id": task.id,
                    "target_code": task.target_code,
                    "stage": "fetching",
                }

        with _progress_lock:
            _dispatch_progress.update(
                running=False,
                finished_at=datetime.now().isoformat(timespec="seconds"),
                current=None,
            )
        logger.info("后台派单完成：%s 个任务派给 %s", len(pending), assignee)
    except Exception as exc:  # noqa: BLE001
        logger.exception("后台派单异常：%s", exc)
        with _progress_lock:
            _dispatch_progress.update(running=False, finished_at=datetime.now().isoformat(timespec="seconds"))
    finally:
        db.close()


def start_dispatch_all(assignee: str) -> dict:
    """启动后台一键派单，立即返回让前端去轮询进度。

    Raises:
        ValueError: 接单方非法，或已有派单任务在运行。
    """
    if assignee not in ASSIGNEES:
        raise ValueError(f"不支持的接单方：{assignee}，可选 {ASSIGNEES}")
    with _progress_lock:
        if _dispatch_progress.get("running"):
            return {"started": False, "reason": "已有派单任务进行中", **dict(_dispatch_progress)}
    thread = threading.Thread(target=_dispatch_worker, args=(assignee,), daemon=True)
    thread.start()
    return {"started": True, "assignee": assignee, "message": "后台派单已启动，请轮询 /dispatch-progress 查看进度。"}
