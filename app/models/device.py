"""设备库模型：来自金山文档「热控室仪器台账」的最新年度设备快照。"""
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Device(Base):
    """单台仪器设备记录（最新年度台账的一行）。

    字段与金山文档 2026 工作表列一一对应；seq 为台账内序号，作为业务唯一键。
    """

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 台账序号仅作展示/排序：原表按类别分组重新编号，序号会重复，不能作唯一键。
    seq: Mapped[int] = mapped_column(Integer, index=True, default=0)
    year: Mapped[str] = mapped_column(String(8), default="")  # 台账年份
    destination: Mapped[str] = mapped_column(String(64), default="")  # 设备去向
    category: Mapped[str] = mapped_column(String(64), default="", index=True)  # 类别
    name: Mapped[str] = mapped_column(String(128), default="", index=True)  # 计量器具名称
    owner: Mapped[str] = mapped_column(String(64), default="")  # 设备主人
    serial_no: Mapped[str] = mapped_column(String(64), default="", index=True)  # 出厂编码
    model: Mapped[str] = mapped_column(String(128), default="")  # 型号规格
    asset_no: Mapped[str] = mapped_column(String(64), default="")  # 资产编码
    accuracy: Mapped[str] = mapped_column(String(64), default="")  # 精度等级
    commission_date: Mapped[str] = mapped_column(String(32), default="")  # 投用日期
    purchase_price: Mapped[str] = mapped_column(String(32), default="")  # 购置价格
    manufacturer: Mapped[str] = mapped_column(String(128), default="")  # 生产厂家
    dept: Mapped[str] = mapped_column(String(64), default="")  # 配备部门
    purchase_time: Mapped[str] = mapped_column(String(32), default="")  # 采购时间
    amount: Mapped[str] = mapped_column(String(32), default="")  # 金额
    source: Mapped[str] = mapped_column(String(64), default="")  # 设备来源
    status: Mapped[str] = mapped_column(String(32), default="", index=True)  # 状态：在用/停用/移交
    cert_no: Mapped[str] = mapped_column(String(64), default="")  # 检验证编号
    verify_date: Mapped[str] = mapped_column(String(32), default="")  # 检定日期
    verify_cycle: Mapped[str] = mapped_column(String(32), default="")  # 检定周期/年
    next_verify_date: Mapped[str] = mapped_column(String(32), default="")  # 下次检定日期
    batch: Mapped[str] = mapped_column(String(32), default="")  # 送检批次安排
    verify_fee: Mapped[str] = mapped_column(String(32), default="")  # 检定费
    remark: Mapped[str] = mapped_column(Text, default="")  # 备注
    location: Mapped[str] = mapped_column(String(128), default="")  # 仪器存放位置
    old_name: Mapped[str] = mapped_column(String(128), default="")  # 计量器具名称（旧）
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)  # 同步时间
