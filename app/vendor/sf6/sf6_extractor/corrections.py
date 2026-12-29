"""OCR 特殊字符校正规则。

OCR 对罗马数字、希腊字母等非 ASCII 字符存在系统性误识别，
本模块集中管理这些校正规则，解析后统一应用，便于后续扩展。

规则分三类：
- CHAR_CORRECTIONS：字段内字符级替换，适用于确定性的单字符误识别。
- VALUE_CORRECTIONS：整值精确替换。
- PATTERN_CORRECTIONS：正则模式替换，适用于同类批量误识别（如测点位置的罗马数字）。
"""

from __future__ import annotations

import re
from typing import Callable

from .models import SF6Record

# 字符级替换：{字段名: {误识别字符: 正确字符}}
CHAR_CORRECTIONS: dict[str, dict[str, str]] = {
    # 出厂编号：希腊字母大写 Phi（U+03A6）被 OCR 误识别为带斜杠的 o（U+00F8）
    "serial_no": {"\u00f8": "\u03a6"},
}

# 整值替换：{字段名: {OCR 原值: 正确值}}（保留给精确匹配场景）
VALUE_CORRECTIONS: dict[str, dict[str, str]] = {}


# 模式替换：{字段名: [(正则, 替换函数), ...]}
def _to_roman_location(match: re.Match[str]) -> str:
    """把 NL + 1~2 个大写 I + -数字 归一化为罗马数字二 Ⅱ（U+2161）。"""
    return f"{match.group(1)}\u2161{match.group(2)}"


PATTERN_CORRECTIONS: dict[str, list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]]] = {
    # 测点位置：NLⅡ 被 OCR 识别成 1~2 个大写 I（如 NLI-05、NLII-03），
    # 真值为罗马数字二 Ⅱ（U+2161）。用模式统一归一化，新增同格式测点自动适用。
    "location": [(re.compile(r"^(NL)I{1,2}(-\d+)$"), _to_roman_location)],
}


def apply_corrections(rec: SF6Record) -> SF6Record:
    """对一条记录应用全部 OCR 校正规则（原地修改并返回）。

    Args:
        rec: 已完成字段解析的记录。

    Returns:
        应用校正后的同一条记录对象。
    """
    for field, mapping in VALUE_CORRECTIONS.items():
        current = getattr(rec, field)
        if current in mapping:
            setattr(rec, field, mapping[current])

    for field, mapping in CHAR_CORRECTIONS.items():
        current = getattr(rec, field)
        for wrong, right in mapping.items():
            current = current.replace(wrong, right)
        setattr(rec, field, current)

    for field, rules in PATTERN_CORRECTIONS.items():
        current = getattr(rec, field)
        for pattern, replacer in rules:
            current = pattern.sub(replacer, current)
        setattr(rec, field, current)

    return rec
