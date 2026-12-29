"""作业指导书扰动量规则加载与匹配（收紧关键词，排除词优先）。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "guide_rules.json"
_REGEX_CHARS = re.compile(r"[.*+?\[\]()|]")


def keyword_hit(keyword: str, text: str) -> bool:
    """判断关键词是否命中系统名称（支持 ``.*`` 正则片段，大小写不敏感）。"""
    if not keyword or not text:
        return False
    if _REGEX_CHARS.search(keyword):
        return re.search(keyword, text, re.IGNORECASE) is not None
    return keyword.casefold() in text.casefold()


@dataclass(frozen=True)
class GuideRule:
    """单个控制系统的品质指标规则。"""

    id: str
    system: str
    keywords: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    disturbance: dict[str, Any] | None = None
    steady_state: dict[str, Any] | None = None
    decay_ratio: tuple[float, float] | None = None
    stable_time_max_s: float | None = None
    variants: tuple[dict[str, Any], ...] = ()
    default_variant: str = ""
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GuideRule":
        """从 JSON 字典构造规则。"""
        ratio = data.get("decay_ratio")
        return cls(
            id=data["id"],
            system=data["system"],
            keywords=tuple(data.get("keywords", ())),
            exclude=tuple(data.get("exclude", ())),
            disturbance=data.get("disturbance"),
            steady_state=data.get("steady_state"),
            decay_ratio=tuple(ratio) if ratio else None,
            stable_time_max_s=data.get("stable_time_max_s"),
            variants=tuple(data.get("variants", ())),
            default_variant=data.get("default_variant", ""),
            note=data.get("note", ""),
        )

    def standard_text(self) -> str:
        """返回一行简明品质标准，供系统名称确认窗口检索展示。"""
        parts: list[str] = []
        if self.disturbance:
            parts.append(f"扰动±{self.disturbance['value']:g}{self.disturbance.get('unit', '')}")
        if self.steady_state:
            parts.append(f"稳态±{self.steady_state['value']:g}{self.steady_state.get('unit', '')}")
        if self.decay_ratio:
            parts.append(f"ψ≥{self.decay_ratio[0]:g}")
        if self.stable_time_max_s is not None:
            parts.append(f"≤{self.stable_time_max_s:g}s")
        return "｜".join(parts)


@dataclass(frozen=True)
class GuideBook:
    """作业指导书规则集。"""

    source: str
    edition: str
    rules: tuple[GuideRule, ...]
    defaults: dict[str, Any] = field(default_factory=dict)

    def match_detail(self, system_name: str) -> tuple[GuideRule | None, str]:
        """按系统名称检索最具体的规则，返回 ``(规则, 命中关键词)``。

        收紧策略：
        1) 命中任一 ``exclude`` 排除词的规则直接淘汰，杜绝宽泛词跨类别抢占；
        2) 仅允许命中具体 ``keywords``（无关键词的兜底规则不参与自动匹配）；
        3) 命中关键词越长、命中数量越多视为越具体；
        4) 关键词支持 ``.*`` 正则片段与大小写不敏感匹配，兼容手写 OCR 误识。
        """
        text = str(system_name or "").strip()
        if not text:
            return None, ""
        best: GuideRule | None = None
        best_kw = ""
        best_score = (0, 0)
        for rule in self.rules:
            if not rule.keywords:
                continue
            if any(keyword_hit(word, text) for word in rule.exclude):
                continue
            hits = [k for k in rule.keywords if keyword_hit(k, text)]
            if not hits:
                continue
            longest = max(hits, key=len)
            score = (len(longest), len(hits))
            if score > best_score:
                best, best_kw, best_score = rule, longest, score
        return best, best_kw

    def match(self, system_name: str) -> GuideRule | None:
        """按系统名称关键字匹配最具体的规则（排除词优先、具体词优先）。"""
        return self.match_detail(system_name)[0]


def load_rules(path: str | Path | None = None) -> GuideBook:
    """加载规则 JSON；未指定时使用内置作业指导书规则。

    Args:
        path: 自定义规则文件路径；``None`` 表示使用内置规则。

    Returns:
        ``GuideBook`` 实例。

    Raises:
        FileNotFoundError: 指定的规则文件不存在。
        ValueError: JSON 格式或必需字段缺失。
    """
    p = Path(path) if path else DEFAULT_RULES_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    return GuideBook(
        source=data.get("source", ""),
        edition=data.get("edition", ""),
        rules=tuple(GuideRule.from_dict(r) for r in data["rules"]),
        defaults=data.get("defaults", {}),
    )
