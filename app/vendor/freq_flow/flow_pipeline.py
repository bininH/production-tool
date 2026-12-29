# -*- coding: utf-8 -*-
r"""一次调频全流程串联程序：TK2 -> data/picture -> 指标计算 -> 模板填表。

流程：
  1) 调用 TK2 批量处理主程序核心 (tk2_pipeline.run_batch)，在每个工况文件夹内
     生成 picture\<名>_C.BMP 与 data\<名>_C.xlsx；
  2) 直接读取 data 文件夹内已检索好的 *_C.xlsx（不再需要检索词），
     按固定列名映射提取时间/转差/功率/主汽压力/调频前馈，调用已验证的
     analyze_series 计算 17 项指标，导出「<工况>_指标分析结果.xlsx」；
     并按负荷响应方向判定转差符号（负荷增加→负转差），把 data / picture
     文件重命名为「<工况>Pe(<转差>)」（如 50Pe(+4)），覆盖原文件；
  3) 复制 Word 模板，按转差档位 ±4/±6/±8 填入表2，计算 6 组平均值并判定
     合格/不合格填入表3，同步更新工况标题与试验负荷；在附录「附图1」之后按
     表2顺序（+4、-4、+6、-6、+8、-8）插入对应 picture 图片与图名，并在
     「附录」下同步增加附图名称，输出「<工况>_一次调频试验报告.docx」。
  4) 新增「多工况汇总报告」（GUI 默认勾选 / 命令行 --combined）：处理主文件夹下
     全部含 data 的工况子文件夹，按工况顺序复制 4.4.1 节（4.4.1、4.4.2…），
     每个工况之间插入分页并填入各自表2/表3与标题；所有工况的附图统一插在附录
     「附图1」之后，按工况顺序连续编号，输出「<主文件夹名>_一次调频试验报告.docx」。

运行（本机 Python 3.11）：
  直接运行（双击 bat 或不带 --root）：弹出文件夹选择窗口与参数输入界面
  python 一次调频全流程_串联.py --root "主文件夹" [--pn 1000] [--n0 3000] [--droop 4]
  python 一次调频全流程_串联.py --root "主文件夹" --combined --pn 400
  python 一次调频全流程_串联.py --root "主文件夹" --skip-tk2   # 复用已有 data 文件夹
"""
from __future__ import annotations

import argparse
import datetime
import math
import os
import re
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import tk2_analysis as az
import tk2_pipeline as pipe

DEFAULT_TEMPLATE = (Path(__file__).resolve().parents[3] / "data" / "templates"
                    / "一次调频模板.docx")
TEMPLATE_SPEEDS = (4.0, -4.0, 6.0, -6.0, 8.0, -8.0)

# 运行前由用户选择的控制方式（用于图名与 4.4.1/表2/表3 标题）
CONTROL_MODES = ("“DEH+CCS”方式", "DEH方式")
DEFAULT_MODE = CONTROL_MODES[0]


def normalize_mode(mode: str | None) -> str:
    """把命令行/界面的控制方式统一成模板用语。"""
    s = (mode or "").strip()
    if not s:
        return DEFAULT_MODE
    if s in CONTROL_MODES:
        return s
    key = s.replace("“", "").replace("”", "").replace("\"", "").strip()
    if key.upper() == "DEH+CCS":
        return CONTROL_MODES[0]
    if key.upper() == "DEH":
        return CONTROL_MODES[1]
    return s

# 表2 行标签 -> 分析结果列名（严格按模板 16 行顺序）
TABLE2_FIELDS = (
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

# 表3：(模板行标签, 指标来源列, 标准要求, 判定函数, 小数位)
TABLE3_SPECS = (
    ("实际转速不等率|%", "实际转速不等率|%", "3%～6%", lambda v: 3.0 <= v <= 6.0, 2),
    ("响应时间|s", "响应时间|s", "≤2", lambda v: v <= 2.0, 2),
    ("15s响应幅值|%", "15s负荷变化幅度|%", "≥75%", lambda v: v >= 75.0, 2),
    ("30s响应幅值|%", "30s负荷变化幅度|%", "≥90%", lambda v: v >= 90.0, 2),
    ("最大超调量|%", "最大超调量", "≤30%", lambda v: v <= 30.0, 2),
    ("振荡次数", "振荡次数", "≤2", lambda v: v <= 2.0, 0),
    ("调节时间|s", "调节时间|s", "≤45", lambda v: v <= 45.0, 2),
    ("死区|r/min", None, "±2", lambda v: True, 0),
    ("60s电量响应指数", "60s电量贡献指数", "≥0.7", lambda v: v >= 0.7, 3),
)


_LOG_SINK = None  # GUI 运行时指向日志队列，CLI 时为 None


def log(msg: str) -> None:
    if _LOG_SINK is not None:
        _LOG_SINK(msg)
    else:
        print(msg, flush=True)


# =============================================================================
# 一、TK2 data 固定列映射（无需检索词）
# =============================================================================

def _pick(header: list[str], keywords: tuple[str, ...], excludes: tuple[str, ...] = ()) -> int | None:
    """按优先级挑选第一个包含关键词、且不含排除词的列。"""
    for kw in keywords:
        for i, h in enumerate(header):
            low = h.lower()
            if kw.lower() in low and not any(ex.lower() in low for ex in excludes):
                return i
    return None


def map_tk2_columns(header: list[str]) -> dict[str, int | None]:
    """把 TK2 输出的 data 表头映射到五个固定字段。"""
    m = {
        "时间": _pick(header, ("时间(s)", "时间", "时标")),
        "转差": _pick(header, ("转速偏差", "转差", "频差")),
        "功率": _pick(header, ("功率(mw)", "实际功率", "发电机功率", "功率"), ("功率2",)),
        "主汽压": _pick(header, ("主汽压力", "主蒸汽压力", "主汽压", "主汽门前压力", "进汽压")),
        "调频前馈": _pick(header, ("一次调频分量", "一次调频前馈", "调频前馈", "调频分量")),
    }
    return m


def rename_by_verdict(rows: list[dict], case_dir: Path, pct: str | None = None,
                      suffix: str = "_C") -> dict[str, str]:
    """按判定完成的转差，把 data / picture 文件重命名为 <工况>Pe(<转差>).<ext>。

    文件名中的转差符号由 _table_speed 决定（负荷增加→负转差，负荷减少→正转差），
    正号保留（如 50Pe(+4)、50Pe(-4)）。采用两阶段临时名中转，支持正负档位互换
    并直接覆盖同名原文件；返回 {旧data文件名: 新data文件名}。
    """
    if not pct:
        return {}
    data_dir, pic_dir = case_dir / "data", case_dir / "picture"
    jobs: list[tuple[Path, Path, Path | None, Path | None, dict]] = []
    for r in rows:
        sp = _table_speed(r)
        if sp is None:
            continue
        name = str(r.get("文件名", ""))
        src_data = data_dir / name
        if not src_data.is_file():
            continue
        stem = src_data.stem
        base = stem[:-len(suffix)] if suffix and stem.endswith(suffix) else stem
        new_stem = f"{pct}Pe({sp:+g})"
        dst_data = data_dir / f"{new_stem}{src_data.suffix}"
        pic_stems = [stem] + ([base] if base != stem else [])
        src_pic = next((pic_dir / f"{ps}{ext}" for ps in pic_stems
                        for ext in (".BMP", ".bmp", ".png", ".PNG")
                        if (pic_dir / f"{ps}{ext}").is_file()), None)
        dst_pic = pic_dir / f"{new_stem}{src_pic.suffix}" if src_pic else None
        jobs.append((src_data, dst_data, src_pic, dst_pic, r))

    # 第一阶段：全部先改唯一临时名，避免 A→B 与 B→A 互换时互相覆盖
    staged = []
    for i, (sd, dd, sp, dp, r) in enumerate(jobs):
        t_data = sd.with_name(f"__verdict_tmp_{i}_{sd.name}")
        os.replace(sd, t_data)
        t_pic = None
        if sp:
            t_pic = sp.with_name(f"__verdict_tmp_{i}_{sp.name}")
            os.replace(sp, t_pic)
        staged.append((t_data, dd, t_pic, dp, r, dd.name))

    # 第二阶段：落到目标名（同名则覆盖）
    mapping: dict[str, str] = {}
    for t_data, dd, t_pic, dp, r, new_name in staged:
        old_name = r.get("文件名")
        os.replace(t_data, dd)
        r["文件名"] = new_name
        if old_name:
            mapping[str(old_name)] = new_name
        if t_pic and dp:
            os.replace(t_pic, dp)
        log(f"  重命名 ↔ {dd.name}" + (f" / {dp.name}" if dp else "（未找到对应图片）"))
    return mapping


def analyze_data_folder(data_dir: Path, *, pn: float, n0: float, droop_pct: float,
                        win_pss: tuple[float, float], deadband: float = 2.0,
                        rename_pct: str | None = None, suffix: str = "_C") -> list[dict]:
    """直接处理 data 文件夹内所有 *_C.xlsx，返回指标行列表。"""
    all_files = [f for f in sorted(data_dir.glob("*"))
                 if f.is_file() and f.suffix.lower() in (".xls", ".xlsx")
                 and not f.name.startswith(("~$", "分析结果", "指标分析结果"))]
    # 若存在 TK2 新生成的文件，只处理新文件；否则复用已按判定转差命名的文件
    fresh = [f for f in all_files if not re.match(r"^\d+(?:\.\d+)?Pe\(", f.name)]
    files = fresh or all_files
    if not files:
        raise ValueError(f"data 文件夹中没有数据文件：{data_dir}")

    rows: list[dict] = []
    col_maps: list[dict[str, str]] = []
    skipped: list[str] = []
    for f in files:
        try:
            header, data = az.read_xlsx(str(f), log=lambda _s: None)
            if len(data) < 2:
                skipped.append(f"{f.name}：数据为空")
                continue
            m = map_tk2_columns(header)
            if m["时间"] is None or m["转差"] is None or m["功率"] is None:
                skipped.append(f"{f.name}：缺少固定列（时间/转差/功率），表头={header}")
                log(f"  跳过 {f.name}：缺少固定列，表头={header}")
                continue

            def col(idx: int | None) -> list[float] | None:
                if idx is None:
                    return None
                return [r[idx] if idx < len(r) else az.NAN for r in data]

            t, cleaned = az.clean_series(
                col(m["时间"]),
                [c for c in (col(m["转差"]), col(m["功率"]),
                             col(m["主汽压"]), col(m["调频前馈"])) if c is not None],
            )
            pos = iter(cleaned)
            speed = next(pos)
            power = next(pos)
            press = next(pos) if m["主汽压"] is not None else None
            if m["调频前馈"] is None:
                action = [0.0] * len(t)
                action_status = "未检出（已填 0）"
            else:
                action = next(pos)
                action_status = f"已检出（{header[m['调频前馈']]}）"

            speed_header = header[m["转差"]]
            if "频差" in speed_header and "转速" not in speed_header and "转差" not in speed_header:
                speed = [v * 60.0 if az._finite(v) else v for v in speed]
                speed_src = f"频差×60（{speed_header}）"
            else:
                speed_src = f"原值 r/min（{speed_header}）"

            res = az.analyze_series(
                t, speed, power, press, action,
                pn=pn, n0=n0, droop_pct=droop_pct, deadband=deadband, win_pss=win_pss,
            )
            if res is None:
                skipped.append(f"{f.name}：无有效阶跃或数据不足")
                log(f"  跳过 {f.name}：无有效阶跃或数据不足")
                continue

            row: dict = {"文件名": f.name}
            for c in az.METRIC_COLUMNS:
                row[c] = res[c]
            for c in az.EXTRA_COLUMNS[1:]:
                row[c] = res.get(c, "")
            row["转差来源"] = speed_src
            row["调频前馈状态"] = action_status
            row["_阶跃核对"] = res["_阶跃核对"]
            row["_实测转差"] = res["实测转差|r/min"]
            rows.append(row)

            map_info = {"文件名": f.name, "字段": "固定列（无需检索词）", "检索词": "-",
                        "列号": "", "匹配列名": "；".join(
                            f"{k}={header[i]}" for k, i in m.items() if i is not None),
                        "匹配方式": "TK2 data 固定映射"}
            col_maps.append(map_info)
            log(f"  完成 {f.name}：转差 {res['转差']:g} r/min，"
                f"15s {res['15s负荷变化幅度|%']}%，30s {res['30s负荷变化幅度|%']}%，"
                f"结论 {res['结论']}")
        except Exception as exc:  # noqa: BLE001 - 单文件失败不中断批处理
            skipped.append(f"{f.name}：{exc}")
            log(f"  错误 {f.name}：{exc}")

    if not rows:
        raise ValueError(f"data 文件夹中无有效分析结果：{data_dir}（{'; '.join(skipped)}）")

    if rename_pct:
        mapping = rename_by_verdict(rows, data_dir.parent, rename_pct, suffix)
        for info in col_maps:
            old = info.get("文件名")
            if old in mapping:
                info["文件名"] = mapping[old]

    params = {
        "folder": str(data_dir),
        "keys_text": "（TK2 已检索完成，直接按固定列名读取，无需检索词）",
        "pn": pn, "n0": n0, "droop_pct": droop_pct, "deadband": deadband,
        "win_pss": win_pss,
    }
    out_xlsx = data_dir.parent / f"{data_dir.parent.name}_指标分析结果.xlsx"
    az.export_results(str(out_xlsx), rows, col_maps, skipped, params)
    log(f"  指标结果已导出：{out_xlsx}")
    return rows


# =============================================================================
# 二、Word 模板填表（python-docx，保留原格式）
# =============================================================================

def _set_cell(cell, text: str, color: str | None = None) -> None:
    """写入单元格，保留单元格内首段样式；color 为 'FF0000' 时文字设红色。"""
    from docx.shared import Pt, RGBColor
    p = cell.paragraphs[0]
    if p.runs:
        r = p.runs[0]
        r.text = text
        for other in p.runs[1:]:
            other.text = ""
    else:
        r = p.add_run(text)
        # 参照同表已有文字单元格的字体（一般为宋体 12pt）
        r.font.name = "宋体"
        r.font.size = Pt(12)
    if color:
        r.font.color.rgb = RGBColor.from_string(color)
    elif r.font.color is not None and r.font.color.rgb is not None:
        r.font.color.rgb = None  # 清除旧显式颜色，恢复模板默认
    for extra in cell.paragraphs[1:]:
        for other in extra.runs:
            other.text = ""


def _set_document_font(doc) -> int:
    """统一字号小四（12pt）：表1、图1标题与正文附图标题用黑体，其余用宋体。

    参照《一次调频模板.docx》：表1/图1标题、正文附图标题为黑体小四；
    附录目录中附图条目、表2/表3标题及表格内容、正文等均为宋体小四。
    插图内嵌文字不受影响；仅改文字格式，不动图片、版式、分页符与图片尺寸。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.text.run import Run

    def apply_rpr(rPr, font_name: str) -> None:
        rFonts = rPr.find(qn("w:rFonts"))
        if rFonts is None:
            rFonts = OxmlElement("w:rFonts")
            rStyle = rPr.find(qn("w:rStyle"))
            if rStyle is not None:
                rStyle.addnext(rFonts)
            else:
                rPr.insert(0, rFonts)
        # 清除主题字体属性，否则 Word 中主题字体优先于显式字体
        for key in list(rFonts.attrib):
            if key.rsplit("}", 1)[-1].lower().endswith("theme"):
                del rFonts.attrib[key]
        for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
            rFonts.set(qn(f"w:{attr}"), font_name)
        for tag in ("sz", "szCs"):
            el = rPr.find(qn(f"w:{tag}"))
            if el is None:
                el = OxmlElement(f"w:{tag}")
                rPr.append(el)
            el.set(qn("w:val"), "24")  # 24 半点 = 12pt = 小四

    # 定位正文附录区（附录分节符之后），区分正文附图标题与附录目录条目
    body_children = list(doc.element.body)
    ai = next((i for i, el in enumerate(body_children)
               if el.tag == qn("w:p") and "".join(
                   t.text or "" for t in el.iter(qn("w:t"))).strip() == "附录"), None)
    body_appendix_from = None
    if ai is not None:
        si = next((i for i in range(ai + 1, len(body_children))
                   if body_children[i].tag == qn("w:p")
                   and body_children[i].find(qn("w:pPr")) is not None
                   and body_children[i].find(qn("w:pPr")).find(qn("w:sectPr")) is not None), None)
        if si is not None:
            body_appendix_from = si + 1
    appendix_paras = set(body_children[body_appendix_from:]) if body_appendix_from is not None else set()

    def font_of(p) -> str:
        txt = "".join(t.text or "" for t in p.iter(qn("w:t"))).strip()
        if re.match(r"^表\s*1(?:\s|$)", txt) or re.match(r"^图\s*1(?:\s|$)", txt):
            return "黑体"
        if p in appendix_paras and re.match(r"^附图\s*\d+", txt):
            return "黑体"
        return "宋体"

    count = 0
    # 1) 样式默认字体（避免空段或后续新增文字沿用旧字体）
    for st in doc.styles:
        rPr = st.element.find(qn("w:rPr"))
        if rPr is not None:
            apply_rpr(rPr, "宋体")

    # 2) 正文、表格、文本框、页眉页脚中的所有 run
    roots = [doc.element.body]
    for sec in doc.sections:
        for part in (sec.header, sec.footer, sec.first_page_header,
                     sec.first_page_footer, sec.even_page_header,
                     sec.even_page_footer):
            roots.append(part._element)
    for root in roots:
        for p in root.iter(qn("w:p")):
            font_name = font_of(p)
            pPr = p.find(qn("w:pPr"))
            if pPr is not None:
                mark_rpr = pPr.find(qn("w:rPr"))
                if mark_rpr is not None:
                    apply_rpr(mark_rpr, font_name)
            for r_el in p.findall(qn("w:r")):
                run = Run(r_el, doc._body)
                apply_rpr(run._element.get_or_add_rPr(), font_name)
                count += 1
    return count


def _replace_para_text(p, old: str, new: str) -> bool:
    """段落内替换文本，尽量保留 run 格式。"""
    if old not in p.text:
        return False
    full = p.text.replace(old, new)
    p.text = full
    return True


def _load_delta(r: dict) -> float | None:
    """取阶跃后负荷变化量（MW，正=增加，负=减少）；优先 30s，回退稳态、15s。"""
    p0 = r.get("试验前负荷|MW")
    if not isinstance(p0, (int, float)) or not _finite(float(p0)):
        return None
    for key in ("30s负荷|MW", "试验稳定负荷|MW", "15s负荷|MW"):
        p = r.get(key)
        if isinstance(p, (int, float)) and _finite(float(p)):
            return float(p) - float(p0)
    return None


def _table_speed(r: dict) -> float | None:
    """按负荷响应方向重判填表转差符号：负荷增加→负转差，负荷减少→正转差。"""
    dn = r.get("转差")
    if not isinstance(dn, (int, float)) or not _finite(float(dn)):
        return None
    d = _load_delta(r)
    if d is None or abs(d) < 0.1:  # 负荷变化过小，视为无法判定方向
        return None
    return -abs(float(dn)) if d > 0 else abs(float(dn))


def _finite(v: float) -> bool:
    return math.isfinite(v)


def _select_rows(rows: list[dict]) -> dict[float, dict]:
    """按负荷响应方向重判符号后，每个标准转差档位选实测最接近的一行；无该档位填 '-'。"""
    tagged: list[tuple[float, dict]] = []
    for r in rows:
        sp = _table_speed(r)
        if sp in TEMPLATE_SPEEDS:
            tagged.append((sp, r))
    picked: dict[float, dict] = {}
    for speed in TEMPLATE_SPEEDS:
        cands = [r for sp, r in tagged if sp == speed]
        if not cands:
            continue
        def err(r: dict) -> float:
            try:
                return abs(abs(float(r.get("_实测转差", speed))) - abs(speed))
            except (TypeError, ValueError):
                return 999.0
        picked[speed] = min(cands, key=err)
    return picked


LIMIT_SPEED = 9.2  # 限幅测试转差档位（±9.2 r/min，在 ±4/±6/±8 完成后单独处理）
LIMIT_PARA_KEY = "一次调频限幅及最大调频量测试曲线见附图"


def _num(v, default: float | None = None) -> float | None:
    """安全取数值，非有限值返回默认值。"""
    try:
        fv = float(v)
        return fv if math.isfinite(fv) else default
    except (TypeError, ValueError):
        return default


def _select_limit_rows(rows: list[dict]) -> dict[float, dict]:
    """按与 ±4/±6/±8 相同的负荷方向口径，重判实际转差并选出 ±9.2 各一行。"""
    picked: dict[float, dict] = {}
    for r in rows:
        sp = _table_speed(r)
        if sp is None or abs(abs(sp) - LIMIT_SPEED) > 0.3:
            continue
        key = -LIMIT_SPEED if sp < 0 else LIMIT_SPEED
        def err(rr: dict) -> float:
            return abs(abs(_num(rr.get("_实测转差"), LIMIT_SPEED) or LIMIT_SPEED) - LIMIT_SPEED)
        if key not in picked or err(r) < err(picked[key]):
            picked[key] = r
    return picked


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _clone_ppr(src_p, dst_p) -> None:
    from copy import deepcopy
    src_pr = src_p._p.pPr
    if src_pr is None:
        return
    dst_pr = dst_p._p.pPr
    if dst_pr is not None:
        dst_p._p.remove(dst_pr)
    dst_p._p.insert(0, deepcopy(src_pr))


def _clone_rpr(src_p, run) -> None:
    from copy import deepcopy
    src_run = src_p.runs[0] if src_p.runs else None
    if src_run is None or src_run._r.rPr is None:
        return
    dst_pr = run._r.rPr
    if dst_pr is not None:
        run._r.remove(dst_pr)
    run._r.insert(0, deepcopy(src_run._r.rPr))


def _has_drawing(p) -> bool:
    return bool(p._p.findall(f".//{_A}blip"))


def _has_page_break(p) -> bool:
    return bool(p._p.findall(f".//{_W}br[@{_W}type='page']"))


def _strip_page_breaks(p) -> None:
    """移除段落内的分页符（w:br type=page 与 w:pageBreakBefore），保留图片等其余内容。"""
    pPr = p._p.pPr
    if pPr is not None:
        for el in pPr.findall(_W + "pageBreakBefore"):
            pPr.remove(el)
    for br in p._p.findall(f".//{_W}br[@{_W}type='page']"):
        parent = br.getparent()
        if parent is not None:
            parent.remove(br)


def _clean_appendix_after_fig1(doc, img1_p):
    """清理附录「附图1」图片之后的旧图名/旧图片/独立分页符空段，保证重跑幂等且无空白页。"""
    from docx.text.paragraph import Paragraph

    body = doc.element.body
    _strip_page_breaks(img1_p)  # 附图1 图片段内的旧分页符一并清除，重新按需添加
    el = img1_p._element.getnext()
    pending_img = False
    while el is not None:
        nxt = el.getnext()
        if el.tag == _W + "p":
            txt = _body_text(el).strip()
            has_img = bool(el.findall(f".//{_A}blip"))
            is_old_cap = bool(re.match(r"^\s*附图\s*[2-9]\d*\s", txt)
                              and ("转速变换" in txt or "限幅测试转速变化" in txt))
            if pending_img and has_img and not txt:
                body.remove(el)
                el = nxt
                pending_img = False
                continue
            # 空段、仅含分页符的段、旧图名段都清理；图片段仅在紧跟旧图名时清理
            if (not txt and not has_img) or is_old_cap:
                pending_img = is_old_cap
                body.remove(el)
                el = nxt
                continue
        break
    nxt_el = img1_p._element.getnext()
    return Paragraph(nxt_el, doc._body) if nxt_el is not None and nxt_el.tag == _W + "p" else None


def figure_caption(pct: str | None, mode: str, speed: float, num: int) -> str:
    """图名：对应工况 + 纯凝工况 + 用户选择方式 + 判定转差，格式与附图1一致。"""
    pct_txt = f"{pct}%Pe" if pct else "当前工况Pe"
    return f"附图{num}  {pct_txt}纯凝工况{mode}，转速变换{speed:+g} r/min"


def _find_picture(case_dir: Path, row: dict, speed: float) -> Path | None:
    """按判定转差匹配 picture 文件（重命名后为 <工况>Pe(+4).BMP 等）。"""
    pic_dir = case_dir / "picture"
    if not pic_dir.is_dir():
        return None
    stem = Path(str(row.get("文件名", ""))).stem
    bases = [stem]
    if stem.endswith("_C"):
        bases.append(stem[:-2])
    for base in bases:
        for ext in (".BMP", ".bmp", ".png", ".PNG", ".jpg", ".jpeg"):
            cand = pic_dir / f"{base}{ext}"
            if cand.is_file():
                return cand
    tag = re.escape(f"({speed:+g})")
    for f in sorted(pic_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in (".bmp", ".png", ".jpg", ".jpeg") \
                and re.search(tag + r"(?=[._])", f.name):
            return f
    return None


def _insert_figures(doc, picked: dict[float, dict], case_dir: Path,
                    pct: str | None, mode: str) -> int:
    """在附录「附图1」后按表2顺序插图，并在附录下同步增加附图名称。"""
    from docx.enum.text import WD_BREAK
    from docx.shared import Cm

    FIG_W, FIG_H = Cm(24.50), Cm(13.81)  # 用户指定：宽 24.50 cm、高 13.81 cm

    def locate() -> tuple[int, int, int, int] | None:
        ps = doc.paragraphs
        ai = next((i for i, p in enumerate(ps) if p.text.strip() == "附录"), None)
        if ai is None:
            return None
        si = next((i for i in range(ai + 1, len(ps))
                   if ps[i]._p.pPr is not None and ps[i]._p.pPr.find(_W + "sectPr") is not None), None)
        if si is None:
            return None
        c1 = next((i for i in range(si + 1, len(ps))
                   if re.match(r"^\s*附图\s*1\s", ps[i].text)), None)
        if c1 is None:
            return None
        im1 = next((i for i in range(c1 + 1, len(ps)) if _has_drawing(ps[i])), None)
        if im1 is None:
            return None
        return ai, si, c1, im1

    loc = locate()
    if loc is None:
        log("  警告：模板中未找到「附录」或「附图1」，跳过插图")
        return 0
    ai, si, c1, im1 = loc
    ps = doc.paragraphs

    # 清理旧的自动插入内容，保证可重复运行
    for p in list(ps[ai + 1:si]):
        if re.match(r"^\s*附图\s*[2-9]\d*\s", p.text):
            p._element.getparent().remove(p._element)
    cap1, img1_p = ps[c1], ps[im1]
    fig_anchor = _clean_appendix_after_fig1(doc, img1_p)

    # 附录目录插入位置：附图1 目录行之后（清理目录旧条目后重新定位）
    ps = doc.paragraphs
    ai2 = next(i for i, p in enumerate(ps) if p.text.strip() == "附录")
    si2 = next(i for i in range(ai2 + 1, len(ps))
               if ps[i]._p.pPr is not None and ps[i]._p.pPr.find(_W + "sectPr") is not None)
    list1 = next((i for i in range(ai2 + 1, si2)
                  if re.match(r"^\s*附图\s*1\s", ps[i].text)), None)
    list_anchor = ps[list1 + 1] if list1 is not None and list1 + 1 < si2 else ps[si2]
    list_style = ps[list1] if list1 is not None else ps[ai2]

    # 先收集全部待插图，最后一张之后不加分页符，避免末尾空白页
    items: list[tuple[str, Path]] = []
    num = 2
    for s in TEMPLATE_SPEEDS:
        row = picked.get(s)
        if row is None:
            continue
        pic = _find_picture(case_dir, row, s)
        if pic is None:
            log(f"  警告：未找到 {s:+g} 对应的 picture 图片，跳过附图{num}")
            continue
        items.append((figure_caption(pct, mode, s, num), pic))
        num += 1

    if items:
        # 分页符放在图片所在段落末尾，使其后附图另起一页
        img1_p.add_run().add_break(WD_BREAK.PAGE)

    for idx, (cap_text, pic) in enumerate(items):
        # 附录目录同步增加附图名称
        lp = list_anchor.insert_paragraph_before()
        _clone_ppr(list_style, lp)
        lr = lp.add_run(cap_text)
        _clone_rpr(list_style, lr)
        # 正文：图名（格式与附图1一致：居中、黑体小四）
        cp = fig_anchor.insert_paragraph_before() if fig_anchor is not None else doc.add_paragraph()
        _clone_ppr(cap1, cp)
        cr = cp.add_run(cap_text)
        _clone_rpr(cap1, cr)
        # 正文：图片（固定 24.50 cm 宽 × 13.81 cm 高）
        ip = fig_anchor.insert_paragraph_before() if fig_anchor is not None else doc.add_paragraph()
        _clone_ppr(img1_p, ip)
        ir = ip.add_run()
        ir.add_picture(str(pic), width=FIG_W, height=FIG_H)
        # 仅当后面还有下一张图时，在图片所在段落末尾加分页符，保证一图一页且不产生空白页
        if idx < len(items) - 1:
            ip.add_run().add_break(WD_BREAK.PAGE)
        log(f"  附图{idx + 2}：{cap_text} <- {pic.name}")
    return len(items)


def _fmt_val(v, digits: int | None = None) -> str:
    """表2/表3 填写的数值一律保留两位小数；缺少数据填 '-'。digits 参数仅保留兼容。"""
    if v is None:
        return "-"
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return "-"
        try:
            return f"{float(s):.2f}"
        except ValueError:
            return s
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return "-"
    if not math.isfinite(fv):
        return "-"
    return f"{fv:.2f}"


def _fill_case_tables(t2, t3, picked: dict[float, dict], rows: list[dict],
                      pct: str | None, case_name: str = "") -> tuple[str, str]:
    """填表2（16 行 × 6 档位）与表3（6 组均值 + 合格判定），返回 (pct_num, load_str)。"""
    # 校验表2表头转差档位
    head_speeds = [t2.cell(1, c).text.strip() for c in range(1, 7)]
    expected = ["4", "-4", "6", "-6", "8", "-8"]
    if head_speeds != expected:
        log(f"  警告：表2 转差行实际为 {head_speeds}，按原列顺序填入")

    pct_num = re.sub(r"[^\d]", "", pct or case_name or "")
    if pct_num:
        for c in range(1, 7):
            txt = t2.cell(0, c).text
            new = re.sub(r"\d+(?:\.\d+)?%Pe", f"{pct_num}%Pe", txt)
            if new != txt:
                _set_cell(t2.cell(0, c), new)

    for r_idx, field in enumerate(TABLE2_FIELDS, start=2):
        for c_idx, speed in enumerate(TEMPLATE_SPEEDS, start=1):
            row = picked.get(speed)
            val = row.get(field) if row else None
            _set_cell(t2.cell(r_idx, c_idx), _fmt_val(val))

    for r_idx, (_label, field, _std_text, judge, digits) in enumerate(TABLE3_SPECS, start=1):
        if field is None:  # 死区固定 ±2
            _set_cell(t3.cell(r_idx, 1), "±2")
            _set_cell(t3.cell(r_idx, 3), "合格")
            continue
        vals = []
        for speed in TEMPLATE_SPEEDS:
            row = picked.get(speed)
            if not row:
                continue
            v = row.get(field)
            if isinstance(v, (int, float)) and math.isfinite(v):
                vals.append(float(v))
        if not vals:
            _set_cell(t3.cell(r_idx, 1), "-")
            _set_cell(t3.cell(r_idx, 3), "-")
            continue
        avg = sum(vals) / len(vals)
        _set_cell(t3.cell(r_idx, 1), _fmt_val(avg, digits))
        verdict = "合格" if judge(avg) else "不合格"
        _set_cell(t3.cell(r_idx, 3), verdict,
                  color="FF0000" if verdict == "不合格" else None)

    loads = [r.get("试验前负荷|MW") for r in picked.values()
             if isinstance(r.get("试验前负荷|MW"), (int, float))]
    if not loads and isinstance(rows, (list, tuple)):
        loads = [r.get("试验前负荷|MW") for r in rows
                 if isinstance(r, dict) and isinstance(r.get("试验前负荷|MW"), (int, float))]
    load_str = f"{sum(loads) / len(loads):.0f}" if loads else ""
    return pct_num, load_str


def _sync_case_paragraphs(paragraphs, *, pct_num: str, load_str: str,
                          mode: str, section_no: int | None = None,
                          fig_refs: list[int] | None = None,
                          table_nums: tuple[int, int] | None = None) -> None:
    """同步 4.4.x 节内标题、试验负荷、表号、图号、工况百分比、控制方式与负荷。

    table_nums 为 (表2对应序号, 表3对应序号)；多工况汇总时按工况递增（2/3、4/5、6/7…），
    正文「分析一次调频性能见表2、表3」与表标题一起同步。
    """
    ref_idx = [0]
    for p in paragraphs:
        txt = p.text
        if not txt.strip():
            continue
        new = txt
        if section_no is not None and section_no > 1:
            new = re.sub(r"^(\s*)4\.4\.1\b", rf"\g<1>4.4.{section_no}", new)
        is_caption = ("表2" in txt or "表3" in txt or "附图2" in txt
                      or bool(re.match(r"^\s*4\.4\.\d+", txt)))
        if pct_num and is_caption:
            new = re.sub(r"\d+(?:\.\d+)?%Pe", f"{pct_num}%Pe", new)
            new = re.sub(r"\d+(?:\.\d+)?%P0", f"{pct_num}%P0", new)
        if is_caption and mode:
            new = re.sub(r"“?DEH\+CCS”?方式|“?DEH”?方式", mode, new)
        if load_str:
            new = re.sub(r"(试验负荷[：:]\s*)[\d.]+\s*(MW)", rf"\g<1>{load_str} \g<2>", new)
        if fig_refs:
            def _sub_ref(m):
                k = ref_idx[0]
                ref_idx[0] += 1
                return (m.group(0) if k >= len(fig_refs) or fig_refs[k] is None
                        else f"一次调频响应曲线见附图{fig_refs[k]}")
            new = re.sub(r"一次调频响应曲线见附图\s*\d+", _sub_ref, new)
        if table_nums and tuple(table_nums) != (2, 3):
            def _sub_table(m):
                return f"{m.group(1)}{table_nums[int(m.group(2)) - 2]}"
            new = re.sub(r"(表\s*)([23])(?!\d)", _sub_table, new)
        if new != txt:
            _replace_para_text(p, txt, new)


def fill_template(rows: list[dict], template: Path, out_docx: Path,
                  case_name: str, pct: str | None = None,
                  case_dir: Path | None = None, mode: str = DEFAULT_MODE,
                  deadzone_pic: Path | None = None,
                  deadzone_pct: str | None = None) -> None:
    """按 ±4/±6/±8 填表2、平均值与合格判定填表3，同步标题并插入附图。"""
    if not template.is_file():
        raise FileNotFoundError(f"模板文件不存在：{template}")
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("本机 Python 需要安装 python-docx 才能填 Word 模板") from exc

    out_docx.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(template, out_docx)
    except PermissionError:
        out_docx = out_docx.with_name(
            f"{out_docx.stem}_{datetime.datetime.now():%Y%m%d_%H%M%S}{out_docx.suffix}")
        log(f"  目标文件被占用，自动另存为：{out_docx}")
        shutil.copyfile(template, out_docx)
    doc = Document(str(out_docx))
    if len(doc.tables) < 3:
        raise ValueError("模板表格数不足 3 张（需含仪器表、表2、表3）")

    t2, t3 = doc.tables[1], doc.tables[2]
    picked = _select_rows(rows)
    pct_num, load_str = _fill_case_tables(t2, t3, picked, rows, pct, case_name)
    _sync_case_paragraphs(doc.paragraphs, pct_num=pct_num, load_str=load_str, mode=mode)

    fig_count = 0
    if case_dir is not None:
        fig_count = _insert_figures(doc, picked, case_dir, pct_num or None, mode)
        # ±9.2 限幅测试放在 ±4/±6/±8 之后：只改 4.5 文字并续编末尾附图
        fig_count += _apply_limit_test(
            doc, [{"rows": rows, "case_dir": case_dir, "pct": pct_num or None}],
            mode=mode)
    if deadzone_pic is not None and deadzone_pic.is_file():
        _replace_fig1(doc, deadzone_pic, str(deadzone_pct or pct_num or "当前"))

    _set_document_font(doc)
    doc.save(str(out_docx))
    log(f"  模板已填入：{out_docx}（插图 {fig_count} 张，控制方式：{mode}）")
    log(f"  档位命中：{', '.join(f'{s:g}' for s in sorted(picked, reverse=True)) or '无'}；"
        f"工况 {pct_num or '未指定'}%Pe，试验负荷 {load_str or '未得'} MW")
    for s in TEMPLATE_SPEEDS:
        r = picked.get(s)
        if r:
            d = _load_delta(r)
            d_txt = f"{d:+.3f} MW" if d is not None else "未知"
            log(f"    转差 {s:g} ← {r.get('文件名', '')}（实测 {r.get('_实测转差', '')}，"
                f"30s负荷变化 {d_txt}，负荷{'增加' if d is not None and d > 0 else '减少'}→"
                f"{'负' if s < 0 else '正'}转差）")
        else:
            log(f"    转差 {s:g} ← 未命中（表2该列填 '-'）")
    if not pct_num:
        log("  提示：未能从工况名推断工况百分比，标题保持模板原样；如需同步请用 --pct 指定")
    missing = [f"{s:g}" for s in TEMPLATE_SPEEDS if s not in picked]
    if missing:
        log(f"  提示：缺少转差档位 {', '.join(missing)} r/min，表2对应列填 '-'、表3按已有档位均值统计")


# =============================================================================
# 二·补充、多工况汇总报告（复制 4.4.1 节 + 附录统一插图）
# =============================================================================

def _body_text(el) -> str:
    return "".join(t.text or "" for t in el.iter(_W + "t"))


def _is_page_break_para(el) -> bool:
    return (el.tag == _W + "p"
            and not _body_text(el).strip()
            and bool(el.findall(f".//{_W}br[@{_W}type='page']")))


def _make_page_break_para():
    from docx.oxml import OxmlElement
    p = OxmlElement("w:p")
    r = OxmlElement("w:r")
    br = OxmlElement("w:br")
    br.set(_W + "type", "page")
    r.append(br)
    p.append(r)
    return p


def discover_case_folders(root: Path) -> list[Path]:
    """扫描主文件夹下的工况子文件夹（含 data 目录），按自然数字顺序排序。"""
    root = Path(root)
    skip = {"picture", "data", "__pycache__"}
    folders = []
    for d in root.iterdir():
        if not d.is_dir() or d.name in skip or d.name.startswith("~$"):
            continue
        if (d / "data").is_dir():
            folders.append(d)
    if not folders:  # 兼容更深一层或 data 直接在主文件夹的情况
        for d in root.rglob("data"):
            if d.is_dir() and d.parent != root:
                p = d.parent
                if not any(part.lower() in skip for part in p.relative_to(root).parts):
                    folders.append(p)
        if (root / "data").is_dir() and not folders:
            folders.append(root)
    return sorted(set(folders), key=pipe.natural_key)


def _locate_appendix(doc):
    """定位附录目录「附图1」、正文「附图1」标题与图片。"""
    ps = doc.paragraphs
    ai = next((i for i, p in enumerate(ps) if p.text.strip() == "附录"), None)
    if ai is None:
        return None
    si = next((i for i in range(ai + 1, len(ps))
               if ps[i]._p.pPr is not None and ps[i]._p.pPr.find(_W + "sectPr") is not None), None)
    if si is None:
        return None
    c1 = next((i for i in range(si + 1, len(ps))
               if re.match(r"^\s*附图\s*1\s", ps[i].text)), None)
    if c1 is None:
        return None
    im1 = next((i for i in range(c1 + 1, len(ps)) if _has_drawing(ps[i])), None)
    if im1 is None:
        return None
    return ai, si, c1, im1


def _replace_fig1(doc, pic: Path, pct: str) -> None:
    """用死区验证图片替换模板附图1，并同步目录与正文图名中的工况百分比。"""
    from docx.enum.text import WD_BREAK
    from docx.shared import Cm

    loc = _locate_appendix(doc)
    if loc is None:
        log("  警告：模板中未找到「附录」或「附图1」，跳过死区附图替换")
        return
    ai, si, c1, im1 = loc
    ps = doc.paragraphs
    cap_text = f"附图1  {pct}%Pe纯凝工况一次调频死区验证"

    # 正文图名 + 附录目录图名同步
    _replace_para_text(ps[c1], ps[c1].text, cap_text)
    list1 = next((i for i in range(ai + 1, si)
                  if re.match(r"^\s*附图\s*1\s", ps[i].text)), None)
    if list1 is not None:
        _replace_para_text(ps[list1], ps[list1].text, cap_text)

    # 替换图片段中的图片，保留原有分页符位置（图片在分页符之前）
    img1_p = ps[im1]
    has_br = _has_page_break(img1_p)
    for r in list(img1_p._p.findall(_W + "r")):
        if (r.findall(".//" + _A + "blip") or r.findall(".//" + _W + "pict")
                or r.findall(".//" + _W + "br")):
            img1_p._p.remove(r)
    img1_p.add_run().add_picture(str(pic), width=Cm(24.50), height=Cm(13.81))
    if has_br:
        img1_p.add_run().add_break(WD_BREAK.PAGE)
    log(f"  附图1 已替换：{cap_text} <- {pic.name}")


def _plan_figures(case_infos: list[dict]) -> list[dict[float, tuple[int, Path]]]:
    """预分配每个工况每个档位的附图编号与图片路径，保证正文引用与图名一致。"""
    num = 2
    plans = []
    for info in case_infos:
        case_dir = Path(info["case_dir"])
        plan: dict[float, tuple[int, Path]] = {}
        for s in TEMPLATE_SPEEDS:
            row = info["picked"].get(s)
            if row is None:
                continue
            pic = _find_picture(case_dir, row, s)
            if pic is None:
                log(f"  警告：{case_dir.name} 未找到 {s:+g} 对应的 picture 图片，跳过该档位")
                continue
            plan[s] = (num, pic)
            num += 1
        plans.append(plan)
    return plans


def _insert_figures_combined(doc, case_infos: list[dict],
                             fig_plans: list[dict[float, tuple[int, Path]]],
                             mode: str) -> int:
    """所有工况的附图统一插在附录「附图1」后，按工况顺序连续编号。"""
    from docx.enum.text import WD_BREAK
    from docx.shared import Cm

    FIG_W, FIG_H = Cm(24.50), Cm(13.81)
    loc = _locate_appendix(doc)
    if loc is None:
        log("  警告：模板中未找到「附录」或「附图1」，跳过插图")
        return 0
    ai, si, c1, im1 = loc
    ps = doc.paragraphs

    # 清理模板附录目录中原有的「附图2…」旧条目，保证幂等与目录干净
    for p in list(ps[ai + 1:si]):
        if re.match(r"^\s*附图\s*[2-9]\d*\s", p.text):
            p._element.getparent().remove(p._element)

    loc = _locate_appendix(doc)
    if loc is None:
        return 0
    ai, si, c1, im1 = loc
    ps = doc.paragraphs
    cap1, img1_p = ps[c1], ps[im1]
    fig_anchor = _clean_appendix_after_fig1(doc, img1_p)

    ps = doc.paragraphs
    list1 = next((i for i in range(ai + 1, si)
                  if re.match(r"^\s*附图\s*1\s", ps[i].text)), None)
    list_anchor = ps[list1 + 1] if list1 is not None and list1 + 1 < si else ps[si]
    list_style = ps[list1] if list1 is not None else ps[ai]

    # 先收集全部待插图，最后一张之后不加分页符，避免末尾空白页
    items: list[tuple[int, str, Path]] = []
    for info, plan in zip(case_infos, fig_plans):
        pct = info.get("pct")
        for s in TEMPLATE_SPEEDS:
            if s not in plan:
                continue
            num, pic = plan[s]
            items.append((num, figure_caption(pct, mode, s, num), pic))

    if items:
        # 分页符放在图片所在段落末尾，使其后附图另起一页
        img1_p.add_run().add_break(WD_BREAK.PAGE)

    for idx, (num, cap_text, pic) in enumerate(items):
        lp = list_anchor.insert_paragraph_before()
        _clone_ppr(list_style, lp)
        lr = lp.add_run(cap_text)
        _clone_rpr(list_style, lr)
        cp = fig_anchor.insert_paragraph_before() if fig_anchor is not None else doc.add_paragraph()
        _clone_ppr(cap1, cp)
        cr = cp.add_run(cap_text)
        _clone_rpr(cap1, cr)
        ip = fig_anchor.insert_paragraph_before() if fig_anchor is not None else doc.add_paragraph()
        _clone_ppr(img1_p, ip)
        ir = ip.add_run()
        ir.add_picture(str(pic), width=FIG_W, height=FIG_H)
        # 仅当后面还有下一张图时，在图片所在段落末尾加分页符，保证一图一页且不产生空白页
        if idx < len(items) - 1:
            ip.add_run().add_break(WD_BREAK.PAGE)
        log(f"  附图{num}：{cap_text} <- {pic.name}")
    return len(items)


def limit_figure_caption(pct: str | None, mode: str, sign: float, num: int) -> str:
    """限幅测试图名：对应工况 + 纯凝工况 + 控制方式 + 限幅测试转速变化。"""
    pct_txt = f"{pct}%Pe" if pct else "当前工况Pe"
    return (f"附图{num}  {pct_txt}纯凝工况{mode}，"
            f"限幅测试转速变化{sign:+g} r/min")


def _limit_sentence(r: dict, sign: float, mode: str, *, first: bool) -> str:
    """生成 4.5 节限幅测试单句：先实际 -9.2，后实际 +9.2。"""
    theory = -math.copysign(abs(_num(r.get("理论调频量|MW"), 0.0) or 0.0), sign)
    over = _num(r.get("最大超调量"), 0.0) or 0.0
    actual = theory * (1.0 + over / 100.0)
    load = _num(r.get("试验前负荷|MW"))
    press = _num(r.get("试验前主汽压力|MPa"))
    speed = "2990.8" if sign < 0 else "3009.2"
    prefix = (f"试验前机组运行在{normalize_mode(mode)}，" if first
              else "恢复强制，待机组参数稳定后，")
    load_part = f"机组负荷为 {_fmt_val(load)} MW左右，" if first else ""
    return (f"{prefix}{load_part}"
            f"主蒸汽压力为 {_fmt_val(press)} MPa左右，"
            f"强制机组转速由3000 r/min至{speed} r/min，"
            f"理论调频量为 {theory:.2f} MW，"
            f"实际功率最大变化量为 {actual:.2f} MW。")


def _find_picture_exact(case_dir: Path | None, row: dict) -> Path | None:
    """按行文件名精确匹配 picture 图片（限幅图不做标签回退，防止 ±9.2 符号错配）。"""
    if case_dir is None:
        return None
    pic_dir = case_dir / "picture"
    if not pic_dir.is_dir():
        return None
    stem = Path(str(row.get("文件名", ""))).stem
    bases = [stem, stem[:-2]] if stem.endswith("_C") else [stem]
    for base in bases:
        for ext in (".BMP", ".bmp", ".png", ".PNG", ".jpg", ".jpeg"):
            cand = pic_dir / f"{base}{ext}"
            if cand.is_file():
                return cand
    return None


def _append_limit_figures(doc, items: list[tuple[str, Path]]) -> int:
    """把限幅测试图追加到附录最后：分页符附着图片段末尾，末图不加，无空白页。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Cm

    FIG_W, FIG_H = Cm(24.50), Cm(13.81)
    if not items:
        return 0
    loc = _locate_appendix(doc)
    if loc is None:
        log("  警告：模板中未找到「附录」或「附图1」，跳过限幅附图")
        return 0
    ai, si, c1, im1 = loc
    ps = doc.paragraphs
    cap1, img1_p = ps[c1], ps[im1]

    # 附录目录同步：插在最后一条附图目录行之后
    list_items = [i for i in range(ai + 1, si)
                  if re.match(r"^\s*附图\s*\d+\s", ps[i].text)]
    if list_items:
        li = list_items[-1]
        list_anchor = ps[li + 1] if li + 1 < si else ps[si]
        list_style = ps[li]
    else:
        list_anchor, list_style = ps[si], ps[ai]

    # 正文附录区最后一张图片段作为分页锚点
    img_paras = [p for p in ps[si + 1:] if _has_drawing(p)]
    prev_img_p = img_paras[-1] if img_paras else img1_p
    _strip_page_breaks(prev_img_p)
    prev_img_p.add_run().add_break(WD_BREAK.PAGE)

    for idx, (cap_text, pic) in enumerate(items):
        lp = list_anchor.insert_paragraph_before()
        _clone_ppr(list_style, lp)
        lr = lp.add_run(cap_text)
        _clone_rpr(list_style, lr)

        cp = doc.add_paragraph()
        _clone_ppr(cap1, cp)
        cr = cp.add_run(cap_text)
        _clone_rpr(cap1, cr)
        cp.alignment = WD_ALIGN_PARAGRAPH.CENTER

        ip = doc.add_paragraph()
        _clone_ppr(img1_p, ip)
        ir = ip.add_run()
        ir.add_picture(str(pic), width=FIG_W, height=FIG_H)
        if idx < len(items) - 1:
            ip.add_run().add_break(WD_BREAK.PAGE)
        log(f"  限幅附图：{cap_text} <- {pic.name}")
    return len(items)


def _apply_limit_test(doc, sources: list[dict], *, mode: str) -> int:
    """在 ±4/±6/±8 完成后处理 ±9.2：只改 4.5 节文字与末尾插图，不动表2/表3。

    sources: [{"rows": list[dict], "case_dir": Path | None, "pct": str | None}, ...]
    判定口径与 ±4/±6/±8 一致（负荷升→负转差），每个工况先填实际 -9.2、再填实际 +9.2；
    若某工况只有一条，则只填该条对应的一句与一张附图。
    """
    from docx.oxml import OxmlElement
    from docx.text.paragraph import Paragraph

    max_fig = 1
    for p in doc.paragraphs:
        for mt in re.finditer(r"^\s*附图\s*(\d+)\s", p.text):
            max_fig = max(max_fig, int(mt.group(1)))

    plans: list[tuple[str, list[int], list[tuple[str, Path]], str | None]] = []
    next_num = max_fig + 1
    for src in sources:
        picked = _select_limit_rows(src.get("rows") or [])
        signs = [s for s in (-LIMIT_SPEED, LIMIT_SPEED) if s in picked]
        if not signs:
            continue
        pct, case_dir = src.get("pct"), src.get("case_dir")
        figs: list[int] = []
        items: list[tuple[str, Path]] = []
        parts: list[str] = []
        for sign in signs:
            row = picked[sign]
            pic = _find_picture_exact(case_dir, row)
            if pic is None:
                log(f"  警告：未找到 ±9.2 对应的 picture 图片（{row.get('文件名', '')}），跳过该条")
                continue
            num = next_num
            next_num += 1
            figs.append(num)
            items.append((limit_figure_caption(pct, mode, sign, num), pic))
            parts.append(_limit_sentence(row, sign, mode, first=(len(parts) == 0)))
        if not parts:
            continue
        parts.append("一次调频限幅及最大调频量测试曲线见"
                     + "、".join(f"附图{n}" for n in figs) + "。")
        plans.append(("".join(parts), figs, items, pct))

    if not plans:
        log("  限幅测试：未检出 ±9.2 数据，4.5 节与附图保持模板原样")
        return 0

    target = next((p for p in doc.paragraphs
                   if p.text.strip().startswith("试验前机组运行在")
                   and (LIMIT_PARA_KEY in p.text or "11.099" in p.text)), None)
    sub_tpl = next((p for p in doc.paragraphs
                    if re.match(r"^\s*4\.5\.\d+\b", p.text)), None)
    if target is None or sub_tpl is None:
        log("  警告：模板中未找到 4.5 节限幅测试段落或小标题，跳过文字替换")
        return 0

    def heading_of(idx: int, pct: str | None) -> str:
        pct_txt = str(pct).strip() if pct else "当前"
        pct_txt = re.sub(r"%.*$", "", pct_txt)
        return f"4.5.{idx + 1} {pct_txt}%Pe纯凝工况"

    _replace_para_text(sub_tpl, sub_tpl.text, heading_of(0, plans[0][3]))
    _replace_para_text(target, target.text, plans[0][0])
    last_el = target._p
    for idx, (text, _figs, _items, pct) in enumerate(plans[1:], start=1):
        he = OxmlElement("w:p")
        last_el.addnext(he)
        hp = Paragraph(he, target._parent)
        _clone_ppr(sub_tpl, hp)
        hr = hp.add_run(heading_of(idx, pct))
        _clone_rpr(sub_tpl, hr)

        ne = OxmlElement("w:p")
        he.addnext(ne)
        np = Paragraph(ne, target._parent)
        _clone_ppr(target, np)
        nr = np.add_run(text)
        _clone_rpr(target, nr)
        last_el = ne

    all_items = [it for _t, _f, items, _p in plans for it in items]
    count = _append_limit_figures(doc, all_items)
    all_nums = [n for _t, figs, _i, _p in plans for n in figs]
    log(f"  限幅测试：{len(plans)} 组工况（4.5.1~4.5.{len(plans)}），"
        f"附图{', 附图'.join(str(n) for n in all_nums)}")
    return count


def build_combined_report(case_infos: list[dict], template: Path,
                          out_docx: Path, mode: str = DEFAULT_MODE,
                          deadzone_pic: Path | None = None,
                          deadzone_pct: str | None = None) -> Path:
    """把多个工况合并到一份 Word 报告：复制 4.4.1 节并逐份填表，附录统一插图。"""
    from copy import deepcopy
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    if not template.is_file():
        raise FileNotFoundError(f"模板文件不存在：{template}")
    if not case_infos:
        raise ValueError("没有可合并的工况数据")

    out_docx.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(template, out_docx)
    except PermissionError:
        out_docx = out_docx.with_name(
            f"{out_docx.stem}_{datetime.datetime.now():%Y%m%d_%H%M%S}{out_docx.suffix}")
        log(f"  目标文件被占用，自动另存为：{out_docx}")
        shutil.copyfile(template, out_docx)

    doc = Document(str(out_docx))
    body = doc.element.body
    s = next((i for i, el in enumerate(body)
              if el.tag == _W + "p" and re.match(r"^\s*4\.4\.1\b", _body_text(el))), None)
    if s is None:
        raise ValueError("模板中未找到 4.4.1 节标题")
    e = next((i for i in range(s + 1, len(body))
              if body[i].tag == _W + "p" and re.match(r"^\s*4\.5(?:\D|$)", _body_text(body[i]))), None)
    if e is None:
        raise ValueError("模板中未找到 4.5 节标题（4.4.1 节结束位置）")

    proto = [deepcopy(el) for el in body[s:e]]
    tail_break = proto.pop() if proto and _is_page_break_para(proto[-1]) else None
    anchor = body[e]
    for el in list(body[s:e]):
        body.remove(el)

    fig_plans = _plan_figures(case_infos)
    log(f"=== 生成多工况汇总报告：{len(case_infos)} 个工况 ===")
    for idx, info in enumerate(case_infos):
        block = [deepcopy(el) for el in proto]
        if idx > 0:
            anchor.addprevious(_make_page_break_para())
        for el in block:
            anchor.addprevious(el)

        tbls = [el for el in block if el.tag == _W + "tbl"]
        if len(tbls) < 2:
            raise ValueError(f"4.4.1 节表格数不足 2 张（实际 {len(tbls)}）")
        t2 = Table(tbls[0], doc._body)
        t3 = Table(tbls[1], doc._body)
        paras = [Paragraph(el, doc._body) for el in block if el.tag == _W + "p"]
        pct_num, load_str = _fill_case_tables(
            t2, t3, info["picked"], info["rows"], info.get("pct"), info["case"])
        plan = fig_plans[idx]
        fig_refs = [plan[s][0] if s in plan else None for s in TEMPLATE_SPEEDS[:3]]
        table_nums = (2 + idx * 2, 3 + idx * 2)
        _sync_case_paragraphs(paras, pct_num=pct_num, load_str=load_str,
                              mode=mode, section_no=idx + 1, fig_refs=fig_refs,
                              table_nums=table_nums)
        log(f"  4.4.{idx + 1} ← {info['case']}（{pct_num or '?'}%Pe，"
            f"表{table_nums[0]}/表{table_nums[1]}，"
            f"试验负荷 {load_str or '未得'} MW，命中 {len(info['picked'])}/6 档）")

    if tail_break is not None:
        anchor.addprevious(deepcopy(tail_break))

    fig_count = _insert_figures_combined(doc, case_infos, fig_plans, mode)
    # ±9.2 限幅测试放在所有工况 ±4/±6/±8 之后：只改 4.5 文字并续编末尾附图
    fig_count += _apply_limit_test(
        doc,
        [{"rows": info.get("rows"), "case_dir": info.get("case_dir"),
          "pct": info.get("pct")} for info in case_infos],
        mode=mode)
    if deadzone_pic is not None and deadzone_pic.is_file():
        _replace_fig1(doc, deadzone_pic, str(deadzone_pct or "当前"))
    _set_document_font(doc)
    doc.save(str(out_docx))
    log(f"  汇总报告已生成：{out_docx}（4.4.1~4.4.{len(case_infos)}，插图 {fig_count} 张）")
    return out_docx


# =============================================================================
# 三、全流程串联
# =============================================================================

def run_case(case_dir: Path, *, pn: float, n0: float, droop_pct: float,
             win_pss: tuple[float, float], template: Path, deadband: float = 2.0,
             out_dir: Path | None = None, pct_override: str | None = None,
             suffix: str = "_C", mode: str = DEFAULT_MODE,
             fill_doc: bool = True,
             deadzone_pic: Path | None = None,
             deadzone_pct: str | None = None) -> dict:
    """处理一个工况文件夹：data -> 指标 -> 按判定转差重命名 -> 模板。"""
    data_dir = case_dir / "data"
    log(f"【工况】{case_dir.name}  数据目录：{data_dir}")
    # 工况百分比：命令行优先，其次从文件夹名推断（如 75、100、35）
    pct = re.search(r"(\d+(?:\.\d+)?)", pct_override) if pct_override else None
    if pct is None:
        pct = re.search(r"(\d+(?:\.\d+)?)", case_dir.name)
    pct_str = pct.group(1) if pct else None
    rows = analyze_data_folder(data_dir, pn=pn, n0=n0, droop_pct=droop_pct,
                               win_pss=win_pss, deadband=deadband,
                               rename_pct=pct_str, suffix=suffix)
    target = None
    if fill_doc:
        target = (out_dir or case_dir) / f"{case_dir.name}_一次调频试验报告.docx"
        # 避免覆盖已打开的原模板副本
        if target.resolve() == template.resolve():
            target = target.with_name(target.stem + "_已填入.docx")
        fill_template(rows, template, target, case_dir.name,
                      pct=pct_str, case_dir=case_dir, mode=normalize_mode(mode),
                      deadzone_pic=deadzone_pic, deadzone_pct=deadzone_pct)
    return {"case": case_dir.name, "rows": rows, "rows_count": len(rows),
            "xlsx": case_dir / f"{case_dir.name}_指标分析结果.xlsx",
            "docx": target, "picked": _select_rows(rows),
            "pct": pct_str, "case_dir": case_dir}


def _deadzone_pct_from_image_name(pic: Path) -> str | None:
    """从用户自选死区图片文件名中推断工况百分比（仅允许 30/35/40/50/60/75/90/100）。"""
    allowed = {str(p) for p in pipe.DEADZONE_PCTS}
    for s in re.findall(r"(?<!\d)(\d{1,3})(?!\d)", pic.stem):
        if s in allowed:
            return s
    return None


def run_pipeline(*, root: str | Path, pn: float, n0: float, droop_pct: float,
                 deadband: float = 2.0, win_pss: tuple[float, float] = (48.0, 60.0),
                 template: str | Path = DEFAULT_TEMPLATE, out: str = "",
                 case: str = "", pct: str = "", test_name: str = "试验1",
                 suffix: str = "_C", skip_tk2: bool = False,
                 groups: dict[str, list[str]] | None = None,
                 mode: str = DEFAULT_MODE, combined: bool = False,
                 deadzone_enabled: bool = True, deadzone_pct: str = "",
                 deadzone_pic: str | Path | None = None) -> dict:
    """执行完整串联流程，返回结果摘要字典（GUI 与 CLI 共用）。"""
    root = Path(root)
    template = Path(template)
    out_dir = Path(out) if out else None
    if not root.is_dir():
        raise FileNotFoundError(f"主文件夹不存在：{root}")

    result = {"done": 0, "cases": 0, "tk2_ok": 0, "tk2_fail": 0,
              "warnings": [], "combined_docx": None,
              "deadzone_pic": None, "deadzone_pct": None}
    groups = groups or pipe.load_groups()
    user_dz_pic = Path(deadzone_pic) if deadzone_pic else None
    if user_dz_pic is not None and not user_dz_pic.is_file():
        log(f"  警告：指定的死区图片不存在：{user_dz_pic}，改用死区 tk2 分析")
        user_dz_pic = None
    # 无论是否运行死区分析，根目录的死区 tk2 都不当作普通工况处理
    dz_file = pipe.find_deadzone_tk2(root) if (deadzone_enabled or user_dz_pic is not None) else None
    dz_pic, dz_pct = None, None

    if not skip_tk2:
        log(f"=== 第 1 步：TK2 批量处理 -> {root} ===")
        log("检索词：" + "；".join(f"{k}={'、'.join(v)}" for k, v in groups.items() if v))
        summ = pipe.run_batch(root, groups, mode="groups",
                              test_name=test_name, suffix=suffix,
                              exclude_tk2={dz_file} if dz_file else None, log=log)
        log(f"TK2 完成：工况 {summ['folders']} 个，文件 {summ['files']} 个，"
            f"成功 {summ['ok']}，失败 {summ['fail']}")
        result["tk2_ok"], result["tk2_fail"] = summ["ok"], summ["fail"]
        if summ["ok"] == 0:
            return result

    if user_dz_pic is not None:
        dz_pic = user_dz_pic
        dz_pct = (str(deadzone_pct).strip()
                  or _deadzone_pct_from_image_name(dz_pic) or "90")
        result["deadzone_pic"], result["deadzone_pct"] = str(dz_pic), dz_pct
        log(f"=== 死区验证附图：使用用户指定图片 {dz_pic.name}（不运行死区分析程序，"
            f"工况 {dz_pct}%Pe） ===")
    elif dz_file is not None:
        log("=== 死区验证分析（独立于工况文件夹，只出图片；转差 Y 轴单格幅值缩小 4 倍，曲线放大 4 倍） ===")
        dz = pipe.process_deadzone(dz_file, root, groups=groups,
                                   test_name=test_name, suffix=suffix, pn=pn,
                                   manual_pct=deadzone_pct or None, log=log)
        if dz["ok"]:
            dz_pic, dz_pct = dz["pic"], dz["pct"]
            result["deadzone_pic"], result["deadzone_pct"] = str(dz_pic), dz_pct
        else:
            log(f"  死区分析失败：{dz['message']}")
            result["warnings"].append(f"死区分析失败：{dz['message']}")

    log(f"=== 第 2/3 步：data 指标计算 + {'多工况汇总报告' if combined else '模板填表'} ===")
    log(f"参数：额定负荷 {pn:g} MW · 额定转速 {n0:g} r/min · 不等率 {droop_pct:g}% · "
        f"死区 {deadband:g} r/min · 稳态时段 [{win_pss[0]:g}, {win_pss[1]:g}] s · "
        f"控制方式 {normalize_mode(mode)}")
    case_dirs = discover_case_folders(root)
    if not case_dirs:
        case_dirs = [d for d, _fs in pipe.iter_case_folders(root)]
    if case:
        case_dirs = [d for d in case_dirs if d.name == case]
    if not case_dirs:
        log("未找到工况文件夹")
        return result
    result["cases"] = len(case_dirs)

    done = 0
    infos = []
    for case_dir in case_dirs:
        if not (case_dir / "data").is_dir():
            log(f"  跳过 {case_dir.name}：无 data 文件夹")
            continue
        try:
            info = run_case(case_dir, pn=pn, n0=n0, droop_pct=droop_pct,
                            win_pss=win_pss, template=template, deadband=deadband,
                            out_dir=out_dir, pct_override=pct or None, suffix=suffix,
                            mode=mode, fill_doc=not combined,
                            deadzone_pic=dz_pic, deadzone_pct=dz_pct)
            done += 1
            infos.append(info)
            hit = sorted(info["picked"], reverse=True)
            miss = [f"{s:g}" for s in TEMPLATE_SPEEDS if s not in info["picked"]]
            log(f"  表2档位命中 {len(hit)}/6：{', '.join(f'{s:g}' for s in hit) or '无'}"
                + (f"；未命中：{', '.join(miss)}" if miss else ""))
            if miss:
                result["warnings"].append(
                    f"{case_dir.name}：表2缺少 {', '.join(miss)} r/min 档位数据，对应列填 '-'")
        except Exception as exc:  # noqa: BLE001
            log(f"  工况 {case_dir.name} 失败：{exc}")
    result["done"] = done

    if combined and infos:
        try:
            combined_path = (out_dir or root) / f"{root.name}_一次调频试验报告.docx"
            combined_out = build_combined_report(infos, template, combined_path,
                                                 mode=normalize_mode(mode),
                                                 deadzone_pic=dz_pic,
                                                 deadzone_pct=dz_pct)
            result["combined_docx"] = str(combined_out)
        except Exception as exc:  # noqa: BLE001
            log(f"  多工况汇总报告生成失败：{exc}")
            result["warnings"].append(f"多工况汇总报告生成失败：{exc}")

    log(f"=== 全流程完成：成功 {done}/{len(case_dirs)} 个工况 ===")
    if result["combined_docx"]:
        log(f"  汇总报告：{result['combined_docx']}")
    for w in result["warnings"]:
        log(f"  提示：{w}")
    return result


# =============================================================================
# 四、图形界面：文件夹选择 + 参数输入 + 运行日志
# =============================================================================

def run_gui(args: argparse.Namespace) -> int:
    import queue
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    global _LOG_SINK

    class PipelineApp:
        def __init__(self, win: tk.Tk):
            self.win = win
            self.win.title("一次调频全流程串联程序")
            self.win.geometry("980x880")
            self.win.minsize(880, 720)
            self.q: queue.Queue = queue.Queue()
            self.running = False

            p = az.DEFAULT_PARAMS
            self.var_root = tk.StringVar(value=args.root or "")
            self.var_pn = tk.StringVar(value=f"{p['pn']:g}")
            self.var_n0 = tk.StringVar(value=f"{p['n0']:g}")
            self.var_droop = tk.StringVar(value=f"{p['droop_pct']:g}")
            self.var_deadband = tk.StringVar(value=f"{az.TH['deadband']:g}")
            self.var_pss_start = tk.StringVar(value=f"{az.TH['win_pss'][0]:g}")
            self.var_pss_end = tk.StringVar(value=f"{az.TH['win_pss'][1]:g}")
            self.var_template = tk.StringVar(value=args.template or str(DEFAULT_TEMPLATE))
            self.var_out = tk.StringVar(value=args.out or "")
            self.var_pct = tk.StringVar(value=args.pct or "")
            self.var_case = tk.StringVar(value=args.case or "")
            self.var_skip_tk2 = tk.BooleanVar(value=args.skip_tk2)
            # TK2 的 7 类检索词：默认来自 同控_显示关键词.json，可在界面修改
            default_groups = pipe.load_groups()
            self.group_vars = {
                cat: tk.StringVar(value=pipe.format_keywords(default_groups.get(cat, [])))
                for cat in pipe.GROUP_ORDER
            }

            frm = ttk.Frame(win, padding=12)
            frm.pack(fill="both", expand=True)
            frm.columnconfigure(1, weight=1)

            row = 0
            ttk.Label(frm, text="主文件夹：", font=("微软雅黑", 10, "bold")).grid(
                row=row, column=0, sticky="w", pady=4)
            ttk.Entry(frm, textvariable=self.var_root).grid(row=row, column=1, sticky="ew", pady=4)
            ttk.Button(frm, text="选择文件夹…", command=self.pick_folder).grid(
                row=row, column=2, padx=6, pady=4)

            row += 1
            box = ttk.LabelFrame(frm, text="机组参数（默认值：Pn=1000 MW · n0=3000 r/min · 不等率=4%）", padding=8)
            box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
            box.columnconfigure(7, weight=1)
            fields = [
                ("额定负荷 Pn (MW)", self.var_pn, 10),
                ("额定转速 n0 (r/min)", self.var_n0, 10),
                ("不等率 δ (%)", self.var_droop, 8),
                ("死区 (r/min)", self.var_deadband, 8),
            ]
            for i, (label, var, width) in enumerate(fields):
                ttk.Label(box, text=label).grid(row=0, column=i * 2, sticky="w", padx=(0, 4))
                ttk.Entry(box, textvariable=var, width=width).grid(
                    row=0, column=i * 2 + 1, sticky="w", padx=(0, 14))
            ttk.Label(box, text="稳定负荷取数时段 (s，相对阶跃时刻)：").grid(
                row=1, column=0, sticky="w", pady=(8, 0))
            ttk.Entry(box, textvariable=self.var_pss_start, width=8).grid(
                row=1, column=1, sticky="w", pady=(8, 0))
            ttk.Label(box, text="~").grid(row=1, column=2, sticky="w", padx=(4, 4), pady=(8, 0))
            ttk.Entry(box, textvariable=self.var_pss_end, width=8).grid(
                row=1, column=3, sticky="w", pady=(8, 0))
            ttk.Label(box, text="默认 [48, 60]").grid(
                row=1, column=4, columnspan=2, sticky="w", padx=(8, 0), pady=(8, 0))

            row += 1
            mode_box = ttk.LabelFrame(frm, text="试验方式（运行前选择，用于图名与标题）", padding=8)
            mode_box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
            ttk.Label(mode_box, text="控制方式：").grid(row=0, column=0, sticky="w")
            self.var_mode = tk.StringVar(value=normalize_mode(getattr(args, "mode", "")))
            ttk.Combobox(mode_box, textvariable=self.var_mode, values=CONTROL_MODES,
                         state="readonly", width=22).grid(row=0, column=1, sticky="w", padx=6)
            ttk.Label(mode_box, text="附图名称将按此方式生成").grid(
                row=0, column=2, sticky="w", padx=6)

            row += 1
            kw_box = ttk.LabelFrame(
                frm, text="TK2 通道检索词（提取 .tk2 数据用；模糊包含匹配，多个词用逗号/顿号分隔）", padding=8)
            kw_box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
            kw_box.columnconfigure(1, weight=1)
            for i, cat in enumerate(pipe.GROUP_ORDER):
                ttk.Label(kw_box, text=f"{cat}：").grid(
                    row=i, column=0, sticky="w", padx=(0, 6), pady=2)
                ttk.Entry(kw_box, textvariable=self.group_vars[cat]).grid(
                    row=i, column=1, sticky="ew", pady=2)
            ttk.Button(kw_box, text="恢复默认", command=self.reset_groups, width=12).grid(
                row=0, column=2, sticky="e", padx=6, pady=2)

            row += 1
            opt = ttk.LabelFrame(frm, text="可选设置", padding=8)
            opt.grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
            opt.columnconfigure(1, weight=1)
            ttk.Label(opt, text="Word 模板：").grid(row=0, column=0, sticky="w", pady=2)
            ttk.Entry(opt, textvariable=self.var_template).grid(row=0, column=1, sticky="ew", pady=2)
            ttk.Button(opt, text="选择…", command=self.pick_template).grid(
                row=0, column=2, padx=6, pady=2)
            ttk.Label(opt, text="工况百分比：").grid(row=1, column=0, sticky="w", pady=2)
            ttk.Entry(opt, textvariable=self.var_pct, width=14).grid(row=1, column=1, sticky="w", pady=2)
            ttk.Label(opt, text="如 75、100；留空从文件夹名推断").grid(
                row=1, column=2, sticky="w", padx=6, pady=2)
            ttk.Label(opt, text="仅处理工况名：").grid(row=2, column=0, sticky="w", pady=2)
            ttk.Entry(opt, textvariable=self.var_case, width=14).grid(row=2, column=1, sticky="w", pady=2)
            ttk.Checkbutton(opt, text="跳过 TK2（直接处理已有 data 文件夹）",
                            variable=self.var_skip_tk2).grid(
                row=2, column=2, sticky="w", padx=6, pady=2)
            self.var_combined = tk.BooleanVar(value=True)
            ttk.Checkbutton(opt, text="生成多工况汇总报告（全部工况合并到一份 Word，复制 4.4.1 节）",
                            variable=self.var_combined).grid(
                row=3, column=0, columnspan=3, sticky="w", pady=2)
            self.var_deadzone = tk.BooleanVar(value=True)
            ttk.Checkbutton(opt, text="分析主文件夹死区 tk 文件（只出图片，替换模板附图1）",
                            variable=self.var_deadzone).grid(
                row=4, column=0, columnspan=3, sticky="w", pady=2)
            self.var_deadzone_manual = tk.BooleanVar(value=False)
            ttk.Checkbutton(opt, text="手动指定死区工况百分比（勾选后不自动判定）：",
                            variable=self.var_deadzone_manual).grid(
                row=5, column=0, sticky="w", pady=2)
            self.var_deadzone_pct = tk.StringVar(value=args.deadzone_pct or "35")
            ttk.Combobox(opt, textvariable=self.var_deadzone_pct,
                         values=["30", "35", "40", "50", "60", "75", "90", "100"],
                         width=10).grid(row=5, column=1, sticky="w", pady=2)
            ttk.Label(opt, text="不勾选则按阶跃前功率/额定功率自动推断").grid(
                row=5, column=2, sticky="w", padx=6, pady=2)
            self.var_deadzone_pic_use = tk.BooleanVar(value=False)
            ttk.Checkbutton(opt, text="直接选择图片作为死区验证附图（勾选后不运行死区分析程序）：",
                            variable=self.var_deadzone_pic_use).grid(
                row=6, column=0, sticky="w", pady=2)
            self.var_deadzone_pic = tk.StringVar(value="")
            ttk.Entry(opt, textvariable=self.var_deadzone_pic).grid(
                row=6, column=1, sticky="ew", pady=2)
            ttk.Button(opt, text="选择图片…", command=self.pick_deadzone_pic).grid(
                row=6, column=2, padx=6, pady=2)
            ttk.Label(opt, text="可从图片文件名推断工况百分比；或用上方手动指定；否则沿用模板 90%Pe").grid(
                row=7, column=0, columnspan=3, sticky="w", pady=2)

            row += 1
            bar = ttk.Frame(frm)
            bar.grid(row=row, column=0, columnspan=3, pady=8)
            self.btn_run = ttk.Button(bar, text="开始运行", command=self.start)
            self.btn_run.pack(side="left", padx=4)
            ttk.Button(bar, text="清空日志",
                       command=lambda: self.txt.delete("1.0", "end")).pack(side="left", padx=4)
            self.lbl_status = ttk.Label(bar, text="请选择存放各工况子文件夹的主文件夹")
            self.lbl_status.pack(side="left", padx=12)

            row += 1
            ttk.Label(frm, text="运行日志：").grid(row=row, column=0, sticky="nw", pady=(4, 0))
            log_frm = ttk.Frame(frm)
            log_frm.grid(row=row, column=1, columnspan=2, sticky="nsew", pady=(4, 0))
            frm.rowconfigure(row, weight=1)
            self.txt = tk.Text(log_frm, wrap="word", height=12)
            scroll = ttk.Scrollbar(log_frm, orient="vertical", command=self.txt.yview)
            self.txt.configure(yscrollcommand=scroll.set)
            self.txt.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")

            self.win.after(150, self._startup_pick)
            self.win.after(120, self._poll)

        def _startup_pick(self) -> None:
            """启动时立即弹出文件夹选择窗口。"""
            if self.var_root.get():
                return
            d = filedialog.askdirectory(title="请选择存放各工况子文件夹的主文件夹")
            if d:
                self.var_root.set(d)
                self.lbl_status.config(text=f"已选择：{d}")
                self.log(f"已选择主文件夹：{d}")

        def pick_folder(self) -> None:
            d = filedialog.askdirectory(title="请选择存放各工况子文件夹的主文件夹",
                                        initialdir=self.var_root.get() or ".")
            if d:
                self.var_root.set(d)
                self.lbl_status.config(text=f"已选择：{d}")
                self.log(f"已选择主文件夹：{d}")

        def pick_template(self) -> None:
            f = filedialog.askopenfilename(
                title="请选择 Word 模板",
                initialdir=str(Path(self.var_template.get()).parent or "."),
                filetypes=[("Word 文档", "*.docx")],
            )
            if f:
                self.var_template.set(f)

        def pick_deadzone_pic(self) -> None:
            f = filedialog.askopenfilename(
                title="请选择死区验证附图",
                initialdir=str(Path(self.var_deadzone_pic.get()).parent
                               or self.var_root.get() or "."),
                filetypes=[("图片文件", "*.BMP *.bmp *.PNG *.png *.JPG *.jpg *.JPEG *.jpeg"),
                           ("所有文件", "*.*")],
            )
            if f:
                self.var_deadzone_pic.set(f)
                self.var_deadzone_pic_use.set(True)

        def log(self, msg: str) -> None:
            self.q.put(msg)

        def reset_groups(self) -> None:
            d = pipe.DEFAULT_GROUPS
            for cat, var in self.group_vars.items():
                var.set(pipe.format_keywords(d.get(cat, [])))
            self.log("已恢复 TK2 默认检索词")

        def get_groups(self) -> dict[str, list[str]]:
            return {cat: pipe.parse_keywords(var.get())
                    for cat, var in self.group_vars.items() if pipe.parse_keywords(var.get())}

        def _num(self, label: str, var: tk.StringVar, default: float) -> float:
            raw = var.get().strip()
            if not raw:
                var.set(f"{default:g}")
                return default
            try:
                v = float(raw)
            except ValueError as exc:
                raise ValueError(f"{label} 必须是数字：{raw!r}") from exc
            if v <= 0:
                raise ValueError(f"{label} 必须大于 0：{raw!r}")
            return v

        def start(self) -> None:
            if self.running:
                return
            root = self.var_root.get().strip()
            if not root or not Path(root).is_dir():
                messagebox.showerror("路径错误", "请先选择有效的主文件夹路径。")
                self.pick_folder()
                return
            try:
                cfg = {
                    "root": root,
                    "pn": self._num("额定负荷 Pn", self.var_pn, az.DEFAULT_PARAMS["pn"]),
                    "n0": self._num("额定转速 n0", self.var_n0, az.DEFAULT_PARAMS["n0"]),
                    "droop_pct": self._num("不等率 δ", self.var_droop, az.DEFAULT_PARAMS["droop_pct"]),
                    "deadband": self._num("死区", self.var_deadband, az.TH["deadband"]),
                    "win_pss": (self._num("稳态时段起点", self.var_pss_start, az.TH["win_pss"][0]),
                                self._num("稳态时段终点", self.var_pss_end, az.TH["win_pss"][1])),
                    "template": self.var_template.get().strip() or str(DEFAULT_TEMPLATE),
                    "out": self.var_out.get().strip(),
                    "case": self.var_case.get().strip(),
                    "pct": self.var_pct.get().strip(),
                    "test_name": args.test_name,
                    "suffix": args.suffix,
                    "skip_tk2": bool(self.var_skip_tk2.get()),
                    "groups": self.get_groups(),
                    "mode": self.var_mode.get(),
                    "combined": bool(self.var_combined.get()),
                    "deadzone_enabled": bool(self.var_deadzone.get()),
                    "deadzone_pct": (self.var_deadzone_pct.get().strip()
                                     if self.var_deadzone_manual.get() else ""),
                    "deadzone_pic": (self.var_deadzone_pic.get().strip()
                                     if self.var_deadzone_pic_use.get() else ""),
                }
            except ValueError as exc:
                messagebox.showerror("参数错误", str(exc))
                return
            self.running = True
            self.btn_run.config(state="disabled")
            self.lbl_status.config(text="运行中，请稍候…")
            threading.Thread(target=self._worker, args=(cfg,), daemon=True).start()

        def _worker(self, cfg: dict) -> None:
            global _LOG_SINK
            try:
                _LOG_SINK = self.log
                res = run_pipeline(**cfg)
                self.q.put(("__done__", res, None))
            except Exception as exc:  # noqa: BLE001
                self.log(f"发生错误：{exc}")
                self.q.put(("__done__", None, str(exc)))
            finally:
                _LOG_SINK = None

        def _poll(self) -> None:
            try:
                while True:
                    item = self.q.get_nowait()
                    if isinstance(item, tuple) and item and item[0] == "__done__":
                        _, res, err = item
                        self.running = False
                        self.btn_run.config(state="normal")
                        if err:
                            self.lbl_status.config(text="运行失败")
                            messagebox.showerror("运行失败", err)
                        else:
                            summary = f"全流程完成：成功 {res['done']}/{res['cases']} 个工况"
                            if res.get("combined_docx"):
                                summary += f"\n汇总报告：{res['combined_docx']}"
                            if res.get("warnings"):
                                summary += "\n\n" + "\n".join(res["warnings"][:5])
                                if len(res["warnings"]) > 5:
                                    summary += f"\n…等共 {len(res['warnings'])} 条提示"
                            self.lbl_status.config(text=summary.splitlines()[0])
                            messagebox.showinfo("运行完成", summary)
                    else:
                        self.txt.insert("end", str(item) + "\n")
                        self.txt.see("end")
            except queue.Empty:
                pass
            self.win.after(120, self._poll)

    win = tk.Tk()
    PipelineApp(win)
    win.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一次调频全流程：TK2 -> data -> 指标 -> 模板")
    ap.add_argument("--root", default="", help="存放 .tk2 的主文件夹（不填则弹出文件夹选择窗口）")
    ap.add_argument("--case", default="", help="仅处理指定工况子文件夹名（默认全部）")
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE), help="Word 模板路径")
    ap.add_argument("--out", default="", help="报告输出目录（默认各工况文件夹内）")
    ap.add_argument("--pn", type=float, default=az.DEFAULT_PARAMS["pn"],
                    help="额定负荷 MW（默认 1000）")
    ap.add_argument("--n0", type=float, default=az.DEFAULT_PARAMS["n0"],
                    help="额定转速 r/min（默认 3000）")
    ap.add_argument("--droop", type=float, default=az.DEFAULT_PARAMS["droop_pct"],
                    help="转速不等率 %%（默认 4）")
    ap.add_argument("--deadband", type=float, default=az.TH["deadband"],
                    help="转差死区 r/min（默认 2）")
    ap.add_argument("--pss-start", type=float, default=az.TH["win_pss"][0],
                    help="稳态负荷取数起点 s（默认 48）")
    ap.add_argument("--pss-end", type=float, default=az.TH["win_pss"][1],
                    help="稳态负荷取数终点 s（默认 60）")
    ap.add_argument("--test-name", default="试验1", help="TK2 出图试验名称")
    ap.add_argument("--suffix", default="_C", help="TK2 输出文件后缀")
    ap.add_argument("--pct", default="", help="工况百分比（如 75、100），用于同步标题；默认从工况文件夹名推断")
    ap.add_argument("--skip-tk2", action="store_true", help="跳过 TK2，直接处理已有 data 文件夹")
    ap.add_argument("--groups-json", default="",
                    help="TK2 检索词 JSON 文件路径（默认读取 同控_显示关键词.json）")
    ap.add_argument("--mode", default=DEFAULT_MODE,
                    help="试验控制方式，用于图名与标题：“DEH+CCS”方式 / DEH方式（默认前一种）")
    ap.add_argument("--combined", action="store_true",
                    help="生成多工况汇总报告：全部工况复制到同一份 4.4.1~4.4.N 节并统一在附录插图")
    ap.add_argument("--no-deadzone", action="store_true",
                    help="禁用死区 tk2 分析（默认启用，只出图片并替换模板附图1）")
    ap.add_argument("--deadzone-pct", default="",
                    help="手动指定死区工况百分比（30/35/40/50/60/75/90/100），指定后不运行自动判定")
    ap.add_argument("--deadzone-image", default="",
                    help="直接指定图片作为死区验证附图（指定后不运行死区分析程序）")
    ap.add_argument("--no-gui", action="store_true", help="不弹窗，强制命令行模式（需指定 --root）")
    args = ap.parse_args(argv)

    if not args.root and not args.no_gui:
        return run_gui(args)
    if not args.root:
        ap.error("命令行模式必须指定 --root，或不加 --no-gui 使用图形界面")

    res = run_pipeline(
        root=args.root, pn=args.pn, n0=args.n0, droop_pct=args.droop,
        deadband=args.deadband, win_pss=(args.pss_start, args.pss_end),
        template=args.template, out=args.out, case=args.case, pct=args.pct,
        test_name=args.test_name, suffix=args.suffix, skip_tk2=args.skip_tk2,
        groups=pipe.load_groups(args.groups_json) if args.groups_json else None,
        mode=args.mode, combined=args.combined,
        deadzone_enabled=not args.no_deadzone, deadzone_pct=args.deadzone_pct,
        deadzone_pic=args.deadzone_image,
    )
    return 0 if res["done"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
