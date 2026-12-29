# -*- coding: utf-8 -*-
"""按《模拟量扰动试验报告-模板.doc》填写各系统扰动数据、表格与趋势图附录（单文件可复用工具）。

用法：
    python 填充模拟量扰动试验报告.py
    python 填充模拟量扰动试验报告.py --picture-dir "C:/Users/bin/Desktop/模拟量扰动/picture"
    python 填充模拟量扰动试验报告.py --picture-dir <目录> --picture-map 图片映射.json

模板须为"接受全部修订后的净版"（蓝色字体为待替换占位）；程序克隆模板样式段落与表格，
仅替换文字并把蓝色改为黑色，保证字体/字号/边框/页眉页脚与模板完全一致。
趋势图按"系统名称+扰动量"检索：支持单张 ± 合图与 +/- 两张分图；名称略有差异时
自动模糊识别并输出《图片匹配确认清单.csv》，用户确认后可写入 --picture-map 复用。
「试验内容」一节按 12 类系统统称去重描述（含「煤」且扰动量单位为 t/h 的系统归为
「磨煤机一次风量控制系统」）；稳态偏差保留位数在同一系统各工况间以最多者为准；
第 5 节小标题/正文/表题统一补「控制系统」后缀；「附录」标题下按模板样式列出全部附图名称。
按系统对比稳定时间与衰减率标准，欠佳系统改写正文品质描述并在结论中列出；
存在缺图工况时弹出补选窗口从插图文件夹全部图片中挑选。附录插图高宽固定为
高 12.18 cm、宽 23.11 cm（不按原图比例缩放）。弹窗选择原始 PDF 与插图文件夹
请运行 `模拟量扰动试验报告_一键生成.py`。
"""

from __future__ import annotations

import argparse
import copy
import csv
import difflib
import hashlib
import json
import re
from collections import OrderedDict
from decimal import Decimal
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from docx.table import Table
from docx.text.paragraph import Paragraph

try:
    from analog_disturbance_extractor.picture_confirm import (
        MissingPictureRow,
        confirm_missing_pictures,
    )
    from analog_disturbance_extractor.guide_rules import load_rules
    from analog_disturbance_extractor.system_lookup import (
        SYSTEM_CATEGORIES,
        canonical_system as _lookup_canonical_system,
    )
except ImportError:  # 允许单脚本脱离包目录运行
    MissingPictureRow = None  # type: ignore[assignment,misc]
    confirm_missing_pictures = None  # type: ignore[assignment]
    load_rules = None  # type: ignore[assignment]
    SYSTEM_CATEGORIES = None  # type: ignore[assignment,misc]
    _lookup_canonical_system = None  # type: ignore[assignment]

_TIME_SEP = r"[:：.．,，\-–]"
_TIME_RE = re.compile(rf"^(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}})$")
_TIME_SHORT_RE = re.compile(rf"^(\d{{1,2}}){_TIME_SEP}\s*(\d{{1,2}})$")
_VALUE_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*(.*)$")
_DIST_RE = re.compile(r"([±+\-])\s*(\d+(?:\.\d+)?)\s*(mm|℃|°C|kPa|Pa|%)?", re.IGNORECASE)
_BLACK = {"", "—", "-", "一", "无"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
_CAPTION_STYLE = "MCS模板表格、图片标题"
# 附录插图固定尺寸（用户指定：高 12.18 cm、宽 23.11 cm；同时指定宽度与高度，不按比例缩放）
_FIGURE_WIDTH_CM = 23.11
_FIGURE_HEIGHT_CM = 12.18
_TEMPLATE_IMG_WIDTH_PT = _FIGURE_WIDTH_CM * 72 / 2.54  # 兼容旧别名
_GUIDE_RULES_PATH = Path(__file__).resolve().parent / "analog_disturbance_extractor" / "guide_rules.json"

# 兜底品质标准（与 guide_rules.json 同步收紧）：(具体关键词, 排除词, 衰减率下限, 稳定时间上限_s)
# 仅当无法加载同目录 guide_rules.json 时使用；None 表示该项无标准要求。
_QUALITY_STANDARDS: tuple[tuple[tuple[str, ...], tuple[str, ...], float | None, float | None], ...] = (
    (("汽包水位",), ("除氧器", "凝汽器", "加热器", "低加", "高加"), 0.75, 300),
    (("过热汽温", "过热蒸汽温度", "主汽温", "屏式过热器", r"过热器.*出温度", r"过热器.*温度控制"), ("再热", "磨煤机", "煤机"), 0.75, 900),
    (("再热汽温", "再热蒸汽温度", r"再热器.*出温度", r"再热器.*温度"), ("过热", "磨煤机", "煤机"), 0.75, 1800),
    (("炉膛压力", "炉膛负压"), ("风箱", "差压"), 0.9, 180),
    (("二次风箱", "风箱差压", r"风箱.*差压"), ("磨煤机", "一次风", "增压风机"), 0.9, 60),
    (("二次风总风量", "送风总风量", "总风量"), ("磨煤机", "一次风", "入口空气流量"), 0.9, 60),
    (("一次风压", "一次风压力"), ("磨煤机", "二次风", "风箱"), 0.9, 60),
    (("磨煤机入口一次风", "磨煤机一次风", "磨煤机入口空气流量", r"磨.*入口空气流量", r"磨.*一次风量"), ("出口温度", "出口风温"), 0.9, 20),
    (("磨煤机出口温度", r"磨煤机.*出口温度", r"磨煤机.*出口风温", r"磨.*出口风温", r"磨.*出口温度"), ("过热器", "再热器", "屏式", "过热汽温", "再热汽温"), 0.9, 300),
    (("除氧器水位",), ("凝汽器", "汽包", "加热器"), 0.75, 600),
    (("除氧器压力",), ("增压风机", "一次风", "炉膛"), 0.75, 60),
    (("低加水位", "高加水位", "加热器水位", "低加水化", "仇加水位", r"高加.*水位", r"低加.*水位", "危疏"), ("过热器", "再热器", "除氧器", "凝汽器"), 0.75, None),
    (("凝汽器水位",), ("除氧器", "汽包", "加热器"), 0.75, 480),
    (("pH", "浆液塔", "吸收塔pH"), (), 0.75, 1800),
    (("增压风机", "增压风机动叶"), ("磨煤机", "一次风", "炉膛"), None, 45),
    (("NOx", "脱硝"), (), 0.75, 900),
    ((), (), 0.75, None),
)

# 归一化系统名时剔去的通用词，便于"7高加±30"与"7号高加水位"这类略称互相匹配
_NOISE_WORDS = (
    "磨煤机", "高压加热器", "低压加热器", "加热器", "调节系统", "控制系统",
    "系统", "控制", "水位", "液位", "出口温度", "出口风温", "温度", "风温",
    "出口", "磨", "号", "定值", "扰动", "试验", "压力", "风量",
)

# 「试验内容」12 类系统统称（与 system_lookup.SYSTEM_CATEGORIES 同源；排除词防止跨类别抢占）
_FALLBACK_SYSTEM_CATEGORIES: tuple[tuple[str, str, str], ...] = (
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
_SYSTEM_CATEGORIES = SYSTEM_CATEGORIES or _FALLBACK_SYSTEM_CATEGORIES
_REGEX_CHARS = re.compile(r"[.*+?\[\]()|]")


def _keyword_hit(keyword: str, text: str) -> bool:
    """关键词命中（支持 ``.*`` 正则片段与大小写不敏感）。"""
    if not keyword or not text:
        return False
    if _REGEX_CHARS.search(keyword):
        return re.search(keyword, text, re.IGNORECASE) is not None
    return keyword.casefold() in text.casefold()


def _is_t_per_hour(unit: str) -> bool:
    """判断扰动量单位是否为 t/h（兼容全角斜杠与 t·h-1 写法）。"""
    return bool(re.search(r"t\s*[/／]\s*h|t\s*·\s*h\s*-?\s*1", str(unit), re.IGNORECASE))


def canonical_system(name: str, disturbance_unit: str = "") -> str | None:
    """将原始记录中的具体系统名归一为「试验内容」使用的统称；无法识别时返回 None。

    含「煤」且该工况扰动量单位为 t/h 时，一律归为「磨煤机一次风量控制系统」。
    """
    if _lookup_canonical_system is not None:
        return _lookup_canonical_system(name, disturbance_unit)
    s = str(name).strip()
    if "煤" in s and _is_t_per_hour(disturbance_unit):
        return "磨煤机一次风量控制系统"
    for category, pattern, excludes in _SYSTEM_CATEGORIES:
        if excludes and re.search(excludes, s, re.IGNORECASE):
            continue
        if re.search(pattern, s, re.IGNORECASE):
            return category
    return None


def canonical_system_names(
    systems: list[str],
    records_by_system: dict[str, list[dict]] | None = None,
) -> tuple[list[str], list[str]]:
    """按首次出现顺序去重返回统称，并列出未能归类的原始系统名。

    Args:
        systems: 系统名称列表。
        records_by_system: 系统名到其扰动记录的映射；用于按扰动量单位判定统称。
    """
    result: list[str] = []
    unknown: list[str] = []
    for sys_name in systems:
        unit = ""
        if records_by_system:
            for rec in records_by_system.get(sys_name, []):
                u = _split_value(rec.get("扰动变化", ""))[1]
                if u:
                    unit = u
                    break
        cat = canonical_system(sys_name, unit)
        if cat is None:
            unknown.append(sys_name)
            result.append(sys_name)
        elif cat not in result:
            result.append(cat)
    return result, unknown


def full_system_name(name: str) -> str:
    """第 5 节小标题与正文使用完整名称，统一补「控制系统」后缀。

    例：'4号低加水位' -> '4号低加水位控制系统'；
        '3号低加水位控制' -> '3号低加水位控制系统'（避免 '控制系统控制'）。
    """
    s = str(name).strip()
    for suffix in ("控制系统", "调节系统", "系统", "控制", "调节"):
        if s.endswith(suffix):
            s = s[: -len(suffix)].strip()
            break
    return f"{s}控制系统"


def _is_blank(text: str) -> bool:
    """判断是否为未填写/无数据占位。"""
    return str(text).strip() in _BLACK


def _split_value(text: str) -> tuple[str, str]:
    """拆分数值与单位，如 '160mm' -> ('160', 'mm')。"""
    s = str(text).strip().replace("℃", " ℃").replace("°C", " ℃")
    s = " ".join(s.split())
    m = _VALUE_RE.match(s)
    if not m:
        return s, ""
    return m.group(1), m.group(2).strip()


def _fmt_value(text: str, *, plus_sign: bool = False) -> str:
    """按模板风格格式化数值与单位（数字和单位间留一个空格）。"""
    if _is_blank(text):
        return "-"
    num, unit = _split_value(text)
    if plus_sign and not num.startswith(("+", "-")):
        num = "+" + num
    return f"{num} {unit}".strip()


def _deviation_digits(text: str) -> int:
    """返回单条稳态偏差区间中的最多小数位数（非数值返回 0）。"""
    if _is_blank(text):
        return 0
    s = str(text).strip().replace("～", "~").replace("℃", " ℃")
    parts = [p.strip() for p in s.split("~") if p.strip()]
    nums = [_split_value(p)[0] for p in parts]
    decimals = [
        len(num.partition(".")[2])
        for num in nums
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", num)
    ]
    return max(decimals, default=0)


def _system_deviation_digits(items: list[dict]) -> int:
    """同一系统下不同扰动量工况的稳态偏差保留位数，以最多者为准。"""
    return max((_deviation_digits(rec.get("稳态偏差", "")) for rec in items), default=0)


def _fmt_deviation(text: str, *, digits: int | None = None) -> str:
    """格式化稳态偏差区间：'-4.9mm~+5.1mm' -> '-4.9 mm～+5.1 mm'。

    上下限小数位数保持一致，以小数位较多者为准（不足补 0）：
    '-0.5mm~+7.57mm' -> '-0.50 mm～+7.57 mm'。
    同一系统跨工况统一时可由 ``digits`` 指定系统级最多小数位数。
    """
    if _is_blank(text):
        return "-"
    s = str(text).strip().replace("～", "~").replace("℃", " ℃")
    parts = [p.strip() for p in s.split("~") if p.strip()]
    nums = [_split_value(p)[0] for p in parts]
    local_digits = max(
        (len(num.partition(".")[2]) for num in nums
         if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", num)),
        default=0,
    )
    n_digits = max(local_digits, int(digits or 0))
    quant = Decimal(1).scaleb(-n_digits)
    formatted: list[str] = []
    for part, num in zip(parts, nums):
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", num):
            num = format(Decimal(num).quantize(quant), "f")
        if not num.startswith(("+", "-")):
            num = "+" + num
        _, unit = _split_value(part)
        formatted.append(f"{num} {unit}".strip())
    return "～".join(formatted)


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


def _delta_seconds(start: str, end: str) -> int | None:
    """计算两个时间字符串的秒差，跨午夜自动加 24h。"""
    a, b = _parse_time(start), _parse_time(end)
    if not a or not b:
        return None
    sa = a[0] * 3600 + a[1] * 60 + a[2]
    sb = b[0] * 3600 + b[1] * 60 + b[2]
    if sb < sa:
        sb += 86400
    return sb - sa


def _fmt_date(date_str: str) -> str:
    """将 2026-11-20 / 2026.11.20 转为模板格式 '2026年11月20日'。"""
    m = re.match(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", str(date_str).strip())
    if not m:
        return str(date_str).strip()
    return f"{int(m.group(1)):04d}年{int(m.group(2)):02d}月{int(m.group(3)):02d}日"


def _black_run(rpr_template) -> object:
    """构造与模板 run 格式一致但去掉蓝色提示色的 rPr。"""
    if rpr_template is None:
        return None
    rpr = copy.deepcopy(rpr_template)
    for color in rpr.findall(qn("w:color")):
        rpr.remove(color)
    return rpr


def _set_paragraph_text(p: Paragraph, text: str) -> None:
    """替换段落文字，沿用原段落样式与首个 run 的字体格式，并去除蓝色。"""
    p_elem = p._p
    first_rpr = None
    for r in p.runs:
        if r._element.rPr is not None:
            first_rpr = r._element.rPr
            break
    for child in list(p_elem):
        if child.tag in (qn("w:r"), qn("w:hyperlink"), qn("w:ins"), qn("w:del")):
            p_elem.remove(child)
    run = p.add_run(text)
    new_rpr = _black_run(first_rpr)
    if new_rpr is not None:
        if run._element.rPr is not None:
            run._element.remove(run._element.rPr)
        run._element.insert(0, new_rpr)
    # 段落标记自身的 rPr 颜色也一并去掉，避免残留蓝色
    if p_elem.pPr is not None:
        mark_rpr = p_elem.pPr.find(qn("w:rPr"))
        if mark_rpr is not None:
            for color in mark_rpr.findall(qn("w:color")):
                mark_rpr.remove(color)


def _set_cell_text(cell, text: str) -> None:
    """替换表格单元格文字，沿用单元格原字体/字号/对齐并去掉蓝色。"""
    p = cell.paragraphs[0]
    _set_paragraph_text(p, text)
    for extra in cell.paragraphs[1:]:
        extra._p.getparent().remove(extra._p)


def _clone_paragraph(template_p: Paragraph, text: str) -> object:
    """深拷贝模板段落元素并替换文字。"""
    el = copy.deepcopy(template_p._p)
    p = Paragraph(el, template_p._parent)
    _set_paragraph_text(p, text)
    return el


def _clone_table(template_tbl: Table, values: list[str]) -> object:
    """深拷贝模板表格元素并替换数据行（保留表头、列宽、边框与字体，去除蓝色提示色）。"""
    el = copy.deepcopy(template_tbl._tbl)
    for color in list(el.iter(qn("w:color"))):
        if color.get(qn("w:val")) == "0000FF":
            color.getparent().remove(color)
    tbl = Table(el, template_tbl._parent)
    for c, val in enumerate(values):
        _set_cell_text(tbl.rows[1].cells[c], val)
    return el


def _group_by_system(records: list[dict]) -> OrderedDict[str, list[dict]]:
    """按系统分组，组内按开始时间（当日）排序，组间按各自首次开始时间排序。"""
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for rec in records:
        groups.setdefault(rec["系统名称"], []).append(rec)
    for items in groups.values():
        items.sort(key=lambda r: r.get("开始时间", ""))
    return OrderedDict(sorted(groups.items(), key=lambda kv: kv[1][0].get("开始时间", "")))


def _direction(rec: dict) -> str:
    """根据扰动变化符号返回'正向'/'负向'。"""
    val = _split_value(rec.get("扰动变化", ""))[0]
    return "负向" if val.startswith("-") else "正向"


def _quality_phrase(stable_bad: bool, decay_bad: bool) -> str:
    """根据稳定时间与衰减率判定结果给出正文品质描述。"""
    if stable_bad and decay_bad:
        return "可以看出该调节系统调节时间较长，收敛较慢"
    if stable_bad:
        return "可以看出该调节系统调节时间较长"
    if decay_bad:
        return "可以看出该调节系统收敛较慢"
    return "可以看出该调节系统调节品质良好"


def _match_quality_standard(system: str) -> tuple[float | None, float | None]:
    """返回系统的 (衰减率下限, 稳定时间上限_s)；None 表示无该项要求。

    与提取器共用 ``guide_rules.json`` 的排除词优先、具体关键词优先策略，
    避免报告侧与判定侧对同一系统名给出不同标准。
    """
    if load_rules is not None:
        rule = load_rules().match(system)
        if rule is not None:
            ratio = rule.decay_ratio
            return (float(ratio[0]) if ratio else None, rule.stable_time_max_s)
    for keywords, excludes, decay_lo, stable_limit in _QUALITY_STANDARDS[:-1]:
        if any(_keyword_hit(word, system) for word in excludes):
            continue
        if any(_keyword_hit(k, system) for k in keywords):
            return decay_lo, stable_limit
    return _QUALITY_STANDARDS[-1][2], _QUALITY_STANDARDS[-1][3]


def load_system_quality(
    data_path: str | Path,
    groups: OrderedDict[str, list[dict]],
    *,
    blank_decay: str = "1",
) -> dict[str, dict]:
    """按系统判定调节品质（稳定时间偏大 / 衰减率不合格）。

    优先读取提取器生成的 ``系统调节品质判定.json``（与作业指导书规则同源）；
    若单独使用报告填写程序，则按内置/同级规则文件直接计算。

    Args:
        data_path: 扰动明细 JSON 路径，用于定位同目录品质判定 JSON。
        groups: 按系统分组的扰动记录。
        blank_decay: 衰减率原件未填时的默认值（按 ψ=1 计）。

    Returns:
        ``{系统名: {"stable_time_exceeded", "decay_ratio_failed", "poor",
                  "phrase", "reasons", "standard"}}``。
    """
    qpath = Path(data_path).parent / "系统调节品质判定.json"
    if qpath.is_file():
        payload = json.loads(qpath.read_text(encoding="utf-8"))
        exported = {item["系统名称"]: item for item in payload.get("systems", ())}
        if all(system in exported for system in groups):
            result: dict[str, dict] = {}
            for system in groups:
                item = exported[system]
                stable_bad = bool(item.get("稳定时间偏大"))
                decay_bad = bool(item.get("衰减率不合格"))
                reasons = [x for x in str(item.get("判定说明", "")).split("; ") if x]
                result[system] = {
                    "stable_time_exceeded": stable_bad,
                    "decay_ratio_failed": decay_bad,
                    "poor": stable_bad or decay_bad,
                    "phrase": item.get("描述") or _quality_phrase(stable_bad, decay_bad),
                    "reasons": reasons,
                    "standard": item.get("适用规则", ""),
                }
            return result

    result = {}
    for system, items in groups.items():
        decay_lo, stable_limit = _match_quality_standard(system)
        stable_bad = decay_bad = False
        reasons: list[str] = []
        for rec in items:
            if stable_limit is not None:
                dur = _delta_seconds(rec.get("开始时间", ""), rec.get("稳定时间", ""))
                if dur is not None and dur > stable_limit:
                    stable_bad = True
                    reasons.append(f"稳定时间 {dur}s > 标准 {stable_limit:g}s")
            if decay_lo is not None:
                raw = rec.get("衰减率", "")
                try:
                    val = float(blank_decay) if _is_blank(raw) else float(_split_value(raw)[0])
                except ValueError:
                    val = None
                if val is not None and val < decay_lo:
                    decay_bad = True
                    reasons.append(f"衰减率 ψ={val:g} < 标准 {decay_lo:g}")
        result[system] = {
            "stable_time_exceeded": stable_bad,
            "decay_ratio_failed": decay_bad,
            "poor": stable_bad or decay_bad,
            "phrase": _quality_phrase(stable_bad, decay_bad),
            "reasons": reasons,
            "standard": f"衰减率≥{decay_lo:g}" if decay_lo is not None else "无衰减率要求",
        }
    return result


def _build_sentence(
    system: str,
    recs: list[dict],
    table_nos: list[int],
    figure_nos: list[int],
    date_cn: str,
    quality: dict | None = None,
) -> str:
    """按模板文字句式生成一节正文（按时间顺序），同步表号、附图号与品质描述。"""
    phrase = (quality or {}).get("phrase") or "可以看出该调节系统调节品质良好"
    parts: list[str] = []
    for idx, (rec, table_no, fig_no) in enumerate(zip(recs, table_nos, figure_nos)):
        prefix = date_cn if idx == 0 else ""
        direction = _direction(rec)
        verb = "下降" if direction == "负向" else "上升"
        before = _fmt_value(rec.get("开始时设定值", ""))
        after = _fmt_value(rec.get("扰动后设定值", ""), plus_sign=_is_blank(rec.get("开始时设定值", "")))
        fig_text = f"附图{fig_no}" if fig_no else "附图（待补）"
        parts.append(
            f"{prefix}{rec.get('开始时间', '')}对{system}进行{direction}定值扰动试验，"
            f"设定值从{before}{verb}至{after}，试验数据如表{table_no}所示，"
            f"扰动过程曲线见{fig_text}，{phrase}。"
        )
    return "".join(parts)


def _build_table_row(
    rec: dict, blank_decay: str = "1", *, deviation_digits: int | None = None
) -> list[str]:
    """生成 6 列表格数据行：扰动量、稳态偏差、最大超调、峰值时间、衰减率、稳定时间。"""
    peak = _delta_seconds(rec.get("开始时间", ""), rec.get("峰值时间", ""))
    stable = _delta_seconds(rec.get("开始时间", ""), rec.get("稳定时间", ""))
    decay = blank_decay if _is_blank(rec.get("衰减率", "")) else _split_value(rec["衰减率"])[0]
    return [
        _fmt_value(rec.get("扰动变化", ""), plus_sign=True),
        _fmt_deviation(rec.get("稳态偏差", ""), digits=deviation_digits),
        _fmt_value(rec.get("最大超调", "")),
        f"{peak} s" if peak is not None else "-",
        decay,
        f"{stable} s" if stable is not None else "-",
    ]


# --------------------------------------------------------------------------- #
# 趋势图检索、模糊识别与确认清单
# --------------------------------------------------------------------------- #


@dataclass
class PictureInfo:
    """图片文件及其从文件名识别出的系统简称与扰动量。"""

    path: Path
    core: str
    hint: str = ""          # 文件名中的系统简称（去除扰动量）
    sign: str = ""          # "+" / "-" / "±"
    magnitude: float = 0.0
    unit: str = ""
    digest: str = ""
    matched_system: str = ""
    score: float = 0.0
    method: str = ""
    note: str = ""


@dataclass
class FigureEntry:
    """附录中的一张附图及其对应的正文组。"""

    number: int
    caption: str
    path: Path
    system: str = ""
    group_indices: list[int] = field(default_factory=list)
    source_name: str = ""  # 原始图片文件名，附于附录每幅图下方


def _core_name(name: str) -> str:
    """剔除扰动量与通用词，得到便于模糊匹配的系统核心词。"""
    s = _DIST_RE.sub("", str(name))
    for word in _NOISE_WORDS:
        s = s.replace(word, "")
    return re.sub(r"[\s（）()号_\-—+、±./\\]+", "", s)


def _parse_picture(path: Path) -> PictureInfo:
    """从文件名解析系统简称、扰动方向与幅值，并计算内容指纹。"""
    stem = path.stem
    m = _DIST_RE.search(stem)
    sign, magnitude, unit = "", 0.0, ""
    if m:
        raw_sign, raw_num, unit = m.group(1), m.group(2), m.group(3) or ""
        sign = "±" if raw_sign == "±" else raw_sign
        magnitude = float(raw_num)
        unit = "℃" if unit and unit.lower() == "°c" else unit
    digest = hashlib.md5(path.read_bytes()).hexdigest()
    return PictureInfo(
        path=path,
        core=_core_name(stem),
        hint=_DIST_RE.sub("", stem).strip(" _-—+±"),
        sign=sign,
        magnitude=magnitude,
        unit=unit,
        digest=digest,
    )


def _system_magnitudes(items: list[dict]) -> dict[float, str]:
    """返回该系统各组扰动量的绝对值与单位。"""
    result: dict[float, str] = {}
    for rec in items:
        num, unit = _split_value(rec.get("扰动变化", ""))
        try:
            result[abs(float(num))] = unit
        except ValueError:
            continue
    return result


def match_pictures(
    groups: OrderedDict[str, list[dict]],
    picture_dir: str | Path,
    picture_map: dict | None = None,
    manual_figures: dict[tuple[str, int], str | Path] | None = None,
) -> tuple[list[PictureInfo], list[FigureEntry], list[str]]:
    """按系统名与扰动量检索图片，生成附录附图计划与确认清单。

    Args:
        groups: 按时间排序的系统分组。
        picture_dir: 趋势图文件夹。
        picture_map: 用户确认的映射，支持 ``{系统名: [文件名]}`` 或 ``{文件名: 系统名}``。
        manual_figures: 缺图补选的精确绑定 ``{(系统名, 工况索引): 图片路径}``，优先级最高。

    Returns:
        ``(pictures, figures, warnings)``：图片识别清单、附图计划、异常提醒。
    """
    folder = Path(picture_dir)
    if not folder.is_dir():
        raise FileNotFoundError(f"图片文件夹不存在：{folder}")
    pictures = [
        _parse_picture(p)
        for p in sorted(folder.iterdir())
        if p.is_file() and p.suffix.lower() in _IMAGE_EXTS
    ]
    by_name = {p.path.name: p for p in pictures}
    warnings: list[str] = []

    # 1) 先应用用户确认的映射（最高优先级）
    confirmed: set[str] = set()
    if picture_map:
        for key, val in picture_map.items():
            if key in by_name:  # {文件名: 系统名}
                pic = by_name[key]
                if val in groups:
                    pic.matched_system = str(val)
                    pic.score = 1.0
                    pic.method = "人工确认"
                    confirmed.add(pic.path.name)
                else:
                    warnings.append(f"人工映射中的系统不存在：{key} → {val}")
            elif key in groups:  # {系统名: [文件名, ...]}
                names = val if isinstance(val, list) else [val]
                for name in names:
                    name = str(name)
                    if name in by_name:
                        pic = by_name[name]
                        pic.matched_system = key
                        pic.score = 1.0
                        pic.method = "人工确认"
                        confirmed.add(name)
                    else:
                        warnings.append(f"人工映射中的图片不存在：{key} → {name}")
            else:
                warnings.append(f"人工映射键无法识别：{key}")

    # 1b) 缺图补选的精确绑定（优先级最高，直接锁定到具体工况）
    if manual_figures:
        for (sys_name, idx), pth in manual_figures.items():
            pic = by_name.get(Path(pth).name)
            if pic is None:
                warnings.append(f"人工补选图片不存在：{pth}")
                continue
            if sys_name not in groups:
                warnings.append(f"人工补选的系统不存在：{sys_name} → {pic.path.name}")
                continue
            pic.matched_system = sys_name
            pic.score = 1.0
            pic.method = "人工补选"
            confirmed.add(pic.path.name)

    # 2) 自动识别：核心名相似度 + 扰动量匹配
    for pic in pictures:
        if pic.path.name in confirmed:
            continue
        mags = {}
        for sys_name, items in groups.items():
            mags[sys_name] = _system_magnitudes(items)
        best: tuple[float, str, str] = (0.0, "", "")
        for sys_name, items in groups.items():
            core_sys = _core_name(sys_name)
            name_sim = difflib.SequenceMatcher(None, core_sys, pic.core).ratio()
            dist_ok = pic.magnitude > 0 and any(
                abs(pic.magnitude - mag) <= 1e-6 for mag in mags[sys_name]
            )
            score = 0.6 * name_sim + (0.4 if dist_ok else 0.0)
            if dist_ok and (name_sim >= 0.6 or core_sys == pic.core):
                # 文件名中的系统简称若不是系统全称的字面子串，仍列为"待确认"
                literal = pic.hint in sys_name or sys_name in pic.hint
                method = "精确匹配" if (core_sys == pic.core and literal) else "模糊识别"
                if score > best[0]:
                    best = (score, sys_name, method)
        if best[1]:
            pic.matched_system, pic.score, pic.method = best[1], best[0], best[2]
            if pic.method == "模糊识别":
                pic.note = f"文件名简称“{pic.hint}”与系统“{best[1]}”字面不同，请确认是否为该系统"

    # 3) 重复图片提醒
    seen: dict[str, str] = {}
    for pic in pictures:
        if pic.digest in seen:
            pic.note = (pic.note + "；" if pic.note else "") + f"与 {seen[pic.digest]} 内容完全相同（疑似重复文件）"
            warnings.append(f"图片重复：{pic.path.name} 与 {seen[pic.digest]} 内容完全相同")
        else:
            seen[pic.digest] = pic.path.name

    # 4) 为每个系统排布附图（人工补选优先 → ± 合图 → +/- 单方向图）
    figures: list[FigureEntry] = []
    fig_no = 0
    for sys_name, items in groups.items():
        assigned = [p for p in pictures if p.matched_system == sys_name]
        mag_to_unit = _system_magnitudes(items)
        full_name = full_system_name(sys_name)
        used: set[str] = set()
        covered: set[int] = set()
        # 4a) 人工补选：按 (系统, 工况索引) 直接绑定，不受文件名是否含扰动量限制
        for idx, rec in enumerate(items):
            manual = manual_figures.get((sys_name, idx)) if manual_figures else None
            if manual is None:
                continue
            pic = by_name.get(Path(manual).name)
            if pic is None:
                continue
            num, unit = _split_value(rec.get("扰动变化", ""))
            sign = "-" if num.startswith("-") else "+"
            try:
                mag = abs(float(num))
            except ValueError:
                mag = 0.0
            unit = unit or pic.unit or next(iter(mag_to_unit.values()), "")
            fig_no += 1
            figures.append(
                FigureEntry(
                    number=fig_no,
                    caption=f"附图{fig_no}  {full_name}定值{sign}{mag:g} {unit}扰动试验趋势图",
                    path=pic.path,
                    system=sys_name,
                    group_indices=[idx],
                    source_name=pic.path.name,
                )
            )
            used.add(pic.path.name)
            covered.add(idx)
        # 4b) 先处理 ± 合图（仅覆盖尚未人工补选的工况）
        uncovered = [i for i in range(len(items)) if i not in covered]
        combined = (
            next((p for p in assigned if p.sign == "±" and p.path.name not in used), None)
            if uncovered else None
        )
        if combined:
            fig_no += 1
            unit = combined.unit or next(iter(mag_to_unit.values()), "")
            figures.append(
                FigureEntry(
                    number=fig_no,
                    caption=f"附图{fig_no}  {full_name}定值±{combined.magnitude:g} {unit}扰动试验趋势图",
                    path=combined.path,
                    system=sys_name,
                    group_indices=uncovered,
                    source_name=combined.path.name,
                )
            )
            used.add(combined.path.name)
            covered.update(uncovered)
        # 4c) 再处理单方向图（已被人工补选或 ± 合图覆盖的组不再重复检索）
        for idx, rec in enumerate(items):
            if idx in covered:
                continue
            num, unit = _split_value(rec.get("扰动变化", ""))
            try:
                mag = abs(float(num))
            except ValueError:
                continue
            sign = "-" if num.startswith("-") else "+"
            pic = next(
                (p for p in assigned
                 if p.path.name not in used and p.sign == sign and abs(p.magnitude - mag) <= 1e-6),
                None,
            )
            if pic is None:
                warnings.append(f"未找到趋势图：{sys_name} {sign}{mag:g}{unit}（{rec.get('开始时间', '')}）")
                continue
            fig_no += 1
            figures.append(
                FigureEntry(
                    number=fig_no,
                    caption=f"附图{fig_no}  {full_name}定值{sign}{mag:g} {unit}扰动试验趋势图",
                    path=pic.path,
                    system=sys_name,
                    group_indices=[idx],
                    source_name=pic.path.name,
                )
            )
            used.add(pic.path.name)
        for pic in assigned:
            if pic.path.name not in used:
                warnings.append(f"同一系统有多余趋势图未插入：{pic.path.name}（{sys_name}）")

    unmatched = [p.path.name for p in pictures if not p.matched_system]
    if unmatched:
        warnings.append(f"以下图片未匹配到本报告系统，已跳过：{', '.join(unmatched)}")
    return pictures, figures, warnings


def find_missing_pictures(
    groups: OrderedDict[str, list[dict]],
    figures: list[FigureEntry],
) -> list:
    """列出尚未被任何附图（含 ± 合图）覆盖的系统/工况。"""
    covered = {(f.system, i) for f in figures for i in f.group_indices}
    rows = []
    for sys_name, items in groups.items():
        for idx, rec in enumerate(items):
            if (sys_name, idx) not in covered:
                if MissingPictureRow is None:
                    raise RuntimeError("缺少 analog_disturbance_extractor.picture_confirm 模块")
                rows.append(MissingPictureRow(
                    system=sys_name,
                    group_index=idx,
                    start_time=str(rec.get("开始时间", "")),
                    disturbance=str(rec.get("扰动变化", "")),
                ))
    return rows


def export_picture_confirm_csv(pictures: list[PictureInfo], path: str | Path) -> Path:
    """导出图片识别确认清单，供用户核对并生成 --picture-map。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["图片文件", "识别系统", "扰动量", "匹配方式", "匹配得分", "状态", "备注"])
        for pic in pictures:
            status = "待确认" if pic.method == "模糊识别" else ("已确认" if pic.method == "人工确认" else "自动匹配")
            if not pic.matched_system:
                status = "未匹配"
            dist = f"{pic.sign}{pic.magnitude:g}{pic.unit}" if pic.sign else "-"
            writer.writerow([
                pic.path.name, pic.matched_system or "-", dist, pic.method or "-",
                f"{pic.score:.2f}" if pic.score else "-", status, pic.note,
            ])
    return p


def _rebuild_appendix(doc: Document, figures: list[FigureEntry]) -> None:
    """用实际趋势图替换模板附录中的示例文字与图片，并在「附录」标题下附全部附图名称。"""
    body = doc.element.body
    children = list(body)
    appendix_idx = next(
        i for i, ch in enumerate(children)
        if ch.tag == qn("w:p") and Paragraph(ch, doc).text.strip() == "附录"
    )
    # 模板「附录」标题下第一行即为附图名称清单样式（MCS模板正文、首行缩进）
    tpl_list_p = next(
        (
            Paragraph(ch, doc)
            for ch in children[appendix_idx + 1:]
            if ch.tag == qn("w:p") and "附图" in Paragraph(ch, doc).text
        ),
        None,
    )
    # 删除"附录"标题之后的示例内容（含旧图片与空段），保留纵向分节段落与文档末尾的
    # 横向 sectPr，确保新附图仍位于模板的横向附录分节中
    for ch in children[appendix_idx + 1:]:
        if ch.tag == qn("w:sectPr"):
            continue
        if ch.tag == qn("w:p"):
            ppr = ch.find(qn("w:pPr"))
            if ppr is not None and ppr.find(qn("w:sectPr")) is not None:
                continue
        body.remove(ch)

    # 在「附录」标题下逐条列出每个附图名称，沿用模板的正文缩进样式
    heading_el = children[appendix_idx]
    for entry in figures:
        el = (
            _clone_paragraph(tpl_list_p, entry.caption)
            if tpl_list_p is not None
            else _clone_paragraph(Paragraph(heading_el, doc), entry.caption)
        )
        heading_el.addnext(el)
        heading_el = el

    # python-docx 的 add_paragraph 会插入到 sectPr 之前，保持附录横向分节设置不变
    for entry in figures:
        cap_p = doc.add_paragraph(style=_CAPTION_STYLE)
        cap_p.add_run(entry.caption)
        if entry.number > 1:
            cap_p.paragraph_format.page_break_before = True
        img_p = doc.add_paragraph()
        img_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        img_p.add_run().add_picture(
            str(entry.path),
            width=Cm(_FIGURE_WIDTH_CM),
            height=Cm(_FIGURE_HEIGHT_CM),
        )


def _figure_nos_for_group(
    figures: list[FigureEntry], system: str, group_idx: int
) -> int | None:
    """查找系统某组对应的附图编号。"""
    for entry in figures:
        if entry.system == system and group_idx in entry.group_indices:
            return entry.number
    return None


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #


def fill_report(
    data_path: str | Path,
    template_path: str | Path,
    out_path: str | Path,
    *,
    unit: str = "7号机组",
    blank_decay: str = "1",
    picture_dir: str | Path | None = None,
    picture_map: dict | None = None,
    confirm_csv: str | Path | None = None,
    confirm_missing: bool = True,
    manual_figures: dict[tuple[str, int], str | Path] | None = None,
) -> tuple[Path, list[FigureEntry], list[str]]:
    """按模板生成填写完成的试验报告。

    Args:
        data_path: 扰动明细 JSON。
        template_path: 接受修订后的模板净版 .docx。
        out_path: 输出 .docx 路径。
        unit: 机组名称，用于试验内容与结论。
        blank_decay: 衰减率原件未填时的填写值（用户确认视为 1）。
        picture_dir: 趋势图文件夹；传入时自动检索并填写附录。
        picture_map: 用户确认的图片映射（优先级最高）。
        confirm_csv: 图片匹配确认清单输出路径。
        confirm_missing: 存在缺图工况时是否弹出图片补选窗口。
        manual_figures: Web 端补选的精确绑定 ``{(系统名, 工况索引): 图片路径}``，
            传入时优先于自动匹配，且不再依赖 Win32 补选窗口。

    Returns:
        ``(输出路径, 附图计划, 图片匹配提醒)``。
    """
    data = json.loads(Path(data_path).read_text(encoding="utf-8"))
    records = data["records"]
    groups = _group_by_system(records)
    date_cn = _fmt_date(records[0].get("试验日期", ""))
    quality_map = load_system_quality(data_path, groups, blank_decay=blank_decay)
    poor_systems = [s for s in groups if quality_map[s]["poor"]]
    pic_warnings: list[str] = []
    for system in poor_systems:
        q = quality_map[system]
        pic_warnings.append(
            f"系统调节品质欠佳：{system}（{'；'.join(q['reasons']) or '未达标准要求'}）；"
            f"正文描述：{q['phrase']}"
        )

    pictures: list[PictureInfo] = []
    figures: list[FigureEntry] = []
    if picture_dir:
        pictures, figures, match_warnings = match_pictures(
            groups, picture_dir, picture_map, manual_figures=manual_figures,
        )
        if confirm_missing and confirm_missing_pictures is not None:
            missing = find_missing_pictures(groups, figures)
            if missing:
                print(f"发现 {len(missing)} 个工况缺少附图，弹出补选窗口...", flush=True)
                manual = confirm_missing_pictures(missing, picture_dir)
                if manual:
                    pictures, figures, match_warnings = match_pictures(
                        groups, picture_dir, picture_map, manual_figures=manual,
                    )
                    pic_warnings.append(
                        f"人工补选附图 {len(manual)} 张：" +
                        "；".join(f"{s} 第{i + 1}组 ← {p.name}" for (s, i), p in manual.items())
                    )
        pic_warnings.extend(match_warnings)
        if confirm_csv:
            export_picture_confirm_csv(pictures, confirm_csv)

    doc = Document(template_path)
    body = doc.element.body
    children = list(body)
    result_idx = next(
        i for i, ch in enumerate(children)
        if ch.tag == qn("w:p") and "试验结果" in Paragraph(ch, doc).text
    )
    conclusion_idx = next(
        i for i, ch in enumerate(children)
        if i > result_idx and ch.tag == qn("w:p") and "结论" in Paragraph(ch, doc).text
    )
    tpl_heading = Paragraph(children[result_idx + 1], doc)
    tpl_sentence = Paragraph(children[result_idx + 2], doc)
    tpl_caption = Paragraph(children[result_idx + 3], doc)
    tpl_table = Table(children[result_idx + 4], doc)

    for ch in children[result_idx + 1:conclusion_idx]:
        body.remove(ch)

    insert_before = children[conclusion_idx]
    table_no = 0
    for system, items in groups.items():
        full_name = full_system_name(system)
        dev_digits = _system_deviation_digits(items)
        captions: list[str] = []
        values: list[list[str]] = []
        fig_nos: list[int] = []
        for idx, rec in enumerate(items):
            table_no += 1
            captions.append(f"表{table_no}  {full_name}定值扰动试验数据")
            values.append(_build_table_row(rec, blank_decay, deviation_digits=dev_digits))
            fig_nos.append(_figure_nos_for_group(figures, system, idx) or 0)
        sentence = _build_sentence(
            full_name, items, list(range(table_no - len(items) + 1, table_no + 1)),
            fig_nos, date_cn, quality_map.get(system),
        )

        insert_before.addprevious(_clone_paragraph(tpl_heading, f"{full_name}定值扰动试验"))
        insert_before.addprevious(_clone_paragraph(tpl_sentence, sentence))
        for cap, val in zip(captions, values):
            insert_before.addprevious(_clone_paragraph(tpl_caption, cap))
            insert_before.addprevious(_clone_table(tpl_table, val))

    paras = doc.paragraphs
    for i, p in enumerate(paras):
        txt = p.text
        if p.style.name == "MCS模板标题1" and txt.strip() == "试验时间" and i + 1 < len(paras):
            nxt = paras[i + 1]
            if re.search(r"\d{4}年\d{2}月\d{2}日", nxt.text):
                _set_paragraph_text(nxt, f"{date_cn}。")
        elif txt.startswith("为检查调节系统的工作情况"):
            # 试验内容一节只列系统统称（如各高/低加水位统称为加热器水位控制系统）
            cat_names, unknown = canonical_system_names(list(groups.keys()), groups)
            if unknown:
                pic_warnings.append(
                    f"以下系统未归入标准统称，试验内容按原名填写：{'、'.join(unknown)}"
                )
            names = "、".join(cat_names)
            _set_paragraph_text(
                p, f"为检查调节系统的工作情况，本次试验对{unit}{names}进行定值扰动试验。"
            )
        elif txt.startswith("国能（泉州）热电有限责任公司") and "1号机组" in txt:
            _set_paragraph_text(p, txt.replace("1号机组", unit))
        elif "主要模拟量控制系统品质参数" in txt:
            if poor_systems:
                names = "、".join(full_system_name(s) for s in poor_systems)
                _set_paragraph_text(
                    p,
                    f"通过本次模拟量控制系统定值扰动试验验证：{unit}{names}调节品质欠佳，"
                    "其余模拟量控制系统品质参数基本符合《火力发电厂热工自动化系统检修运行维护规程》的要求。"
                )
            else:
                _set_paragraph_text(p, txt.replace("1号机组", unit))
        elif any(r._element.rPr is not None and r._element.rPr.find(qn("w:color")) is not None
                 and r._element.rPr.find(qn("w:color")).get(qn("w:val")) == "0000FF"
                 for r in p.runs):
            _set_paragraph_text(p, txt)

    if figures:
        _rebuild_appendix(doc, figures)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.save(out)
    except PermissionError as exc:
        raise PermissionError(
            f"报告文件被占用，无法写入：{out}\n"
            "请先关闭已打开的 Word / WPS 报告窗口后重试。"
        ) from exc
    return out, figures, pic_warnings


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="按模板填写模拟量扰动试验报告")
    parser.add_argument("--data", type=Path, default=Path("analog_output_judged/扰动明细.json"))
    parser.add_argument("--template", type=Path, default=Path("_tmp_template/模板净版.docx"))
    parser.add_argument("-o", "--output", type=Path,
                        default=Path("analog_output_judged/模拟量扰动试验报告.docx"))
    parser.add_argument("--unit", default="7号机组", help="机组名称")
    parser.add_argument("--blank-decay", default="1", help="衰减率原件未填时的填写值")
    parser.add_argument("--picture-dir", type=Path, default=None,
                        help="趋势图文件夹（按系统名称+扰动量检索并填写附录）")
    parser.add_argument("--picture-map", type=Path, default=None,
                        help="用户确认的图片映射 JSON（{系统: [文件名]} 或 {文件名: 系统}）")
    parser.add_argument("--confirm-csv", type=Path, default=None,
                        help="图片匹配确认清单 CSV 路径（默认输出目录/图片匹配确认清单.csv）")
    parser.add_argument("--skip-picture-confirm", action="store_true",
                        help="存在缺图工况时不弹出图片补选窗口")
    args = parser.parse_args()

    pic_map = json.loads(args.picture_map.read_text(encoding="utf-8")) if args.picture_map else None
    confirm_csv = args.confirm_csv
    if args.picture_dir and confirm_csv is None:
        confirm_csv = args.output.parent / "图片匹配确认清单.csv"

    out, figures, pic_warnings = fill_report(
        args.data, args.template, args.output,
        unit=args.unit,
        blank_decay=args.blank_decay,
        picture_dir=args.picture_dir,
        picture_map=pic_map,
        confirm_csv=confirm_csv,
        confirm_missing=not args.skip_picture_confirm,
    )
    print(f"已生成：{out.resolve()}（{out.stat().st_size} bytes）")
    if args.picture_dir:
        print(f"附图数：{len(figures)}；确认清单：{confirm_csv}")
        for fig in figures:
            print(f"  {fig.caption}  <- {fig.source_name or fig.path.name}")
        for w in pic_warnings:
            print(f"  ! {w}")


if __name__ == "__main__":
    main()
