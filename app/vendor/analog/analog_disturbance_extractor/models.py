"""模拟量定值扰动试验数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field

# 目标字段（与原件表格列名一一对应）
FIELD_LABELS: tuple[tuple[str, str], ...] = (
    ("start_time", "开始时间"),
    ("start_setpoint", "开始时设定值"),
    ("stable_time", "稳定时间"),
    ("disturbance", "扰动变化"),
    ("after_setpoint", "扰动后设定值"),
    ("steady_deviation", "稳态偏差"),
    ("max_overshoot", "最大超调"),
    ("peak_time", "峰值时间"),
    ("decay_ratio", "衰减率"),
)


@dataclass
class DisturbanceRecord:
    """单组系统定值扰动试验数据。"""

    system: str = ""
    test_date: str = ""
    page: int = 0
    group_no: int = 0
    source: str = ""

    start_time: str = ""
    start_setpoint: str = ""
    stable_time: str = ""
    disturbance: str = ""
    after_setpoint: str = ""
    steady_deviation: str = ""
    max_overshoot: str = ""
    peak_time: str = ""
    decay_ratio: str = ""

    warnings: list[str] = field(default_factory=list)

    @property
    def direction(self) -> str:
        """扰动方向：正扰动 / 负扰动 / 未知。"""
        text = self.disturbance.replace(" ", "")
        if text.startswith("+"):
            return "正扰动"
        if text.startswith("-"):
            return "负扰动"
        return ""

    def to_dict(self) -> dict[str, str | int | list[str]]:
        """转换为可序列化字典，键名使用中文列名。"""
        data: dict[str, str | int | list[str]] = {
            "系统名称": self.system,
            "试验日期": self.test_date,
            "页": self.page,
            "组别": self.group_no,
            "扰动方向": self.direction,
        }
        for attr, label in FIELD_LABELS:
            data[label] = getattr(self, attr)
        if self.warnings:
            data["核验提示"] = "; ".join(self.warnings)
        return data


@dataclass
class DocumentMeta:
    """表单页眉元信息。"""

    project_name: str = ""
    test_date: str = ""
    standard: str = ""
    source: str = ""
