"""数据模型与字段定义。

定义 SF6 记录的数据结构、14 个目标字段及其输出列名。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, fields
from typing import Any


# 14 个目标字段（字段名 -> 输出中文列名），顺序与用户要求一致
FIELD_LABELS: dict[str, str] = {
    "location": "测点位置",
    "manufacturer": "制造厂家",
    "model": "型号规格",
    "serial_no": "出厂编号",
    "rated_pressure": "额定压力",
    "alarm_action": "报警设定点动作值",
    "alarm_up_on": "报警设定点上切换值",
    "alarm_off_on": "报警设定点下切换值",
    "lock1_action": "闭锁1设定点动作值",
    "lock1_up_on": "闭锁1设定点上切换值",
    "lock1_off_on": "闭锁1设定点下切换值",
    "lock2_action": "闭锁2设定点动作值",
    "lock2_up_on": "闭锁2设定点上切换值",
    "lock2_off_on": "闭锁2设定点下切换值",
}

TARGET_FIELDS: tuple[str, ...] = tuple(FIELD_LABELS.keys())


@dataclass
class SF6Record:
    """单份 SF6 密度继电器校准记录（对应 PDF 的一页）。

    Attributes:
        source: 来源文件名。
        page: 页码（从 1 开始）。
        location: 测点位置，如 ``NLII-03``。
        manufacturer: 制造厂家，如 ``WIKAI``。
        model: 型号规格，如 ``212.22.100LT``。
        serial_no: 出厂编号，含 ø / Φ / 罗马数字等特殊字符，原样保留。
        rated_pressure: 额定压力，如 ``0.5 MPa``。
        alarm_action: 报警设定点动作值。
        alarm_up_on: 报警设定点上切换值 P20。
        alarm_off_on: 报警设定点下切换值 P20。
        lock1_action: 闭锁1设定点动作值。
        lock1_up_on: 闭锁1设定点上切换值 P20。
        lock1_off_on: 闭锁1设定点下切换值 P20。
        lock2_action: 闭锁2设定点动作值。
        lock2_up_on: 闭锁2设定点上切换值 P20。
        lock2_off_on: 闭锁2设定点下切换值 P20。
    """

    source: str = ""
    page: int = 0
    location: str = ""
    manufacturer: str = ""
    model: str = ""
    serial_no: str = ""
    rated_pressure: str = ""
    alarm_action: str = ""
    alarm_up_on: str = ""
    alarm_off_on: str = ""
    lock1_action: str = ""
    lock1_up_on: str = ""
    lock1_off_on: str = ""
    lock2_action: str = ""
    lock2_up_on: str = ""
    lock2_off_on: str = ""

    def to_row(self) -> list[str]:
        """按 14 个目标字段顺序返回值列表。

        Returns:
            与 ``TARGET_FIELDS`` 顺序一致的字符串列表。
        """
        return [getattr(self, name) for name in TARGET_FIELDS]

    def to_dict(self) -> dict[str, Any]:
        """转换为普通字典（含来源与页码）。

        Returns:
            键为字段名的字典。
        """
        return asdict(self)
