"""标准库相关模型：标准、版本历史、差异记录。"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Standard(Base):
    """标准（按标准编号唯一，记录当前最新状态）。"""

    __tablename__ = "standards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # 标准编号，如 DL/T 774-2015
    name: Mapped[str] = mapped_column(String(256))  # 标准名称
    category: Mapped[str] = mapped_column(String(32), index=True)  # DL/T、GB、GB/T 等
    status: Mapped[str] = mapped_column(String(32), default="现行")  # 现行/作废/已修订/即将实施
    current_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    publish_date: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 发布日期（展示用）
    implement_date: Mapped[str | None] = mapped_column(String(32), nullable=True)  # 实施日期（展示用）
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)  # 本地文件路径
    file_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)

    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class StandardVersion(Base):
    """标准版本历史：每发布一个新版本/新文件各记一条。"""

    __tablename__ = "standard_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    standard_code: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[str] = mapped_column(String(64))  # 版本号/年份，如 2015、2024
    name: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(32), default="现行")
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    publish_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    implement_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class StandardDiff(Base):
    """新旧标准差异记录。"""

    __tablename__ = "standard_diffs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    standard_code: Mapped[str] = mapped_column(String(64), index=True)
    old_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    change_type: Mapped[str] = mapped_column(String(32))  # 新增/作废/修订
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)  # 差异摘要
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 差异明细（结构化）
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class FulltextTask(Base):
    """全文下载任务。

    状态核查发现「需下载全文」的变更后生成，派单给外部 Agent
    （workbuddy / deepseek harness）下载标准全文，完成后回填更新标准库。

    生命周期：pending → assigned → downloading → completed / failed / cancelled
    """
    __tablename__ = "fulltext_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    standard_code: Mapped[str] = mapped_column(String(64), index=True)  # 关联标准编号
    target_code: Mapped[str] = mapped_column(String(64))  # 官方最新编号（如 DL/T 1213-2025）
    standard_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)  # 官方详情页
    diff_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 来源差异记录 id

    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # pending 待派单 / assigned 已派单 / downloading 下载中 / completed 已完成 /
    # failed 失败 / cancelled 已取消
    assignee: Mapped[str | None] = mapped_column(String(32), nullable=True)  # workbuddy / deepseek-harness
    task_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)  # 派单给 Agent 的自包含提示词
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # 备注/失败原因

    # 流程阶段（独立于 status 的业务状态，用于前端步骤条可视化）
    # pending / dispatching / fetching / backfilling / done / failed / cancelled
    stage: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    # 各阶段进入时间戳 {stage: iso字符串}，用于步骤条 hover 展示
    stage_log: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)  # 回填文件相对路径
    file_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class WebhookDelivery(Base):
    """Webhook 派单推送记录（成功/失败/跳过留痕）。"""
    __tablename__ = "webhook_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    event: Mapped[str] = mapped_column(String(64), default="task.assigned")
    target_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="skipped")  # success/failed/skipped
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
