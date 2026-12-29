# -*- coding: utf-8 -*-
r"""C 方案：纯 Python 直接解析 TK2 二进制，输出黑白曲线图与 2点/周波 Excel。

完全不依赖同控界面、截屏、鼠标键盘操作。

标定来源：由同控导出 data/+4.txt 与 +4.tk2 原始 int16 最小二乘拟合得到，
并已核对 12 个 .tk2 头部通道配置表仅长度/时标字段不同，标定字段完全一致。

用法（本机 Python 3.11）：
  python "TK2纯Python导出.py" [文件名.tk2 ...]
  不传参数则处理一次调频目录下全部 .tk2。

输出：
  C:\Users\bin\Desktop\一次调频\picture\<stem>.BMP   黑白曲线图
  C:\Users\bin\Desktop\一次调频\data\<stem>.xlsx     2点/周波数据
"""
from __future__ import annotations

import csv
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Font
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tk2_reader import TK2File  # noqa: E402

ROOT = Path(r"C:\Users\bin\Desktop\一次调频")
OUT_PIC = ROOT / "picture"
OUT_DATA = ROOT / "data"
KEYWORDS_FILE = Path(__file__).resolve().parent / "同控_显示关键词.json"

# 14 通道标定（旧批次）：k (物理量/AD), b (物理量零点偏移)，由同控 +4.txt 拟合
CALIB_14 = (
    (0.00025454917, -1.503009),      # 0 中压缸进汽压力
    (4.2392356e-05, -0.3500495),     # 1 中排压力
    (0.00084845776, -5.009992),      # 2 调节级前压力
    (0.00084600642, -4.967341),      # 3 汽包压力
    (1.6968699e-05, -0.3000132),     # 4 频差
    (5.3018486e-05, -0.3124113),     # 5 最后流量指令输
    (0.00050916376, -9.001853),      # 6 一次调频理论响应
    (0.016977162, -100.1491),        # 7 机组功率
    (4.6649903e-05, -0.2748979),     # 8 高调加权指令
    (4.6654867e-05, -0.2749481),     # 9 高压调门位移反
    (0.00084825154, -4.997973),      # 10 主汽门前压力
    (0.00025872343, -1.624618),      # 11 高排压力
    (0.015288792, -90.2732),         # 12 主蒸汽流量
    (0.004245679, -25.06917),        # 13 总煤量
)

# 10 通道标定（新批次，2026-12 新录波）：由同控 +2.6_cal.txt 与 +2.6.tk2 拟合
CALIB_10 = (
    (0.000354510981, -0.983066821),  # 0 主汽压力
    (0.001271325368, -22.4951763),   # 1 转速偏差
    (0.01911663683, 1039.73163),     # 2 转速
    (0.004261784293, -24.6730606),   # 3 高调2
    (0.004435601957, -22.3385048),   # 4 总阀位指令
    (0.004263008279, -24.6894923),   # 5 高调1
    (0.004237778655, -74.9850348),   # 6 一次调频分量
    (0.0004064972284, -2.20425091),  # 7 调节级压力
    (0.05213054472, -244.089524),    # 8 功率
    (0.05205031233, -274.072892),    # 9 功率2
)

# 7 通道标定（湄洲湾4号机深调）：由同控原生导出 50/+4(...)xls 与对应 7 通道 .tk2 逐通道最小二乘拟合
# 相关系数 0.99992，转差 rmse 0.015 rpm、实际功率 0.048 MW
CALIB_7 = (
    (0.0016970866, -10.023121),   # 0 主蒸汽压力 (MPa)
    (0.0042388049, -25.002283),   # 1 总流量指令 (%)
    (0.0016956900, -30.003326),   # 2 转差 (rpm)
    (0.0595323100, -351.045397),  # 3 实际功率 (MW)
    (0.0046659951, -32.499268),   # 4 高调1指令 (%)
    (0.0042418719, -25.000135),   # 5 高调1反馈 (%)
    (0.0067851708, -119.971907),  # 6 一次调频分量 (MW)
)

# 8 通道标定（湄洲湾1期1号机组）：由同控原生导出 excel/50/*.xls 与对应 .tk2 逐通道最小二乘拟合
# 8 文件交叉验证，关键通道 k 离散 < 0.6%；ch5/ch6 参考值几乎恒定，沿用 ch4 同量程阀位反馈标定
CALIB_8 = (
    (0.0008438974, -4.920897),    # 0 主蒸汽压力 (MPa)
    (0.0057985014, -34.180495),   # 1 总流量指令 (%)
    (0.0016932729, -29.962755),   # 2 转差 (rpm)
    (0.0190659194, -112.124602),  # 3 实际功率 (MW)
    (0.0042411947, -24.984389),   # 4 CV1反馈 (%)
    (0.0042411947, -24.984389),   # 5 CV3反馈 (%) 同量程阀位反馈
    (0.0042411947, -24.984389),   # 6 CV4反馈 (%) 同量程阀位反馈
    (0.0033894947, -59.734477),   # 7 一次调频分量 (MW)
)

# 单位（与同控导出表头一致）
# 严格沿用同控导出表头中的单位；同控留空的通道保持空字符串，不自造单位
UNITS_14 = {
    "中压缸进汽压力": "MPa", "中排压力": "MPa", "调节级前压力": "MPa",
    "汽包压力": "MPa", "频差": "Hz", "最后流量指令输": "",
    "一次调频理论响应": "", "机组功率": "MW", "高调加权指令": "",
    "高压调门位移反": "", "主汽门前压力": "MPa", "高排压力": "MPa",
    "主蒸汽流量": "", "总煤量": "",
}
UNITS_10 = {
    "主汽压力": "MPa", "转速偏差": "rpm", "转速": "rpm",
    "高调2": "%", "总阀位指令": "%", "高调1": "%",
    "一次调频分量": "MW", "调节级压力": "MPa", "功率": "MW", "功率2": "MW",
}
UNITS_8 = {
    "主蒸汽压力": "MPa", "总流量指令": "%", "转差": "rpm", "实际功率": "MW",
    "CV1反馈": "%", "CV3反馈": "%", "CV4反馈": "%", "一次调频分量": "MW",
}
UNITS_7 = {
    "主蒸汽压力": "MPa", "总流量指令": "%", "转差": "rpm", "实际功率": "MW",
    "高调1指令": "%", "高调1反馈": "%", "一次调频分量": "MW",
}

# 类别 -> 滤波窗口（采样点数，50Hz 下 周波/N = 128/N）：
#   转差、理论调频量不滤波；主汽压力 周波/4=32；其余 周波/8=16
FILTER_POINTS = {
    "转差": 1, "理论调频量": 1, "主汽压力": 32,
    "功率": 16, "流量指令": 16, "高调反馈": 16, "高调指令": 16,
}

PRE_S, POST_S = 8.0, 5.0          # 显示时间窗口 t1-8 ~ t2+5
CUR_R_PRE_S, CUR_G_POST_S = 3.0, 3.0  # 游标 R=t1-3、G=t2+3（TXT/数据导出区间）
TARGET_RATIO = 1.0 / 12.0         # 每类上下差值占绘图区比例
PTS_PER_OUT = 64                  # 2点/周波：6400Hz / (50Hz*2) = 64 点/输出点


def load_groups() -> dict[str, list[str]]:
    with open(KEYWORDS_FILE, encoding="utf-8") as f:
        obj = json.load(f)
    if isinstance(obj, dict) and "groups" in obj:
        return obj["groups"]
    return obj


def match_channels(names: list[str], groups: dict[str, list[str]]) -> list[tuple[str, int, str]]:
    """按类别顺序返回 (类别, 通道索引, 通道名)，每类优先精确关键词、再模糊匹配。

    关键词按配置顺序优先（如「高调1反馈」先于「高调1」），避免宽泛词抢占
    「高调1指令」这类同名前缀通道。
    """
    out: list[tuple[str, int, str]] = []
    used: set[int] = set()
    for cat, kws in groups.items():
        for kw in kws:
            hit = None
            for i, name in enumerate(names):
                if i in used:
                    continue
                if kw in name or (len(name) >= 4 and name in kw):
                    hit = (cat, i, name)
                    break
            if hit is not None:
                out.append(hit)
                used.add(hit[1])
                break
    return out


def box_filter(a: np.ndarray, w: int) -> np.ndarray:
    if w <= 1:
        return a
    return np.convolve(a, np.ones(w) / w, mode="same")


def _batch_kind(tk: TK2File) -> str:
    """按通道数与通道名联合识别录波批次，避免不同机组套用错误标定。"""
    names = tk.channel_names
    if tk.n_channels == 7 and "转差" in names and "实际功率" in names:
        return "7ch"
    if tk.n_channels == 8 and "转差" in names and "实际功率" in names:
        return "8ch_mzw"
    if tk.n_channels == 10:
        return "10ch"
    if tk.n_channels == 14:
        return "14ch"
    raise ValueError(
        f"未知 TK2 录波批次：{tk.n_channels} 通道 {names}，无对应标定系数；"
        "请提供该批次的同控原生导出 Excel/TXT 以拟合标定，禁止套用其他机组系数"
    )


def calib_for(tk: TK2File):
    kind = _batch_kind(tk)
    return {"7ch": CALIB_7, "8ch_mzw": CALIB_8, "10ch": CALIB_10, "14ch": CALIB_14}[kind]


def units_for(tk: TK2File) -> dict[str, str]:
    kind = _batch_kind(tk)
    return {"7ch": UNITS_7, "8ch_mzw": UNITS_8, "10ch": UNITS_10, "14ch": UNITS_14}[kind]


def extract_channel(tk: TK2File, idx: int, i0: int, i1: int, filt_w: int) -> np.ndarray:
    """取 [i0, i1) 区间，施加滤波，按 2点/周波 降采样并换算物理量。"""
    n = i1 - i0
    raw = np.array(tk.channel(idx)[i0:i1], dtype=np.float64)
    k, b = calib_for(tk)[idx]
    if filt_w > 1:
        raw = np.convolve(raw, np.ones(filt_w) / filt_w, mode="valid")
        # 保持与未滤波相同的输出长度，前端对齐
        raw = np.pad(raw, (0, n - len(raw)), mode="edge")
    m = n // PTS_PER_OUT
    sm = raw[:m * PTS_PER_OUT].reshape(m, PTS_PER_OUT).mean(axis=1)
    return sm * k + b


def read_header_time(path: Path) -> str:
    with path.open("rb") as f:
        raw = f.read(20000)
    m = re.search(rb"20\d\d/\d\d/\d\d \d\d:\d\d:\d\d", raw)
    return m.group().decode("ascii") if m else ""


def fmt_val(v: float) -> str:
    """与同控右侧当前值一致的小数位格式。"""
    a = abs(v)
    if a >= 100:
        return f"{v:.2f}"
    if a >= 0.1:
        return f"{v:.3f}"
    return f"{v:.4f}"


def fmt_grid(v: float) -> str:
    """与同控右侧单格幅值一致的 4 位小数格式。"""
    return f"{v:.4f}"


def write_excel(out: Path, t: np.ndarray, series: list[tuple[str, str, np.ndarray]]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = out.stem[:31]
    header = ["时间(s)"] + [f"{name}({unit})" if unit else name for name, unit, _, _ in series]
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in range(len(t)):
        ws.append([round(float(t[r]), 4)] + [round(float(v[r]), 4) for _, _, v, _ in series])
    ws.freeze_panes = "A2"
    wb.save(out)


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for p in (r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\msyh.ttc",
              r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\arial.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


# 同控原生导出 BMP 版式参数（由 picture/+2.6-1.BMP 2560×1443 像素级实测）
TEST_NAME = "试验1"
TPL_W, TPL_H = 2560, 1443
TPL_HEADER_H = 25          # 顶部信息栏底线 y=25,26（2px）
TPL_PLOT_BOT_LINE = 1327   # 绘图区底线 y=1327..1328（x=X0+1..X1+1，2px）
TPL_FOOT_TOP = 1381        # 底部备注栏顶线 y=1381..1383（3px）
TPL_XL, TPL_XR = 255, 2405 # 左右 Y 轴竖实线（2px 灰线）
TPL_AXIS_GRAY = (176, 176, 176)
FILTER_BY_NAME = {
    "转速偏差": 1, "频差": 1, "转差": 1, "转速差": 1,
    "一次调频分量": 1, "一次调频理论响应": 1,
    "主汽压力": 32, "主汽门前压力": 32,
}
SHOW_ALL_CHANNELS = True   # True=按 tk 文件全部数据列出图出数；False=仅 7 类关键词筛选
# 同控界面/导出图显示顺序（数据段 CH3=高调2、CH4=总阀位指令，界面把总阀位指令排在前面）
DISPLAY_ORDER_10 = (0, 1, 2, 4, 3, 5, 6, 7, 8, 9)


def choose_grid(p2p: float, name: str) -> float:
    """按同控 1-2-3-5 档位选择单格幅值，使曲线约占 2~3 格；转速通道固定 5 rpm/格。"""
    if p2p <= 0:
        return 1.0
    if name == "转速":
        return 5.0
    target = p2p / 2.5
    exp = math.floor(math.log10(target))
    cands = [m * (10 ** exp) for m in (1, 2, 3, 5, 10)]
    return min(cands, key=lambda c: abs(math.log(c / target)))


def draw_picture(out: Path, stem: str, t: np.ndarray,
                 series: list[tuple[str, str, str, np.ndarray]],
                 r_time: float, g_time: float, header_time: str,
                 *, deadzone: bool = False) -> None:
    """按同控原生导出 BMP 模板绘制黑白曲线图。

    版式要点（与同控 +2.6-1.BMP / 参考图一致）：
      - 顶部试验信息栏：试验名称: 试验1 / 试验地点 / 试验时间 / 机组号 / 图号
      - 外框、顶栏底线、底栏顶线、左右 Y 轴竖实线
      - 左 Y 轴仅显示 tk 通道名 + 黑色三角箭头，无 min/max 数值；
        三角尖端与通道名均锚定在该曲线与左 Y 轴的交点处（首采样点 y）
      - 右 Y 轴显示当前值 + 单格幅值，同样锚定在曲线与左 Y 轴交点处
      - 绘图区底线 y=1327..1328；其下 11 个时间刻度 + t/s（y≈1338..1348）
      - 底部备注栏顶线 y=1381..1383（3px），左下角紧贴其下「备注:」，无网格
    """
    W, H = TPL_W, TPL_H
    HEADER_H, FOOT_TOP = TPL_HEADER_H, TPL_FOOT_TOP
    X0, X1 = TPL_XL, TPL_XR
    PLOT_TOP, PLOT_BOT = HEADER_H + 2, TPL_PLOT_BOT_LINE - 1
    PLOT_H = PLOT_BOT - PLOT_TOP
    PLOT_W = X1 - X0

    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    f_head = load_font(16)
    f_name = load_font(20)
    f_val = load_font(18)
    f_tick = load_font(16)
    f_fig = load_font(20)
    black = (0, 0, 0)
    dark = (32, 32, 32)

    # 外框：左右为 2px 黑竖线，顶边为浅灰、最底边为浅灰（同控最下面无黑色实线）
    d.line((0, 0, 0, H - 1), fill=black, width=2)
    d.line((W - 1, 0, W - 1, H - 1), fill=black, width=2)
    d.line((0, 0, W, 0), fill=(24, 24, 24), width=2)
    d.line((0, H - 2, W, H - 2), fill=(132, 132, 132), width=2)
    # 顶栏底线、绘图区底线（浅灰）、底部备注栏顶线（上浅灰 + 2px 黑）
    d.line((0, HEADER_H, W, HEADER_H), fill=black, width=2)
    d.line((X0 + 1, TPL_PLOT_BOT_LINE, X1 + 1, TPL_PLOT_BOT_LINE), fill=(132, 132, 132), width=2)
    d.line((0, FOOT_TOP, W, FOOT_TOP), fill=(132, 132, 132), width=1)
    d.line((0, FOOT_TOP + 1, W, FOOT_TOP + 1), fill=black, width=2)
    # 左右 Y 轴竖实线：至绘图区底线（X 轴）即止，不向下延伸到备注栏
    d.line((X0, HEADER_H, X0, TPL_PLOT_BOT_LINE + 1), fill=TPL_AXIS_GRAY, width=2)
    d.line((X1, HEADER_H, X1, TPL_PLOT_BOT_LINE + 1), fill=TPL_AXIS_GRAY, width=2)

    # 顶部试验信息栏（各字段固定位置，与同控一致）
    d.text((6, 4), f"试验名称: {TEST_NAME}", font=f_head, fill=black)
    d.text((460, 4), "试验地点:", font=f_head, fill=black)
    d.text((720, 4), f"试验时间:{header_time}", font=f_head, fill=black)
    d.text((2100, 4), "机组号:", font=f_head, fill=black)
    d.text((2350, 4), "图号:", font=f_head, fill=black)

    n = len(series)
    t0, t1 = float(t[0]), float(t[-1])

    band = PLOT_H / n  # 通道带高始终等分，与同控版式一致

    def px_of(time_s: float) -> float:
        return X0 + (time_s - t0) / (t1 - t0) * PLOT_W

    dz_kw = ("转差", "转速偏差", "频差", "转速差")
    y_off = PLOT_TOP
    for i, (cat, name, unit, v) in enumerate(series):
        yc = y_off + band * 0.5
        grid_px = band / 12.0  # 同控语义：每格 = 通道带高 / 12
        max_h = band * 0.86
        vmin, vmax = float(v.min()), float(v.max())
        p2p = max(vmax - vmin, 1e-9)
        mid = (vmin + vmax) / 2.0
        grid_val = choose_grid(p2p, name)
        scale = grid_px / grid_val
        if p2p * scale > max_h:
            scale = max_h / p2p
            grid_val = grid_px / scale
        # 死区图片专用：调整 Y 轴单格幅值而非通道带高——
        # 转差类通道单格幅值缩小为 1/4（同样像素代表更小物理量，曲线放大 4 倍）；
        # 其余通道单格幅值放大为 2 倍（曲线缩小 2 倍）。仅死区图片生效。
        if deadzone:
            is_speed = any(k in str(cat) or k in str(name) for k in dz_kw)
            grid_val = grid_val / 4.0 if is_speed else grid_val * 2.0
            scale = grid_px / grid_val
            if p2p * scale > max_h:
                scale = max_h / p2p
                grid_val = grid_px / scale
        ys = yc - (v - mid) * scale

        # 曲线（细黑线，按像素宽度降采样）
        step = max(1, len(t) // PLOT_W)
        pts = [(px_of(float(t[j])), float(ys[j])) for j in range(0, len(t), step)]
        if len(pts) > 1:
            d.line(pts, fill=dark, width=1)

        # 曲线与左 Y 轴交点（首采样点）：三角、通道名与右侧数值均锚定于此
        y_anchor = max(PLOT_TOP + 14, min(PLOT_BOT - 14, float(ys[0])))

        # 左 Y 轴：仅通道名 + 箭头（右对齐到竖线，无 min/max）
        w_name = d.textlength(name, font=f_name)
        d.text((X0 - 16 - w_name, y_anchor - 11), name, font=f_name, fill=black)
        d.polygon([(X0 - 14, y_anchor - 4), (X0 - 2, y_anchor),
                   (X0 - 14, y_anchor + 4)], fill=black)

        # 右 Y 轴：当前值 + 单格幅值
        d.text((X1 + 12, y_anchor - 18), f"{fmt_val(float(v[-1]))}{unit}", font=f_val, fill=black)
        d.text((X1 + 12, y_anchor + 7), f"{fmt_grid(grid_val)}{unit}", font=f_val, fill=black)
        y_off += band

    # 底部时间刻度（11 个，绝对时间，绘图区底线下方，与同控导出一致）
    ntick = 11
    for j in range(ntick):
        ts = t0 + (t1 - t0) * j / (ntick - 1)
        x = px_of(ts) + 16
        lbl = f"{r_time + ts:.3f}"
        w = d.textlength(lbl, font=f_tick)
        d.text((x - w / 2, TPL_PLOT_BOT_LINE + 8), lbl, font=f_tick, fill=black)
    d.text((W - 62, TPL_PLOT_BOT_LINE + 8), "t/s", font=f_tick, fill=black)
    # 底部备注栏：左下角紧贴栏顶线下方（与同控「图1:」同位置同字体）
    d.text((0, FOOT_TOP - 2), "备注:", font=f_fig, fill=black)

    im.save(out)


def process(path: Path) -> None:
    tk = TK2File(path)
    steps = tk.detect_two_steps()
    if not steps["complete"]:
        raise RuntimeError(
            f"{path.name}: 未检出两次阶跃（通道={steps['step_channel_name']}，"
            f"有效终点={steps['valid_end']}），请检查阈值或文件完整性"
        )
    t1, t2 = steps["first"]["time_s"], steps["second"]["time_s"]
    r_time, g_time = t1 - CUR_R_PRE_S, t2 + CUR_G_POST_S
    i0 = max(0, int(round(r_time * tk.sample_rate)))
    i1 = min(tk.points_per_channel, int(round(g_time * tk.sample_rate)))
    n_out = (i1 - i0) // PTS_PER_OUT
    t = np.arange(n_out) * (PTS_PER_OUT / tk.sample_rate)

    units = units_for(tk)
    series = []
    if SHOW_ALL_CHANNELS:
        # 按同控显示顺序列出全部数据列，左侧 Y 轴用 tk 文件原始通道名
        order = DISPLAY_ORDER_10 if tk.n_channels == 10 else range(tk.n_channels)
        for idx in order:
            name = tk.channel_names[idx]
            v = extract_channel(tk, idx, i0, i1, FILTER_BY_NAME.get(name, 16))
            series.append((name, name, units.get(name, ""), v))
    else:
        groups = load_groups()
        matched = match_channels(tk.channel_names, groups)
        for cat, idx, name in matched:
            v = extract_channel(tk, idx, i0, i1, FILTER_POINTS.get(cat, 1))
            series.append((cat, name, units.get(name, ""), v))

    OUT_PIC.mkdir(parents=True, exist_ok=True)
    OUT_DATA.mkdir(parents=True, exist_ok=True)
    pic = OUT_PIC / f"{path.stem}_C.BMP"
    xls = OUT_DATA / f"{path.stem}_C.xlsx"
    draw_picture(pic, path.stem, t, series, r_time, g_time, read_header_time(path))
    write_excel(xls, t, [(name, unit, v, cat) for cat, name, unit, v in series])
    print(f"{path.name}: t1={t1:.4f} t2={t2:.4f} 游标[{r_time:.4f},{g_time:.4f}] "
          f"通道{len(series)}={[name for _, name, _, _ in series]} -> {pic.name}, {xls.name} ({n_out}行)")


def main() -> int:
    args = [Path(a) for a in sys.argv[1:]]
    files = args if args else sorted(ROOT.glob("*.tk2"))
    if not files:
        print("未找到 .tk2 文件")
        return 1
    for p in files:
        process(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
