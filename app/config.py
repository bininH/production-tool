"""应用配置。"""
import os
import shutil
import threading
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    """平台配置，可通过环境变量 PT_* 或 .env 文件覆盖。"""

    app_name: str = "生产工具平台"
    app_version: str = "0.9.3"

    data_dir: Path = DATA_DIR
    database_url: str = f"sqlite:///{DATA_DIR / 'platform.db'}"

    # 标准库定期检查间隔（天）。业务口径"每3个月"暂按 90 天实现，
    # 后续可改为精确的季度 Cron（如 month='1,4,7,10', day=1）。
    standards_check_interval_days: int = 90
    scheduler_enabled: bool = True
    timezone: str = "Asia/Shanghai"

    # 标准文件落盘目录（导入时把源 PDF 复制进来，使平台自包含）。
    standards_file_dir: Path = DATA_DIR / "standards"
    # 标准文件默认来源目录，可通过 PT_STANDARDS_SOURCE_DIR 覆盖（云端默认指向自带目录）。
    standards_source_dir: Path = DATA_DIR / "standards"
    # 云端模式：禁用本机弹窗/目录浏览/本机 CLI，统一走浏览器上传与降级提示。
    cloud_mode: bool = False
    # 平台对外访问地址：留空时自动取本次请求的 Host（兼容云端反代域名）。
    public_base_url: str = ""
    # 全文工单回调专用令牌：留空则回调接口同样需要登录；云端由 .env 注入。
    callback_token: str = ""

    # ===== 全文下载任务 · Webhook 自动派单 =====
    # webhook 接收地址：外部 Agent（WorkBuddy / DeepSeek Harness）提供的 HTTP 端点。
    # 平台在任务生成/派单后把工单以 JSON POST 过去。留空则只派单、不推送。
    dispatch_webhook_url: str = ""
    # 内置回显接收端（供自测）：POST 到本地 /api/audit/webhook/mock，不产生副作用。
    webhook_mock_url: str = "http://127.0.0.1:8000/api/audit/webhook/mock"
    dispatch_auto_enabled: bool = True  # 任务生成后是否自动派单并推送
    dispatch_default_assignee: str = "workbuddy"  # 自动派单默认接单方
    dispatch_webhook_timeout: float = 5.0  # 推送超时（秒），失败降级不阻塞主流程

    # ===== DCS 性能试验模块 =====
    # SOE 报告模板与产物目录
    dcs_template_dir: Path = DATA_DIR / "templates"
    dcs_report_dir: Path = DATA_DIR / "soe_reports"
    dcs_upload_dir: Path = DATA_DIR / "soe_uploads"
    soe_template_name: str = "SOE性能测试报告模板.docx"

    # ===== 火电一次调频模块（全流程：TK2 -> data/图 -> 指标 -> Word 模板报告）=====
    # 上传目录（自定义模板/死区图片）、产物报告目录（docx + 指标 xlsx）
    frequency_upload_dir: Path = DATA_DIR / "frequency_uploads"
    frequency_report_dir: Path = DATA_DIR / "frequency_reports"
    # TK2 通道检索词配置（7 类；缺失时回退 vendor 内置默认值）
    frequency_keywords_file: Path = DATA_DIR / "frequency_keywords.json"
    # 默认 Word 报告模板（优先使用的「默认模板」）：用户不另选模板时直接使用此文件；
    # 该文件缺失时回退到 data/templates 下的内置副本，保证仍可运行。
    frequency_default_template_file: Path = DATA_DIR / "templates" / "一次调频模板.docx"
    # 内置 Word 报告模板（回退副本）
    frequency_template_file: Path = DATA_DIR / "templates" / "一次调频模板.docx"

    # ===== 设备库模块（金山文档 · 热控室仪器台账）=====
    device_doc_url: str = "https://www.kdocs.cn/l/ci4vSX5EjpOu"
    device_doc_file_id: str = "EudtKpHAxrMvp7vaSmzK1xskcwQw47kz8"
    # kdocs-cli 可执行文件路径；留空时按系统 PATH 查找。
    kdocs_cli_path: str = ""
    # 本地解析结果缓存，供离线/CLI 不可用时回退
    device_seed_file: Path = DATA_DIR / "devices_2026.json"

    # ===== SF6 气体密度继电器校验模块 =====
    # 报告模板、上传 PDF、产物 docx、签名图片、云登记配置
    sf6_template_name: str = "SF6气体密度继电器校验报告模板-1.docx"
    sf6_upload_dir: Path = DATA_DIR / "sf6_uploads"
    sf6_report_dir: Path = DATA_DIR / "sf6_reports"
    sf6_signature_dir: Path = DATA_DIR / "sf6_signatures"
    sf6_cloud_config_file: Path = DATA_DIR / "sf6_cloud_config.json"
    # 扫描全能王 CLI（PDF -> 结构化 Markdown）；留空按 PATH 查找
    camscanner_cli_path: str = ""

    # ===== 模拟量扰动试验模块（原始记录 OCR/解析 -> 系统名称确认与判定 -> 趋势图匹配 -> 报告生成）=====
    # 上传记录与解析缓存、按次归档的报告目录、Word 报告模板（接受修订后的净版）
    analog_upload_dir: Path = DATA_DIR / "analog_uploads"
    analog_report_dir: Path = DATA_DIR / "analog_reports"
    analog_template_file: Path = DATA_DIR / "templates" / "模拟量扰动试验报告模板净版.docx"
    analog_default_unit: str = "7号机组"

    # env_file 用绝对路径，保证从任意工作目录启动都能读到项目根的配置
    model_config = SettingsConfigDict(env_prefix="PT_", env_file=BASE_DIR / ".env", extra="ignore")


settings = Settings()


def resolve_camscanner_cli() -> str:
    """扫描全能王 CLI 路径：配置优先，其次随包 Linux 客户端 / 系统 PATH。

    Windows 本机优先使用 PATH 中已安装的 camscanner-cli.exe；
    云端 Linux 使用随部署包一起上传的 tools/camscanner-cli，保证无需安装即可 OCR。
    """
    configured = settings.camscanner_cli_path
    if configured and Path(configured).is_file():
        return configured
    bundled = BASE_DIR / "tools" / "camscanner-cli"
    in_path = shutil.which("camscanner-cli")
    if os.name == "nt":
        if in_path:
            return in_path
        return str(bundled) if bundled.is_file() else "camscanner-cli"
    if bundled.is_file():
        return str(bundled)
    return in_path or "camscanner-cli"


def resolve_kdocs_cli() -> str:
    """金山文档 CLI 路径：配置优先，其次随包 Linux 客户端 / 系统 PATH。"""
    configured = settings.kdocs_cli_path
    if configured and Path(configured).is_file():
        return configured
    bundled = BASE_DIR / "tools" / "kdocs-cli"
    in_path = shutil.which("kdocs-cli")
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", "")) / "kdocs-cli" / "kdocs-cli.exe"
        if in_path:
            return in_path
        if local.is_file():
            return str(local)
        return str(bundled) if bundled.is_file() else "kdocs-cli"
    if bundled.is_file():
        return str(bundled)
    return in_path or "kdocs-cli"


# 记录最近一次外部请求的访问地址，供后台线程生成工单回填 URL 使用
_origin_lock = threading.Lock()
_last_origin = ""


def remember_origin(origin: str) -> None:
    """由 HTTP 中间件记录经反代后的实际访问根地址。"""
    global _last_origin
    if origin:
        with _origin_lock:
            _last_origin = origin.rstrip("/")


def api_base() -> str:
    """平台对外基础地址：显式配置优先，其次取最近一次请求 Host。"""
    with _origin_lock:
        fallback = _last_origin
    return (settings.public_base_url or fallback or "http://127.0.0.1:8000").rstrip("/")
