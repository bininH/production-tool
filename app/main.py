"""FastAPI 应用入口。"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth
from app.config import BASE_DIR, remember_origin, settings
from app.database import init_db
from app.routers import (
    analog, audit, dashboard, dcs_test, devices, frequency, fs, kdocs, ocr, sf6, standards, tasks, tools,
)
from app.services import scheduler as scheduler_service
from app.services import device_service
from app.services.seed import seed_data

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_data()
    # 设备库首次启动用本地缓存初始化；在线最新数据由用户手动同步触发。
    from app.database import SessionLocal
    with SessionLocal() as _db:
        try:
            device_service.seed_from_cache(_db)
        except Exception:  # 缓存初始化失败不影响平台启动
            pass
    scheduler_service.start_scheduler()
    yield
    scheduler_service.stop_scheduler()


app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)

PUBLIC_PATHS = {"/login", "/api/auth/login", "/api/health"}


@app.middleware("http")
async def login_guard(request: Request, call_next):
    """班组共用登录门禁：未登录的页面重定向 /login，API 返回 401。"""
    path = request.url.path
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    if path not in ("/api/health",):
        remember_origin(f"{proto}://{host}")
    if path not in PUBLIC_PATHS and not path.startswith("/static/login."):
        if not (auth.is_authenticated(request) or auth.is_callback_request(request)):
            if path.startswith("/api/"):
                return JSONResponse({"detail": "未登录或登录已过期，请重新登录"}, status_code=401)
            return RedirectResponse(url="/login", status_code=302)
    return await call_next(request)


app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(standards.router)
app.include_router(audit.router)
app.include_router(tools.router)
app.include_router(tasks.router)
app.include_router(dcs_test.router)
app.include_router(frequency.router)
app.include_router(fs.router)
app.include_router(devices.router)
app.include_router(sf6.router)
app.include_router(analog.router)
app.include_router(ocr.router)
app.include_router(kdocs.router)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/login")
def login_page():
    return FileResponse(STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"})


@app.get("/")
def index():
    # 入口页禁用缓存，避免旧侧栏/旧脚本继续生效；静态资源本身已加版本查询参数。
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace("</head>", "<script>window.PT_CLOUD_MODE = true;</script></head>", 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.app_name, "version": settings.app_version}
