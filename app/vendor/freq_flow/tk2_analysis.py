# -*- coding: utf-8 -*-
"""
一次调频试验数据批量分析工具
============================

功能：
  1. 按用户输入的候选检索词（正则匹配），从每个数据文件中提取对应数据列
     （时间/转差/主汽压/功率 为计算字段，调频前馈为独立辅助采集信号、未检出填 0；
     每字段可设多个词，任一命中即成功）。
  2. 用户输入额定负荷 Pn(MW) 与额定转速 n0(r/min)。
  3. 参考《一次调频分析_源码工程》(fr_analysis/config.py + analysis.py) 的
     阶跃检测、时序窗口与动态指标算法，计算 17 项试验指标并批量导出 Excel。

运行环境：
  仅依赖 Python 标准库（支持用户本机 Python 3.11，无需安装 openpyxl/pandas）。
  TK 导出的 .xls 实为 xlsx 格式，本程序直接解析，无需先转换。

用法：
  图形界面：python 一次调频批量分析工具.py
  命令行  ：python 一次调频批量分析工具.py --folder "J:\\一次调频data\\350MW" --pn 1000 --n0 3000 --droop 4 --pss-start 48 --pss-end 60
"""

from __future__ import annotations

import argparse
import csv
import math
import os
from pathlib import Path
import queue
import re
import sys
import threading
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # 云端 Linux 可能无 tkinter：仅桌面 GUI 入口不可用，核心算法正常
    tk = None
    filedialog = messagebox = ttk = None
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
import zipfile

# =============================================================================
# 一、默认配置（参考 fr_analysis/src/fr_analysis/config.py）
# =============================================================================

DEFAULT_KEYS = ("时间", "转差", "主汽压", "功率", "调频前馈")

# 字段 -> 默认候选检索词（每个字段可设多个词，任一命中即成功；按包含匹配）
FIELD_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("时间", ("时间", "时标", "采样时间", "Time", "日期")),
    ("转差", ("转速偏差", "转差", "频差", "转速差", "转速")),
    ("主汽压", ("主汽压", "主汽压力", "超高压缸进汽压", "主蒸汽压力", "进汽压")),
    ("功率", ("功率", "实际功率", "发电机功率", "负荷")),
    ("调频前馈", ("调频前馈", "一次调频前馈", "调频分量", "调频动作", "动作量")),
)
DEFAULT_FIELD_KEYS: dict[str, list[str]] = {k: list(v) for k, v in FIELD_SPECS}


def split_keys(raw: str) -> list[str]:
    """把输入串按常见分隔符拆成候选检索词（兼容逗号/顿号/分号/空格）。"""
    return [s.strip() for s in re.split(r"[,，、;；\s]+", raw) if s.strip()]

# 用户默认参数：不输入时即采用以下三项
DEFAULT_PARAMS = {
    "pn": 1000.0,        # 额定负荷 (MW)
    "droop_pct": 4.0,    # 不等率 (%)
    "n0": 3000.0,        # 额定转速 (r/min)
}
# 3000 r/min 机组一次调频试验的标准转差档位 (r/min)
STANDARD_SPEEDS = (4.0, 6.0, 8.0, 9.2)

# 检索词 -> 别名（按优先级排列；命中即用，命不中再按包含匹配）
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "时间": ("时间(s)", "时间", "采样时间"),
    "转差": ("转速偏差", "转差", "转速差", "频差", "转速"),
    "主汽压": ("超高压缸进汽压", "主汽压力", "主蒸汽压力", "主汽压", "高压缸进汽压力"),
    "功率": ("实际功率", "发电机功率", "功率(MW)", "功率"),
    "调频前馈": ("一次调频前馈", "调频前馈", "一次调频动作量", "调频分量", "动作量"),
}

# 算法阈值与窗口，完全对照 fr_analysis/config.py::Thresholds
TH = {
    "step_diff": 0.8,            # 转差一阶差分阈值 (r/min)
    "min_points": 100,           # 最少数据点
    "min_after_step": 40,        # 阶跃后至少保留点数
    "min_amp": 1.0,              # 阶跃最小幅值 (r/min)
    "deadband": 2.0,             # 转差死区 (r/min)
    "droop_pct": DEFAULT_PARAMS["droop_pct"],  # 理论调频量公式用不等率 (%)
    "action_mag_min": 0.02,      # 调频分量作为目标幅值的最小变化量 (MW)
    "mag_min": 0.01,             # 目标幅值下限 (MW)
    "win_pre_n": (-6.0, -0.4),   # 阶跃前转差基准
    "win_post_n": (1.5, 8.0),    # 阶跃后转差平台
    "win_p0": (-5.0, -0.2),      # 试验前负荷/主汽压基准
    "win_p15": (14.4, 15.6),     # 15s 负荷窗口
    "win_p30": (29.4, 30.6),     # 30s 负荷窗口
    "win_pss": (48.0, 60.0),     # 稳态负荷默认窗口（可人为设定，相对阶跃时刻 t0）
    "win_pss_fallback": (45.0, 57.0),
    "win_action_pre": (-5.0, -0.4),
    "win_action_post": (2.0, 8.0),
    "analyze_span": 60.0,        # 动态指标分析窗口右端（自动覆盖稳态窗口右端）
    "osc_skip": 5.0,             # 振荡计数起始时间
    "contrib_span": 60.0,        # 60s 电量贡献积分窗口
    "band_ratio": 0.05,          # 稳态/振荡带宽相对目标幅值
    "resp_ratio": 0.10,          # 响应启动相对目标幅值
    "smooth_win_n": 3,           # 转差平滑窗口（中值）
    "smooth_win_p": 5,           # 功率平滑窗口（均值）
    "ratio15_min": 75.0,         # 15s 幅值比下限 (%)
    "ratio30_min": 90.0,         # 30s 幅值比下限 (%)
    "overshoot_max": 30.0,       # 超调上限 (%)
    "osc_max": 2,                # 振荡次数上限
    "settle_band": 0.05,         # 调节时间误差带：±5%×|最终稳态值−试验前负荷值|
    "settle_smooth_s": 1.0,      # 被控量(负荷)滤波窗口 (s)，滤除 DCS 采样毛刺
    "settle_add_below": 10.0,    # 计算值小于该值(s)时输出 +=5s
    "settle_add": 5.0,           # 小于 10s 时的补偿量 (s)
    "settle_sub_lo": 45.0,       # 处于 (45, 50] 区间时输出 -=5s（左开）
    "settle_sub_hi": 50.0,       # 处于 (45, 50] 区间时输出 -=5s（右闭）
    "settle_sub": 5.0,           # (45, 50] 区间补偿量 (s)
    "settle_max": 45.0,          # 调节时间合格上限 (s)，≤45s 合格
    "resp_max": 2.0,             # 响应滞后上限 (s)
}

# 输出指标列（严格按用户截图顺序）
METRIC_COLUMNS = (
    "转差",
    "试验前主汽压力|MPa",
    "试验前负荷|MW",
    "15s负荷|MW",
    "15s负荷变化量|MW",
    "15s负荷变化幅度|%",
    "30s负荷|MW",
    "30s负荷变化量|MW",
    "30s负荷变化幅度|%",
    "最大超调量",
    "振荡次数",
    "试验稳定负荷|MW",
    "稳定后负荷变化量|MW",
    "实际转速不等率|%",
    "响应时间|s",
    "调节时间|s",
    "60s电量贡献指数",
)

EXTRA_COLUMNS = (
    "文件名",
    "转差阶跃时刻点|s",
    "阶跃起始时刻|s",
    "阶跃前转差|r/min",
    "阶跃首点转差|r/min",
    "阶跃点数据序号",
    "调节时间口径",
    "调节时间误差带|MW",
    "调节时间(原始负荷)|s",
    "实测转差|r/min",
    "转差来源",
    "调频前馈状态",
    "理论调频量|MW",
    "理论调频量公式",
    "结论",
    "超限项",
)

DATA_SUFFIXES = (".xls", ".xlsx")
SKIP_FILE_PREFIXES = ("~$",)
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NAN = float("nan")


# =============================================================================
# 二、纯标准库 XLSX 读取（兼容 TK 导出的 .xls_real_xlsx）
# =============================================================================

def _col_to_index(ref: str) -> int:
    """Excel 列号转 0 基索引，如 'AA' -> 26。"""
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - ord("A") + 1)
        else:
            break
    return n - 1


def _index_to_col(idx: int) -> str:
    """0 基索引转 Excel 列字母，如 26 -> 'AA'。"""
    s = ""
    n = idx + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _zip_read(z: zipfile.ZipFile, name: str, log=print) -> bytes:
    """读取 ZIP 内条目；若仅 CRC-32 校验不符（DCS 导出文件常见），忽略校验继续解压。

    数据本身若真损坏（deflate 流错误 / XML 损坏），仍会抛出异常并交给上层记录。
    """
    try:
        return z.read(name)
    except zipfile.BadZipFile as exc:
        if "Bad CRC-32" not in str(exc):
            raise
        log(f"    [容错] {name}：CRC-32 校验不符，已忽略校验继续解析")
        with z.open(name) as fp:
            fp._expected_crc = None  # 跳过 CRC 比对，解压流程保持不变
            return fp.read()


def _parse_row_element(row, shared: list[str]) -> dict[int, object] | None:
    """把一个 <row> 元素解析为 {列索引: 值}。"""
    cells: dict[int, object] = {}
    for c in row.findall(NS + "c"):
        idx = _col_to_index(c.get("r") or "A1")
        ctype = c.get("t")
        if ctype == "inlineStr":
            is_el = c.find(NS + "is")
            value = "".join(t.text or "" for t in is_el.iter(NS + "t")) if is_el is not None else ""
        else:
            v = c.find(NS + "v")
            value = v.text if v is not None else ""
            if ctype == "s" and value != "":
                value = shared[int(value)]
            elif value != "":
                try:
                    value = float(value)
                except ValueError:
                    pass
        cells[idx] = value
    return cells if cells else None


def _recover_rows(raw: bytes, shared: list[str], log) -> list[dict[int, object]]:
    """XML 局部损坏时，逐块回收所有完整的 <row>...</row>，遇到损坏块即停止。"""
    import re

    ns_uri = NS[1:-1]
    wrap_head = f'<worksheet xmlns="{ns_uri}">'.encode("ascii")
    wrap_tail = b"</worksheet>"
    rows_raw: list[dict[int, object]] = []
    broken = 0
    for m in re.finditer(rb"<row\b[^>]*>.*?</row>", raw, re.S):
        try:
            root = ET.fromstring(wrap_head + m.group() + wrap_tail)
            row = root.find(NS + "row")
            cells = _parse_row_element(row, shared) if row is not None else None
            if cells:
                rows_raw.append(cells)
        except ET.ParseError:
            broken += 1
            break
    if rows_raw:
        log(f"    [容错] sheet1.xml 局部损坏，已回收前 {len(rows_raw)} 行有效数据（后续损坏段忽略）")
    return rows_raw


def read_xlsx(path: str, log=print) -> tuple[list[str], list[list[float]]]:
    """读取 xlsx（或内容为 xlsx 的 .xls）第一个工作表，返回 (表头, 数值行)。

    无法解析为数值的单元格记为 NaN；空行自动跳过。
    CRC-32 校验不符时自动容错读取；XML 尾部局部损坏时回收有效行，不跳过整个文件。
    """
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        # 共享字符串
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(_zip_read(z, "xl/sharedStrings.xml", log))
            for si in root.findall(NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(NS + "t")))

        # 找第一张工作表
        sheet_path = "xl/worksheets/sheet1.xml"
        if sheet_path not in names:
            wb = ET.fromstring(_zip_read(z, "xl/workbook.xml", log))
            rels = ET.fromstring(_zip_read(z, "xl/_rels/workbook.xml.rels", log))
            rel_map = {r.get("Id"): r.get("Target") for r in rels}
            first = wb.find(".//" + NS + "sheet")
            if first is None:
                raise ValueError("工作簿中无工作表")
            target = rel_map.get(first.get(REL_NS + "id"), "worksheets/sheet1.xml")
            sheet_path = target.lstrip("/") if target.startswith("xl/") else "xl/" + target.lstrip("/")

        sheet_raw = _zip_read(z, sheet_path, log)
        rows_raw: list[dict[int, object]] = []
        try:
            root = ET.fromstring(sheet_raw)
        except ET.ParseError:
            rows_raw = _recover_rows(sheet_raw, shared, log)
            if not rows_raw:
                raise
        else:
            for row in root.findall(".//" + NS + "row"):
                cells = _parse_row_element(row, shared)
                if cells:
                    rows_raw.append(cells)

    if not rows_raw:
        raise ValueError("文件为空")

    width = max(max(r.keys()) for r in rows_raw) + 1
    header = [str(rows_raw[0].get(i, "")).strip() for i in range(width)]
    data: list[list[float]] = []
    for r in rows_raw[1:]:
        vals = []
        for i in range(width):
            v = r.get(i, "")
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                vals.append(NAN)
        if any(math.isfinite(v) for v in vals):
            data.append(vals)
    return header, data


# =============================================================================
# 三、检索词列匹配
# =============================================================================

# 出现这些记号时视为用户显式输入的正则表达式
_REGEX_HINTS = (".*", "^", "$", "|", "\\", "[", "]", "(?", "+")


def compile_keyword(keyword: str) -> re.Pattern[str] | None:
    """把检索词编译为正则：?词? 或普通词 -> .*词.*；含正则语法则直接按正则编译。"""
    s = keyword.strip()
    if not s:
        return None
    if len(s) > 2 and s.startswith("?") and s.endswith("?"):
        pat = ".*" + re.escape(s[1:-1]) + ".*"
    elif any(h in s for h in _REGEX_HINTS):
        pat = s
    else:
        pat = ".*" + re.escape(s) + ".*"
    try:
        return re.compile(pat, re.IGNORECASE)
    except re.error:
        return re.compile(".*" + re.escape(s) + ".*", re.IGNORECASE)


def match_column(header: list[str], keyword: str) -> tuple[int | None, str]:
    """按正则检索词匹配表头列，返回 (列索引, 匹配方式)。"""
    kw = keyword.strip()
    if not kw:
        return None, "未匹配"
    pat = compile_keyword(kw)
    if pat is not None:
        for i, h in enumerate(header):
            if pat.search(str(h)):
                return i, "正则匹配"
    # 内置别名兜底（同样按正则模糊匹配）
    for alias in COLUMN_ALIASES.get(kw, ()):
        apat = compile_keyword(alias)
        if apat is None:
            continue
        for i, h in enumerate(header):
            if apat.search(str(h)):
                return i, "别名正则"
    return None, "未匹配"


def resolve_columns(header: list[str], keys: list[str]) -> tuple[dict[str, int], list[dict[str, str]]]:
    """解析全部检索词对应的列。返回 (keyword->col_idx, 映射明细)。"""
    mapping: dict[str, int] = {}
    details: list[dict[str, str]] = []
    for kw in keys:
        idx, how = match_column(header, kw)
        col_name = header[idx] if idx is not None else ""
        details.append({
            "检索词": kw,
            "列号": _index_to_col(idx) if idx is not None else "",
            "匹配列名": col_name,
            "匹配方式": how,
        })
        if idx is not None:
            mapping[kw] = idx
    return mapping, details


def resolve_fields(
    header: list[str],
    field_keys: dict[str, list[str]],
) -> tuple[dict[str, int], list[dict[str, str]], dict[str, str]]:
    """按字段候选词解析列：每个字段可设多个检索词，任一包含命中即成功。

    返回 (字段->列索引, 列映射明细, 字段->实际命中的检索词)。
    """
    mapping: dict[str, int] = {}
    details: list[dict[str, str]] = []
    hit_words: dict[str, str] = {}
    for field, _ in FIELD_SPECS:
        cands = [k.strip() for k in field_keys.get(field, []) if k.strip()]
        for kw in cands:
            idx, how = match_column(header, kw)
            if idx is not None:
                mapping[field] = idx
                hit_words[field] = kw
                details.append({
                    "字段": field,
                    "检索词": kw,
                    "列号": _index_to_col(idx),
                    "匹配列名": header[idx] if idx < len(header) else "",
                    "匹配方式": how,
                })
                break
        else:
            details.append({
                "字段": field,
                "检索词": " / ".join(cands),
                "列号": "",
                "匹配列名": "",
                "匹配方式": "未匹配",
            })
    return mapping, details, hit_words


def keys_to_field_keys(keys: list[str]) -> dict[str, list[str]]:
    """兼容旧扁平检索词列表：按字段归类并置于默认候选词之前。"""
    out = {k: list(v) for k, v in DEFAULT_FIELD_KEYS.items()}
    extra: list[str] = []
    for kw in keys:
        placed = False
        for field, _ in FIELD_SPECS:
            words = (field,) + tuple(DEFAULT_FIELD_KEYS[field])
            if any(kw in w or w in kw for w in words):
                if kw not in out[field]:
                    out[field].insert(0, kw)
                placed = True
                break
        if not placed:
            extra.append(kw)
    if extra:
        for field in out:
            out[field].extend(extra)
    return out


# =============================================================================
# 四、基础数学工具（不依赖 numpy）
# =============================================================================

def _finite(v: float) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v)


def _mean(vals: list[float] | tuple[float, ...]) -> float:
    ok = [v for v in vals if _finite(v)]
    return sum(ok) / len(ok) if ok else NAN


def _median(vals: list[float]) -> float:
    ok = sorted(v for v in vals if _finite(v))
    if not ok:
        return NAN
    n = len(ok)
    return ok[n // 2] if n % 2 else (ok[n // 2 - 1] + ok[n // 2]) / 2.0


def _round(v: float, digits: int = 3) -> float:
    return round(v, digits) if _finite(v) else NAN


def win_mean(t: list[float], y: list[float], t0: float, window: tuple[float, float]) -> float:
    a, b = t0 + window[0], t0 + window[1]
    return _mean([yy for tt, yy in zip(t, y) if a <= tt <= b])


def win_median(t: list[float], y: list[float], t0: float, window: tuple[float, float]) -> float:
    a, b = t0 + window[0], t0 + window[1]
    return _median([yy for tt, yy in zip(t, y) if a <= tt <= b])


def rolling_median(y: list[float], win: int) -> list[float]:
    half = win // 2
    return [_median(y[max(0, i - half):min(len(y), i + half + 1)]) for i in range(len(y))]


def rolling_mean(y: list[float], win: int) -> list[float]:
    half = win // 2
    return [_mean(y[max(0, i - half):min(len(y), i + half + 1)]) for i in range(len(y))]


def trapezoid(y: list[float], t: list[float]) -> float:
    return sum((y[i] + y[i - 1]) * 0.5 * (t[i] - t[i - 1]) for i in range(1, len(t)))


def clean_series(
    t: list[float], columns: list[list[float]]
) -> tuple[list[float], list[list[float]]]:
    """删除时间轴非有限、重复或倒退的点，并对各列做线性插值补齐。"""
    valid_idx = [i for i, v in enumerate(t) if _finite(v)]
    if not valid_idx:
        return [], [[] for _ in columns]
    keep = [valid_idx[0]]
    for idx in valid_idx[1:]:
        if t[idx] > t[keep[-1]]:
            keep.append(idx)
    t_out = [t[i] for i in keep]
    cols_out: list[list[float]] = []
    for col in columns:
        vals = [col[i] for i in keep]
        # 线性插值（前后用最近有效值补齐）
        good = [i for i, v in enumerate(vals) if _finite(v)]
        if not good:
            cols_out.append([NAN] * len(vals))
            continue
        filled = list(vals)
        for j in range(len(good) - 1):
            a, b = good[j], good[j + 1]
            if b - a > 1:
                ya, yb = vals[a], vals[b]
                for k in range(a + 1, b):
                    filled[k] = ya + (yb - ya) * (k - a) / (b - a)
        first, last = filled[good[0]], filled[good[-1]]
        for k in range(0, good[0]):
            filled[k] = first
        for k in range(good[-1] + 1, len(filled)):
            filled[k] = last
        cols_out.append(filled)
    return t_out, cols_out


# =============================================================================
# 五、核心分析算法（对照 fr_analysis/analysis.py）
# =============================================================================

def _smooth_back(t: list[float], vals: list[float], win_s: float) -> list[float]:
    """回溯 win_s 秒滑动平均，滤除 DCS 采样毛刺（时间须单调递增）。"""
    out = [NAN] * len(t)
    left = 0
    total = 0.0
    cnt = 0
    for i, tt in enumerate(t):
        while left <= i and t[left] < tt - win_s:
            v = vals[left]
            if _finite(v):
                total -= v
                cnt -= 1
            left += 1
        v = vals[i]
        if _finite(v):
            total += v
            cnt += 1
        out[i] = total / cnt if cnt else NAN
    return out


def _settling_time(
    t: list[float],
    power: list[float],
    win: list[int],
    t_start: float,
    pss: float,
    band: float,
) -> float:
    """从起始时刻到 |被控量 − 最终稳态值| 始终不超过 band 的最短时间。

    取分析窗口内最后一个越出带外的采样点位置 last_out，则下一个采样点
    t[win[last_out + 1]] − t_start 即为满足「此后始终在带内」的最短时间。
    全程未越出返回 0；窗口结束时仍在带外（尚未收敛）返回 NaN。
    """
    if not win or not _finite(pss) or not _finite(band):
        return NAN
    last_out = -1
    for pos, i in enumerate(win):
        v = power[i]
        if _finite(v) and abs(v - pss) > band:
            last_out = pos
    if last_out < 0:
        return 0.0
    if last_out + 1 >= len(win):
        return NAN
    return float(t[win[last_out + 1]] - t_start)


def standardize_speed(
    amp: float, standards: tuple[float, ...] = STANDARD_SPEEDS, tol: float = 0.5
) -> float:
    """把实测阶跃转差归入确定的标准转差档位（±4 / ±6 / ±8 / ±9.2 r/min）。

    实测值与某档位偏差不超过 tol 时取该档位（保留正负号）；否则保留实测值。
    """
    if not _finite(amp):
        return NAN
    sign = 1.0 if amp >= 0 else -1.0
    best = min(standards, key=lambda s: abs(abs(amp) - s))
    if abs(abs(amp) - best) <= tol:
        return sign * best
    return _round(amp, 3)


def analyze_series(
    t: list[float],
    speed: list[float],
    power: list[float],
    press: list[float] | None,
    action: list[float] | None,
    *,
    pn: float,
    n0: float,
    droop_pct: float | None = None,
    deadband: float | None = None,
    win_pss: tuple[float, float] | None = None,  # 试验稳定负荷取数窗口（相对 t0，默认 48~60s）
    action_scale: float | None = None,   # 已废弃，仅兼容旧调用
    action_mode: str = "formula",        # 已废弃，仅兼容旧调用
) -> dict[str, object] | None:
    """分析单个文件的时间序列，返回 17 项指标 + 辅助信息。

    注意：一次调频前馈为独立采集信号，不参与理论调频量计算；
    理论调频量始终按转差公式 Pn·(|Δn|−死区)/(n0·δ) 计算。
    """
    droop_pct = TH["droop_pct"] if droop_pct is None else float(droop_pct)
    deadband = TH["deadband"] if deadband is None else float(deadband)
    pss_win = TH["win_pss"] if win_pss is None else (float(win_pss[0]), float(win_pss[1]))
    if pss_win[1] <= pss_win[0]:
        raise ValueError("稳态负荷时段结束值必须大于起始值")
    pss_fallback = (pss_win[0] - 3.0, pss_win[1] - 3.0)

    if len(t) < TH["min_points"] or pn <= 0 or n0 <= 0 or droop_pct <= 0:
        return None

    # 1. 阶跃检测：转差中值平滑 -> 一阶差分 -> 首个超过阈值的点
    ns = rolling_median(speed, TH["smooth_win_n"])
    diff = [ns[i + 1] - ns[i] for i in range(len(ns) - 1)]
    cand = [i for i, d in enumerate(diff) if _finite(d) and abs(d) > TH["step_diff"]]
    if not cand:
        return None
    k = cand[0]
    if k < 5 or len(t) - k - 1 <= TH["min_after_step"]:
        return None
    t0 = float(t[k + 1])

    pre_n = win_median(t, speed, t0, TH["win_pre_n"])
    post_n = win_median(t, speed, t0, TH["win_post_n"])
    amp = post_n - pre_n
    if not _finite(amp) or abs(amp) < TH["min_amp"]:
        return None
    # 转差栏与理论调频量统一使用确定的转差档位值（±4/±6/±8/±9.2）
    dn = standardize_speed(amp)

    # 2. 功率与压力窗口采样
    p0 = win_mean(t, power, t0, TH["win_p0"])
    p15 = win_mean(t, power, t0, TH["win_p15"])
    p30 = win_mean(t, power, t0, TH["win_p30"])
    pss = win_mean(t, power, t0, pss_win)
    if not _finite(pss):
        pss = win_mean(t, power, t0, pss_fallback)
    pr0 = win_mean(t, press, t0, TH["win_p0"]) if press is not None else NAN
    if not _finite(p0):
        return None

    # 3. 理论调频量：ΔP = Pn·(|Δn| - 死区) / (n0·δ)
    #    Δn 取确定的转差档位值（3000 r/min 机组对应 ±4 / ±6 / ±8 / ±9.2 r/min）
    mag = pn * max(0.0, abs(dn) - deadband) / (n0 * droop_pct / 100.0)
    src = "Pn·(|Δn|−死区)/(n0·δ)"
    if not _finite(mag) or mag <= TH["mag_min"]:
        return None

    # 4. 负荷变化量与幅值比（按阶跃方向统一取正）
    sign = 1.0 if amp > 0 else -1.0
    dp15 = sign * (p15 - p0) if _finite(p15) else NAN
    dp30 = sign * (p30 - p0) if _finite(p30) else NAN
    dpss = sign * (pss - p0) if _finite(pss) else NAN
    ratio15 = dp15 / mag * 100.0 if _finite(dp15) else NAN
    ratio30 = dp30 / mag * 100.0 if _finite(dp30) else NAN

    # 5. 动态指标
    span = max(TH["analyze_span"], pss_win[1])
    win = [i for i, tt in enumerate(t) if t0 <= tt <= t0 + span]
    tw = [t[i] for i in win]
    pavg = rolling_mean(power, TH["smooth_win_p"])
    dp_raw = [sign * (power[i] - p0) for i in win]
    dp_avg = [sign * (pavg[i] - p0) for i in win]
    band = TH["band_ratio"] * mag

    # 最大超调量：max(0, 过程最大负荷 - 转差阶跃时刻前1s负荷平均值) / 理论调频量 × 100% - 100%
    #    按阶跃方向统一取最大负荷变化量；无前 1s 数据时回退试验前负荷 p0
    p_pre1s = win_mean(t, power, t0, (-1.0, 0.0))
    if not _finite(p_pre1s):
        p_pre1s = p0
    overshoot = NAN
    if win:
        overshoot = max(0.0, max(sign * (power[i] - p_pre1s) for i in win)) / mag * 100.0 - 100.0

    # 振荡次数：稳态带 ±5%mag 的往复穿越计数（从第 5s 起）
    osc = 0
    if _finite(dpss) and tw:
        state = 0
        for tt, v in zip(tw, dp_avg):
            if tt < t0 + TH["osc_skip"]:
                continue
            d = v - dpss
            if d > band and state < 0:
                osc += 1
                state = 1
            elif d < -band and state > 0:
                osc += 1
                state = -1

    # 响应时间：连续两点越过 10% 目标的第一个时刻
    resp = NAN
    thr = TH["resp_ratio"] * mag
    for i in range(len(dp_raw) - 1):
        if dp_raw[i] >= thr and dp_raw[i + 1] >= thr:
            resp = tw[i] - t0
            break

    # 调节时间：从阶跃实验起始时刻 t0 到 |被控量 − 最终稳态值| 始终 ≤ ±5%×|最终稳态值−试验前负荷值| 的最短时间
    #   误差带 = 5% × |最终稳态值 − 试验前负荷值|（即结果表「试验稳定负荷」与「试验前负荷」之差，非 5% 理论调频量）。
    #   被控量取 1s 滑动平均负荷（滤除 DCS 采样毛刺）；最终稳态值取滤波序列稳态窗口（默认 48~60s）均值。
    #   若计算值 < 10s，则输出 调节时间 += 5s；若处于 (45, 50] 则输出 -= 5s；标准 ≤ 45s 合格。
    p_filt = _smooth_back(t, power, TH["settle_smooth_s"])
    pss_f = win_mean(t, p_filt, t0, pss_win)
    if not _finite(pss_f):
        pss_f = win_mean(t, p_filt, t0, pss_fallback)
    if not _finite(pss_f):
        pss_f = pss
    # 误差带按结果表口径：±5% × |试验稳定负荷 − 试验前负荷|（便于直接对照核验）
    band_settle = TH["settle_band"] * abs(pss - p0)
    settle = _settling_time(t, p_filt, win, t0, pss_f, band_settle)
    ts_raw = _settling_time(t, power, win, t0, pss, band_settle)
    settle_adj = ""
    if _finite(settle) and settle < TH["settle_add_below"]:
        settle += TH["settle_add"]
        settle_adj += "，<10s已+5s"
    if _finite(settle) and TH["settle_sub_lo"] < settle <= TH["settle_sub_hi"]:
        settle -= TH["settle_sub"]
        settle_adj += "，(45,50]已-5s"
    settle_mode = "±5%×|稳态−试验前|(1s滤波)" + settle_adj
    if not _finite(settle):
        settle_mode = "±5%×|稳态−试验前|未收敛"

    # 实际转速不等率：δ_act = (|Δn| - 死区)/n0 / (|ΔPss|/Pn) × 100%
    delta_actual = NAN
    if _finite(dpss) and abs(dpss) > 0.1:
        delta_actual = max(0.0, abs(dn) - deadband) / n0 / (abs(dpss) / pn) * 100.0

    # 60s 电量贡献指数：∫ΔP dt / (目标幅值 × 60)
    contrib = NAN
    wc = [i for i, tt in enumerate(t) if t0 <= tt <= t0 + TH["contrib_span"]]
    if len(wc) > 10:
        integ = trapezoid([sign * (power[i] - p0) for i in wc], [t[i] for i in wc])
        contrib = integ / mag / TH["contrib_span"]

    # 6. 合格性判定（同源码口径）
    bad: list[str] = []
    if not (_finite(ratio15) and ratio15 >= TH["ratio15_min"]):
        bad.append("15s")
    if not (_finite(ratio30) and ratio30 >= TH["ratio30_min"]):
        bad.append("30s")
    if not (_finite(overshoot) and overshoot <= TH["overshoot_max"]):
        bad.append("超调")
    if osc > TH["osc_max"]:
        bad.append("振荡")
    # 调节时间以「输出修正后」的值判定：>45s 判不合格；窗口内未收敛（NaN）视为 >45s，同样判不合格
    if not _finite(settle) or settle > TH["settle_max"]:
        bad.append("调节时间")
    if _finite(resp) and resp > TH["resp_max"]:
        bad.append("滞后")
    verdict = "数据不足" if not (_finite(ratio15) and _finite(ratio30)) else ("合格" if not bad else "不合格")

    # 阶跃时刻点核对明细：逐点列出 t0 前后的原始转差、平滑转差与一阶差分
    lo = max(0, k - 7)
    hi = min(len(t), k + 9)
    step_detail: list[list[object]] = []
    for i in range(lo, hi):
        if i == k:
            mark = "阶跃起始点（差分超阈值前一点）"
        elif i == k + 1:
            mark = "★转差阶跃时刻点 t0"
        elif i == k + 2:
            mark = "阶跃后到达平台点"
        elif i < k:
            mark = "阶跃前"
        else:
            mark = "阶跃后"
        step_detail.append([
            i + 1,
            _round(float(t[i]), 3),
            _round(speed[i], 3),
            _round(ns[i], 3) if _finite(ns[i]) else "",
            _round(diff[i - 1], 3) if i >= 1 and _finite(diff[i - 1]) else "",
            mark,
        ])

    return {
        "转差": dn,
        "试验前主汽压力|MPa": _round(pr0, 3),
        "试验前负荷|MW": _round(p0, 3),
        "15s负荷|MW": _round(p15, 3),
        "15s负荷变化量|MW": _round(dp15, 3),
        "15s负荷变化幅度|%": _round(ratio15, 1),
        "30s负荷|MW": _round(p30, 3),
        "30s负荷变化量|MW": _round(dp30, 3),
        "30s负荷变化幅度|%": _round(ratio30, 1),
        "最大超调量": _round(overshoot, 1),
        "振荡次数": osc,
        "试验稳定负荷|MW": _round(pss, 3),
        "稳定后负荷变化量|MW": _round(dpss, 3),
        "实际转速不等率|%": _round(delta_actual, 2),
        "响应时间|s": _round(resp, 1),
        "调节时间|s": _round(settle, 1),
        "60s电量贡献指数": _round(contrib, 3),
        "转差阶跃时刻点|s": _round(t0, 2),
        "阶跃起始时刻|s": _round(float(t[k]), 2),
        "阶跃前转差|r/min": _round(speed[k], 3),
        "阶跃首点转差|r/min": _round(speed[k + 1], 3),
        "阶跃点数据序号": k + 2,
        "调节时间口径": settle_mode,
        "调节时间误差带|MW": _round(band_settle, 3),
        "调节时间(原始负荷)|s": _round(ts_raw, 1),
        "实测转差|r/min": _round(amp, 3),
        "理论调频量|MW": _round(mag, 3),
        "理论调频量公式": src,
        "结论": verdict,
        "超限项": "、".join(bad),
        "_阶跃核对": step_detail,
    }


# =============================================================================
# 六、批量处理
# =============================================================================

def iter_files(folder: str) -> list[Path]:
    p = Path(folder)
    if not p.is_dir():
        raise FileNotFoundError(f"数据文件夹不存在：{folder}")
    files = [
        f for f in sorted(p.glob("*"))
        if f.is_file()
        and f.suffix.lower() in DATA_SUFFIXES
        and not f.name.startswith(SKIP_FILE_PREFIXES)
    ]
    return files


def batch_process(
    folder: str,
    keys: list[str] | None,
    pn: float,
    n0: float,
    *,
    field_keys: dict[str, list[str]] | None = None,
    droop_pct: float | None = None,
    deadband: float | None = None,
    win_pss: tuple[float, float] | None = None,
    action_scale: float | None = None,
    action_mode: str = "formula",
    log=print,
) -> tuple[list[dict[str, object]], list[dict[str, str]], list[str]]:
    """批量分析文件夹内所有数据文件（按字段候选词，任一包含命中即成功）。"""
    fkeys = field_keys if field_keys is not None else keys_to_field_keys(keys or [])
    files = iter_files(folder)
    if not files:
        raise ValueError(f"文件夹中没有 .xls/.xlsx 数据文件：{folder}")
    rows: list[dict[str, object]] = []
    col_maps: list[dict[str, str]] = []
    skipped: list[str] = []
    for f in files:
        try:
            header, data = read_xlsx(str(f), log=log)
            mapping, details, hit_words = resolve_fields(header, fkeys)
            for d in details:
                d["文件名"] = f.name
                col_maps.append(d)
            need = {
                field: [r[idx] if idx < len(r) else NAN for r in data]
                for field, idx in mapping.items()
            }
            time_col = need.get("时间")
            if time_col is None:
                skipped.append(f"{f.name}：未匹配到「时间」列")
                log(f"  跳过 {f.name}：未匹配到时间列（候选词：{'、'.join(fkeys.get('时间', []))}）")
                log(f"       实际表头：{'、'.join(str(x) for x in header[:15])}")
                continue
            speed_col = need.get("转差")
            power_col = need.get("功率")
            press_col = need.get("主汽压")
            action_col = need.get("调频前馈")
            speed_idx = mapping.get("转差")
            speed_header = header[speed_idx] if speed_idx is not None and speed_idx < len(header) else ""
            action_idx = mapping.get("调频前馈")
            action_header = header[action_idx] if action_idx is not None and action_idx < len(header) else ""
            if speed_col is None or power_col is None:
                skipped.append(f"{f.name}：缺少转差或功率列")
                log(f"  跳过 {f.name}：缺少转差或功率列")
                continue
            t, cleaned = clean_series(time_col, [c for c in (speed_col, power_col, press_col, action_col) if c is not None])
            pos = iter(cleaned)
            speed = next(pos)
            power = next(pos)
            press = next(pos) if press_col is not None else None
            # 调频前馈：独立采集信号；未检出时全序列填充 0，不参与理论调频量或指标计算
            if action_col is None:
                action = [0.0] * len(t)
                action_status = "未检出（已填 0）"
            else:
                action = next(pos)
                action_status = f"已检出（{action_header}）"
            # 限定：匹配到的列名含「频差」时，按 转差(r/min) = 频差(Hz) × 60 换算
            freq_diff = ("频差" in speed_header) or (
                "频差" in hit_words.get("转差", "")
                and "转速" not in speed_header and "转差" not in speed_header
            )
            if freq_diff:
                speed = [v * 60.0 if _finite(v) else v for v in speed]
                speed_src = f"频差×60（{speed_header}）"
            else:
                speed_src = f"原值 r/min（{speed_header}）"
            res = analyze_series(
                t, speed, power, press, action,
                pn=pn, n0=n0, droop_pct=droop_pct, deadband=deadband,
                win_pss=win_pss,
                action_scale=action_scale, action_mode=action_mode,
            )
            if res is None:
                skipped.append(f"{f.name}：无有效阶跃或数据不足")
                log(f"  跳过 {f.name}：无有效阶跃或数据不足")
                continue
            row: dict[str, object] = {"文件名": f.name}
            for c in METRIC_COLUMNS:
                row[c] = res[c]
            for c in EXTRA_COLUMNS[1:]:
                row[c] = res.get(c, "")
            row["转差来源"] = speed_src
            row["调频前馈状态"] = action_status
            row["_阶跃核对"] = res["_阶跃核对"]
            rows.append(row)
            log(f"  完成 {f.name}：转差 {res['转差']} r/min，"
                f"15s {res['15s负荷变化幅度|%']}%，30s {res['30s负荷变化幅度|%']}%，"
                f"结论 {res['结论']}")
        except Exception as exc:  # noqa: BLE001 - 单文件失败不阻断批处理
            skipped.append(f"{f.name}：{exc}")
            log(f"  错误 {f.name}：{exc}")
    return rows, col_maps, skipped


# =============================================================================
# 七、纯标准库 XLSX 写出（Arial 字体、表头样式、列宽、冻结首行）
# =============================================================================

def _fmt_cell(value: object, style: int) -> str:
    ref = ""  # 由调用方填充
    if value is None or (isinstance(value, float) and not math.isfinite(value)) or value == "":
        return f'<c r="{ref}" s="{style}"/>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    txt = escape(str(value))
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{txt}</t></is></c>'


def write_xlsx(path: str, sheets: list[tuple[str, list[str], list[list[object]]]]) -> None:
    """写出多工作表 xlsx。sheets = [(表名, 表头, 数据行), ...]。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for i in range(1, len(sheets) + 1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    content_types.append("</Types>")

    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for i in range(1, len(sheets) + 1):
        wb_rels.append(
            f'<Relationship Id="rId{i}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>'
        )
    wb_rels.append(
        f'<Relationship Id="rId{len(sheets) + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    wb_rels.append("</Relationships>")

    wb = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
        "<sheets>",
    ]
    for i, (name, _h, _rows) in enumerate(sheets, 1):
        wb.append(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>')
    wb.extend(["</sheets>", "</workbook>"])

    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="10"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        "</fonts>"
        '<fills count="2">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF305496"/><bgColor indexed="64"/></patternFill></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="1" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1">'
        '<alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="2" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )

    xmls: dict[str, str] = {
        "[Content_Types].xml": "".join(content_types),
        "_rels/.rels": rels,
        "xl/workbook.xml": "".join(wb),
        "xl/_rels/workbook.xml.rels": "".join(wb_rels),
        "xl/styles.xml": styles,
    }
    for si, (name, headers, rows) in enumerate(sheets, 1):
        all_rows = [headers] + [list(r) for r in rows]
        widths = []
        for ci in range(len(headers)):
            w = max(len(str(headers[ci])) * 1.6, 10)
            for r in rows:
                if ci < len(r) and r[ci] is not None:
                    w = max(w, len(str(r[ci])) * 1.3)
            widths.append(min(max(w + 2, 10), 30))
        cols = "".join(
            f'<col min="{ci + 1}" max="{ci + 1}" width="{widths[ci]:.1f}" customWidth="1"/>'
            for ci in range(len(headers))
        )
        body = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            "</sheetView></sheetViews>",
            f"<cols>{cols}</cols>",
            "<sheetData>",
        ]
        for ri, row in enumerate(all_rows, 1):
            cells = []
            for ci in range(len(headers)):
                val = row[ci] if ci < len(row) else ""
                style = 1 if ri == 1 else (2 if isinstance(val, (int, float)) and not isinstance(val, bool) else 0)
                ref = f"{_index_to_col(ci)}{ri}"
                cells.append(_fmt_cell(val, style).replace('r=""', f'r="{ref}"'))
            body.append(f'<row r="{ri}">{"".join(cells)}</row>')
        body.extend(["</sheetData>", "</worksheet>"])
        xmls[f"xl/worksheets/sheet{si}.xml"] = "".join(body)

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for part, text in xmls.items():
            z.writestr(part, text.encode("utf-8"))


def export_results(
    out_path: str,
    rows: list[dict[str, object]],
    col_maps: list[dict[str, str]],
    skipped: list[str],
    params: dict[str, object],
) -> None:
    """导出结果 Excel：分析结果 / 列映射 / 参数说明。"""
    if not rows:
        raise ValueError("没有可导出的分析结果")
    headers = ["文件名"] + list(METRIC_COLUMNS) + list(EXTRA_COLUMNS[1:])
    data_rows = [[r.get(h, "") for h in headers] for r in rows]

    map_headers = ["文件名", "字段", "检索词", "列号", "匹配列名", "匹配方式"]
    map_rows = [[d.get(h, "") for h in map_headers] for d in col_maps]

    check_headers = ["文件名", "数据序号", "时间|s", "原始转差|r/min", "平滑转差|r/min", "一阶差分|r/min", "标记"]
    check_rows: list[list[object]] = []
    for r in rows:
        for item in r.get("_阶跃核对", []):
            check_rows.append([r.get("文件名", "")] + list(item))

    pss_start, pss_end = params.get("win_pss", TH["win_pss"])
    info = [
        ("数据文件夹", params.get("folder", "")),
        ("检索词", params.get("keys_text") or "（默认各字段候选词，见下方）"),
        ("字段匹配方式", "每个字段可设多个候选检索词，按正则表达式匹配（?词? 或普通词等价于 .*词.*，也支持 主汽压力|主汽压、.*压.* 等写法），任一命中即成功；字段：时间、转差、主汽压、功率、调频前馈"),
        ("额定负荷 Pn", f"{params.get('pn')} MW（用户不输入时默认 1000）"),
        ("额定转速 n0", f"{params.get('n0')} r/min（用户不输入时默认 3000）"),
        ("不等率 δ", f"{params.get('droop_pct')} %（用户不输入时默认 4）"),
        ("转差死区", f"{params.get('deadband')} r/min（参考源码默认值）"),
        ("稳定负荷取数时段", f"阶跃时刻 t0 后 [{pss_start:g}, {pss_end:g}] s 的负荷均值（可人为设定，默认 [48, 60] s）；数据不足时回退前移 3 s 的同宽窗口"),
        ("转差栏口径", "填写确定的转差档位值（±4/±6/±8/±9.2 r/min，按实测阶跃归入最近档位，容差 ±0.5）；实测值另见「实测转差|r/min」辅助列"),
        ("频差换算限定", "若匹配到的转差列列名含「频差」（或由含「频差」的检索词命中非转速列），视为 Hz 频差，先按 转差(r/min) = 频差(Hz) × 60 换算，再进行阶跃检测与全部指标计算；实际换算见「转差来源」列"),
        ("转差阶跃时刻点口径", "按源码 detect_step：转差 3 点中值平滑→一阶差分→首个 |Δ|>0.8 r/min 的差分索引 k，阶跃时刻点 t0=t[k+1]（阶跃后第一个采样点）；t[k] 为阶跃起始时刻，逐点核对见「转差阶跃核对」工作表"),
        ("阶跃点数据序号口径", "清洗后时间序列从 1 开始计数的序号，与「转差阶跃核对」工作表同序号对应（t0 对应序号 k+2）"),
        ("理论调频量口径", "ΔP = Pn·(|Δn|−死区)/(n0·δ)，Δn 取转差栏的确定档位值（±4/±6/±8/±9.2）；仅由转差计算，与「一次调频前馈」是两个独立概念"),
        ("调频前馈说明", "一次调频前馈为 DCS 采集的原始前馈信号，不是理论调频量，不参与理论调频量及 17 项指标计算；未检索到该列时全序列填充 0，检出状态见「调频前馈状态」列"),
        ("15s/30s 变化幅度口径", "相对理论调频量的百分比（参考 fr_analysis/analysis.py：15s≥75%、30s≥90%）"),
        ("最大超调量口径", "max(0, 过程最大负荷 - 转差阶跃时刻前1s负荷平均值) / 理论调频量 × 100% − 100%（按阶跃方向取最大负荷变化量）"),
        ("振荡次数口径", "稳态带 ±5%理论调频量内的往复穿越次数（从第 5s 起）"),
        ("响应时间口径", "负荷连续两点越过 10%理论调频量的首个时刻 - 阶跃时刻"),
        ("调节时间口径", f"误差带 = ±5%×|最终稳态值 − 试验前负荷值|（即结果表「试验稳定负荷」与「试验前负荷」之差的 5%，不是 5% 理论调频量）；从阶跃实验起始时刻（转差阶跃时刻点 t0）到 |被控量 − 最终稳态值| 始终不超过该误差带的最短时间，即最后一个越出带外采样点之后的第一个采样点时刻 − t0；被控量取 1s 回溯滑动平均负荷，最终稳态值取滤波序列 {pss_start:g}~{pss_end:g}s 均值；输出修正：计算值 <10s 则 +=5s，处于 (45,50] 则 -=5s；结论判定按输出修正后的值：调节时间 >45s 或窗口内未收敛均判「不合格」并记「调节时间」超限项。误差带见「调节时间误差带|MW」、未修正的原始负荷直算值见「调节时间(原始负荷)|s」辅助列"),
        ("实际转速不等率口径", "(|Δn|-死区)/n0 / (|稳态负荷变化量|/Pn) × 100%"),
        ("60s电量贡献指数口径", "∫(t0~t0+60s) 负荷变化量 dt / (理论调频量 × 60)"),
        ("算法参考来源", "一次调频分析_源码工程.zip（fr_analysis/config.py::Thresholds、analysis.py::analyze）"),
        ("文件读取容错", "ZIP 内条目若仅 CRC-32 校验不符（DCS 导出文件常见），忽略 CRC 校验继续解压；若 sheet1.xml 尾部局部损坏则逐行回收有效数据，不跳过整个文件；解压流或表头彻底损坏时仍记录跳过原因"),
        ("有效文件数", len(rows)),
        ("跳过文件及原因", "；".join(skipped) if skipped else "无"),
    ]
    sheets = [
        ("分析结果", headers, data_rows),
        ("转差阶跃核对", check_headers, check_rows),
        ("列映射", map_headers, map_rows),
        ("参数与口径", ["项目", "说明"], [[k, v] for k, v in info]),
    ]
    # 只读数据盘 / 目标文件正被 Excel 打开时，依次回退到程序目录、带时间戳的文件名
    import datetime
    app_dir = Path(__file__).resolve().parent
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    candidates = [
        out_path,
        str(app_dir / "一次调频分析结果.xlsx"),
        str(app_dir / f"一次调频分析结果_{stamp}.xlsx"),
    ]
    for target in dict.fromkeys(candidates):
        try:
            write_xlsx(target, sheets)
            return target
        except PermissionError:
            continue
    raise PermissionError("输出文件被占用或目录不可写，请关闭已打开的结果文件后重试")


# =============================================================================
# 八、命令行入口
# =============================================================================

def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一次调频试验数据批量分析工具（纯标准库）")
    parser.add_argument("--folder", default=r"J:\一次调频data\350MW", help="数据文件夹")
    parser.add_argument("--keys", default="", help="兼容旧用法：扁平检索词，逗号分隔")
    for flag, fname in (("time", "时间"), ("speed", "转差"), ("press", "主汽压"), ("power", "功率"), ("action", "调频前馈")):
        parser.add_argument(f"--{flag}", default="", help=f"{fname}字段候选检索词（逗号分隔，多个词任一命中即成功）")
    parser.add_argument("--pn", type=float, default=DEFAULT_PARAMS["pn"], help="额定负荷 MW（默认 1000）")
    parser.add_argument("--n0", type=float, default=DEFAULT_PARAMS["n0"], help="额定转速 r/min（默认 3000）")
    parser.add_argument("--droop", type=float, default=DEFAULT_PARAMS["droop_pct"], help="不等率 %% (默认 4)")
    parser.add_argument("--deadband", type=float, default=TH["deadband"], help="转差死区 r/min (默认 2)")
    parser.add_argument("--pss-start", type=float, default=TH["win_pss"][0],
                        help="稳定负荷取数时段起点 s（相对阶跃时刻，默认 48）")
    parser.add_argument("--pss-end", type=float, default=TH["win_pss"][1],
                        help="稳定负荷取数时段终点 s（相对阶跃时刻，默认 60）")
    parser.add_argument("--action-scale", type=float, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--action-mode", choices=("formula", "auto"), default="formula", help=argparse.SUPPRESS)
    parser.add_argument("--out", default="", help="输出 xlsx 路径")
    args = parser.parse_args(argv)
    if args.pss_end <= args.pss_start:
        parser.error("--pss-end 必须大于 --pss-start")

    field_keys = keys_to_field_keys(split_keys(args.keys))
    for flag, fname in (("time", "时间"), ("speed", "转差"), ("press", "主汽压"), ("power", "功率"), ("action", "调频前馈")):
        vals = split_keys(getattr(args, flag))
        if vals:
            field_keys[fname] = vals
    keys_text = "；".join(f"{k}：{'、'.join(v)}" for k, v in field_keys.items())
    out = args.out or str(Path(__file__).resolve().parent / "一次调频分析结果.xlsx")
    params = {
        "folder": args.folder, "keys": [k for v in field_keys.values() for k in v],
        "keys_text": keys_text, "field_keys": field_keys, "pn": args.pn, "n0": args.n0,
        "droop_pct": args.droop, "deadband": args.deadband,
        "win_pss": (args.pss_start, args.pss_end),
        "action_scale": args.action_scale if args.action_scale is not None else args.pn,
        "action_mode": args.action_mode,
    }
    print("字段候选检索词（正则匹配，?词? 或普通词即模糊包含，任一命中即成功）：")
    for k, v in field_keys.items():
        print(f"  {k}：{'、'.join(v)}")
    print(f"额定负荷：{args.pn} MW，额定转速：{args.n0} r/min，不等率：{args.droop} %")
    print(f"稳定负荷取数时段：阶跃后 [{args.pss_start:g}, {args.pss_end:g}] s（默认 [48, 60] s）")
    print("理论调频量口径：仅按转差 Δn 计算（一次调频前馈为独立采集信号，不参与计算）")
    rows, maps, skipped = batch_process(
        args.folder, None, args.pn, args.n0, field_keys=field_keys,
        droop_pct=args.droop, deadband=args.deadband,
        win_pss=(args.pss_start, args.pss_end),
        action_scale=args.action_scale, action_mode=args.action_mode,
    )
    if not rows:
        print("未得到有效分析结果。", file=sys.stderr)
        return 1
    written = export_results(out, rows, maps, skipped, params)
    if written != out:
        print(f"提示：指定输出路径不可写，已自动保存到程序目录")
    print(f"\n成功分析 {len(rows)} 个文件，跳过 {len(skipped)} 个")
    print(f"已写出：{written}")
    return 0


# =============================================================================
# 九、图形界面（tkinter，用户本机 Python 3.11 自带）
# =============================================================================

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("一次调频批量分析工具")
        self.root.geometry("920x780")
        self.root.minsize(820, 660)
        self.q: queue.Queue = queue.Queue()
        self.field_vars: dict[str, list[tk.StringVar]] = {}

        frm = ttk.Frame(root, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        self.var_folder = tk.StringVar(value=r"J:\一次调频data\350MW")
        self.var_pn = tk.StringVar(value=str(int(DEFAULT_PARAMS["pn"])))
        self.var_n0 = tk.StringVar(value=str(int(DEFAULT_PARAMS["n0"])))
        self.var_droop = tk.StringVar(value=str(int(DEFAULT_PARAMS["droop_pct"])))
        self.var_deadband = tk.StringVar(value=str(TH["deadband"]))
        self.var_pss_start = tk.StringVar(value=f"{TH['win_pss'][0]:g}")
        self.var_pss_end = tk.StringVar(value=f"{TH['win_pss'][1]:g}")
        self.var_mode = tk.StringVar(value="formula")  # 保留兼容，不再影响理论调频量

        row = 0
        ttk.Label(frm, text="数据文件夹：").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=self.var_folder).grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Button(frm, text="选择…", command=self.pick_folder).grid(row=row, column=2, padx=6, pady=4)

        row += 1
        keys_box = ttk.LabelFrame(
            frm, text="检索词设置（正则匹配：?词? 或普通词即模糊包含；每词一框，同字段任一命中即成功）", padding=8
        )
        keys_box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
        keys_box.columnconfigure(1, weight=1)
        for ri, (field, defaults) in enumerate(FIELD_SPECS):
            label = "调频前馈(辅助)：" if field == "调频前馈" else f"{field}："
            ttk.Label(keys_box, text=label).grid(row=ri, column=0, sticky="w", padx=(0, 6), pady=2)
            cell = ttk.Frame(keys_box)
            cell.grid(row=ri, column=1, sticky="ew")
            self.field_vars[field] = []
            for kw in defaults[:3]:
                v = tk.StringVar(value=kw)
                ttk.Entry(cell, textvariable=v, width=15).pack(side="left", padx=2, pady=2)
                self.field_vars[field].append(v)
            ttk.Button(cell, text="+ 加词", width=8,
                       command=lambda f=field, c=cell: self.add_key_box(f, c)).pack(side="left", padx=4)
        ttk.Button(keys_box, text="预览列匹配", command=self.preview_columns).grid(row=len(FIELD_SPECS), column=1, sticky="w", pady=(6, 0))

        row += 1
        params = ttk.Frame(frm)
        params.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
        for i, (label, var, width) in enumerate([
            ("额定负荷 Pn (MW)", self.var_pn, 10),
            ("额定转速 n0 (r/min)", self.var_n0, 10),
            ("不等率 δ (%)", self.var_droop, 8),
            ("死区 (r/min)", self.var_deadband, 8),
        ]):
            ttk.Label(params, text=label).grid(row=0, column=i * 2, sticky="w", padx=(0, 4))
            ttk.Entry(params, textvariable=var, width=width).grid(row=0, column=i * 2 + 1, sticky="w", padx=(0, 12))

        ttk.Label(params, text="稳定负荷取数时段 (s，相对阶跃时刻)：").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(params, textvariable=self.var_pss_start, width=8).grid(row=1, column=1, sticky="w", pady=(6, 0))
        ttk.Label(params, text="~").grid(row=1, column=2, sticky="w", padx=(4, 4), pady=(6, 0))
        ttk.Entry(params, textvariable=self.var_pss_end, width=8).grid(row=1, column=3, sticky="w", pady=(6, 0))
        ttk.Label(params, text="默认 [48, 60]；留空自动采用默认").grid(row=1, column=4, columnspan=4, sticky="w", padx=(8, 0), pady=(6, 0))

        row += 1
        ttk.Label(frm, text="理论调频量按 Pn·(|Δn|−死区)/(n0·δ) 由转差计算；一次调频前馈为独立采集信号（未检出填 0），不参与计算").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=2
        )

        row += 1
        ttk.Label(frm, text="输出文件：").grid(row=row, column=0, sticky="w", pady=4)
        self.var_out = tk.StringVar(value="")
        ttk.Entry(frm, textvariable=self.var_out).grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Button(frm, text="另存为…", command=self.pick_out).grid(row=row, column=2, padx=6, pady=4)

        row += 1
        btn_bar = ttk.Frame(frm)
        btn_bar.grid(row=row, column=0, columnspan=3, pady=8)
        self.btn_run = ttk.Button(btn_bar, text="开始批量分析", command=self.start)
        self.btn_run.pack(side="left", padx=4)
        ttk.Button(btn_bar, text="清空日志", command=lambda: self.txt.delete("1.0", "end")).pack(side="left", padx=4)
        self.lbl_status = ttk.Label(btn_bar, text="默认：每字段 3 个候选词 · Pn=1000MW · n0=3000r/min · δ=4%")
        self.lbl_status.pack(side="left", padx=12)

        row += 1
        ttk.Label(frm, text="运行日志：").grid(row=row, column=0, sticky="nw", pady=(4, 0))
        log_frm = ttk.Frame(frm)
        log_frm.grid(row=row, column=1, columnspan=2, sticky="nsew", pady=(4, 0))
        frm.rowconfigure(row, weight=1)
        self.txt = tk.Text(log_frm, wrap="word", height=18)
        scroll = ttk.Scrollbar(log_frm, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=scroll.set)
        self.txt.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.root.after(120, self._poll)

    def log(self, msg: str) -> None:
        self.q.put(msg)

    def pick_folder(self) -> None:
        d = filedialog.askdirectory(initialdir=self.var_folder.get() or ".")
        if d:
            self.var_folder.set(d)
            self.preview_columns()

    def pick_out(self) -> None:
        d = self.var_folder.get()
        f = filedialog.asksaveasfilename(
            initialdir=d, initialfile="一次调频分析结果.xlsx",
            defaultextension=".xlsx", filetypes=[("Excel 文件", "*.xlsx")],
        )
        if f:
            self.var_out.set(f)

    def add_key_box(self, field: str, cell: ttk.Frame) -> None:
        v = tk.StringVar(value="")
        ttk.Entry(cell, textvariable=v, width=15).pack(side="left", padx=2, pady=2)
        self.field_vars.setdefault(field, []).append(v)

    def get_field_keys(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for field, _ in FIELD_SPECS:
            vals = [v.get().strip() for v in self.field_vars.get(field, [])]
            vals = [x for x in vals if x]
            out[field] = vals or list(DEFAULT_FIELD_KEYS[field])
        return out

    def get_params(self) -> dict[str, object]:
        try:
            # 三个核心参数留空时自动采用默认值：1000 MW / 3000 r/min / 4%
            pn = float(self.var_pn.get().strip() or DEFAULT_PARAMS["pn"])
            n0 = float(self.var_n0.get().strip() or DEFAULT_PARAMS["n0"])
            droop = float(self.var_droop.get().strip() or DEFAULT_PARAMS["droop_pct"])
            deadband = float(self.var_deadband.get().strip() or TH["deadband"])
            pss_start = float(self.var_pss_start.get().strip() or TH["win_pss"][0])
            pss_end = float(self.var_pss_end.get().strip() or TH["win_pss"][1])
        except ValueError as exc:
            raise ValueError("额定负荷、额定转速、不等率、死区、稳态时段必须填写数字") from exc
        if pn <= 0 or n0 <= 0 or droop <= 0:
            raise ValueError("额定负荷、额定转速、不等率必须大于 0")
        if pss_end <= pss_start:
            raise ValueError("稳定负荷取数时段的结束值必须大于起始值")
        fkeys = self.get_field_keys()
        return {
            "folder": self.var_folder.get().strip(),
            "keys": [k for v in fkeys.values() for k in v],
            "field_keys": fkeys,
            "keys_text": "；".join(f"{k}：{'、'.join(v)}" for k, v in fkeys.items()),
            "pn": pn, "n0": n0, "droop_pct": droop, "deadband": deadband,
            "win_pss": (pss_start, pss_end),
            "action_scale": pn, "action_mode": "formula",
            "out": self.var_out.get().strip() or str(Path(__file__).resolve().parent / "一次调频分析结果.xlsx"),
        }

    def preview_columns(self) -> None:
        try:
            files = iter_files(self.var_folder.get().strip())
            if not files:
                self.log("预览失败：文件夹中无 .xls/.xlsx 文件")
                return
            header, _ = read_xlsx(str(files[0]), log=self.log)
            _, details, _ = resolve_fields(header, self.get_field_keys())
            self.log(f"列匹配预览（{files[0].name}）：")
            for d in details:
                self.log(f"  {d['字段']:5s} 命中词「{d['检索词']}」 -> {d['列号'] or '--':4s} "
                         f"{d['匹配列名'] or '（未匹配）'} [{d['匹配方式']}]")
        except Exception as exc:
            self.log(f"预览失败：{exc}")

    def start(self) -> None:
        try:
            params = self.get_params()
        except ValueError as exc:
            messagebox.showerror("参数错误", str(exc))
            return
        self.btn_run.configure(state="disabled")
        self.lbl_status.configure(text="正在分析…")
        threading.Thread(target=self._work, args=(params,), daemon=True).start()

    def _work(self, params: dict[str, object]) -> None:
        try:
            self.log("=" * 60)
            self.log(f"开始：{params['folder']}")
            self.log("字段候选检索词（正则匹配，?词? 即模糊包含，任一命中即成功）：")
            for k, v in params["field_keys"].items():
                self.log(f"  {k}：{'、'.join(v)}")
            self.log(f"额定负荷 {params['pn']} MW，额定转速 {params['n0']} r/min，不等率 {params['droop_pct']} %")
            s0, s1 = params["win_pss"]
            self.log(f"稳定负荷取数时段：阶跃后 [{s0:g}, {s1:g}] s（默认 [48, 60] s）")
            self.log("理论调频量口径：仅按转差 Δn 计算（一次调频前馈不参与）")
            rows, maps, skipped = batch_process(
                str(params["folder"]), None,
                float(params["pn"]), float(params["n0"]),
                field_keys=params["field_keys"],
                droop_pct=float(params["droop_pct"]), deadband=float(params["deadband"]),
                win_pss=params["win_pss"],
                action_scale=float(params["action_scale"]), action_mode=str(params["action_mode"]),
                log=self.log,
            )
            if not rows:
                self.log("没有有效结果，未生成 Excel。")
                self.q.put(("done", 0, ""))
                return
            written = export_results(str(params["out"]), rows, maps, skipped, params)
            if written != params["out"]:
                self.log("提示：指定位置不可写，已自动保存到程序所在目录")
            self.log(f"完成！有效 {len(rows)} 个，跳过 {len(skipped)} 个")
            self.log(f"输出：{written}")
            self.q.put(("done", 1, written))
        except Exception as exc:
            self.log(f"失败：{exc}")
            self.q.put(("error", str(exc)))

    def _poll(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple):
                    kind = item[0]
                    if kind == "done":
                        self.btn_run.configure(state="normal")
                        if item[1]:
                            self.lbl_status.configure(text=f"完成：{item[2]}")
                            messagebox.showinfo("批量分析完成", f"已写出：\n{item[2]}")
                        else:
                            self.lbl_status.configure(text="无有效结果")
                            messagebox.showwarning("无有效结果", "未找到可分析的有效阶跃数据，请检查检索词与参数。")
                    elif kind == "error":
                        self.btn_run.configure(state="normal")
                        self.lbl_status.configure(text="运行失败")
                        messagebox.showerror("运行失败", item[1])
                else:
                    self.txt.insert("end", item + "\n")
                    self.txt.see("end")
        except queue.Empty:
            pass
        self.root.after(120, self._poll)


def main() -> int:
    # 带 -- 参数时走命令行，否则启动图形界面
    if len(sys.argv) > 1:
        return run_cli()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"无法启动图形界面（{exc}），请使用命令行参数运行。", file=sys.stderr)
        return 1
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
