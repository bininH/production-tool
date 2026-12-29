"""按作业指导书规则判定扰动试验数据是否合规。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .guide_rules import GuideBook, GuideRule
from .models import DisturbanceRecord

_NUM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*([A-Za-z0-9℃%³₂/]*)")
_TIME_SEP = r"[:：.．,，\-–]"
_TIME_RE = re.compile(rf"^(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}})$")
_TIME_SHORT_RE = re.compile(rf"^(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}})$")

# 压力单位到 Pa 的换算系数（1 mmH2O = 10 Pa，工程换算）
_PRESSURE_TO_PA = {
    "pa": 1.0,
    "mmh2o": 10.0,
    "mmh₂o": 10.0,
    "mmh20": 10.0,
    "mm水柱": 10.0,
    "kpa": 1000.0,
    "mpa": 1000000.0,
}


def _pressure_factor(unit: str) -> float | None:
    """返回压力单位相对 Pa 的换算系数；非压力单位返回 None。"""
    return _PRESSURE_TO_PA.get(unit.strip().lower().replace(" ", ""))


def _first_number_and_unit(text: str) -> tuple[float, str] | None:
    """提取首个数值及其单位。"""
    m = _NUM_RE.search(text.replace(" ", ""))
    if not m:
        return None
    return float(m.group(1)), m.group(2)


def _all_numbers_and_units(text: str) -> list[tuple[float, str]]:
    """提取文本中所有带符号数值及其单位（用于稳态偏差区间）。"""
    return [(float(m.group(1)), m.group(2)) for m in _NUM_RE.finditer(text.replace(" ", ""))]


def _to_standard(value: float, unit: str, standard_unit: str) -> tuple[float, bool]:
    """压力量按标准单位归一；返回 ``(换算后数值, 是否发生单位换算)``。"""
    std_factor = _pressure_factor(standard_unit)
    act_factor = _pressure_factor(unit)
    if std_factor is not None and act_factor is not None:
        return value * act_factor / std_factor, act_factor != std_factor
    return value, False


@dataclass
class Judgement:
    """单组扰动数据的判定结果。"""

    record: DisturbanceRecord
    rule: GuideRule | None
    variant: str = ""
    checks: dict[str, str] = field(default_factory=dict)
    verdict: str = "无法判定"
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        """转换为可序列化字典。"""
        return {
            "系统名称": self.record.system,
            "组别": self.record.group_no,
            "适用规则": self.rule.system if self.rule else "未匹配",
            "型式": self.variant,
            "判定": self.verdict,
            "扰动量核查": self.checks.get("扰动量", ""),
            "稳态偏差核查": self.checks.get("稳态偏差", ""),
            "衰减率核查": self.checks.get("衰减率", ""),
            "稳定时间核查": self.checks.get("稳定时间", ""),
            "说明": "; ".join(self.reasons),
        }


def _first_number(text: str) -> float | None:
    """提取文本中第一个数字。"""
    m = _NUM_RE.search(text.replace(" ", ""))
    return float(m.group(1)) if m else None


def _all_numbers(text: str) -> list[float]:
    """提取文本中所有带符号数字（用于稳态偏差范围）。"""
    return [float(m.group(1)) for m in _NUM_RE.finditer(text.replace(" ", ""))]


def _parse_time(text: str) -> tuple[int, int, int] | None:
    """解析 HH:MM:SS 或 HH:MM（分隔符兼容 OCR 误识的点/全角冒号/短横）。"""
    s = str(text).strip()
    m = _TIME_RE.match(s)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 0 <= h <= 23 and 0 <= mi <= 59 and 0 <= sec <= 59:
            return h, mi, sec
        return None
    m = _TIME_SHORT_RE.match(s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return h, mi, 0
    return None


def _duration_seconds(start: str, end: str) -> int | None:
    """计算两个时间字符串之间的秒数，跨午夜自动加 24h。"""
    a, b = _parse_time(start), _parse_time(end)
    if not a or not b:
        return None
    sa = a[0] * 3600 + a[1] * 60 + a[2]
    sb = b[0] * 3600 + b[1] * 60 + b[2]
    if sb < sa:
        sb += 86400
    return sb - sa


def _is_blank(text: str) -> bool:
    """判断是否为未填写或无数据占位。"""
    return not text or text.strip() in ("—", "-", "一", "无")


def judge_record(
    rec: DisturbanceRecord,
    guide: GuideBook,
    *,
    heater_type: str | None = None,
) -> Judgement:
    """按指导书规则判定单组扰动数据。

    Args:
        rec: 已解析的扰动记录。
        guide: 规则集。
        heater_type: 加热器型式（"立式"/"卧式"）；为 None 时按规则默认型式（卧式）。

    Returns:
        ``Judgement`` 判定对象。
    """
    rule = guide.match(rec.system)
    j = Judgement(record=rec, rule=rule)
    if rule is None:
        j.verdict = "无法判定"
        j.reasons.append("作业指导书中未找到对应系统规则")
        return j

    # 多型式规则（如加热器水位：立式 50mm / 卧式 30mm）
    disturbance = rule.disturbance
    steady = rule.steady_state
    if rule.variants:
        # 默认按规则中的 default_variant（卧式），仅当用户显式选择立式时才切换。
        variant_name = heater_type or rule.default_variant or guide.defaults.get("heater_type", "")
        chosen = next((v for v in rule.variants if v["name"] == variant_name), None)
        if chosen is None:
            chosen = rule.variants[0]
        j.variant = chosen["name"]
        disturbance = chosen["disturbance"]
        steady = chosen["steady_state"]

    has_disturbance = disturbance is not None
    has_steady = steady is not None
    failed, missing = False, False

    # 1) 扰动量核查（± 均视为合规，比较绝对值；压力量按标准单位归一，兼容 mmH2O/Pa）
    if has_disturbance and disturbance is not None:
        expected = float(disturbance["value"])
        unit = disturbance.get("unit", "")
        tol = float(disturbance.get("tolerance", 0))
        pair = _first_number_and_unit(rec.disturbance)
        if pair is None:
            j.checks["扰动量"] = "未填写"
            missing = True
        else:
            actual, converted = _to_standard(abs(pair[0]), pair[1], unit)
            note = f"（原件 {abs(pair[0]):g}{pair[1]} 折算）" if converted else ""
            if abs(actual - expected) <= tol:
                j.checks["扰动量"] = f"符合（{actual:g}{unit} = ±{expected:g}{unit}）{note}"
            else:
                j.checks["扰动量"] = f"不符合（实测 {actual:g}{unit}，要求 ±{expected:g}{unit}）{note}"
                failed = True
                j.reasons.append(f"扰动量不符：要求 ±{expected:g}{unit}，实际 {rec.disturbance}")

    # 2) 稳态偏差核查（区间两端绝对值均不得超过稳态品质指标；压力量统一折算到标准单位）
    if has_steady and steady is not None:
        limit = float(steady["value"])
        unit = steady.get("unit", "")
        pairs = _all_numbers_and_units(rec.steady_deviation)
        if not pairs:
            j.checks["稳态偏差"] = "未填写"
            missing = True
        else:
            norm = [_to_standard(abs(v), u, unit) for v, u in pairs]
            worst = max(n for n, _ in norm)
            note = "（原件已按压力单位折算）" if any(c for _, c in norm) else ""
            if worst <= limit + 1e-6:
                j.checks["稳态偏差"] = f"符合（最大 |偏差| {worst:g} ≤ ±{limit:g}{unit}）{note}"
            else:
                j.checks["稳态偏差"] = f"不符合（最大 |偏差| {worst:g} > ±{limit:g}{unit}）{note}"
                failed = True
                j.reasons.append(f"稳态偏差超限：{rec.steady_deviation}，要求 ±{limit:g}{unit}")

    # 3) 衰减率核查：原件未填按 ψ=1（非周期衰减）计，视为符合
    if rule.decay_ratio:
        lo, hi = rule.decay_ratio
        assumed = _is_blank(rec.decay_ratio)
        if assumed:
            val = float(guide.defaults.get("blank_decay_ratio", 1.0))
        else:
            val = _first_number(rec.decay_ratio)
        if val is None:
            j.checks["衰减率"] = "未识别"
            missing = True
        elif assumed:
            j.checks["衰减率"] = f"符合（原件未填，按 ψ={val:g} 计）"
        elif val >= 1.0:
            j.checks["衰减率"] = f"符合（ψ={val:g}，非周期衰减，视为满足 {lo:g}～{hi:g}）"
        elif lo <= val <= hi:
            j.checks["衰减率"] = f"符合（ψ={val:g}，要求 {lo:g}～{hi:g}）"
        else:
            j.checks["衰减率"] = f"不符合（ψ={val:g}，要求 {lo:g}～{hi:g}）"
            failed = True
            j.reasons.append(f"衰减率 ψ={val:g} 超出 {lo:g}～{hi:g}")

    # 4) 稳定时间核查
    if rule.stable_time_max_s is not None:
        dur = _duration_seconds(rec.start_time, rec.stable_time)
        if dur is None:
            j.checks["稳定时间"] = "未填写"
            missing = True
        else:
            limit = rule.stable_time_max_s
            if dur <= limit:
                j.checks["稳定时间"] = f"符合（{dur}s ≤ {limit:g}s）"
            else:
                j.checks["稳定时间"] = f"不符合（{dur}s > {limit:g}s）"
                failed = True
                j.reasons.append(f"稳定时间 {dur}s 超过限值 {limit:g}s")

    if failed:
        j.verdict = "不符合"
    elif missing:
        j.verdict = "待补数据"
    else:
        j.verdict = "符合"
    return j


def judge_all(
    records: list[DisturbanceRecord],
    guide: GuideBook,
    *,
    heater_type: str | None = None,
) -> list[Judgement]:
    """批量判定所有扰动记录。"""
    return [judge_record(r, guide, heater_type=heater_type) for r in records]


@dataclass
class SystemQuality:
    """单系统调节品质判定（仅依据稳定时间与衰减率）。"""

    system: str
    rule: str = ""
    stable_time_limit_s: float | None = None
    stable_time_max_s: float | None = None
    stable_time_exceeded: bool = False
    decay_ratio_min: float | None = None
    decay_ratio_min_actual: float | None = None
    decay_ratio_failed: bool = False
    poor: bool = False
    reasons: list[str] = field(default_factory=list)
    phrase: str = "可以看出该调节系统调节品质良好"

    def to_dict(self) -> dict[str, object]:
        """转换为可序列化字典。"""
        return {
            "系统名称": self.system,
            "适用规则": self.rule,
            "稳定时间标准_s": self.stable_time_limit_s,
            "稳定时间实测最大_s": self.stable_time_max_s,
            "稳定时间偏大": self.stable_time_exceeded,
            "衰减率标准下限": self.decay_ratio_min,
            "衰减率实测最小": self.decay_ratio_min_actual,
            "衰减率不合格": self.decay_ratio_failed,
            "调节品质": "欠佳" if self.poor else "良好",
            "描述": self.phrase,
            "判定说明": "; ".join(self.reasons),
        }


def judge_system_quality(
    records: list[DisturbanceRecord],
    guide: GuideBook,
    *,
    heater_type: str | None = None,
) -> list[SystemQuality]:
    """按系统汇总判定调节品质：稳定时间是否偏大、衰减率是否低于标准。

    某系统规则未规定稳定时间（如加热器水位）时不判定稳定时间；
    衰减率原件未填按 ψ=1（非周期衰减）计，视为符合要求。

    Args:
        records: 已解析并校正的扰动记录。
        guide: 指导书规则集。
        heater_type: 加热器型式（"立式"/"卧式"）。

    Returns:
        按原件出现顺序排列的 ``SystemQuality`` 列表。
    """
    ordered: dict[str, list[DisturbanceRecord]] = {}
    for rec in records:
        ordered.setdefault(rec.system, []).append(rec)

    results: list[SystemQuality] = []
    for system, items in ordered.items():
        rule = guide.match(system)
        q = SystemQuality(system=system, rule=rule.system if rule else "未匹配")
        if rule is None:
            results.append(q)
            continue
        stable_limit = rule.stable_time_max_s
        decay_lo = rule.decay_ratio[0] if rule.decay_ratio else None
        q.stable_time_limit_s = stable_limit
        q.decay_ratio_min = decay_lo
        for rec in items:
            if stable_limit is not None:
                dur = _duration_seconds(rec.start_time, rec.stable_time)
                if dur is not None:
                    q.stable_time_max_s = dur if q.stable_time_max_s is None else max(q.stable_time_max_s, dur)
                    if dur > stable_limit:
                        q.stable_time_exceeded = True
                        q.reasons.append(f"稳定时间 {dur}s > 标准 {stable_limit:g}s")
            if decay_lo is not None:
                val = (
                    float(guide.defaults.get("blank_decay_ratio", 1.0))
                    if _is_blank(rec.decay_ratio)
                    else _first_number(rec.decay_ratio)
                )
                if val is not None:
                    q.decay_ratio_min_actual = (
                        val if q.decay_ratio_min_actual is None else min(q.decay_ratio_min_actual, val)
                    )
                    if val < decay_lo:
                        q.decay_ratio_failed = True
                        q.reasons.append(f"衰减率 ψ={val:g} < 标准 {decay_lo:g}")
        q.poor = q.stable_time_exceeded or q.decay_ratio_failed
        if q.stable_time_exceeded and q.decay_ratio_failed:
            q.phrase = "可以看出该调节系统调节时间较长，收敛较慢"
        elif q.stable_time_exceeded:
            q.phrase = "可以看出该调节系统调节时间较长"
        elif q.decay_ratio_failed:
            q.phrase = "可以看出该调节系统收敛较慢"
        results.append(q)
    return results
