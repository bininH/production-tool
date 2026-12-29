"""初始化种子数据：6 个生产工具 + 标准库定期检查任务。"""
from app.database import SessionLocal
from app.models.task import ScheduledTask
from app.models.tool import Tool

TOOLS = [
    {
        "code": "thermal-primary-frequency",
        "name": "火电一次调频",
        "category": "一次调频",
        "description": "火电一次调频全流程：TK2 原生录波解析 → 曲线图与 data 导出 → 17 项指标计算判定 → 转差重命名 → Word 模板填表（单工况/多工况汇总报告），支持死区验证与检索词自定义。",
        "icon": "🔥",
        "version": "0.9.2",
        "status": "available",
        "sort_order": 1,
    },
    {
        "code": "renewable-primary-frequency",
        "name": "新能源一次调频",
        "category": "一次调频",
        "description": "风电场/光伏电站一次调频试验与指标计算。",
        "icon": "🌬️",
        "sort_order": 2,
    },
    {
        "code": "dcs-performance-test",
        "name": "DCS性能试验",
        "category": "控制系统试验",
    "description": "分散控制系统（DCS）性能试验：扫描周期、冗余切换、负荷率等。",
    "icon": "🖥️",
    "version": "0.5.0",
    "status": "available",
    "sort_order": 3,
    },
    {
        "code": "sf6-density-relay-check",
        "name": "SF6气体密度继电器校验",
        "category": "仪表校验",
        "description": "上传校准记录 PDF，自动 OCR 识别并生成 SF6 校验证书：14 字段提取、参数与签名选择、编号递增、合并报告、金山文档登记。",
        "icon": "🧪",
        "version": "0.8.0",
        "status": "available",
        "sort_order": 4,
    },
    {
        "code": "analog-disturbance-test",
        "name": "模拟量扰动试验",
        "category": "控制系统试验",
        "description": "模拟量定值扰动试验全流程：上传原始记录（PDF OCR / 结构化 Markdown）→ 核对系统名称与指导书判定 → 匹配趋势图并补选缺图 → 按模板生成试验报告（含明细表、判定表与附图附录）。",
        "icon": "📈",
        "version": "1.0.0",
        "status": "available",
        "sort_order": 5,
    },
    {
        "code": "load-swing-test",
        "name": "负荷摆动试验",
        "category": "控制系统试验",
        "description": "负荷摆动试验：负荷波动与摆动幅度分析。",
        "icon": "🔄",
        "sort_order": 6,
    },
    {
        "code": "equipment-library",
        "name": "设备库",
        "category": "仪器管理",
        "description": "热控室仪器台账（来自金山文档在线表格），自动取最新年度的设备清单、状态、检定与存放位置，支持搜索筛选与一键同步。",
        "icon": "📦",
        "version": "0.7.0",
        "status": "available",
        "sort_order": 7,
    },
]


def seed_data() -> None:
    """幂等写入种子工具与定时任务，并刷新已接入工具的元数据。

    旧库中的 DCS 工具仍是 v0.0.1 / developing，重启时需要把卡片升级为可用入口；
    只覆盖 TOOLS 中显式声明的字段，避免误改其他工具的历史状态。
    """
    db = SessionLocal()
    try:
        existing = {t.code: t for t in db.query(Tool).all()}
        for meta in TOOLS:
            tool = existing.get(meta["code"])
            if tool is None:
                db.add(Tool(**meta))
                continue
            for key in ("name", "category", "description", "icon", "version", "status", "sort_order"):
                if key in meta:
                    setattr(tool, key, meta[key])

        if not db.query(ScheduledTask).filter_by(code="standards_check").first():
            db.add(
                ScheduledTask(
                    name="标准库定期检查",
                    code="standards_check",
                    description="每3个月检查标准作废/更新，替换文件并生成新旧差异。",
                    trigger_type="interval",
                    interval_days=90,
                    enabled=True,
                )
            )
        db.commit()
    finally:
        db.close()
