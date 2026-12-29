"""SOE 性能测试报告生成服务。

按图片文件名关键词把屏拷图分类，替换模板中附图 1/2/3 的示例图，
并把「试验时间」段落替换为用户选择的日期。其余格式完全沿用模板。

图片分类关键词（按优先级匹配，长关键词在前避免子串误判）：
  - 同站同卡      -> 附图1  同一控制站同一模件
  - 同站不同卡    -> 附图2  同一控制站不同模件
  - 不同站不同卡  -> 附图3  不同控制站
"""
from __future__ import annotations

import re
import shutil
from datetime import date, datetime
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm

from app.config import BASE_DIR, settings

# 附图目标尺寸（用户要求：高 13.33cm × 宽 23.69cm）
FIG_W_CM = 23.69
FIG_H_CM = 13.33

# 分类规则：(键, 关键词列表)。匹配时对文件名去空格/下划线/横线后包含任一关键词即命中。
# 顺序即优先级：先匹配更具体的「不同站不同卡」，再「同站不同卡」，最后「同站同卡」。
CLASS_RULES: list[tuple[str, list[str]]] = [
    ("different_station", ["不同站不同卡", "不同站不同模件"]),
    ("same_station_diff_card", ["同站不同卡", "同站不同模件"]),
    ("same_station_same_card", ["同站同卡", "同站同模件"]),
]

# 附图编号 -> 分类键
FIG_CLASS = {
    1: "same_station_same_card",
    2: "same_station_diff_card",
    3: "different_station",
}

# 附图标题定位（用于兜底按标题找图片段；优先用 inline_shapes 顺序）
FIG_TITLES = {
    1: "附图1",
    2: "附图2",
    3: "附图3",
}

IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff"}


def _norm(name: str) -> str:
    """文件名归一化：去空格、下划线、横线、斜杠，转小写，便于关键词匹配。"""
    return re.sub(r"[\s_\-—∕/\\()（）]", "", name).lower()


def classify_images(files: list[Path]) -> dict[str, list[Path]]:
    """按文件名关键词把图片分到三类。返回 {class_key: [Path,...]}。"""
    result: dict[str, list[Path]] = {key: [] for key, _ in CLASS_RULES}
    result["unmatched"] = []
    for p in files:
        norm = _norm(p.name)
        matched = None
        for key, keywords in CLASS_RULES:
            if any(_norm(k) in norm for k in keywords):
                matched = key
                break
        if matched:
            result[matched].append(p)
        else:
            result["unmatched"].append(p)
    return result


def format_test_date(value: str | date | datetime) -> str:
    """把 2026-12-15 / 2026/12/15 / date 统一格式化为「2026年12月15日。」"""
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        s = str(value).strip()
        m = re.search(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})", s)
        if not m:
            raise ValueError(f"无法解析日期：{value}")
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    # 中文习惯：月、日不补零（与模板 2025年02月19日 略有差异，但更自然；如需补零可改 :02d）
    return f"{d.year}年{d.month:02d}月{d.day:02d}日。"


def _replace_paragraph_text(paragraph, text: str) -> None:
    """替换段落文本但保留段落样式与首个 run 的字符格式。"""
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(text)
        return
    # 把完整文本写入第一个 run，清空其余 run 的文本（保留其 rPr 结构不破坏样式）
    runs[0].text = text
    for r in runs[1:]:
        r.text = ""


def _clear_drawing(run) -> None:
    """删除一个 run 内的所有 drawing/pict 元素（原图）。"""
    r = run._r
    for tag in ("w:drawing", "w:pict"):
        for el in r.findall(qn(tag)):
            r.remove(el)


def _set_shape_size(shape, w_cm: float, h_cm: float) -> None:
    shape.width = Cm(w_cm)
    shape.height = Cm(h_cm)


def _find_time_paragraph(doc: Document):
    """定位「试验时间」标题后的正文段落。"""
    paras = doc.paragraphs
    for i, p in enumerate(paras):
        if p.text.strip().replace(" ", "") == "试验时间":
            # 下一个非空段落即为日期段落
            for j in range(i + 1, min(i + 4, len(paras))):
                if paras[j].text.strip():
                    return paras[j]
    return None


def _collect_image_runs(doc: Document) -> list[tuple]:
    """按文档顺序收集所有含真实图片（a:blip）的 (paragraph, run)。

    只认 w:drawing 内的 a:blip，排除 VML w:pict 备用图（图1波形段 P25
    同时有 drawing 和 pict 两个 run，若把 pict 也算进去会导致索引错位）。

    模板图片顺序固定：索引0=图1波形示意（保留），
    索引1/2/3 分别是附图1/2/3 的原图。按此顺序定位比按标题文本可靠
    （正文目录区存在同名「附图X」标题，文本定位会误命中）。
    """
    found = []
    for p in doc.paragraphs:
        for run in p.runs:
            if run._r.findall(".//" + qn("a:blip")):
                found.append((p, run))
    return found


def _find_fig_image_paragraph(doc: Document, fig_no: int):
    """定位附图 fig_no 的原图 run，返回 (paragraph, run)。"""
    image_runs = _collect_image_runs(doc)
    # 索引 0 是图1波形示意图；附图1/2/3 对应索引 1/2/3
    idx = fig_no  # fig_no=1 -> idx 1
    if idx < len(image_runs):
        return image_runs[idx]
    return None, None


def generate_report(
    images: dict[str, list[Path]],
    test_date: str | date | datetime,
    output_name: str | None = None,
) -> dict:
    """生成 SOE 报告。

    Args:
        images: classify_images() 的分类结果，需含三个分类键。
        test_date: 用户选择的试验日期。
        output_name: 输出文件名（不含扩展名）；留空则按日期自动生成。

    Returns:
        dict: {output_path, file_name, date_text, replaced: {fig_no: 原文件名},
               missing: [缺失分类], size: {...}}
    """
    template = settings.dcs_template_dir / settings.soe_template_name
    if not template.exists():
        raise FileNotFoundError(f"SOE 模板不存在：{template}")

    report_dir = settings.dcs_report_dir
    report_dir.mkdir(parents=True, exist_ok=True)

    date_text = format_test_date(test_date)
    if not output_name:
        stamp = re.sub(r"\D", "", date_text)[:8] or datetime.now().strftime("%Y%m%d")
        output_name = f"国能（福州）热电有限公司_2号机组SOE性能测试报告_{stamp}"
    if not output_name.lower().endswith(".docx"):
        output_name += ".docx"
    # 清洗非法文件名字符
    output_name = re.sub(r'[\\/:*?"<>|]', "_", output_name)
    out_path = report_dir / output_name

    doc = Document(str(template))

    # 1) 替换试验时间
    time_para = _find_time_paragraph(doc)
    if time_para is None:
        raise RuntimeError("模板中未找到「试验时间」正文段落，无法写入日期")
    _replace_paragraph_text(time_para, date_text)

    # 2) 替换附图 1/2/3
    replaced: dict[int, str] = {}
    missing: list[str] = []
    for fig_no, cls_key in FIG_CLASS.items():
        candidates = images.get(cls_key) or []
        para, run = _find_fig_image_paragraph(doc, fig_no)
        if para is None or run is None:
            missing.append(f"附图{fig_no}图片段未定位")
            continue
        if not candidates:
            # 没有对应分类的图片：保留模板原图，仅记录提示
            missing.append(f"附图{fig_no}（无匹配图片，保留模板原图）")
            continue
        img_path = candidates[0]
        # 删除原图 drawing
        _clear_drawing(run)
        # 在原 run 插入新图并设尺寸
        run.add_picture(str(img_path), width=Cm(FIG_W_CM), height=Cm(FIG_H_CM))
        replaced[fig_no] = img_path.name

    doc.save(str(out_path))

    # 3) 校验产物
    check = Document(str(out_path))
    fig_sizes = {}
    for i, sh in enumerate(check.inline_shapes):
        fig_sizes[i] = {"w_cm": round(sh.width.cm, 2), "h_cm": round(sh.height.cm, 2)}

    return {
        "output_path": str(out_path),
        "file_name": out_path.name,
        "date_text": date_text,
        "replaced": {str(k): v for k, v in replaced.items()},
        "missing": missing,
        "fig_sizes": fig_sizes,
        "size": out_path.stat().st_size,
    }


def template_info() -> dict:
    """返回模板信息（存在性、附图数量、试验时间原值）。"""
    template = settings.dcs_template_dir / settings.soe_template_name
    info = {
        "template_exists": template.exists(),
        "template_name": template.name,
        "fig_count": 3,
        "fig_size": {"w_cm": FIG_W_CM, "h_cm": FIG_H_CM},
        "categories": [
            {"key": "same_station_same_card", "label": "附图1 同一控制站同一模件", "keywords": CLASS_RULES[2][1]},
            {"key": "same_station_diff_card", "label": "附图2 同一控制站不同模件", "keywords": CLASS_RULES[1][1]},
            {"key": "different_station", "label": "附图3 不同控制站", "keywords": CLASS_RULES[0][1]},
        ],
    }
    if template.exists():
        doc = Document(str(template))
        tp = _find_time_paragraph(doc)
        info["original_date"] = tp.text if tp else None
        info["inline_images"] = len(doc.inline_shapes)
    return info
