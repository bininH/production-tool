"""SF6 气体密度继电器校验证书生成服务。

把桌面版 sf6_extractor 工具链（PDF → 扫描全能王 OCR → 解析 → 填证书 → 合并 → 云登记）
接入 Web 平台。核心算法复用 ``app/vendor/sf6`` 下的源码，本模块只负责：
1. 把 vendor 模块的路径常量注入为平台目录（不改 vendor 源码，便于同步上游）；
2. 编排 OCR / 解析 / 生成 / 云登记；
3. 提供列表、删除、下载等 Web 侧能力。

设计要点：
- vendor 模块在 import 时就把 TPL/BASE/PEOPLE_DIR 绑定到它自己的目录，
  因此在模块加载后统一覆盖为平台配置，且所有函数都用模块级变量读取，覆盖即生效。
- 云登记走本机 kdocs-cli（已在系统密钥链登录），失败不阻断证书生成。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.config import resolve_camscanner_cli, resolve_kdocs_cli, settings

# ---- 加载 vendor 包（用包内绝对路径，避免与其他同名模块冲突）----
_VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor" / "sf6"
if str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

import cloud_config as _cloud_config  # noqa: E402
import cloud_log as _cloud_log  # noqa: E402
import fill_certificates as _fc  # noqa: E402
from sf6_extractor import parse_file as _parse_file  # noqa: E402

# ---- 注入平台路径：覆盖 vendor 模块级常量 ----
_TEMPLATE = settings.dcs_template_dir / settings.sf6_template_name
_REPORT_DIR = settings.sf6_report_dir
_SIGN_DIR = settings.sf6_signature_dir
_UPLOAD_DIR = settings.sf6_upload_dir
for _d in (_REPORT_DIR, _SIGN_DIR, _UPLOAD_DIR):
    _d.mkdir(parents=True, exist_ok=True)

_fc.TPL = _TEMPLATE
_fc.BASE = _REPORT_DIR
_fc.PEOPLE_DIR = _SIGN_DIR

# 云配置：让 cloud_config 从平台 data 目录读取 sf6_cloud_config.json
_CLOUD_CFG_NAME = "sf6_cloud_config.json"
_cloud_config.app_dir = lambda: settings.data_dir  # type: ignore[assignment]
_cloud_config.CONFIG_NAME = _CLOUD_CFG_NAME
_cloud_log._cli_override = resolve_kdocs_cli  # type: ignore[assignment]
_CLOUD_WRITE_LOCK = threading.Lock()  # 班组并发登记时串行，避免抢同一空行

SIGNATURE_LABELS = _fc.SIGNATURE_LABELS
SIGNATURE_ROLES = ("calibrator", "reviewer", "approver")


def template_ready() -> bool:
    """证书模板是否存在。"""
    return _TEMPLATE.is_file()


def _camscanner_cli() -> str:
    """扫描全能王 CLI 路径：配置优先，其次随包 Linux 客户端，最后 PATH。"""
    return resolve_camscanner_cli()


def ocr_pdf(pdf_path: Path) -> str:
    """用扫描全能王 CLI 把 PDF 识别为 Markdown 文本。

    Args:
        pdf_path: 上传的 PDF 路径。
    Returns:
        Markdown 文本。
    Raises:
        RuntimeError: CLI 未找到或识别失败。
    """
    tmp_md = _UPLOAD_DIR / f"sf6_ocr_{uuid.uuid4().hex}.md"
    cmd = [
        _camscanner_cli(), "pdf", "convert", str(pdf_path),
        "--format", "md", "-o", str(tmp_md),
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180,
        )
        if proc.returncode != 0 or not tmp_md.is_file() or tmp_md.stat().st_size == 0:
            raise RuntimeError(
                f"PDF 识别失败：{proc.stdout.strip()}\n{proc.stderr.strip()}"
            )
        return tmp_md.read_text(encoding="utf-8")
    finally:
        try:
            tmp_md.unlink(missing_ok=True)
        except OSError:
            pass


def parse_records(md_text: str) -> list[dict[str, Any]]:
    """把 OCR 的 Markdown 解析为 SF6 记录字典列表。

    Args:
        md_text: Markdown 文本。
    Returns:
        记录列表（每项含 14 字段 + source/page）。
    Raises:
        ValueError: 未识别到有效记录或关键字段缺失。
    """
    tmp_md = _UPLOAD_DIR / f"sf6_parse_{uuid.uuid4().hex}.md"
    tmp_md.write_text(md_text, encoding="utf-8")
    try:
        records = _parse_file(tmp_md)
    finally:
        try:
            tmp_md.unlink(missing_ok=True)
        except OSError:
            pass

    if not records:
        raise ValueError("未识别到任何 SF6 记录页，请确认上传的是校准记录 PDF。")
    items = [asdict(r) for r in records]
    for i, rec in enumerate(items, 1):
        if not rec.get("location") or not rec.get("serial_no") or not rec.get("model"):
            raise ValueError(
                f"第 {i} 页关键字段缺失（测点位置/出厂编号/型号规格），请确认 PDF 内容。"
            )
        if not rec.get("alarm_action"):
            raise ValueError(f"第 {i} 页未识别到报警设定点数据。")
    return items


def scan_signatures() -> list[str]:
    """扫描签名图片目录，返回人名列表（按名称排序）。"""
    exts = {".png", ".jpg", ".jpeg", ".bmp"}
    if not _SIGN_DIR.is_dir():
        return []
    return sorted(
        p.stem for p in _SIGN_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in exts
    )


def cloud_config() -> dict[str, Any]:
    """返回当前云登记配置。"""
    return _cloud_config.load_config()


def cert_preview(year: str, start: str, count: int) -> list[str]:
    """预览本次将生成的证书编号。"""
    y = _fc.parse_cert_year(year)
    s = _fc.parse_cert_start(start)
    return [f"No.{_fc.cert_no(y, s, i)}" for i in range(count)]


def generate(
    records: list[dict[str, Any]],
    cal_iso: str,
    approve_iso: str,
    cert_year: str,
    cert_start: str,
    commission: str = "",
    signatures: dict[str, str] | None = None,
    register_cloud: bool = False,
    cloud_people: dict[str, str] | None = None,
) -> dict[str, Any]:
    """生成证书并合并，可选登记到金山文档。

    Args:
        records: 解析后的记录列表。
        cal_iso/approve_iso: 校准/批准日期 YYYY-MM-DD。
        cert_year/cert_start: 证书编号年份与起始值。
        commission: 委托单位；空则保留模板原值。
        signatures: {role: 人名}，人名需在签名目录中存在。
        register_cloud: 是否登记到金山文档云表。
        cloud_people: 云登记用的人员（未选签名时可单独指定）。
    Returns:
        含产物文件名、编号范围、云登记结果的字典。
    Raises:
        ValueError: 日期/编号非法或无记录。
        RuntimeError: 模板缺失或生成失败。
    """
    if not template_ready():
        raise RuntimeError(f"证书模板不存在：{_TEMPLATE}")
    if not records:
        raise ValueError("没有可生成证书的记录")

    year = _fc.parse_cert_year(cert_year)
    start = _fc.parse_cert_start(cert_start)
    _fc.cn_date(cal_iso)   # 校验日期合法
    _fc.cn_date(approve_iso)

    # 人名 -> 签名图片路径（未选的 role 保留模板原签名）
    sig_paths: dict[str, Path] = {}
    for role, person in (signatures or {}).items():
        if role not in SIGNATURE_ROLES or not person:
            continue
        img = _fc.person_image(person, _SIGN_DIR)
        if img is not None:
            sig_paths[role] = img

    # build() 从 BASE/sf6_records.json 读记录，先落盘
    (_REPORT_DIR / "sf6_records.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    paths = _fc.build(
        cal_iso, approve_iso, year, start,
        commission=commission or None,
        signatures=sig_paths,
    )

    names = [p.name for p in paths]
    first_no = _fc.cert_no(year, start, 0)
    last_no = _fc.cert_no(year, start, len(records) - 1)
    number_range = first_no if first_no == last_no else f"{first_no}—{last_no}"

    cloud_result: dict[str, Any] = {"attempted": register_cloud}
    if register_cloud:
        people = cloud_people or signatures or {}
        try:
            with _CLOUD_WRITE_LOCK:
                row = _cloud_log.append_report(
                    unit=commission or "",
                    number_range=number_range,
                    cal_iso=cal_iso,
                    calibrator=people.get("calibrator", ""),
                    reviewer=people.get("reviewer", ""),
                    approver=people.get("approver", ""),
                )
            cloud_result.update(ok=True, row=row)
        except Exception as exc:  # noqa: BLE001 - 云登记失败不阻断证书
            cloud_result.update(ok=False, error=str(exc))

    return {
        "files": names,
        "merged": names[-1] if names else "",
        "numbers": cert_preview(year, start, len(records)),
        "number_range": number_range,
        "cloud": cloud_result,
    }


def list_reports() -> list[dict[str, Any]]:
    """列出已生成报告（排除内部 sf6_records.json）。"""
    if not _REPORT_DIR.is_dir():
        return []
    items = []
    for p in sorted(_REPORT_DIR.glob("*.docx"), key=lambda x: x.stat().st_mtime, reverse=True):
        st = p.stat()
        items.append({
            "name": p.name,
            "size": st.st_size,
            "modified": st.st_mtime,
        })
    return items


def report_path(name: str) -> Path | None:
    """安全解析报告路径（防目录穿越）。"""
    safe = Path(name).name
    if safe != name or not safe.endswith(".docx"):
        return None
    p = _REPORT_DIR / safe
    return p if p.is_file() else None


def delete_report(name: str) -> bool:
    """删除单份报告。"""
    p = report_path(name)
    if p is None:
        return False
    try:
        p.unlink()
        return True
    except OSError:
        return False


def clear_reports() -> tuple[int, int]:
    """删除全部报告，返回 (成功数, 失败数)。"""
    ok = fail = 0
    for item in list_reports():
        if delete_report(item["name"]):
            ok += 1
        else:
            fail += 1
    return ok, fail
