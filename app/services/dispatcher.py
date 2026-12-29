"""Webhook 派单推送服务。

职责：
1. 把全文下载任务包装成标准 webhook 事件（含工单提示词与回填回调地址）；
2. POST 到外部 Agent（WorkBuddy / DeepSeek Harness）的 webhook 接收端；
3. 记录每次推送结果（成功/失败/跳过），失败降级——不影响任务主流程；
4. 提供内置 mock 接收端的数据留存，供端到端自测。

设计要点：
- 推送是「尽力而为」：网络失败只记 failed 留痕，绝不回滚已派单的任务；
- webhook 地址为空时记 skipped，不发送；
- payload 为自包含 JSON，外部 Agent 无需查询平台即可开始工作。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.config import api_base, settings
from app.models.standard import FulltextTask, WebhookDelivery

logger = logging.getLogger(__name__)

EVENT_ASSIGNED = "task.assigned"
EVENT_STATUS = "task.status"
EVENT_COMPLETED = "task.completed"

_UA = "ProductionToolsPlatform/0.3 (+webhook-dispatch)"


def build_payload(task: FulltextTask, event: str = EVENT_ASSIGNED) -> dict[str, Any]:
    """构造自包含 webhook payload。

    Args:
        task: 全文下载任务（派单后 task_prompt 已生成）。
        event: 事件类型。

    Returns:
        可直接 JSON 序列化的 dict。
    """
    return {
        "event": event,
        "event_id": f"{task.id}-{event}-{int(datetime.now().timestamp())}",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "source": "生产工具平台/状态核查",
        "task": {
            "id": task.id,
            "standard_code": task.standard_code,
            "target_code": task.target_code,
            "standard_name": task.standard_name,
            "category": task.category,
            "source_url": task.source_url,
            "status": task.status,
            "assignee": task.assignee,
        },
        "prompt": task.task_prompt or "",
        "callback": {
            "complete_by_path": f"{api_base()}/api/audit/fulltext-tasks/{task.id}/complete-by-path",
            "complete_upload": f"{api_base()}/api/audit/fulltext-tasks/{task.id}/complete",
            "status": f"{api_base()}/api/audit/fulltext-tasks/{task.id}/status",
        },
    }


def deliver(
    db: Session,
    task: FulltextTask,
    *,
    event: str = EVENT_ASSIGNED,
    webhook_url: str | None = None,
) -> WebhookDelivery:
    """推送单个任务事件并记录结果。

    Args:
        db: 数据库会话。
        task: 全文下载任务。
        event: 事件类型。
        webhook_url: 覆盖默认 webhook 地址；None 用配置值。

    Returns:
        WebhookDelivery 记录（含 status=http/failed/skipped）。
    """
    url = webhook_url if webhook_url is not None else settings.dispatch_webhook_url
    payload = build_payload(task, event)
    record = WebhookDelivery(
        task_id=task.id,
        event=event,
        target_url=url or None,
        status="skipped",
        payload=payload,
    )
    if not url:
        record.error = "未配置 webhook 地址（PT_DISPATCH_WEBHOOK_URL）"
        db.add(record)
        db.commit()
        return record

    try:
        with httpx.Client(timeout=settings.dispatch_webhook_timeout, follow_redirects=True) as client:
            resp = client.post(
                url,
                json=payload,
                headers={"User-Agent": _UA, "Content-Type": "application/json"},
            )
        record.http_status = resp.status_code
        record.status = "success" if 200 <= resp.status_code < 300 else "failed"
        if record.status == "failed":
            record.error = f"HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:  # noqa: BLE001
        record.status = "failed"
        record.error = f"{type(exc).__name__}: {exc}"
        logger.warning("Webhook 推送失败 task=%s url=%s: %s", task.id, url, exc)

    db.add(record)
    db.commit()
    return record


def deliver_batch(
    db: Session,
    tasks: list[FulltextTask],
    *,
    event: str = EVENT_ASSIGNED,
    webhook_url: str | None = None,
) -> dict:
    """批量推送，返回统计（不因单条失败中断）。

    Args:
        db: 数据库会话。
        tasks: 任务列表。
        event: 事件类型。
        webhook_url: 覆盖默认地址。

    Returns:
        统计 dict：total/success/failed/skipped。
    """
    stats = {"total": len(tasks), "success": 0, "failed": 0, "skipped": 0}
    for task in tasks:
        rec = deliver(db, task, event=event, webhook_url=webhook_url)
        stats[rec.status] = stats.get(rec.status, 0) + 1
    return stats


# ===== 内置 mock 接收端留存 =====
# 用内存列表保存最近收到的推送，供自测核对（进程重启即清空，仅测试用途）。
_mock_received: list[dict[str, Any]] = []
_MOCK_MAX = 100


def mock_receive(payload: dict[str, Any]) -> dict[str, Any]:
    """内置 mock webhook 接收端：记录 payload 并返回成功响应。"""
    _mock_received.append({"received_at": datetime.now().isoformat(timespec="seconds"), "payload": payload})
    if len(_mock_received) > _MOCK_MAX:
        del _mock_received[:-_MOCK_MAX]
    return {"ok": True, "received": len(_mock_received), "event": payload.get("event")}


def mock_history() -> list[dict[str, Any]]:
    """返回 mock 接收端最近收到的推送。"""
    return list(_mock_received)


def clear_mock() -> None:
    """清空 mock 接收端记录。"""
    _mock_received.clear()


def delivery_history(db: Session, limit: int = 50) -> list[WebhookDelivery]:
    """查询最近的 webhook 推送记录。"""
    return db.query(WebhookDelivery).order_by(WebhookDelivery.id.desc()).limit(limit).all()
