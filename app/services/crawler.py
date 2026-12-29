"""标准状态爬取与定期检查服务。

数据源：全国标准信息公共服务平台（std.samr.gov.cn）。
- 搜索页 GET /search/stdPage?q=<标准号> 返回服务端渲染的 <table class="s-title"> 结果行，
  每行含 <sacinfo>标准号</sacinfo>、名称、s-status 状态、a[pid] 详情 id。
- 详情页 GET /hb/search/stdHBDetailed?id=<pid> 含发布日期/实施日期/代替标准（dt/dd 结构）。

合规约定：
- 只抓公开元数据（状态、日期、代替关系），不下载受版权保护的全文 PDF；
- 固定 User-Agent、单次请求间隔 >= 1s、失败退避；robots 允许的标准查询路径；
- 状态判定失败一律降级为「未变更」，宁可不报，不可错报。
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.database import SessionLocal
from app.models.standard import Standard, StandardDiff

logger = logging.getLogger(__name__)

BASE_URL = "https://std.samr.gov.cn"
SEARCH_PATH = "/search/stdPage"
DETAIL_PATH = "/hb/search/stdHBDetailed"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
REQUEST_INTERVAL = 1.0  # 秒，礼貌抓取

# 平台状态 -> 平台状态枚举；详情/搜索页的 CSS class 用于二次确认
STATUS_MAP = {
    "现行": "现行",
    "废止": "作废",
    "已废止": "作废",
    "即将实施": "即将实施",
}
STATUS_CLASS_MAP = {
    "label-success": "现行",
    "label-primary": "现行",
    "label-danger": "作废",
    "label-warning": "即将实施",
    "label-info": "即将实施",
}

_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    """模块级复用 httpx 连接，避免每次检查重建连接池。"""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.Client(
            base_url=BASE_URL,
            headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"},
            timeout=15.0,
            follow_redirects=True,
        )
    return _client


@dataclass
class StandardStatus:
    """单个标准在官方平台查到的最新状态。"""
    code: str
    name: str
    status: str
    publish_date: str | None
    implement_date: str | None
    replaces: str | None
    source_url: str
    detail_pid: str | None
    latest_code: str | None = None
    changed: bool = False


def normalize_code(raw: str) -> tuple[str, str]:
    """把标准号归一化为 (base, year)，base 如 'DL/T 774'，year 如 '2015'。

    复用 importer 的变体容忍规则：DL∕T、DL_T、GBT40594 等都能归一。
    """
    text = raw.replace("∕", "/").replace("／", "/").replace("_", "/")
    text = text.upper().replace(" ", "")
    m = re.search(r"([A-Z]+/?T?)(\d+(?:\.\d+)?)[-—]?((?:19|20)\d{2})?", text)
    if not m:
        return raw.strip(), ""
    prefix = m.group(1)
    if prefix.endswith("T") and "/" not in prefix and prefix not in {"JJG", "JJF", "GBT"}:
        prefix = prefix[:-1] + "/T"
    if prefix == "GBT":
        prefix = "GB/T"
    if prefix in {"DLT", "DL"} and "/" not in prefix:
        prefix = "DL/T"
    num = m.group(2)
    year = m.group(3) or ""
    return f"{prefix} {num}", year


def _parse_status(text: str, css_classes: list[str]) -> str | None:
    for cls in css_classes:
        if cls in STATUS_CLASS_MAP:
            return STATUS_CLASS_MAP[cls]
    return STATUS_MAP.get(text.strip())


def _extract_field(soup: BeautifulSoup, label: str) -> str | None:
    dt = soup.find("dt", class_="basicInfo-item name", string=lambda s: s and label in s)
    if not dt:
        return None
    dd = dt.find_next_sibling("dd")
    return dd.get_text(strip=True) if dd else None


def fetch_standard_status(code: str) -> StandardStatus:
    """查询单个标准的最新状态（公开元数据）。

    Args:
        code: 标准编号，如 'DL/T 774-2015'。

    Returns:
        StandardStatus；网络或解析失败时抛异常，由上层降级处理。

    Raises:
        httpx.HTTPError: 请求失败。
        ValueError: 搜索页结构异常。
    """
    base, _ = normalize_code(code)
    client = _get_client()
    time.sleep(REQUEST_INTERVAL)

    resp = client.get(SEARCH_PATH, params={"q": base, "tid": ""})
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find("table", class_="s-title")
    if not table:
        raise ValueError(f"搜索页无结果表：{base}")

    # 平台的搜索高亮会把标准号拆进多个 <sacinfo>（如 <sacinfo>DL</sacinfo>/<sacinfo>T</sacinfo>
    # <sacinfo>261</sacinfo>—2022），因此取整个 en-code 容器的文本，再拼回规范编号。
    def clean_code(raw: str) -> str:
        t = raw.replace("—", "-").replace("–", "-").replace("∕", "/")
        t = re.sub(r"\s+", "", t)
        # 还原 'DL/T 774-2015' 的规范显示格式（前缀与数字间留一个空格）
        m = re.match(r"^([A-Z]+/T)(\d+.+)$", t)
        if m:
            t = f"{m.group(1)} {m.group(2)}"
        return t

    base_key = base.replace(" ", "").upper()
    candidates: list[tuple[str, str, str, str, str]] = []
    for tr in table.find_all("tr"):
        a = tr.find("a", attrs={"pid": True})
        code_span = tr.select_one("span.en-code")
        if not a or not code_span:
            continue
        found_code = clean_code(code_span.get_text(" ", strip=True))
        # 比较时统一去掉空格：found_code 带规范显示空格，base_key 不带。
        if not found_code.replace(" ", "").upper().startswith(base_key):
            continue
        badge = tr.select_one("span.s-status")
        status_text = badge.get_text(strip=True) if badge else ""
        status = _parse_status(status_text, badge.get("class", []) if badge else [])
        name = a.get_text(" ", strip=True)
        name = re.sub(r"^.*?" + re.escape(found_code), "", name).strip()
        candidates.append((found_code, name, status or "", a["pid"], status_text))

    if not candidates:
        raise ValueError(f"未匹配到标准：{base}")

    # 优先现行版本；同等状态下取年份最大
    def score(c):
        _, _, st, _, _ = c
        _, year = normalize_code(c[0])
        return (1 if st == "现行" else 0, int(year or 0))

    chosen = max(candidates, key=score)
    latest_code, name, status, pid, _ = chosen
    _, detail_year = normalize_code(latest_code)
    source_url = f"{BASE_URL}{DETAIL_PATH}?id={pid}"

    publish_date = implement_date = replaces = None
    time.sleep(REQUEST_INTERVAL)
    try:
        dresp = client.get(DETAIL_PATH, params={"id": pid})
        dresp.raise_for_status()
        dsoup = BeautifulSoup(dresp.text, "html.parser")
        publish_date = _extract_field(dsoup, "发布日期")
        implement_date = _extract_field(dsoup, "实施日期")
        replaces = _extract_field(dsoup, "全部代替标准")
    except Exception as exc:  # noqa: BLE001
        logger.warning("详情页解析失败 %s: %s", latest_code, exc)

    return StandardStatus(
        code=latest_code,
        name=name,
        status=status or "现行",
        publish_date=publish_date,
        implement_date=implement_date,
        replaces=replaces,
        source_url=source_url,
        detail_pid=pid,
        latest_code=latest_code,
    )


def _compare(std: Standard, info: StandardStatus) -> tuple[bool, str]:
    """判定是否发生变更，返回 (changed, change_type)。"""
    if info.status == "作废":
        return (std.status != "作废"), "作废"
    if info.latest_code and info.latest_code.replace(" ", "").upper() != std.code.replace(" ", "").upper():
        return True, "修订"
    return False, ""


def check_standards(limit: int | None = None) -> dict:
    """遍历标准库检查状态变更，回写时间戳并落差异记录。

    Args:
        limit: 调试用，限制检查条数；None 表示全部。

    Returns:
        统计 dict：total / changed / added / obsolete / failed / errors。
    """
    db = SessionLocal()
    result = {"total": 0, "changed": 0, "added": 0, "obsolete": 0, "failed": 0, "errors": []}
    try:
        query = db.query(Standard).order_by(Standard.code)
        if limit:
            query = query.limit(limit)
        standards = query.all()
        result["total"] = len(standards)

        for std in standards:
            try:
                info = fetch_standard_status(std.code)
            except Exception as exc:  # noqa: BLE001
                result["failed"] += 1
                result["errors"].append(f"{std.code}: {exc}")
                logger.warning("状态查询失败，跳过：%s - %s", std.code, exc)
                continue

            std.last_checked_at = datetime.now()
            std.next_check_at = datetime.now() + timedelta(days=settings.standards_check_interval_days)
            std.source_url = info.source_url
            if info.publish_date:
                std.publish_date = info.publish_date
            if info.implement_date:
                std.implement_date = info.implement_date

            changed, change_type = _compare(std, info)
            if not changed:
                continue

            old_version = std.current_version
            std.status = info.status
            # 作废时最新编号仍是原编号，保留原版本即可；修订才替换为新版本。
            if change_type != "作废":
                std.current_version = info.latest_code or std.current_version
            result["changed"] += 1
            if info.status == "作废":
                result["obsolete"] += 1
            else:
                result["added"] += 1

            # 差异编号写官方最新编号（如 GB/T 30370-2022），而非检查瞬间的旧编号，
            # 保证差异表与标准库 current_version 一致。
            diff_code = info.latest_code or std.code
            # 幂等：同一主编号 + 同一变更类型 + 同一目标版本已有差异时，
            # 更新已有记录的登记时间与线索，不再重复追加（避免重查累积多条）。
            base = re.sub(r"[-—– ]\s*(?:19|20)\d{2}$", "", diff_code).replace(" ", "").upper()
            existing = None
            for prev in (
                db.query(StandardDiff)
                .filter(StandardDiff.change_type == change_type)
                .all()
            ):
                pbase = re.sub(r"[-—– ]\s*(?:19|20)\d{2}$", "", prev.standard_code).replace(" ", "").upper()
                if pbase == base and (prev.new_version or "") == std.current_version:
                    existing = prev
                    break
            if existing is not None:
                existing.created_at = datetime.now()
                existing.summary = (
                    f"官方平台状态：{info.status}。"
                    + (f"替代版本：{info.latest_code}。" if info.latest_code else "")
                    + (f"代替标准：{info.replaces}。" if info.replaces else "")
                    + "受版权保护，全文需人工下载后导入。"
                )
                details = dict(existing.details or {})
                details.update({
                    "source_url": info.source_url,
                    "official_code": info.latest_code,
                    "official_status": info.status,
                    "replaces": info.replaces,
                })
                existing.details = details
            else:
                db.add(
                    StandardDiff(
                        standard_code=diff_code,
                        old_version=old_version,
                        new_version=std.current_version,
                        change_type=change_type,
                        summary=(
                            f"官方平台状态：{info.status}。"
                            + (f"替代版本：{info.latest_code}。" if info.latest_code else "")
                            + (f"代替标准：{info.replaces}。" if info.replaces else "")
                            + "受版权保护，全文需人工下载后导入。"
                        ),
                        details={
                            "source_url": info.source_url,
                            "official_code": info.latest_code,
                            "official_status": info.status,
                            "replaces": info.replaces,
                            "fulltext_required": True,
                        },
                    )
                )
        db.commit()
        # 重查后统一做一次差异去重 + 编号同步：清理历史遗留的重复记录，
        # 并把旧编号差异同步为库内最新编号（幂等，重复执行不产生副作用）。
        try:
            from app.services.change_service import dedupe_and_sync_changes

            dedupe = dedupe_and_sync_changes(db)
            result["diff_dedupe"] = dedupe
        except Exception as exc:  # noqa: BLE001
            logger.warning("差异去重同步失败（不影响核查结果）：%s", exc)
            result["diff_dedupe"] = None
        # 发现变更后自动派生全文下载任务，形成「核查→派单」闭环。
        # 放在 commit 之后：即使任务派生异常也不影响已落库的状态核查结果。
        try:
            from app.services.fulltext_task import sync_tasks_from_diffs

            sync = sync_tasks_from_diffs(db)
            result["fulltext_tasks_created"] = sync["created"]
        except Exception as exc:  # noqa: BLE001
            logger.warning("派生全文下载任务失败（不影响核查结果）：%s", exc)
            result["fulltext_tasks_created"] = 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return result
