# -*- coding: utf-8 -*-
r"""TK2 批量处理核心流程（供主程序调用）。

职责：
  - 管理 7 类数据列检索词（读取/保存/解析）
  - 递归扫描主文件夹中所有含 .tk2 的工况子文件夹
  - 单个 .tk2：解析 -> 检测两次阶跃 -> 匹配 7 类通道 -> 绘图 -> 出 Excel
  - 每个工况子文件夹内单独生成 picture/ 与 data/

底层解析、标定、模板绘图、Excel 输出均复用已验证的
tk2_reader.py 与 TK2纯Python导出.py，不重复实现。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tk2_export as ex  # noqa: E402
from tk2_reader import TK2File  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
KEYWORDS_FILE = BASE_DIR / "default_keywords.json"

# 默认 7 类检索词（顺序即出图/出数顺序）
DEFAULT_GROUPS: dict[str, list[str]] = {
    "转差": ["转差", "转速偏差", "频差"],
    "功率": ["功率"],
    "主汽压力": ["主汽压", "主汽门前压力", "主蒸汽压力"],
    "流量指令": ["流量指令", "总阀位指令", "最后流量指令输出"],
    "高调反馈": ["高压调门位移反馈", "高调反馈", "高调1"],
    "高调指令": ["高压调门指令", "高调加权指令", "高调2"],
    "理论调频量": ["一次调频理论", "一次调频分量"],
}

GROUP_ORDER = list(DEFAULT_GROUPS.keys())
KW_SEP = re.compile(r"[,，、;；\s]+")

# 死区验证专用规则
DEADZONE_STEP_RPM = 1.0          # 转差阶跃绝对值 > 1 r/min 视为一次阶跃
DEADZONE_STEP_COUNT = 4          # 取第一次阶跃前 3s、第四次阶跃后 3s
DEADZONE_PRE_S = 3.0
DEADZONE_POST_S = 3.0
DEADZONE_PCTS = (30, 35, 40, 50, 60, 75, 90, 100)  # 允许推断的工况百分比


def parse_keywords(text: str) -> list[str]:
    """把输入框中的检索词字符串解析为列表（支持中英文逗号/顿号/分号/空格）。"""
    return [s for s in KW_SEP.split(text.strip()) if s]


def format_keywords(kws: list[str]) -> str:
    return "、".join(kws)


def load_groups(path: Path | str = KEYWORDS_FILE) -> dict[str, list[str]]:
    p = Path(path)
    if not p.exists():
        return {k: list(v) for k, v in DEFAULT_GROUPS.items()}
    with p.open(encoding="utf-8") as f:
        obj = json.load(f)
    groups = obj.get("groups", obj) if isinstance(obj, dict) else {}
    if not isinstance(groups, dict) or not groups:
        return {k: list(v) for k, v in DEFAULT_GROUPS.items()}
    return {str(k): parse_keywords(format_keywords(v) if isinstance(v, list) else str(v))
            for k, v in groups.items() if str(k).strip()}


def save_groups(groups: dict[str, list[str]], path: Path | str = KEYWORDS_FILE) -> None:
    p = Path(path)
    obj = {
        "_说明": "每行一类参数，检索词可自由增删或新增类别；采用模糊包含匹配"
                 "（通道名包含检索词，或通道名因7字截断而成为检索词前缀，也算命中）。",
        "groups": {k: list(v) for k, v in groups.items() if str(k).strip()},
    }
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def natural_key(p: Path) -> tuple:
    """文件名自然排序，避免 +10 排在 +2 之前。"""
    return tuple(int(s) if s.isdigit() else s.lower()
                 for s in re.split(r"(\d+)", p.name))


def iter_case_folders(root: Path | str, *,
                      exclude: set[Path] | None = None) -> list[tuple[Path, list[Path]]]:
    """扫描主文件夹，返回 [(工况文件夹, [该文件夹下的 .tk2 列表]), ...]。

    主文件夹根目录自身若含 .tk2 也作为一组；子文件夹递归扫描。
    忽略 picture / data 目录、~$ 临时文件及 exclude 指定的文件（如死区 tk2）。
    """
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"主文件夹不存在：{root}")
    ex_set = {Path(p).resolve() for p in (exclude or set())}
    buckets: dict[Path, list[Path]] = {}
    for p in root.rglob("*.tk2"):
        if p.name.startswith("~$"):
            continue
        if p.resolve() in ex_set:
            continue
        if any(part.lower() in ("picture", "data") for part in p.relative_to(root).parts[:-1]):
            continue
        buckets.setdefault(p.parent, []).append(p)
    return [(folder, sorted(files, key=natural_key))
            for folder, files in sorted(buckets.items(), key=lambda kv: str(kv[0]).lower())]


def find_deadzone_tk2(root: Path | str) -> Path | None:
    """在主文件夹根目录定位死区 tk2：优先文件名含「死区」，否则取根目录唯一 tk2。"""
    root = Path(root)
    if not root.is_dir():
        return None
    cands = [p for p in root.glob("*.tk2") if not p.name.startswith("~$")]
    if not cands:
        return None
    named = [p for p in cands if "死区" in p.name]
    if named:
        return sorted(named, key=natural_key)[0]
    return sorted(cands, key=natural_key)[0] if len(cands) == 1 else None


def detect_deadzone_steps(tk, *, threshold_rpm: float = DEADZONE_STEP_RPM,
                          n_steps: int = DEADZONE_STEP_COUNT,
                          step_idx: int | None = None) -> list[dict]:
    """死区专用：转差阶跃绝对值 > threshold_rpm 视为一次阶跃，返回前 n_steps 次。

    阶跃时刻取平台切换中点穿越时刻（与常规 detect_two_steps 口径一致）。
    """
    if step_idx is None:
        matched = ex.match_channels(tk.channel_names, {"转差": ["转差", "转速偏差", "频差"]})
        if not matched:
            raise ValueError(f"未找到转差通道：{tk.channel_names}")
        step_idx = matched[0][1]
    k, b = ex.calib_for(tk)[step_idx]
    raw = np.asarray(tk.channel(step_idx), dtype=np.float64) * k + b
    sr = tk.sample_rate / ex.PTS_PER_OUT  # 100 Hz（每 64 点 0.01 s）
    n = len(raw) // ex.PTS_PER_OUT
    sm = raw[:n * ex.PTS_PER_OUT].reshape(n, ex.PTS_PER_OUT).mean(axis=1)
    sm = np.convolve(sm, np.ones(11) / 11, mode="same")

    w = int(round(2.0 * sr))          # 前后平台窗口 2 s
    gap = int(round(1.0 * sr))        # 过渡区最小间隔 1 s
    cd = int(round(5.0 * sr))         # 同一次阶跃冷却 5 s
    steps: list[dict] = []
    i = w + gap
    while i < len(sm) - w - gap and len(steps) < n_steps:
        pre = float(sm[i - gap - w:i - gap].mean())
        post = float(sm[i + gap:i + gap + w].mean())
        if abs(post - pre) >= threshold_rpm:
            mid = (pre + post) / 2.0
            direction = 1 if post > pre else -1
            lo, hi = max(0, i - gap - w), min(len(sm) - 1, i + gap + w)
            idx = lo
            for j in range(lo, hi):
                if direction * (sm[j] - mid) >= 0:
                    idx = j
                    break
            steps.append({"index": idx, "time_s": idx / sr,
                          "pre_rpm": pre, "post_rpm": post, "delta_rpm": post - pre})
            i = idx + cd
        else:
            i += 1
    return steps


def infer_deadzone_pct(power_mw: float, pn: float) -> str:
    """按阶跃前功率与额定功率比值推断工况百分比（仅允许 DEADZONE_PCTS）。"""
    ratio = abs(power_mw) / pn * 100.0
    best = min(DEADZONE_PCTS, key=lambda p: abs(p - ratio))
    return str(best)


def process_deadzone(path: Path, out_dir: Path | None = None, *,
                     groups: dict[str, list[str]] | None = None,
                     mode: str = "groups",
                     test_name: str = "试验1",
                     suffix: str = "_C",
                     pn: float = 1000.0,
                     manual_pct: str | None = None,
                     log=None) -> dict:
    """处理主文件夹下的死区 tk2：只出图片、不出 data，返回图片与推断工况百分比。

    manual_pct 为用户勾选并输入的值；若提供则跳过自动判定。
    """
    emit = log or (lambda _s: None)
    path = Path(path)
    out_dir = Path(out_dir) if out_dir is not None else path.parent
    groups = groups if groups is not None else load_groups()
    res = {"path": path, "ok": False, "message": "", "pic": None,
           "pct": None, "ratio_pct": None, "power_mw": None,
           "steps": [], "r_time": None, "g_time": None, "manual": bool(manual_pct)}

    tk = TK2File(path)
    calib_kind = ex._batch_kind(tk)
    try:
        steps = detect_deadzone_steps(tk)
    except Exception as exc:  # noqa: BLE001
        res["message"] = f"死区阶跃检测失败：{exc}"
        return res
    if len(steps) < DEADZONE_STEP_COUNT:
        res["message"] = (f"仅检出 {len(steps)} 次转差阶跃（阈值 {DEADZONE_STEP_RPM:g} r/min），"
                          f"需要 {DEADZONE_STEP_COUNT} 次")
        return res
    t1, t4 = steps[0]["time_s"], steps[DEADZONE_STEP_COUNT - 1]["time_s"]
    r_time, g_time = t1 - DEADZONE_PRE_S, t4 + DEADZONE_POST_S
    i0 = max(0, int(round(r_time * tk.sample_rate)))
    i1 = min(tk.points_per_channel, int(round(g_time * tk.sample_rate)))
    n_out = (i1 - i0) // ex.PTS_PER_OUT
    if n_out < 2:
        res["message"] = "死区游标区间过短，无有效输出数据"
        return res
    t = np.arange(n_out) * (ex.PTS_PER_OUT / tk.sample_rate)
    units = ex.units_for(tk)

    series: list[tuple[str, str, str, np.ndarray]] = []
    if mode == "all":
        order = ex.DISPLAY_ORDER_10 if tk.n_channels == 10 else range(tk.n_channels)
        for idx in order:
            name = tk.channel_names[idx]
            v = ex.extract_channel(tk, idx, i0, i1, ex.FILTER_BY_NAME.get(name, 16))
            series.append((name, name, units.get(name, ""), v))
    else:
        matched = ex.match_channels(tk.channel_names, groups)
        for cat, idx, name in matched:
            v = ex.extract_channel(tk, idx, i0, i1, ex.FILTER_POINTS.get(cat, 1))
            series.append((cat, name, units.get(name, ""), v))
        if not series:
            res["message"] = ("7 类检索词均未命中任何通道，实际通道："
                              + "、".join(tk.channel_names))
            return res

    # 阶跃前功率（第一次阶跃前 3 s 窗口均值）
    pw_matched = ex.match_channels(tk.channel_names, {"功率": ["功率"]})
    power_mw = None
    if pw_matched:
        pw_idx = pw_matched[0][1]
        pw_raw = np.asarray(tk.channel(pw_idx)[i0:max(i0 + 1, int(round(t1 * tk.sample_rate)))],
                            dtype=np.float64)
        pk, pb = ex.calib_for(tk)[pw_idx]
        power_mw = float((pw_raw * pk + pb).mean())

    is_manual = False
    pipe_pct = None
    if manual_pct is not None and str(manual_pct).strip():
        m = re.search(r"(\d+(?:\.\d+)?)", str(manual_pct))
        pipe_pct = m.group(1) if m else None
        is_manual = pipe_pct is not None
    if pipe_pct is None:
        if power_mw is None:
            res["message"] = "未找到功率通道，无法自动推断死区工况百分比"
            return res
        pipe_pct = infer_deadzone_pct(power_mw, pn)

    pic_dir = out_dir / "picture"
    pic_dir.mkdir(parents=True, exist_ok=True)
    pic = pic_dir / f"{path.stem}{suffix}.BMP"
    old_name = ex.TEST_NAME
    ex.TEST_NAME = test_name
    try:
        ex.draw_picture(pic, path.stem, t, series, r_time, g_time,
                        ex.read_header_time(path), deadzone=True)
    finally:
        ex.TEST_NAME = old_name

    ratio = (power_mw / pn * 100.0) if power_mw is not None else None
    res.update({
        "ok": True, "calib_kind": calib_kind, "pic": pic,
        "pct": pipe_pct, "ratio_pct": ratio, "power_mw": power_mw,
        "steps": steps, "r_time": r_time, "g_time": g_time,
        "manual": is_manual,
        "message": (f"标定={calib_kind} 4次阶跃="
                    + ", ".join(f"{s['time_s']:.2f}s({s['delta_rpm']:+.2f})" for s in steps)
                    + f" 游标[{r_time:.2f},{g_time:.2f}] 仅出图"),
    })
    emit(f"  死区图片：{pic.name}；工况 {pipe_pct}%Pe"
         + ("（手动指定）" if is_manual else
            f"（自动判定，阶跃前功率 {power_mw:.2f} MW / 额定 {pn:g} MW = {ratio:.2f}%）"))
    return res


def process_one(path: Path, out_dir: Path | None = None, *,
                groups: dict[str, list[str]] | None = None,
                mode: str = "groups",
                test_name: str = "试验1",
                suffix: str = "_C") -> dict:
    """处理单个 .tk2，返回执行结果字典。

    mode:
      "groups" -> 按 7 类检索词匹配出目标数据列（保留 tk 原始通道名）
      "all"    -> 按 tk 文件全部数据列出图出数
    """
    path = Path(path)
    out_dir = Path(out_dir) if out_dir is not None else path.parent
    groups = groups if groups is not None else load_groups()
    res = {"path": path, "ok": False, "message": "", "pic": None, "xls": None,
           "t1": None, "t2": None, "r_time": None, "g_time": None,
           "channels": [], "missing": [], "calib_kind": ""}

    tk = TK2File(path)
    calib_kind = ex._batch_kind(tk)
    steps = tk.detect_two_steps()
    if not steps["complete"]:
        res["message"] = (f"未检出两次阶跃（阶跃通道={steps['step_channel_name']}，"
                          f"有效终点={steps['valid_end']}）")
        return res
    t1, t2 = steps["first"]["time_s"], steps["second"]["time_s"]
    r_time, g_time = t1 - ex.CUR_R_PRE_S, t2 + ex.CUR_G_POST_S
    i0 = max(0, int(round(r_time * tk.sample_rate)))
    i1 = min(tk.points_per_channel, int(round(g_time * tk.sample_rate)))
    n_out = (i1 - i0) // ex.PTS_PER_OUT
    if n_out < 2:
        res["message"] = "游标区间过短，无有效输出数据"
        return res
    t = np.arange(n_out) * (ex.PTS_PER_OUT / tk.sample_rate)
    units = ex.units_for(tk)

    series: list[tuple[str, str, str, np.ndarray]] = []
    if mode == "all":
        order = ex.DISPLAY_ORDER_10 if tk.n_channels == 10 else range(tk.n_channels)
        for idx in order:
            name = tk.channel_names[idx]
            v = ex.extract_channel(tk, idx, i0, i1, ex.FILTER_BY_NAME.get(name, 16))
            series.append((name, name, units.get(name, ""), v))
    else:
        matched = ex.match_channels(tk.channel_names, groups)
        hit_cats = {cat for cat, _, _ in matched}
        res["missing"] = [cat for cat in groups if cat not in hit_cats]
        for cat, idx, name in matched:
            v = ex.extract_channel(tk, idx, i0, i1, ex.FILTER_POINTS.get(cat, 1))
            series.append((cat, name, units.get(name, ""), v))
        if not series:
            res["message"] = ("7 类检索词均未命中任何通道，实际通道："
                              + "、".join(tk.channel_names))
            return res

    pic_dir = out_dir / "picture"
    data_dir = out_dir / "data"
    pic_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    pic = pic_dir / f"{path.stem}{suffix}.BMP"
    xls = data_dir / f"{path.stem}{suffix}.xlsx"

    # 试验名称由主程序传入，避免改动已验证模块的全局默认值
    old_name = ex.TEST_NAME
    ex.TEST_NAME = test_name
    try:
        ex.draw_picture(pic, path.stem, t, series, r_time, g_time, ex.read_header_time(path))
    finally:
        ex.TEST_NAME = old_name
    ex.write_excel(xls, t, [(name, unit, v, cat) for cat, name, unit, v in series])

    res.update({
        "ok": True,
        "calib_kind": calib_kind,
        "message": f"标定={calib_kind} t1={t1:.4f}s t2={t2:.4f}s 游标[{r_time:.4f},{g_time:.4f}] "
                   f"通道{len(series)} {n_out}行",
        "pic": pic, "xls": xls,
        "t1": t1, "t2": t2, "r_time": r_time, "g_time": g_time,
        "channels": [name for _, name, _, _ in series],
    })
    return res


def run_batch(root: Path | str, groups: dict[str, list[str]], *,
              mode: str = "groups",
              test_name: str = "试验1",
              suffix: str = "_C",
              exclude_tk2: set[Path] | None = None,
              log=None) -> dict:
    """批量处理主文件夹下所有工况子文件夹。

    exclude_tk2: 排除的 tk2 文件（如主文件夹根目录下的死区验证文件）
    log: 可选回调函数 log(text)
    返回汇总 dict：folders/files/ok/fail/details
    """
    emit = log or (lambda _s: None)
    cases = iter_case_folders(root, exclude=exclude_tk2)
    if not cases:
        emit(f"未在主文件夹下找到 .tk2 文件：{root}")
        return {"folders": 0, "files": 0, "ok": 0, "fail": 0, "details": []}
    total_files = sum(len(fs) for _, fs in cases)
    emit(f"共发现 {len(cases)} 个工况文件夹、{total_files} 个 .tk2 文件")
    done = ok = fail = 0
    details: list[dict] = []
    for folder, files in cases:
        rel = folder.relative_to(Path(root))
        emit(f"【工况】{'.' if str(rel) == '.' else rel}（{len(files)} 个文件）")
        for p in files:
            done += 1
            try:
                r = process_one(p, folder, groups=groups, mode=mode,
                                test_name=test_name, suffix=suffix)
            except Exception as exc:  # noqa: BLE001
                r = {"path": p, "ok": False, "message": f"异常：{exc}",
                     "missing": [], "channels": []}
            if r["ok"]:
                ok += 1
                extra = (f"；未命中类别：{'、'.join(r['missing'])}" if r["missing"] else "")
                emit(f"  [{done}/{total_files}] {p.name} 成功 — {r['message']}{extra}")
            else:
                fail += 1
                emit(f"  [{done}/{total_files}] {p.name} 失败 — {r['message']}")
            details.append(r)
    emit(f"处理完成：成功 {ok} 个，失败 {fail} 个")
    return {"folders": len(cases), "files": total_files, "ok": ok,
            "fail": fail, "details": details}
