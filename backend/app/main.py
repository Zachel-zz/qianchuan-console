import logging
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.core.config import settings
from app.datasource.limiter import CircuitOpenError
from app.db.init_db import init_database
from app.services import (
    baseline_monitor_service,
    control_task_reconcile_service,
    daily_report_service,
    feishu_bot_service,
    live_analysis_scheduler,
    live_scheduler,
    product_catalog_service,
    rate_limit_watchdog_service,
    stock_boost_service,
)

# 应用日志落盘：调度每轮「翻页方式 / 请求数 / add / 追投判定」只走 INFO，
# 不落文件的话重启即丢，事后无法核对「这一轮是跳过了还是做了全量」。
_LOG_DIR = Path(__file__).resolve().parents[2] / "logs"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
_APP_LOGGER = logging.getLogger("app")
if not any(isinstance(h, RotatingFileHandler) for h in _APP_LOGGER.handlers):
    _file_handler = RotatingFileHandler(
        _LOG_DIR / "app.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    _file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    _APP_LOGGER.addHandler(_file_handler)
_APP_LOGGER.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 本地一键启动：建表 + 幂等种子数据；生产环境应改为迁移脚本
    init_database(with_metrics=settings.auto_seed)
    # 近三天基线只有一个计算入口：60 秒轻量轮询「缓存窗口是否还覆盖昨天」，
    # 开机缓存为空会立即算一次，跨零点后同一条件触发重算
    stock_boost_service.start_baseline_poller()
    # 直播盯盘：状态 60 秒 / 素材快照 300 秒两条独立节拍
    live_scheduler.start()
    # 直播分析场次同步：00:30 A / 00:40 B / 今日在播 30 分钟刷新 / 首次回补 30 天
    live_analysis_scheduler.start()
    # 调控任务后台对账：5 分钟一轮，外部改动同步到本地并对页面缓存失效
    control_task_reconcile_service.start()
    # 商品维度 / 计划-商品-素材归属 / 素材日消耗拆分（按日快照）
    product_catalog_service.start()
    # 后台导出基准差额监控：11~50 天每日比对 + 第 50 天冻结确认（只读本地库）
    baseline_monitor_service.start()
    # 每日 08:00 渠道预算提醒卡片（同一天只发一次）
    daily_report_service.start()
    # 千川限流巡检：每分钟评估接口冷却/连续撞线/峰值，状态变化时写日志
    rate_limit_watchdog_service.start()
    # 飞书群机器人（只读）：长连接事件订阅；凭证缺失或开关关闭时自动跳过
    try:
        feishu_bot_service.start()
    except Exception:  # 机器人异常不能影响后端主链路
        logging.getLogger("app").exception("飞书机器人启动失败，已跳过")
    yield
    rate_limit_watchdog_service.stop()
    feishu_bot_service.stop()


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_prefix)


@app.exception_handler(CircuitOpenError)
async def _circuit_open_handler(request: Request, exc: CircuitOpenError):
    """千川限流熔断期：明确返回 503，前端提示稍后再试而不是 500。"""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


# 前端构建产物：由后端 8000 同源提供，同事只需访问 http://<本机IP>:8000
# 5173 的 Vite 开发方式仍可用，但不再是必需。
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="assets",
    )


@app.get("/")
def root():
    index_file = FRONTEND_DIST / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})
    return {"name": settings.app_name, "docs": "/docs", "health": f"{settings.api_prefix}/health"}


@app.get("/{full_path:path}", include_in_schema=False)
def spa_fallback(full_path: str):
    """SPA 路由回退：刷新 /dashboard 等子路由时返回 index.html，接口路径不接管。"""
    if not FRONTEND_DIST.is_dir() or full_path.startswith(("api/", "docs", "openapi.json", "redoc")):
        raise HTTPException(status_code=404, detail="Not Found")
    target = (FRONTEND_DIST / full_path).resolve()
    if FRONTEND_DIST.resolve() in target.parents and target.is_file():
        return FileResponse(target)
    return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
