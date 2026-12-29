# -*- coding: utf-8 -*-
"""
TK2 原生数据文件解析与一次调频阶跃窗口提取
============================================
适配：北京同控 TK2.0 便携式电量记录分析仪 *.tk2

文件结构（实测 12 个 53,771,126 字节样本）：
  - 头部 0 ~ 11126：GBK 通道名、量程/零点、采样率等配置
  - 数据区 11126 ~ EOF：14 个模拟通道 × 1,920,000 个 int16（小端）
    通道顺序与头部第二段 232 字节详细配置表一致
  - 采样率：头部第一段 160 字节通道条目偏移 +150 的 uint16（样本为 6400 Hz）
  - 频差通道：AD 与转差近似线性，约 987 AD/(r/min)（由 ±4/6/8/9.2 标称档位校准）

仅依赖 Python 标准库，兼容用户本机 Python 3.11。
"""
from __future__ import annotations

import math
import re
import struct
from pathlib import Path

# 头部第二段详细配置表中的 14 个模拟通道名（与数据区顺序一致）
DEFAULT_CHANNELS = (
    "中压缸进汽压力", "中排压力", "调节级前压力", "汽包压力",
    "频差", "最后流量指令输", "一次调频理论响应", "机组功率",
    "高调加权指令", "高压调门位移反", "主汽门前压力", "高排压力",
    "主蒸汽流量", "总煤量",
)

# 频差通道名候选（用于自动识别"频差"或"转差"数据行）
STEP_KEYWORDS = ("转差", "频差", "转速偏差", "转速差", "频率偏差")
# 单位 AD / (r/min)；由 12 个标称档位样本校准
DEFAULT_AD_PER_RPM = 987.0
# 预置窗口（相对阶跃时刻 t0）
PRE_SECONDS = 20.0
POST_SECONDS = 90.0

# 文件头中 7500 点/块 × 256 块 = 1,920,000 点/通道
BLOCK_POINTS = 7500
BLOCKS_PER_CHANNEL = 256
POINTS_PER_CHANNEL = BLOCK_POINTS * BLOCKS_PER_CHANNEL


VALID_RATES = (800, 960, 1600, 1920, 3200, 3840, 6400, 7680,
               12800, 25600, 51200)


def _infer_layout(data: bytes) -> tuple[int, int, int]:
    """自适应定位 (数据区起点, 通道数, 每通道点数)。

    兼容已实测的两类 TK2 文件：
      - 旧批次：头 11126 字节、14 通道 × 1,920,000 int16、6400 Hz / 300 s
      - 新批次：头 9926 字节、10 通道 × 1,920,000 int16、6400 Hz / 300 s
    不再写死通道数或头部长度，以「数据区总长度 = 通道数 × 每通道点数 × 2」
    且起始采样平滑为准。
    """
    n = len(data)
    for off in range(8000, min(20000, n), 2):
        n_int16 = (n - off) // 2
        if n_int16 <= 0 or (n - off) % 2:
            continue
        for nch in range(1, 21):
            if n_int16 % nch:
                continue
            pts = n_int16 // nch
            # 允许末尾少量零填充/截断（如 1,919,967 点），同时避免把短片段误判为布局
            if not (1_900_000 <= pts <= 1_930_000):
                continue
            vals = struct.unpack_from("<100h", data, off)
            if all(500 < abs(v) < 32700 for v in vals):
                diffs = [abs(vals[i + 1] - vals[i]) for i in range(99)]
                if max(diffs) < 500:
                    return off, nch, pts
    # 回退：按 14 通道旧布局
    expected = 14 * POINTS_PER_CHANNEL * 2
    for off in range(8000, min(20000, n)):
        if (n - off) == expected:
            return off, 14, POINTS_PER_CHANNEL
    # 再回退：头部末尾零填充后首个非零（对齐偶数）
    for i in range(10000, n):
        if data[i]:
            off = i if i % 2 == 0 else i + 1
            n_int16 = (n - off) // 2
            return off, 14, n_int16 // 14
    raise ValueError("未找到数据区")


def _read_sample_rate(data: bytes, data_offset: int) -> float:
    """读取采样率：优先头部详细配置表中的 float32（每 232 字节重复），
    再回退旧格式的 uint16 条目字段。"""
    # 新格式：通道条目 +100 处 float32 = 6400.0，按 232 字节重复
    for off in range(6000, min(data_offset, 12000)):
        v = struct.unpack_from("<f", data, off)[0]
        if v in VALID_RATES and off + 232 + 4 <= data_offset:
            if struct.unpack_from("<f", data, off + 232)[0] == v:
                return float(v)
    # 旧格式：头部第一段条目 +150 处 uint16，按 160 字节重复
    for off in range(700, 3000):
        if off + 2 > len(data):
            break
        v = struct.unpack_from("<H", data, off)[0]
        if v in VALID_RATES:
            if off + 160 + 2 <= len(data) and struct.unpack_from("<H", data, off + 160)[0] == v:
                return float(v)
    return 6400.0


def _clean_channel_name(seg: bytes) -> str | None:
    """从 232 字节通道条目头部提取干净的 GBK 通道名，跳过乱码头。"""
    z = seg.find(b"\x00")
    b = seg[:z] if z >= 0 else seg
    for i in range(min(len(b) - 1, 20)):
        w = (b[i] << 8) | b[i + 1]
        # GBK 一级汉字区，过滤前缀乱码字节
        if 0xB0A1 <= w <= 0xD7F9:
            txt = b[i:].decode("gbk", errors="ignore")
            m = re.match(r"^[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9%/\-]{1,19}", txt)
            if m:
                name = m.group()
                if name not in ("通道", "长期使用"):
                    return name
    return None


def _read_channel_names(data: bytes, data_offset: int, n_channels: int) -> list[str]:
    """在头部第二段（GBK，每 232 字节一条）按步长 232 扫描连续通道名。"""
    best: list[str] = []
    for base in range(6000, min(data_offset, 11000)):
        seq: list[str] = []
        for o in range(base, data_offset - 24, 232):
            name = _clean_channel_name(data[o:o + 40])
            if not name:
                break
            seq.append(name)
        if len(seq) > len(best):
            best = seq
        if len(best) >= n_channels:
            break
    if len(best) >= n_channels:
        return best[:n_channels]
    return list(DEFAULT_CHANNELS[:n_channels])


class TK2File:
    """单个 .tk2 文件的只读解析对象。"""

    def __init__(self, path: str | Path, sample_rate: float | None = None):
        self.path = Path(path)
        with open(self.path, "rb") as f:
            raw = f.read()
        self.size = len(raw)
        self.data_offset, self.n_channels, self.points_per_channel = _infer_layout(raw)
        self.sample_rate = float(sample_rate) if sample_rate else _read_sample_rate(raw, self.data_offset)
        self.channel_names = _read_channel_names(raw, self.data_offset, self.n_channels)
        self._raw = memoryview(raw)
        self._cache: dict[int, list[int]] = {}

    def channel(self, index: int) -> list[int]:
        """返回指定通道全部 int16 原始采样值（只解码一次）。"""
        if index < 0 or index >= self.n_channels:
            raise IndexError(f"通道索引越界：{index}（共 {self.n_channels} 通道）")
        if index not in self._cache:
            off = self.data_offset + index * self.points_per_channel * 2
            self._cache[index] = list(
                struct.unpack_from("<%dh" % self.points_per_channel, self._raw, off)
            )
        return self._cache[index]

    def find_step_channel(self) -> int:
        """自动定位"频差"或"转差"数据行。"""
        for kw in STEP_KEYWORDS:
            for i, name in enumerate(self.channel_names):
                if kw in name:
                    return i
        # 兜底：按基线特征（17736 附近且存在显著阶跃）查找
        for i in range(self.n_channels):
            vals = self.channel(i)
            seg = vals[:5000]
            base = sum(seg) / len(seg)
            if 17000 < base < 18500:
                return i
        return 4

    def effective_end(self, vals: list[int], head: int = 1000) -> int:
        """估计通道有效数据终点：进入长常数填充段之前的位置。"""
        step = 1000
        n = len(vals)
        run = 0
        base = sum(vals[:head]) / head
        for i in range(0, n - step, step):
            seg = vals[i:i + step]
            mn, mx = min(seg), max(seg)
            mean = sum(seg) / step
            if mx - mn <= 2 and abs(mean - base) > 100:
                run += 1
                if run >= 5:
                    return min(n, max(0, i - (run - 1) * step))
            else:
                run = 0
        return n

    def detect_step(self, vals: list[int] | None = None, *, threshold_ad: float = 1500.0):
        """识别第一个有效阶跃时刻（忽略录波开头初始化瞬态与末尾恢复跳变）。

        返回 dict：
          index        阶跃时刻点索引 t0（阶跃后第一个采样点）
          time_s       t0 对应的秒数（相对录波起点）
          pre_ad       阶跃前基线 AD
          post_ad      阶跃后平台 AD
          delta_ad     阶跃幅值 AD（post - pre）
          amplitude_rpm 换算后的转差幅值（r/min，正值对应频差 AD 下降）
          valid_end    有效数据终点
        """
        step_ch = self.find_step_channel()
        if vals is None:
            vals = self.channel(step_ch)
        end = min(self.effective_end(vals), len(vals))
        if end < 4000:
            end = len(vals)
        win = 20
        prefix = [0] * (end + 1)
        for i in range(end):
            prefix[i + 1] = prefix[i] + vals[i]

        # 跳变候选：跳过开头 2000 点（约 0.3s 的采集初始化）
        raw_hits: list[tuple[int, float]] = []
        for i in range(2000, end - win, 10):
            a = (prefix[i] - prefix[i - win]) / win
            b = (prefix[i + win] - prefix[i]) / win
            diff = b - a
            if abs(diff) >= threshold_ad:
                raw_hits.append((i, diff))
        if not raw_hits:
            return None
        # 合并相邻候选（同一次阶跃过渡）
        groups: list[list[tuple[int, float]]] = [[raw_hits[0]]]
        for i, d in raw_hits[1:]:
            if i - groups[-1][-1][0] <= 400:
                groups[-1].append((i, d))
            else:
                groups.append([(i, d)])

        # 取第一个「前后均有稳定平台」的显著跳变
        chosen = None
        for g in groups:
            center = g[len(g) // 2][0]
            lo, hi = max(2000, center - 300), min(end - 1000, center + 300)
            pre = (prefix[lo - win] - prefix[lo - 2 * win]) / win
            post = (prefix[hi + win] - prefix[hi]) / win
            if abs(post - pre) < threshold_ad:
                continue
            # 平台稳定性：前/后 1000 点极差应较小
            pre_span = max(vals[lo - 1000:lo]) - min(vals[lo - 1000:lo])
            post_span = max(vals[hi:hi + 1000]) - min(vals[hi:hi + 1000])
            if pre_span > 400 or post_span > 400:
                continue
            chosen = (lo, hi, pre, post)
            break
        if chosen is None:
            return None

        lo, hi, pre, post = chosen
        mid = (pre + post) / 2.0
        direction = 1 if post > pre else -1
        idx = lo
        for i in range(lo, hi):
            if direction * (vals[i] - mid) >= 0:
                idx = i
                break
        # 基线 / 平台均值（排除过渡段）
        pre_base = sum(vals[max(0, idx - 2000):max(1, idx - 200)]) / min(1800, idx)
        post_end = min(end, idx + 2000)
        post_base = sum(vals[idx + 200:post_end]) / max(1, post_end - idx - 200)
        delta = post_base - pre_base
        return {
            "index": idx,
            "time_s": idx / self.sample_rate,
            "pre_ad": pre_base,
            "post_ad": post_base,
            "delta_ad": delta,
            "amplitude_rpm": -delta / DEFAULT_AD_PER_RPM,
            "valid_end": end,
            "step_channel": step_ch,
            "step_channel_name": self.channel_names[step_ch],
        }

    def detect_two_steps(self, vals: list[int] | None = None, *,
                         threshold_ad: float = 1500.0, min_gap_s: float = 3.0):
        """识别「转差 / 频差 / 转速偏差」通道的第一次与第二次阶跃时刻。

        通常第一次为施加转差阶跃，第二次为阶跃结束（恢复）。
        返回 dict：
          steps    [第一次, 第二次]，每项含 index / time_s / pre_ad / post_ad /
                   delta_ad / amplitude_rpm
          first / second  等价于 steps[0] / steps[1]（不足时为 None）
          complete         是否检出两次阶跃
        """
        step_ch = self.find_step_channel()
        if vals is None:
            vals = self.channel(step_ch)
        end = min(self.effective_end(vals), len(vals))
        if end < 4000:
            end = len(vals)
        win = 20
        prefix = [0] * (end + 1)
        for i in range(end):
            prefix[i + 1] = prefix[i] + vals[i]

        raw_hits: list[tuple[int, float]] = []
        for i in range(2000, end - win, 10):
            a = (prefix[i] - prefix[i - win]) / win
            b = (prefix[i + win] - prefix[i]) / win
            diff = b - a
            if abs(diff) >= threshold_ad:
                raw_hits.append((i, diff))
        if not raw_hits:
            return {"step_channel": step_ch, "step_channel_name": self.channel_names[step_ch],
                    "valid_end": end, "steps": [], "first": None, "second": None,
                    "complete": False}

        groups: list[list[tuple[int, float]]] = [[raw_hits[0]]]
        for i, d in raw_hits[1:]:
            if i - groups[-1][-1][0] <= 400:
                groups[-1].append((i, d))
            else:
                groups.append([(i, d)])

        steps: list[dict] = []
        min_gap = int(min_gap_s * self.sample_rate)
        for g in groups:
            center = g[len(g) // 2][0]
            lo, hi = max(2000, center - 300), min(end - 1000, center + 300)
            pre = (prefix[lo - win] - prefix[lo - 2 * win]) / win
            post = (prefix[hi + win] - prefix[hi]) / win
            if abs(post - pre) < threshold_ad:
                continue
            # 前后平台稳定性
            pre_span = max(vals[lo - 1000:lo]) - min(vals[lo - 1000:lo])
            post_span = max(vals[hi:hi + 1000]) - min(vals[hi:hi + 1000])
            if pre_span > 400 or post_span > 400:
                continue
            mid = (pre + post) / 2.0
            direction = 1 if post > pre else -1
            idx = lo
            for i in range(lo, hi):
                if direction * (vals[i] - mid) >= 0:
                    idx = i
                    break
            pre_base = sum(vals[max(0, idx - 2000):max(1, idx - 200)]) / min(1800, idx)
            post_end = min(end, idx + 2000)
            post_base = sum(vals[idx + 200:post_end]) / max(1, post_end - idx - 200)
            delta = post_base - pre_base
            if abs(delta) < threshold_ad:
                continue
            if steps and idx - steps[-1]["index"] < min_gap:
                continue
            steps.append({
                "index": idx,
                "time_s": idx / self.sample_rate,
                "pre_ad": pre_base,
                "post_ad": post_base,
                "delta_ad": delta,
                "amplitude_rpm": -delta / DEFAULT_AD_PER_RPM,
            })
            if len(steps) >= 2:
                break
        return {
            "step_channel": step_ch,
            "step_channel_name": self.channel_names[step_ch],
            "valid_end": end,
            "steps": steps,
            "first": steps[0] if len(steps) > 0 else None,
            "second": steps[1] if len(steps) > 1 else None,
            "complete": len(steps) >= 2,
        }

    def window_between(self, first_index: int, second_index: int,
                       pre_s: float = 10.0, post_s: float = 10.0,
                       channels: list[int] | None = None):
        """截取 [第一次阶跃 - pre_s, 第二次阶跃 + post_s] 的时间窗口。

        times 以第一次阶跃时刻为 0 基准；第二次阶跃相对时刻为
        (second_index - first_index) / sample_rate。
        """
        fs = self.sample_rate
        start = first_index - int(round(pre_s * fs))
        end = second_index + int(round(post_s * fs))
        times = [(i - first_index) / fs for i in range(start, end + 1)]
        if channels is None:
            channels = list(range(self.n_channels))
        out: dict[int, list[float | None]] = {}
        for ch in channels:
            vals = self.channel(ch)
            n = len(vals)
            out[ch] = [float(vals[i]) if 0 <= i < n else None for i in range(start, end + 1)]
        return {
            "start_index": start,
            "end_index": end,
            "t1_index": first_index,
            "t2_index": second_index,
            "t1_rel": 0.0,
            "t2_rel": (second_index - first_index) / fs,
            "fs": fs,
            "times": times,
            "data": out,
        }

    def window(self, t0_index: int, pre_s: float = PRE_SECONDS,
               post_s: float = POST_SECONDS, channels: list[int] | None = None):
        """截取 [t0 - pre_s, t0 + post_s] 共 (pre+post) 秒的数据窗口。

        返回 dict：
          start_index, end_index, t0_index, times (相对 t0 的秒列表),
          data {通道索引: int16 列表}（超出有效范围填 None）
        """
        fs = self.sample_rate
        n_pre = int(round(pre_s * fs))
        n_post = int(round(post_s * fs))
        start = t0_index - n_pre
        end = t0_index + n_post
        count = end - start + 1
        times = [(i - t0_index) / fs for i in range(start, end + 1)]
        if channels is None:
            channels = list(range(self.n_channels))
        out: dict[int, list[float | None]] = {}
        for ch in channels:
            vals = self.channel(ch)
            n = len(vals)
            out[ch] = [float(vals[i]) if 0 <= i < n else None for i in range(start, end + 1)]
        return {
            "start_index": start,
            "end_index": end,
            "t0_index": t0_index,
            "fs": fs,
            "times": times,
            "data": out,
        }


def analyze_folder(folder: str | Path, sample_rate: float | None = None):
    """批量分析文件夹内所有 .tk2 文件，返回 [(文件名, TK2File, step_info), ...]。"""
    results = []
    for p in sorted(Path(folder).glob("*.tk2")):
        if p.name.startswith("~$"):
            continue
        try:
            tk = TK2File(p, sample_rate=sample_rate)
            step = tk.detect_step()
            results.append((p.name, tk, step))
        except Exception as exc:  # noqa: BLE001
            results.append((p.name, None, str(exc)))
    return results


if __name__ == "__main__":
    import sys
    folder = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\bin\Desktop\一次调频"
    print("采样率来源：头部通道条目 +150 (uint16)")
    for name, tk, step in analyze_folder(folder):
        if tk is None:
            print(f"{name:12s} ERROR: {step}")
            continue
        if step is None:
            print(f"{name:12s} 未检出阶跃 (fs={tk.sample_rate:g})")
            continue
        print(f"{name:12s} fs={tk.sample_rate:g} Hz  通道={tk.channel_names[step['step_channel']]:8s} "
              f"t0=#{step['index']:7d} ({step['time_s']:7.2f}s)  "
              f"AD {step['pre_ad']:8.1f}->{step['post_ad']:8.1f} "
              f"Δ={step['delta_ad']:8.1f}  转差={step['amplitude_rpm']:+6.2f} r/min  "
              f"有效终点=#{step['valid_end']}")
