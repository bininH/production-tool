"""系统名称检索：统一「试验内容」12 类统称与作业指导书规则检索。

供系统名称确认窗口（用户输入后实时检索）与正式报告填写共用，
避免规则关键词与报告统称各自维护、出现宽泛词抢占不一致。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .guide_rules import GuideBook, GuideRule, load_rules

# 「试验内容」12 类系统统称：(统称, 命中正则, 排除正则)
# 按从具体到通用排列；排除正则用于阻止过热器/再热器/磨煤机之间互相抢占。
SYSTEM_CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("磨煤机出口温度控制系统", r"磨煤机.*出口温度|磨.*出口风温|磨.*出口温度|磨煤机.*风温", r"过热器|再热器|屏式"),
    ("磨煤机一次风量控制系统", r"磨煤机.*一次风量|磨.*一次风量|磨煤机.*入口空气流量|磨.*入口空气流量", r""),
    ("一次风压力控制系统", r"一次风压力|一次风压", r"磨煤机|二次风"),
    ("风量氧量控制系统", r"二次风总风量|送风总风量|总风量|风量|氧量|二次风|送风", r"磨煤机|一次风|入口空气流量"),
    ("给水控制系统", r"给水|汽包水位|中间点温度|给水泵", r""),
    ("过热汽温控制系统", r"过热汽温|主蒸汽温度|主汽温|过热器.*温度|过热器.*出温度|过热器|屏式过热器", r"再热"),
    ("再热汽温控制系统", r"再热汽温|再热蒸汽温度|再热器.*温度|再热器", r"过热"),
    ("炉膛压力控制系统", r"炉膛压力|炉膛负压", r"风箱|差压"),
    ("除氧器水位控制系统", r"除氧器水位", r""),
    ("除氧器压力控制系统", r"除氧器压力", r""),
    ("加热器水位控制系统", r"高加.*水位|低加.*水位|加热器.*水位|高加|低加|仇加|加热器|危疏", r"过热器|再热器|除氧器|凝汽器"),
    ("凝汽器水位控制系统", r"凝汽器水位|凝汽器", r""),
)

_T_PER_HOUR_RE = re.compile(r"t\s*[/／]\s*h|t\s*·\s*h\s*-?\s*1", re.IGNORECASE)


def is_t_per_hour(unit: str) -> bool:
    """判断扰动量单位是否为 t/h（兼容全角斜杠与 t·h-1 写法）。"""
    return bool(_T_PER_HOUR_RE.search(str(unit)))


def canonical_system(name: str, disturbance_unit: str = "") -> str | None:
    """将具体系统名归一为「试验内容」12 类统称；无法识别时返回 None。

    含「煤」且该工况扰动量单位为 t/h 时，一律归为「磨煤机一次风量控制系统」。
    """
    s = str(name).strip()
    if "煤" in s and is_t_per_hour(disturbance_unit):
        return "磨煤机一次风量控制系统"
    for category, pattern, excludes in SYSTEM_CATEGORIES:
        if excludes and re.search(excludes, s, re.IGNORECASE):
            continue
        if re.search(pattern, s, re.IGNORECASE):
            return category
    return None


@dataclass(frozen=True)
class SystemLookup:
    """用户输入系统名后的检索结果。"""

    name: str
    rule: GuideRule | None = None
    matched_keyword: str = ""
    category: str | None = None
    summary: str = "未匹配指导书规则"

    def to_dict(self) -> dict[str, Any]:
        """转换为可序列化字典。"""
        return {
            "系统名称": self.name,
            "命中规则": self.rule.system if self.rule else "未匹配",
            "命中关键词": self.matched_keyword,
            "试验内容统称": self.category or "",
            "品质标准": self.summary,
        }


def lookup_system(
    name: str,
    *,
    disturbance_unit: str = "",
    guide: GuideBook | None = None,
) -> SystemLookup:
    """按用户输入的系统名称检索指导书规则、品质标准与试验内容统称。

    Args:
        name: 用户确认/输入的系统名称。
        disturbance_unit: 该工况扰动量单位，可选；用于 t/h 统称判定。
        guide: 规则集；为 None 时加载内置作业指导书规则。

    Returns:
        ``SystemLookup`` 检索结果。
    """
    book = guide or load_rules()
    rule, keyword = book.match_detail(name)
    category = canonical_system(name, disturbance_unit)
    if rule is None:
        return SystemLookup(name=name, matched_keyword="", category=category)
    summary = f"{rule.system}｜{rule.standard_text()}"
    if category:
        summary += f"｜{category}"
    return SystemLookup(
        name=name,
        rule=rule,
        matched_keyword=keyword,
        category=category,
        summary=summary,
    )
