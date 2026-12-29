"""OCR 值归一化与一致性校验。

所有自动改写都会写入 ``record.warnings``，保证可追溯、不静默改数。
"""

from __future__ import annotations

import re
from decimal import Decimal

from .models import DisturbanceRecord

# 横杠、汉字"一"及手写竖线/斜线（原件表示"无/不适用"）
_DASH_ONLY = re.compile(r"^[—–\-一|｜/]+$")
_NUMBER_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*([A-Za-z0-9℃%₂/]*|°C)")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})$")
# 手写时间冒号常被 OCR 识别为小数点/句点/全角冒号/短横，如 10:55.08、10.55.08
_TIME_SEP = r"[:：.．,，\-–]"
_TIME_FLEX_RE = re.compile(rf"^(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}})$")
_TIME_SHORT_RE = re.compile(rf"^(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}})$")
_PARTIAL_TIME_RE = re.compile(rf"^{_TIME_SEP}(\d{{2}}){_TIME_SEP}(\d{{2}})$")

# 1 mmH2O = 10 Pa（工程换算，与作业指导书 Pa 标准一致）
MMH2O_TO_PA = Decimal("10")
_MMH2O_UNIT = r"mm\s*H\s*[2₂]\s*[O0o]|mm\s*水\s*柱"
_MMH2O_VALUE_RE = re.compile(rf"([+-]?\d+(?:\.\d+)?)\s*({_MMH2O_UNIT})", re.IGNORECASE)


def convert_mmh2o_to_pa(text: str) -> tuple[str, int]:
    """把文本中所有 ``mmH2O`` 数值按 1 mmH2O = 10 Pa 换算为 ``Pa``。

    兼容 OCR 常见写法 ``mmH2O / mmH₂O / mmH20 / mm水柱`` 及正负号、小数、区间。

    Args:
        text: 单元格原始文本。

    Returns:
        ``(换算后文本, 替换次数)``；无 mmH2O 时原样返回、次数为 0。
    """
    if not text or not _MMH2O_VALUE_RE.search(text):
        return text, 0
    count = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        sign = "+" if m.group(1).startswith("+") else ""
        val = Decimal(m.group(1)) * MMH2O_TO_PA
        s = format(val, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return f"{sign}{s}Pa"

    return _MMH2O_VALUE_RE.sub(_repl, text), count


def clean_value(raw: str) -> str:
    """归一化单个单元格值，保留原始数值与单位。

    Args:
        raw: OCR 输出的原始单元格文本。

    Returns:
        归一化后的字符串；横杠占位统一为 ``—``，空白为 ``""``。
    """
    s = raw.strip()
    # 去掉 LaTeX 包裹与命令
    s = s.replace("$", "").replace("\\sim", "~").replace("\\approx", "~")
    s = re.sub(r"\^\{\\circ\}\s*C?", "℃", s)
    s = re.sub(r"\\circ", "°", s)
    s = s.replace("°C", "℃").replace("ºC", "℃")
    s = s.replace("℃C", "℃")
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    # 数字与单位之间的空格去掉（"195 mm" -> "195mm"，"-0.6 ℃" -> "-0.6℃"）
    s = re.sub(r"(\d)\s+(mmH2O|mmH₂O|mmH20|Pa|kPa|MPa|mm|℃|%|bar)\b", r"\1\2", s, flags=re.IGNORECASE)
    s = s.replace("～", "~").replace("−", "-").replace("－", "-")
    if not s or _DASH_ONLY.match(s):
        return "—" if s else ""
    return s


def _number_and_unit(text: str) -> tuple[float, str] | None:
    """从设定值/扰动变化字符串中解析数值与单位。"""
    m = _NUMBER_RE.search(text.replace(" ", ""))
    if not m:
        return None
    try:
        return float(m.group(1)), m.group(2)
    except ValueError:
        return None


def normalize_time(raw: str) -> str:
    """把 OCR 手写时间归一化为 ``HH:MM:SS``。

    兼容 ``10:55.08`` / ``10.55.08`` / ``10：55：08`` / ``14:12:0`` / ``10:55`` 等写法；
    无法识别为时间时原样返回（去掉首尾空格）。
    """
    s = raw.strip()
    m = _TIME_FLEX_RE.match(s)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 0 <= h <= 23 and 0 <= mi <= 59 and 0 <= sec <= 59:
            return f"{h:02d}:{mi:02d}:{sec:02d}"
        return s
    m = _TIME_SHORT_RE.match(s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}:00"
    return s


def _infer_hour(partial_time: str, start_time: str) -> str | None:
    """补全 OCR 丢失小时的时间（如 ``:01:54`` -> ``11:01:54``）。"""
    m = _PARTIAL_TIME_RE.match(partial_time)
    if not m:
        return None
    minute, second = int(m.group(1)), int(m.group(2))
    sm = _TIME_RE.match(start_time)
    if not sm:
        return None
    start_hour, start_minute = int(sm.group(1)), int(sm.group(2))
    # 稳定时间通常晚于开始时间；分钟回绕说明跨小时
    hour = start_hour + 1 if minute < start_minute else start_hour
    if hour > 23:
        return None
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def _fix_deviation_decimal(rec: DisturbanceRecord, ratio_limit: float) -> None:
    """稳态偏差超出扰动量 50% 时自动补回疑似遗漏的小数点，并写入提醒。

    原件手写常把 ``-2.28mm`` 写成 ``-228mm``。仅当偏差绝对值超过
    ``|扰动量| * ratio_limit`` 时按 10 的幂逐级缩小，直到落入阈值内；
    区间形式（如 ``-228mm~+4.75mm``）逐端点独立处理，保留原有正负号。

    Args:
        rec: 待校正的记录，原地修改 ``steady_deviation`` 与 ``warnings``。
        ratio_limit: 允许的偏差/扰动量比值上限（默认 0.5）。
    """
    delta = _number_and_unit(rec.disturbance)
    text = rec.steady_deviation
    if not delta or not text or _DASH_ONLY.match(text) or delta[0] == 0:
        return
    if not re.search(r"\d", rec.disturbance):
        return

    limit = abs(delta[0]) * ratio_limit
    matches = list(re.finditer(r"([+-]?)(\d+(?:\.\d+)?)", text))
    if not matches:
        return
    if max(abs(float(m.group(1) + m.group(2))) for m in matches) <= limit:
        return

    fixed = text
    for m in reversed(matches):
        sign, digits = m.group(1), m.group(2)
        val = float(sign + digits)
        if abs(val) <= limit:
            continue
        power = 0
        while abs(val) / (10 ** power) > limit and power < 4:
            power += 1
        scaled = val / (10 ** power)
        num_str = f"{scaled:.6f}".rstrip("0").rstrip(".")
        # 区间右侧或显式正号保留 "+"，便于与原件区间写法一致
        if sign == "+" or (sign == "" and "~" in text and m.start() > text.find("~")):
            if not num_str.startswith("-"):
                num_str = "+" + num_str
        fixed = fixed[: m.start()] + num_str + fixed[m.end() :]

    if fixed != text:
        rec.warnings.append(
            f"稳态偏差 {text} 超出扰动量 {rec.disturbance} 的 {ratio_limit:.0%}"
            f"（±{limit:g}），疑似遗漏小数点，已自动修正为 {fixed}，请核对原件"
        )
        rec.steady_deviation = fixed


def apply_corrections(rec: DisturbanceRecord, *, deviation_ratio_limit: float = 0.5) -> None:
    """对单组记录执行归一化与一致性校验，自动修正项均写入 ``warnings``。

    Args:
        rec: 待校正的记录，原地修改。
        deviation_ratio_limit: 稳态偏差/扰动量比值上限，超出则判定为疑似漏小数点。
    """
    from .models import FIELD_LABELS

    for attr, _ in FIELD_LABELS:
        setattr(rec, attr, clean_value(getattr(rec, attr)))

    # 0-) 时间字段分隔符规范化（OCR 常把手写冒号识别为小数点，如 10:55.08）
    for attr in ("start_time", "stable_time", "peak_time"):
        old = getattr(rec, attr)
        new = normalize_time(old)
        if new != old:
            setattr(rec, attr, new)
            rec.warnings.append(f"时间格式规范化：{old} → {new}")

    # 0) 单位换算：原件以 mmH2O 记录的压力量统一按 1 mmH2O = 10 Pa 换算为 Pa，
    #    与作业指导书 Pa 标准一致；换算明细写入 warnings 提醒用户。
    converted: list[str] = []
    for attr, label in FIELD_LABELS:
        raw = getattr(rec, attr)
        new_val, n = convert_mmh2o_to_pa(raw)
        if n:
            setattr(rec, attr, new_val)
            converted.append(f"{label} {raw} → {new_val}")
    if converted:
        rec.warnings.append(
            "单位换算（1 mmH2O = 10 Pa，按作业指导书 Pa 标准）：" + "；".join(converted)
        )

    # 1) 稳定时间小时缺失补全
    fixed_time = _infer_hour(rec.stable_time, rec.start_time)
    if fixed_time and fixed_time != rec.stable_time:
        rec.warnings.append(f"稳定时间补全小时：{rec.stable_time} → {fixed_time}（按开始时间推算）")
        rec.stable_time = fixed_time

    # 2) 扰动后设定值算术一致性：若开头多出误识负号，且与"开始值+扰动变化"一致则去掉
    start = _number_and_unit(rec.start_setpoint)
    delta = _number_and_unit(rec.disturbance)
    after = _number_and_unit(rec.after_setpoint)
    if start and delta and after:
        expected = start[0] + delta[0]
        actual = after[0]
        if abs(actual - expected) > 1e-6 and abs(-actual - expected) <= 1e-6 and actual != 0:
            corrected = rec.after_setpoint.lstrip("-－−")
            rec.warnings.append(
                f"扰动后设定值去除疑似误识负号：{rec.after_setpoint} → {corrected}"
                f"（{start[0]:g}{delta[0]:+g}={expected:g}）"
            )
            rec.after_setpoint = corrected

    # 3) 稳态偏差超出扰动量 50%：大概率漏写小数点，自动补回并提醒用户
    _fix_deviation_decimal(rec, deviation_ratio_limit)
    dev = _number_and_unit(rec.steady_deviation)
    if dev and delta and abs(delta[0]) > 0:
        values = [float(v) for v in re.findall(r"[+-]?\d+(?:\.\d+)?", rec.steady_deviation)]
        if values and max(abs(v) for v in values) > abs(delta[0]) * 2:
            rec.warnings.append(
                f"稳态偏差 {rec.steady_deviation} 仍明显大于扰动变化 {rec.disturbance}，"
                "请核对原件"
            )
