"""SF6 气体密度继电器校准证书：模板填充 + 合并为单文件。

数据源为 output/sf6_records.json（由 sf6_extractor 从 PDF 提取）。
本版本**不依赖 tencent-docx / editor_sdk**，仅用纯标准库直接操作 docx 的
OOXML（zipfile + minidom），因此任意 python 都能运行，无需 token 或服务。

关键规则：
1. 若某设定点（闭锁1/闭锁2）无数据，则相关数据格统一填入 "-"。
2. 设定点偏差计算口径（用户 2026-12-20 确认）：
   - 偏差升压 = 动作值升压实际值（保留三位小数前的原始值） - 设定值
   - 偏差降压 = 动作值降压实际值 - 设定值
   - 切换差   = 偏差升压 - 偏差降压（四位小数）
3. 合并单元格（vMerge continue）由 restart 行承载内容，续行不写。
4. 证书编号格式 No.RY-YYYY-Znnn：年份与起始值运行时输入，按证书数量递增；
   封面 1 处 + 两页页脚 2 处同步替换。页脚用制表位固定页码位置，
   编号长度变化时“第 X 页 共2页”不被挤动。
5. 委托单位由用户输入（黑体三号加粗）；校准/审核/批准人从名字文件夹
   选择后替换对应签名图片（rId5/6/7）。名单运行时扫描，可随时更新。
6. 合并报告命名：SF6气体密度继电器校验检测报告-{委托单位}-{校准日期ISO}.docx；
   两份单独证书仍按测点位置命名。
7. 最大示值误差（表1 列5，用户 2026-12-21 确认）：
   = max(|轻敲后被检仪表示值升压 - 标准值|, |轻敲后被检仪表示值降压 - 标准值|)，
   保留三位小数；标准值即标准器的压力值。
"""
from __future__ import annotations

import json
import re
import sys
import zipfile
from datetime import date
from pathlib import Path
from xml.dom import minidom

# 与 生成证书.py 一致：打包后输出到 exe 所在目录的 output，源码运行时为脚本目录
_APP_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
BASE = _APP_DIR / "output"
from portable import find as _res_find  # noqa: E402

# 模板 v2（2026-12-21 起）：封面布局重排，取消了「委托单位/校准日期/证书编号」
# 栏；出厂编号从封面挪到样品信息表（表0行2列1）；只剩页脚 2 处报告编号。
TPL = _res_find(
    "SF6气体密度继电器校验报告模板-1.docx",
    Path(r"C:\Users\bin\Desktop\SF6\SF6气体密度继电器校验报告模板-1.docx"),
)
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

MISSING = "-"
INDICATED_DELTA = {"NLⅡ-05": -0.001, "NLⅡ-03": 0.001}
TPL_CAL_DATE = "2026年11月13日"
TPL_APPROVE_DATE = "2026年11月15日"
TPL_SERIAL_RUNS = ("28", "Φ", "DTIW")  # 封面对应 w:t 序列
TPL_CERT_NO = "RY-2026-Z279"  # 封面 1 处 + 两页页脚 2 处
DEFAULT_CERT_START = "279"

# ---- 新增：委托单位 / 签名图片 ----
TPL_COMMISSION = "国能（泉州）热电有限公司"  # 模板委托单位占位值
PEOPLE_DIR = _res_find("名字", Path(r"D:\生产工具平台\签名日期生成\名字"))  # 签名图片名单目录
PERSON_IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}  # 支持的人名图片格式
# 签名位置 -> (document.xml.rels 中的 rId, 模板 media 文件名)
# 注意：模板「批准人」栏原本有两个重叠的图位——rId7 为嵌入式(inline)签名图，
# rId8 为浮动(anchor)图且盖在 rId7 上（模板里是「程功」）。为避免两张重叠，
# 生成时会删除 rId8 浮动图，只保留 rId7 一张，并把 rId7 替换为用户所选签名。
# rId 允许传字符串（单个）或元组（多个）。
SIGNATURE_SLOTS = {
    "calibrator": ("rId5", "word/media/image1.png"),  # 校准人员
    "reviewer": ("rId6", "word/media/image2.jpeg"),   # 审核人员
    "approver": ("rId7", "word/media/image3.jpeg"),   # 批准人（单图位，rId8 浮动图另删）
}
# 人员标签（用于界面/提示）
SIGNATURE_LABELS = {
    "calibrator": "校准人员",
    "reviewer": "审核人员",
    "approver": "批准人",
}


def scan_people(people_dir: Path = PEOPLE_DIR) -> list[str]:
    """扫描名字文件夹，返回人名列表（图片文件名去扩展名，按名称排序）。

    人员名单以后可能变动，每次运行界面时调用本函数即可拿到最新名单。

    Args:
        people_dir: 签名图片目录，默认 PEOPLE_DIR。
    Returns:
        人名列表（已排序）；目录不存在或无图片时返回空列表。
    """
    if not people_dir.is_dir():
        return []
    names = [
        p.stem for p in people_dir.iterdir()
        if p.is_file() and p.suffix.lower() in PERSON_IMG_EXTS
    ]
    return sorted(names)


def person_image(name: str, people_dir: Path = PEOPLE_DIR) -> Path | None:
    """按人名返回对应的签名图片路径（忽略扩展名大小写）。"""
    if not people_dir.is_dir():
        return None
    for p in people_dir.iterdir():
        if p.is_file() and p.suffix.lower() in PERSON_IMG_EXTS and p.stem == name:
            return p
    return None


def cn_date(iso: str) -> str:
    """把 ISO 日期 YYYY-MM-DD 转为模板格式 YYYY年M月D日（月/日不补零）。

    Args:
        iso: 形如 "2026-12-20" 的日期字符串。
    Returns:
        形如 "2026年12月20日" 的中文日期。
    Raises:
        ValueError: 日期格式非法或不是有效日期。
    """
    y, m, d = (int(x) for x in iso.split("-"))
    date(y, m, d)  # 校验合法日期（会抛 ValueError）
    return f"{y}年{m}月{d}日"


def parse_cert_year(raw: str) -> str:
    """校验证书编号年份，必须为 4 位数字。"""
    value = raw.strip()
    if len(value) != 4 or not value.isdigit():
        raise ValueError("年份需为 4 位数字，例如 2026")
    return value


def parse_cert_start(raw: str) -> str:
    """校验并规范化起始值，返回纯数字串（保留前导零位数）。

    接受 279 / Z279 / z279；返回 "279"。保留输入位数是为了让 Z0279
    这样的编号继续生成 Z0280，而不是 Z280。
    """
    value = raw.strip()
    if value.upper().startswith("Z"):
        value = value[1:].strip()
    if not value.isdigit() or int(value) < 0:
        raise ValueError("起始值需为数字或 Z+数字，例如 279 或 Z279")
    return value


def cert_no(year: str, start: str, index: int) -> str:
    """按起始值和序号生成证书编号主体（不含封面的 No. 前缀）。"""
    digits = parse_cert_start(start)
    seq = str(int(digits) + index).zfill(len(digits))
    return f"RY-{year}-Z{seq}"


def prompt_cert_info(default_year: str | None = None) -> tuple[str, str]:
    """交互式读取证书编号年份与起始值。"""
    year_default = default_year or str(date.today().year)
    while True:
        raw = input(f"请输入证书编号年份（4位，直接回车用 {year_default}）：").strip()
        value = raw or year_default
        try:
            year = parse_cert_year(value)
            break
        except ValueError as exc:
            print(f"  {exc}，请重新输入。")

    while True:
        raw = input(
            f"请输入证书编号起始值（如 279 或 Z279，直接回车用 {DEFAULT_CERT_START}）："
        ).strip()
        value = raw or DEFAULT_CERT_START
        try:
            start = parse_cert_start(value)
            break
        except ValueError as exc:
            print(f"  {exc}，请重新输入。")
    return year, start


def fmt(value: float, digits: int) -> str:
    """按指定小数位格式化数值。"""
    return f"{value:.{digits}f}"


def _child_elements(node, tag: str) -> list:
    """取直接子元素中标签名匹配 tag 的节点。"""
    return [c for c in node.childNodes if c.nodeType == 1 and c.tagName == tag]


class DocxEditor:
    """在 word/document.xml 上做单元格/文本替换（纯标准库）。

    保留 OOXML 其余部件不变：打开 zip -> 改 document.xml -> 重新打包。
    所有写操作都作用在内存 DOM 上，最后 save() 一次性落盘。
    """

    def __init__(self, src: Path) -> None:
        self.src = src
        with zipfile.ZipFile(src) as z:
            self._infos = z.infolist()
            self._parts = {i.filename: z.read(i.filename) for i in self._infos}
        self.dom = minidom.parseString(self._parts["word/document.xml"])
        self._tables = self.dom.getElementsByTagNameNS(W_NS, "tbl")

    # ---- 文本工具 ----
    @staticmethod
    def _runs(node) -> list:
        """返回节点下所有 w:t（递归）。"""
        return node.getElementsByTagNameNS(W_NS, "t")

    @staticmethod
    def _set_single_text(tc, text: str):
        """把单元格文本写入其 w:t：首节点写全部文本，其余清空。

        单元格内通常已有一个 w:t；若为合并续行（无 w:t），则新建
        w:r/w:t。这样既保留原格式，又能覆盖 restart 行内容。

        Returns:
            承载文本的那个 w:r 元素（供调用方进一步设置字体/字号）。
        """
        ts = tc.getElementsByTagNameNS(W_NS, "t")
        if ts:
            if ts[0].firstChild is not None:
                ts[0].firstChild.nodeValue = text
            else:
                ts[0].appendChild(tc.ownerDocument.createTextNode(text))
            for t in ts[1:]:
                if t.firstChild is not None:
                    t.firstChild.nodeValue = ""
            run = ts[0].parentNode
            while run is not None and run.nodeType == 1 and run.tagName != "w:r":
                run = run.parentNode
            return run
        else:
            # 无 w:t：在第一个 w:p 下新建带命名空间的 w:r/w:t
            # 用 createElementNS 才能保证后续 getElementsByTagNameNS 可检索
            doc = tc.ownerDocument
            ps = [c for c in tc.childNodes if c.nodeType == 1 and c.tagName == "w:p"]
            if not ps:
                p = doc.createElementNS(W_NS, "w:p")
                tc.appendChild(p)
            else:
                p = ps[0]
            r = doc.createElementNS(W_NS, "w:r")
            t = doc.createElementNS(W_NS, "w:t")
            t.appendChild(doc.createTextNode(text))
            r.appendChild(t)
            p.appendChild(r)
            return r

    def set_cell(
        self,
        table_idx: int,
        row: int,
        col: int,
        text: str,
        *,
        font: str | None = None,
        sz_half_pt: int | None = None,
    ) -> None:
        """按逻辑坐标（0-based）设置单元格文本，可选覆盖字体/字号。

        Args:
            table_idx: 表格序号（0-based）。
            row: 行号（0-based，数据行）。
            col: 列号（0-based，逻辑列；含合并单元格展开后的列）。
            text: 目标文本。
            font: 字体名（同时写 ascii/hAnsi/eastAsia/cs）；None 表示保留模板默认。
            sz_half_pt: 字号半磅（如小四=24）；None 表示保留模板默认。
        """
        tbl = self._tables[table_idx]
        rows = tbl.getElementsByTagNameNS(W_NS, "tr")
        tcs = rows[row].getElementsByTagNameNS(W_NS, "tc")
        # 模板数据行均为 7 个 tc 无合并；若不足则退化为按物理 col 取
        idx = min(col, len(tcs) - 1)
        tc = tcs[idx]
        run = self._set_single_text(tc, text)
        if (font is not None or sz_half_pt is not None) and run is not None:
            # 直接给承载文本的 run 设字体/字号，避免二次查找命名空间节点
            self._set_run_font(run, font=font, sz_half_pt=sz_half_pt)

    def replace_join(
        self,
        old: str,
        new: str,
        *,
        limit: int = 1,
        font: str | None = None,
        bold: bool | None = None,
        sz_half_pt: int | None = None,
    ) -> int:
        """把文本 old 替换为 new，兼容 old 被拆成多个 w:t（run）的情况。

        逐个段落处理：段落内 w:t 拼接后若含 old，则把该段落文本整体
        重算并写回其首个 w:t，清空同段落其余 w:t。只动命中段落，
        其余段落一字不改。可选地把命中段落的首个 run 设为指定字体，
        用于封面出厂编号/日期等要求 Times New Roman 加粗三号的栏位。

        Args:
            old: 原文本（可能跨 run）。
            new: 新文本。
            limit: 最多替换的段落数。
            font: 字体名（如 "Times New Roman"）；None 表示不改动字体。
            bold: True/False 设置加粗；None 表示不改动。
            sz_half_pt: 字号（半磅，三号=32）；None 表示不改动。
        Returns:
            实际替换处数。
        """
        count = 0
        for p in self.dom.getElementsByTagNameNS(W_NS, "p"):
            if count >= limit:
                break
            ts = p.getElementsByTagNameNS(W_NS, "t")
            if not ts:
                continue
            texts = [t.firstChild.nodeValue if t.firstChild else "" for t in ts]
            joined = "".join(texts)
            if old not in joined:
                continue
            merged = joined.replace(old, new, 1)
            # 写回：首 run 承载全部文本，其余清空
            if ts[0].firstChild is not None:
                ts[0].firstChild.nodeValue = merged
            else:
                ts[0].appendChild(self.dom.createTextNode(merged))
            for t in ts[1:]:
                if t.firstChild is not None:
                    t.firstChild.nodeValue = ""
            # 设置字体：找到首个 w:t 所属的 run，改其 rPr
            if font is not None or bold is not None or sz_half_pt is not None:
                run = ts[0].parentNode
                while run is not None and run.nodeType == 1 and run.tagName != "w:r":
                    run = run.parentNode
                if run is not None:
                    self._set_run_font(run, font=font, bold=bold, sz_half_pt=sz_half_pt)
            count += 1
        return count

    def replace_runs(self, old: str, new: str, limit: int | None = None) -> int:
        """只替换 old 覆盖到的 w:t，保留同段落其他 run 的文字和格式。

        与 replace_join 不同：不把整段文字塞进首个 run。适用于
        “报告编号 + 页码”混排的页脚段落，避免页码格式被合并破坏。
        """
        count = 0
        for p in self.dom.getElementsByTagNameNS(W_NS, "p"):
            if limit is not None and count >= limit:
                break
            tnodes = p.getElementsByTagNameNS(W_NS, "t")
            if not tnodes:
                continue
            texts = [t.firstChild.nodeValue if t.firstChild else "" for t in tnodes]
            joined = "".join(texts)
            pos = joined.find(old)
            while pos >= 0:
                pieces: list[tuple[int, int, int]] = []
                cursor = 0
                for i, txt in enumerate(texts):
                    start, end = cursor, cursor + len(txt)
                    if end > pos and start < pos + len(old):
                        pieces.append(
                            (i, max(start, pos) - start, min(end, pos + len(old)) - start)
                        )
                    cursor = end

                if pieces:
                    first_i, first_a, first_b = pieces[0]
                    if len(pieces) == 1:
                        merged = texts[first_i][:first_a] + new + texts[first_i][first_b:]
                    else:
                        merged = texts[first_i][:first_a] + new
                    self._set_t(tnodes[first_i], merged)
                    texts[first_i] = merged

                    for i, _a, _b in pieces[1:-1]:
                        self._set_t(tnodes[i], "")
                        texts[i] = ""

                    last_i, _last_a, last_b = pieces[-1]
                    if len(pieces) > 1:
                        suffix = texts[last_i][last_b:]
                        self._set_t(tnodes[last_i], suffix)
                        texts[last_i] = suffix

                    count += 1
                    if limit is not None and count >= limit:
                        break

                joined = "".join(texts)
                search_from = pos + len(new) if pieces else pos + len(old)
                pos = joined.find(old, search_from)
        return count

    def _content_right_edge(self) -> int:
        """计算正文区右边界（twips）= 页面宽度 - 左右页边距。"""
        sect = self.dom.getElementsByTagNameNS(W_NS, "sectPr")
        if not sect:
            return 8924  # 模板默认值，见 sectPr: 11906 - 1491*2
        sect = sect[-1]
        pg = sect.getElementsByTagNameNS(W_NS, "pgSz")
        mar = sect.getElementsByTagNameNS(W_NS, "pgMar")
        if not pg or not mar:
            return 8924
        width = int(pg[0].getAttributeNS(W_NS, "w"))
        left = int(mar[0].getAttributeNS(W_NS, "left"))
        right = int(mar[0].getAttributeNS(W_NS, "right"))
        return width - left - right

    def add_footer_tabs(self) -> int:
        """给两处页脚加右对齐制表位，让“第 X 页 共2页”整体贴最右侧。

        编号后插入一个右对齐制表位（正文右边界）：从“第”到段末的
        “第 X 页 共2页”作为整体右对齐；“页”与“共”之间恢复普通空格，
        确保页码文字连在一起。编号长度变化不影响整体位置。

        Returns:
            处理的页脚段落数。
        """
        right_edge = self._content_right_edge()
        count = 0
        for p in self.dom.getElementsByTagNameNS(W_NS, "p"):
            text = "".join(
                t.firstChild.nodeValue if t.firstChild else ""
                for t in p.getElementsByTagNameNS(W_NS, "t")
            )
            if not text.startswith("报告编号：") or "RY-" not in text:
                continue

            runs = p.getElementsByTagNameNS(W_NS, "r")
            page_spacer = None   # 编号与“第”之间的空格 run
            total_spacer = None  # “页”与“共”之间的空格 run
            for i, run in enumerate(runs[:-1]):
                value = "".join(
                    t.firstChild.nodeValue if t.firstChild else ""
                    for t in run.getElementsByTagNameNS(W_NS, "t")
                )
                next_value = "".join(
                    t.firstChild.nodeValue if t.firstChild else ""
                    for t in runs[i + 1].getElementsByTagNameNS(W_NS, "t")
                )
                if not (value and value.strip() == ""):
                    continue
                if next_value.startswith("第"):
                    page_spacer = run
                elif next_value.startswith("共"):
                    total_spacer = run
            if page_spacer is None or total_spacer is None:
                continue

            # pPr/tabs 必须排在 w:spacing 之前；只保留一个右对齐制表位
            pprs = [
                c for c in p.childNodes
                if c.nodeType == 1 and c.tagName == "w:pPr"
            ]
            if pprs:
                ppr = pprs[0]
            else:
                ppr = self.dom.createElement("w:pPr")
                p.insertBefore(ppr, p.firstChild)

            tabs_nodes = [
                c for c in ppr.childNodes
                if c.nodeType == 1 and c.tagName == "w:tabs"
            ]
            if tabs_nodes:
                tabs = tabs_nodes[0]
                for child in list(tabs.childNodes):
                    tabs.removeChild(child)
            else:
                tabs = self.dom.createElement("w:tabs")
                spacing = [
                    c for c in ppr.childNodes
                    if c.nodeType == 1 and c.tagName == "w:spacing"
                ]
                if spacing:
                    ppr.insertBefore(tabs, spacing[0])
                else:
                    ppr.appendChild(tabs)

            # 只用右对齐制表位：把“第 X 页 共2页”整段推到右边距
            stop = self.dom.createElement("w:tab")
            stop.setAttributeNS(W_NS, "w:val", "right")
            stop.setAttributeNS(W_NS, "w:pos", str(right_edge))
            tabs.appendChild(stop)

            # 编号后的空格 run 换成制表符，使整段页码触发右对齐
            page_tnodes = page_spacer.getElementsByTagNameNS(W_NS, "t")
            for t in page_tnodes:
                self._set_t(t, "")
            page_spacer.insertBefore(
                self.dom.createElement("w:tab"),
                page_tnodes[0] if page_tnodes else None,
            )

            # “页”与“共”之间恢复为普通空格，让页码文字连在一起
            total_tnodes = total_spacer.getElementsByTagNameNS(W_NS, "t")
            if total_tnodes:
                self._set_t(total_tnodes[0], " ")
                for extra in total_tnodes[1:]:
                    self._set_t(extra, "")

            # 去掉“共2页”尾部空格，避免整段被空格顶离右边距
            for run in runs:
                run_text = "".join(
                    t.firstChild.nodeValue if t.firstChild else ""
                    for t in run.getElementsByTagNameNS(W_NS, "t")
                )
                if run_text.startswith("共"):
                    run_ts = run.getElementsByTagNameNS(W_NS, "t")
                    if run_ts and run_ts[-1].firstChild is not None:
                        self._set_t(run_ts[-1], run_ts[-1].firstChild.nodeValue.rstrip())
                    break

            count += 1
        return count

    @staticmethod
    def _set_t(tnode, value: str) -> None:
        """写入 w:t 的文本内容，节点为空时补建文本节点。"""
        if tnode.firstChild is not None:
            tnode.firstChild.nodeValue = value
        else:
            tnode.appendChild(tnode.ownerDocument.createTextNode(value))

    @staticmethod
    def _set_run_font(
        run,
        *,
        font: str | None = None,
        bold: bool | None = None,
        sz_half_pt: int | None = None,
    ) -> None:
        """设置 run 的字体/加粗/字号，操作其 w:rPr（不存在则创建）。

        Args:
            run: w:r 元素节点。
            font: 字体名；同时写入 ascii/hAnsi/eastAsia/cs，确保中英文一致。
            bold: True 加粗 / False 取消；None 不动。
            sz_half_pt: 字号（半磅，如三号=32）；同时写 w:sz 与 w:szCs。
        """
        doc = run.ownerDocument
        rprs = [c for c in run.childNodes if c.nodeType == 1 and c.tagName == "w:rPr"]
        if rprs:
            rpr = rprs[0]
        else:
            rpr = doc.createElement("w:rPr")
            run.insertBefore(rpr, run.firstChild)

        if font is not None:
            fonts = [c for c in rpr.childNodes if c.nodeType == 1 and c.tagName == "w:rFonts"]
            if fonts:
                rf = fonts[0]
            else:
                rf = doc.createElement("w:rFonts")
                rpr.insertBefore(rf, rpr.firstChild)
            for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
                rf.setAttributeNS(W_NS, "w:" + attr, font)

        if bold is not None:
            bs = [c for c in rpr.childNodes if c.nodeType == 1 and c.tagName == "w:b"]
            if bold and not bs:
                rpr.appendChild(doc.createElement("w:b"))
            elif not bold:
                for b in bs:
                    rpr.removeChild(b)

        if sz_half_pt is not None:
            for tag in ("w:sz", "w:szCs"):
                els = [c for c in rpr.childNodes if c.nodeType == 1 and c.tagName == tag]
                if els:
                    els[0].setAttributeNS(W_NS, "w:val", str(sz_half_pt))
                else:
                    el = doc.createElement(tag)
                    el.setAttributeNS(W_NS, "w:val", str(sz_half_pt))
                    rpr.appendChild(el)

    def set_signature(self, role: str, img_path: Path) -> None:
        """替换某个签名为指定图片，并保证格式与扩展名一致。

        名单图片都是 PNG，而模板中审核/批准签名是 .jpeg。若直接把 PNG
        字节塞进 .jpeg 部件，WPS 可能按扩展名误判而显示异常。这里改为：
        新增独立的 .png 媒体部件 + 改写 document.xml.rels 的 Target，
        让 rId 指向新 PNG，格式干净且不动 drawing 结构。

        Args:
            role: calibrator/reviewer/approver 之一。
            img_path: 人名对应的签名图片路径。
        """
        if role not in SIGNATURE_SLOTS:
            raise ValueError(f"未知签名角色：{role}")
        rid, _old_media = SIGNATURE_SLOTS[role]
        # 一个角色可能对应多个图位（如批准人 rId7+rId8），统一成列表处理
        rids = [rid] if isinstance(rid, str) else list(rid)
        new_media = f"word/media/sig_{role}.png"
        target = f"media/sig_{role}.png"
        # 1) 新增 PNG 媒体部件（save 会遍历 _parts 全部写回）
        self._parts[new_media] = Path(img_path).read_bytes()
        # 2) 改写 rels：把该角色所有 rId 的 Target 都指向新 PNG
        #    （Target 相对 word/ 目录）。批准人两个图位必须一起换，
        #    否则残留的模板原签名会继续显示。
        rels_name = "word/_rels/document.xml.rels"
        rels = minidom.parseString(self._parts[rels_name])
        found: set[str] = set()
        for rel in rels.getElementsByTagName("Relationship"):
            if rel.getAttribute("Id") in rids:
                rel.setAttribute("Target", target)
                found.add(rel.getAttribute("Id"))
        missing = set(rids) - found
        if missing:
            raise KeyError(f"document.xml.rels 中未找到签名关系：{sorted(missing)}")
        self._parts[rels_name] = rels.toxml().encode("utf-8")

    def remove_approver_overlay(self) -> int:
        """删除批准人栏重叠的浮动签名图（rId8），只留 rId7 一张。

        模板批准人栏有两个重叠图：rId7 是嵌入式(inline)签名图，rId8 是
        浮动(anchor)图，带 posOffset 盖在 rId7 之上（模板原图是「程功」）。
        两者都保留会视觉重叠；本方法删除所有引用 rId8 的 w:drawing 所在的
        整个 w:r，同时清理 rels 中的 rId8 关系（保留 rId7 供签名替换）。

        Returns:
            删除的浮动图数量（模板每份证书 1 个）。
        """
        A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
        R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        removed = 0
        # 1) 从 document.xml 删除引用 rId8 的 blip 所在的整个 w:r
        for blip in list(self.dom.getElementsByTagNameNS(A_NS, "blip")):
            if blip.getAttributeNS(R_NS, "embed") != "rId8":
                continue
            node = blip
            while node is not None and not (
                node.nodeType == 1 and node.tagName == "w:r"
            ):
                node = node.parentNode
            if node is not None and node.parentNode is not None:
                node.parentNode.removeChild(node)
                removed += 1
        # 2) 清理 rels 中 rId8 关系（其指向的 media/image4.jpeg 保留无妨）
        rels_name = "word/_rels/document.xml.rels"
        rels = minidom.parseString(self._parts[rels_name])
        for rel in list(rels.getElementsByTagName("Relationship")):
            if rel.getAttribute("Id") == "rId8":
                rel.parentNode.removeChild(rel)
        self._parts[rels_name] = rels.toxml().encode("utf-8")
        return removed

    def set_commission(self, value: str) -> None:
        """把委托单位占位值替换为用户输入，并显式设为黑体三号加粗。

        模板段落形如「委托单位  国能（泉州）热电有限公司」，值在单独一个
        run 中。只改该 run 的文字与字体，标签 run 保持原样。
        """
        for p in self.dom.getElementsByTagNameNS(W_NS, "p"):
            ts = p.getElementsByTagNameNS(W_NS, "t")
            joined = "".join(t.firstChild.nodeValue if t.firstChild else "" for t in ts)
            if TPL_COMMISSION not in joined:
                continue
            # 找到承载占位值的 w:t（可能跨 run，取拼接后含占位的首个 run）
            for t in ts:
                if t.firstChild is not None and TPL_COMMISSION in t.firstChild.nodeValue:
                    t.firstChild.nodeValue = t.firstChild.nodeValue.replace(
                        TPL_COMMISSION, value, 1
                    )
                    run = t.parentNode
                    while run is not None and run.nodeType == 1 and run.tagName != "w:r":
                        run = run.parentNode
                    if run is not None:
                        self._set_run_font(
                            run, font="黑体", bold=True, sz_half_pt=32
                        )
                    return
            # 占位值被拆到多个 run：整段合并到首 run（此处模板未出现，兜底）
            if ts:
                merged = joined.replace(TPL_COMMISSION, value, 1)
                self._set_t(ts[0], merged)
                for extra in ts[1:]:
                    self._set_t(extra, "")
                run = ts[0].parentNode
                while run is not None and run.nodeType == 1 and run.tagName != "w:r":
                    run = run.parentNode
                if run is not None:
                    self._set_run_font(run, font="黑体", bold=True, sz_half_pt=32)
            return

    def save(self, out: Path) -> None:
        """把内存 DOM 写回 docx（其余部件原样复制）。"""
        xml = self.dom.toxml()
        xml = re.sub(
            r"^<\?xml[^?]*\?>",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            xml,
            count=1,
        )
        data = xml.encode("utf-8")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            # 遍历 _parts 而非 _infos：set_signature 新增的媒体部件也要写入
            for name, content in self._parts.items():
                zout.writestr(name, data if name == "word/document.xml" else content)


def as_sp(rec: dict, prefix: str) -> tuple[float, float, float] | None:
    """从记录中取出设定点三元组；动作值为空则视为无数据。"""
    action = rec.get(f"{prefix}_action", "")
    if action in (None, ""):
        return None
    return (
        float(action),
        float(rec[f"{prefix}_up_on"]),
        float(rec[f"{prefix}_off_on"]),
    )


def setpoint_cells(sp: tuple[float, float, float] | None, rows: list[int]) -> list[dict]:
    """生成设定点表的单元格赋值（逻辑坐标 0-based）。

    Args:
        sp: (设定值, 上切换值, 下切换值)；None 表示无数据。
        rows: 该设定点占用的行号（0-based 数据行）。
    Returns:
        [{"row","col","text"}] 列表。无数据时按判定条件填入 "-"。
    """
    cells: list[dict] = []
    for row in rows:
        if sp is None:
            cells += [{"row": row, "col": c, "text": MISSING} for c in range(1, 7)]
            continue
        action, up, down = sp
        dev_up = round(up - action, 4)
        dev_down = round(down - action, 4)
        switch_dev = round(dev_up - dev_down, 4)
        cells += [
            {"row": row, "col": 1, "text": fmt(action, 2)},
            {"row": row, "col": 2, "text": fmt(round(up, 3), 3)},
            {"row": row, "col": 3, "text": fmt(round(down, 3), 3)},
            {"row": row, "col": 4, "text": fmt(dev_up, 4)},
            {"row": row, "col": 5, "text": fmt(dev_down, 4)},
            {"row": row, "col": 6, "text": fmt(switch_dev, 4)},
        ]
    return cells


def fill_one(
    rec: dict,
    out_name: str,
    cal_date: str,
    approve_date: str,
    cert_year: str,
    cert_start: str,
    index: int = 0,
    commission: str | None = None,
    signatures: dict[str, Path] | None = None,
) -> Path:
    """从模板生成单份证书并保存到 output 目录。

    Args:
        rec: 单条 SF6 记录。
        out_name: 输出文件名。
        cal_date: 校准日期，模板格式 YYYY年M月D日。
        approve_date: 批准日期，模板格式 YYYY年M月D日。
        cert_year: 证书编号年份（4 位数字）。
        cert_start: 证书编号起始值（如 279 或 Z279）。
        index: 本证书相对起始值的递增序号（从 0 开始）。
        commission: 委托单位；None 表示保留模板原值。
        signatures: {role: 签名图片路径}，role 为 calibrator/reviewer/approver；
            未提供的 role 保留模板原签名。
    Returns:
        输出文件路径。
    """
    out = BASE / out_name
    ed = DocxEditor(TPL)

    # 证书编号：新模板只有两页页脚 2 处（取消了封面 No.RY 栏），不动页码 run
    number = cert_no(cert_year, cert_start, index)
    ed.replace_runs(TPL_CERT_NO, number, limit=2)
    # 页脚用制表位固定“第 X 页”位置，编号变长不再挤动后面的文字
    ed.add_footer_tabs()

    # 新模板说明（2026-12-21）：委托单位、校准日期栏已取消，不填入证书；
    # 二者仍由用户输入，仅用于「合并报告文件名」和「金山云台账登记」。
    # 因此这里不再调用 set_commission / 校准日期替换。

    # 批准人栏模板有两个重叠图（rId7 嵌入式 + rId8 浮动盖在上面）：
    # 先删掉浮动的 rId8，只保留 rId7 一张，避免签名重叠显示。
    ed.remove_approver_overlay()

    # 签名图片：按选择新增 PNG 部件并改写 rId 指向（格式与扩展名一致）
    for role, img_path in (signatures or {}).items():
        if role not in SIGNATURE_SLOTS or img_path is None:
            continue
        ed.set_signature(role, Path(img_path))

    # 批准日期：新模板在样品信息表（表0 行10 列1），保留模板原字体
    ed.set_cell(0, 10, 1, approve_date)

    # 表0：型号规格 / 制造厂家 / 安装位置(测点位置) / 出厂编号
    ed.set_cell(0, 0, 3, rec["model"])          # 型号/规格
    ed.set_cell(0, 1, 1, rec["manufacturer"])   # 制造厂家
    ed.set_cell(0, 1, 3, rec["location"])       # 安装位置
    ed.set_cell(0, 2, 1, rec["serial_no"], font="Times New Roman", sz_half_pt=24)  # 出场编号：Times New Roman 小四(12pt)

    # 表1：额定压力 -> 标准器压力值；轻敲后示值升压=降压=标准值±0.001(3位)
    rated = float(rec["rated_pressure"].replace("MPa", "").strip())  # 标准值
    delta = INDICATED_DELTA.get(rec["location"], 0.001)
    indicated_up = round(rated + delta, 3)    # 轻敲后被检仪表示值（升压）
    indicated_down = round(rated + delta, 3)  # 轻敲后被检仪表示值（降压）
    # 最大示值误差 = max(|升压示值-标准值|, |降压示值-标准值|)，保留三位小数
    # 升压/降压示值分开保留，供口径扩展；两者相等时结果仍与旧算法一致。
    max_indication_error = round(
        max(abs(indicated_up - rated), abs(indicated_down - rated)), 3
    )
    data_row = 2
    for col, val in (
        (0, fmt(rated, 3)),
        (1, fmt(indicated_up, 3)),
        (2, fmt(indicated_down, 3)),
        (5, fmt(max_indication_error, 3)),  # 最大示值误差
        (6, "0.000"),                       # 最大回程误差
    ):
        ed.set_cell(1, data_row, col, val)

    # 表2：设定点偏差表（报警行2 / 闭锁1行3续4 / 闭锁2行5续6）
    # 只写 restart 行（3、5），continue 行（4、6）由合并单元格承载
    cells = (
        setpoint_cells(as_sp(rec, "alarm"), [2])
        + setpoint_cells(as_sp(rec, "lock1"), [3])
        + setpoint_cells(as_sp(rec, "lock2"), [5])
    )
    for c in cells:
        ed.set_cell(2, c["row"], c["col"], c["text"])

    ed.save(out)
    return out


def merge(paths: list[Path], out: Path) -> None:
    """把多份证书按页拼接为单个 docx，保留模板版式与图片引用。"""
    with zipfile.ZipFile(paths[0]) as z1:
        infos1 = z1.infolist()
        parts1 = {i.filename: z1.read(i.filename) for i in infos1}
    d1 = minidom.parseString(parts1["word/document.xml"])
    body1 = d1.getElementsByTagNameNS(W_NS, "body")[0]
    sect = [n for n in body1.childNodes if n.nodeType == 1 and n.tagName == "w:sectPr"][0]

    for path in paths[1:]:
        with zipfile.ZipFile(path) as z2:
            d2 = minidom.parseString(z2.read("word/document.xml"))
        body2 = d2.getElementsByTagNameNS(W_NS, "body")[0]
        # 分页符
        pb = d1.createElement("w:p")
        r = d1.createElement("w:r")
        br = d1.createElement("w:br")
        br.setAttribute("w:type", "page")
        r.appendChild(br)
        pb.appendChild(r)
        body1.insertBefore(pb, sect)
        # 拼接 body 顶层内容（跳过 sectPr）
        for node in list(body2.childNodes):
            if node.nodeType != 1 or node.tagName == "w:sectPr":
                continue
            body1.insertBefore(d1.importNode(node, deep=True), sect)

    xml = d1.toxml()
    xml = re.sub(
        r"^<\?xml[^?]*\?>",
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        xml,
        count=1,
    )
    data = xml.encode("utf-8")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in infos1:
            content = data if info.filename == "word/document.xml" else parts1[info.filename]
            zout.writestr(info, content)


def build(
    cal_iso: str,
    approve_iso: str,
    cert_year: str | None = None,
    cert_start: str | None = None,
    commission: str | None = None,
    signatures: dict[str, Path] | None = None,
) -> list[Path]:
    """按日期和编号规则生成所有证书并合并，返回产物路径列表。

    Args:
        cal_iso: 校准日期 ISO 格式 YYYY-MM-DD。
        approve_iso: 批准日期 ISO 格式 YYYY-MM-DD。
        cert_year: 证书编号年份；None 时取当前年份。
        cert_start: 证书编号起始值；None 时用 279。
        commission: 委托单位；None 保留模板原值。
        signatures: {role: 签名图片路径}；None 保留模板原签名。
    Returns:
        生成的文件路径（每份单独 + 一份合并）。
    """
    year = str(date.today().year) if cert_year is None else parse_cert_year(cert_year)
    start = DEFAULT_CERT_START if cert_start is None else parse_cert_start(cert_start)
    cal_date, approve_date = cn_date(cal_iso), cn_date(approve_iso)
    records: list[dict] = json.loads(
        (BASE / "sf6_records.json").read_text(encoding="utf-8")
    )
    if not records:
        raise ValueError("没有可生成证书的记录")

    outputs: list[Path] = []
    used: set[str] = set()
    for i, rec in enumerate(records):
        location = re.sub(r'[\\/:*?"<>|]', "_", rec["location"])
        base_name = f"SF6校准证书_{location}.docx"
        name = base_name
        dup = 2
        while name in used:
            name = f"SF6校准证书_{location}_{dup}.docx"
            dup += 1
        used.add(name)
        outputs.append(
            fill_one(
                rec, name, cal_date, approve_date, year, start, i,
                commission=commission, signatures=signatures,
            )
        )

    # 合并报告命名：SF6气体密度继电器校验检测报告-委托单位-校准日期(ISO)
    unit = (commission or TPL_COMMISSION).strip()
    unit = re.sub(r'[\\/:*?"<>|]', "_", unit)  # 清洗文件名非法字符
    merged_name = f"SF6气体密度继电器校验检测报告-{unit}-{cal_iso}.docx"
    merged = BASE / merged_name
    try:
        merge(outputs, merged)
    except PermissionError:
        # 合并文件被 WPS/预览占用时自动另存，避免程序直接失败
        merged = BASE / merged_name.replace(".docx", "_新.docx")
        merge(outputs, merged)
        print(f"提示：合并文件被占用，已另存为 {merged.name}")
    return outputs + [merged]


def _prompt_date(label: str, default: str) -> str:
    """交互式读取一个日期，回车用默认值，非法则重试。"""
    while True:
        raw = input(f"请输入{label}（YYYY-MM-DD，直接回车用 {default}）：").strip()
        value = raw or default
        try:
            cn_date(value)
            return value
        except ValueError:
            print("  日期无效，请按 YYYY-MM-DD 格式重新输入。")


def main() -> None:
    """运行时交互输入日期和编号规则，生成证书并合并为单文件。"""
    today = date.today().isoformat()
    print("SF6 校准证书生成")
    print("-" * 40)
    print("证书编号格式：No.RY-年份-Z起始值，按证书数量自动递增")
    print("校准日期模板默认：2026年11月13日；批准日期模板默认：2026年11月15日")
    print("可直接回车采用今天日期。\n")
    cal_iso = _prompt_date("校准日期", today)
    approve_iso = _prompt_date("批准日期", today)
    year, start = prompt_cert_info()

    records = json.loads((BASE / "sf6_records.json").read_text(encoding="utf-8"))
    numbers = [f"No.{cert_no(year, start, i)}" for i in range(len(records))]
    print(f"\n本次证书编号：{'、'.join(numbers)}")

    paths = build(cal_iso, approve_iso, year, start)
    print("\n已生成:")
    for p in paths:
        print("  ", p.name)
    print(f"\n填入日期：校准 {cn_date(cal_iso)} / 批准 {cn_date(approve_iso)}")


if __name__ == "__main__":
    main()
