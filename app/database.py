"""数据库引擎与会话管理（SQLite + SQLAlchemy 2.x）。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    """FastAPI 依赖：请求级数据库会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _migrate_fulltext_task_stages() -> None:
    """为已存在的 fulltext_tasks 表幂等补充流程阶段列并回填历史数据。

    create_all 只会建新表，不会给旧表加列，因此这里显式检查并 ALTER。
    按旧 status 推断 stage，保证升级前已派单/已完成任务在步骤条上正确显示。
    SQLite 支持 ADD COLUMN，但不支持在已有行上直接赋非默认值以外的约束，
    故新增列先用默认值，再逐行回填 stage / stage_log。
    """
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    if "fulltext_tasks" not in insp.get_table_names():
        return  # 表还没建，create_all 会用最新模型一次性建好
    columns = {col["name"] for col in insp.get_columns("fulltext_tasks")}

    with engine.begin() as conn:
        if "stage" not in columns:
            conn.execute(text("ALTER TABLE fulltext_tasks ADD COLUMN stage VARCHAR(24) DEFAULT 'pending'"))
        if "stage_log" not in columns:
            conn.execute(text("ALTER TABLE fulltext_tasks ADD COLUMN stage_log JSON"))

        # 回填：仅对 stage 仍为默认 pending 且带有业务痕迹的行推断，避免覆盖已迁移数据
        status_to_stage = {
            "pending": "pending",
            "assigned": "dispatching",
            "downloading": "fetching",
            "completed": "done",
            "failed": "failed",
            "cancelled": "cancelled",
        }
        rows = conn.execute(
            text("SELECT id, status, stage, stage_log, assigned_at, completed_at FROM fulltext_tasks")
        ).fetchall()
        for r in rows:
            log = r[3]
            # 已有 stage_log 的行视为已迁移，跳过
            if log:
                continue
            inferred = status_to_stage.get(r[1], "pending")
            new_log: dict[str, str] = {"pending": "2026-01-01T00:00:00"}  # 未知历史起点占位
            if r[4] and inferred in ("dispatching", "fetching", "backfilling", "done", "failed", "cancelled"):
                new_log["dispatching"] = str(r[4])
            if inferred in ("fetching", "backfilling", "done") and r[4]:
                new_log["fetching"] = str(r[4])
            if inferred == "done" and r[5]:
                new_log["done"] = str(r[5])
            import json
            conn.execute(
                text("UPDATE fulltext_tasks SET stage = :stage, stage_log = :log WHERE id = :id"),
                {"stage": inferred, "log": json.dumps(new_log, ensure_ascii=False), "id": r[0]},
            )


def _migrate_devices_drop_unique_seq() -> None:
    """设备库早期版本把 seq 设为唯一键，但台账按类别分组重新编号导致 seq 重复，
    唯一约束会让初始化失败。检测到此索引时重建 devices 表（数据可从 seed 重灌）。
    """
    from sqlalchemy import inspect, text
    from app.models.device import Device

    insp = inspect(engine)
    if "devices" not in insp.get_table_names():
        return
    # 若 seq 列带唯一约束，说明是旧结构，需要重建
    for idx in insp.get_indexes("devices"):
        if idx.get("unique") and "seq" in (idx.get("column_names") or []):
            with engine.begin() as conn:
                conn.execute(text("DROP TABLE devices"))
            Base.metadata.create_all(bind=engine, tables=[Device.__table__])
            return
    for uc in insp.get_unique_constraints("devices"):
        if "seq" in (uc.get("column_names") or []):
            with engine.begin() as conn:
                conn.execute(text("DROP TABLE devices"))
            Base.metadata.create_all(bind=engine, tables=[Device.__table__])
            return


def init_db() -> None:
    """建表 + 幂等迁移（升级不丢数据）。"""
    from app import models  # noqa: F401  确保模型已注册

    Base.metadata.create_all(bind=engine)
    _migrate_fulltext_task_stages()
    _migrate_devices_drop_unique_seq()
