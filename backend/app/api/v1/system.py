from datetime import date

import logging
import os
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_current_user, require_permission
from app.core.config import settings
from app.core.permissions import PERMISSION_CATALOG, ROLE_DEFINITIONS, Perm
from app.datasource import limiter
from app.db.session import get_db
from app.models.rbac import User
from app.schemas import ReportPeriodSyncRequest, SyncRequest
from app.services import report_period_service
from app.services.audit_service import write_audit
from app.services.contract_service import fetch_contract
from app.services.feishu_bot_service import snapshot as feishu_bot_snapshot
from app.services.scope_service import get_visible_advertiser_ids
from app.services.sync_service import sync_date, sync_recent_days

router = APIRouter(tags=["system"])

logger = logging.getLogger(__name__)

_POWERSHELL = os.path.join(
    os.environ.get("WINDIR", r"C:\Windows"),
    "System32",
    "WindowsPowerShell",
    "v1.0",
    "powershell.exe",
)
_RESTART_LOCK = threading.Lock()
# 同一时间只允许一次重启请求；120 秒内重复调用直接 409，避免把自己反复打断。
_RESTART_STATE = {"pending": False, "started_at": 0.0}
_RESTART_WINDOW_SECONDS = 120
_RESTART_DELAY_SECONDS = 2.0
_RESTART_TASK_NAME = "RestartQianchuanConsole"


def _begin_restart() -> bool:
    now = time.monotonic()
    with _RESTART_LOCK:
        if (
            _RESTART_STATE["pending"]
            and now - _RESTART_STATE["started_at"] < _RESTART_WINDOW_SECONDS
        ):
            return False
        _RESTART_STATE["pending"] = True
        _RESTART_STATE["started_at"] = now
        return True


def _finish_restart() -> None:
    with _RESTART_LOCK:
        _RESTART_STATE["pending"] = False


def _spawn_restart_helper() -> None:
    """通过已注册的 SYSTEM 计划任务重启服务。

    服务本身以 LocalSystem 运行，计划任务的安全描述符对 SY 是全权，
    因此不需要再给当前登录账号授权，也不需要 WMI 脚本文件。
    """
    try:
        result = subprocess.run(
            ["schtasks.exe", "/run", "/tn", _RESTART_TASK_NAME],
            timeout=20,
            capture_output=True,
            text=True,
            check=False,
        )
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        if result.returncode == 0:
            logger.warning(
                "已触发计划任务 %s 重启 %s：%s",
                _RESTART_TASK_NAME,
                settings.qc_service_name,
                output,
            )
            threading.Timer(_RESTART_WINDOW_SECONDS, _finish_restart).start()
            return
        raise RuntimeError(f"schtasks 返回 {result.returncode}: {output}")
    except Exception:
        logger.exception("触发计划任务失败，尝试 WMI 内联命令兜底")

    # 兜底：WMI 内联命令，不经过 .ps1 文件（本机 WMI 子进程执行脚本会被策略拦截）。
    svc = settings.qc_service_name
    command_line = (
        f'"{_POWERSHELL}" -NoProfile -WindowStyle Hidden -Command "'
        f"Start-Sleep -Seconds 2; Stop-Service -Name {svc} -Force; "
        f'Start-Sleep -Seconds 5; Start-Service -Name {svc}"'
    )
    ps = (
        "$c = '" + command_line.replace("'", "''") + "'; "
        "$r = ([wmiclass]'Win32_Process').Create($c); "
        "if (-not $r -or $r.ReturnValue -ne 0) { exit 1 }"
    )
    try:
        result = subprocess.run(
            [_POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            timeout=20,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"WMI 内联命令返回 {result.returncode}")
        logger.warning("已提交 WMI 内联重启命令：%s", svc)
        threading.Timer(_RESTART_WINDOW_SECONDS, _finish_restart).start()
    except Exception:
        logger.exception("WMI 兜底也失败，需要管理员手动重启")
        _finish_restart()


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/meta/rate-limit")
def rate_limit_status():
    """千川回源闸门状态 + 每接口平台配额与本地调用统计。

    40100 是平台「接口总频控」（所有开发者共享、动态调整），不是账户级；
    这里把平台配额（控制台录入）与本地滚动 1 秒峰值、近 30 天调用量放在一起，
    便于判断是平台总频控还是我们自己的突发流量。
    """
    return {
        **limiter.snapshot(),
        **limiter.usage_snapshot(30),
        "localP95": limiter.p95_snapshot(3600),
        "alerts": limiter.alerts(),
    }


@router.post("/admin/restart-service", status_code=202)
def restart_service(
    request: Request,
    confirm: str = Query(default="", description="跨机调用时的一次性确认 token"),
    user: User = Depends(require_permission(Perm.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    """服务自重启：返回 202 后由 WMI 创建独立进程执行停/起。

    安全边界：
    - 必须登录且具备 user:manage（仅管理员角色）；
    - 默认只允许本机 127.0.0.1/::1 调用；
    - 跨机调用必须带 `confirm=<RESTART_CONFIRM_TOKEN>`，未配置 token 时一律拒绝；
    - 120 秒内重复请求返回 409，防重入。
    """
    host = request.client.host if request.client else ""
    is_local = host in ("127.0.0.1", "::1", "localhost")
    token_ok = bool(settings.restart_confirm_token) and confirm == settings.restart_confirm_token
    if not is_local and not token_ok:
        raise HTTPException(
            status_code=403,
            detail="仅允许本机调用；跨机调用需配置 RESTART_CONFIRM_TOKEN 并携带 confirm 参数",
        )
    if not _begin_restart():
        raise HTTPException(status_code=409, detail="已有重启请求在处理中，请 120 秒后再试")

    try:
        write_audit(
            db,
            user,
            action="system:restart_service",
            resource_type="service",
            resource_id=settings.qc_service_name,
            detail={
                "client": host,
                "local": is_local,
                "delaySeconds": int(_RESTART_DELAY_SECONDS),
            },
            ip=client_ip(request),
        )
    except Exception:  # 审计失败不能阻止重启，但要留痕
        logger.exception("重启审计写入失败")
    logger.warning("管理员 %s 触发服务自重启（client=%s）", user.username, host)
    threading.Timer(_RESTART_DELAY_SECONDS, _spawn_restart_helper).start()
    return {
        "status": "accepted",
        "service": settings.qc_service_name,
        "delaySeconds": int(_RESTART_DELAY_SECONDS),
        "message": "服务将在约 2 秒后重启，请 20 秒后刷新页面",
    }


@router.get("/meta/feishu-bot")
def feishu_bot_status():
    """飞书群机器人连接状态：不翻日志也能确认长连接是否起来、有没有收到事件。"""
    return feishu_bot_snapshot()


@router.get("/meta/system")
def system_meta():
    """把「哪些是模拟、哪些是真实」直接暴露给前端做提示条。"""
    return {
        "appName": settings.app_name,
        "dataSource": settings.data_source,
        "executor": settings.executor,
        "reportInterface": "qianchuan/report/uni_promotion/data/get",
        "promotionScopes": [
            {"value": "live", "label": "直播全域"},
            {"value": "product", "label": "商品全域"},
            {"value": "total", "label": "合计"},
        ],
        "defaultPromotionScope": "live",
        "defaultGranularity": "day",
        # 全域推广报表没有 time_granularity 参数，真实源只有日粒度
        "supportsHourly": settings.data_source == "mock",
        "roiBasis": "total_prepay_and_pay_settle_overall_roi2_1h（1h净成交综合ROI，分母含达人佣金）",
        "roiAvailable": True,
        "roiNotice": "转乘方后全站统一：成本为综合成本 stat_cost_for_overall_roi2（含达人佣金），ROI 为1h净成交综合ROI；24h 接口开放后通过 QC_NET_SETTLE_ROI_WINDOW=24h 一处切换",
        "revenueNotice": "整体成交金额含券；净成交、退款按 1 小时结算口径。字段缺失时显示「— 不可用」，不按 0 计算",
        "phase2Enabled": False,
        "mockDataSource": settings.data_source == "mock",
        "mockExecutor": settings.executor == "mock",
        # 调控任务真实执行开关（BOOST_REAL_EXECUTE），默认 false
        "boostRealExecute": settings.boost_real_execute,
        "boostNotice": (
            "真实执行已开启：确认后调用千川 control_task/create 并产生实际消耗"
            if settings.boost_real_execute
            else "真实执行未开启：只做预校验与模拟记录，不会下单"
        ),
        # 自动追投真实执行开关（AUTO_BOOST_REAL_EXECUTE），默认 false：
        # 必须与 boostRealExecute 同时为 true 才会真正建单（见 auto_boost_service._real_execute）
        # 前端四态标签直接读该字段；缺字段会回落 false，把「未知」显示成「关闭」
        "autoBoostRealExecute": bool(settings.auto_boost_real_execute),
        "autoBoostNotice": (
            "自动追投真实执行已开启：自动追投命中后会调用千川建单"
            if settings.auto_boost_real_execute and settings.boost_real_execute
            else "自动追投真实执行未开启：只做判断与记录，不会建单"
        ),
        "maxBatchSize": settings.max_batch_size,
        "hourlyCallLimit": settings.account_hourly_call_limit,
        "cooldownSeconds": settings.plan_cooldown_seconds,
        # 报表分区：乘方期间 OVER_ALL_DATA / 全域期间 UNI_DATA / 合并 ALL_DATA
        "reportDataPeriod": settings.report_data_period,
        # 千川回源闸门实时状态：熔断时前端顶部提示
        "qcGate": limiter.snapshot(),
        # 账户余额 / 日预算 / ROI 目标：三个不同来源，缺失时前端显示「— 不可用」
        "accountFields": {
            "balance": {
                "available": True,
                "source": "qianchuan/account/balance/get（account_general_total）",
                "level": "account",
                "notice": "余额取 account_general_total，接口单位 1/100000 元，已换算成元；取不到时显示「—」",
            },
            "dailyBudget": {
                "available": False,
                "source": "qianchuan/uni_promotion/list（计划 budget）",
                "level": "plan",
                "notice": "无账户日预算接口，只取直播主计划 budget；商品计划预算尚未接入",
            },
            "roiTarget": {
                "available": True,
                "source": "qianchuan/uni_promotion/list（计划 roi2_goal）",
                "level": "plan",
                "notice": "只取直播主计划 roi2_goal；乘方下为综合营销ROI目标，与净成交ROI口径不同，多计划不一致时不展示",
            },
        },
        # 调控能力：开放平台已开放的执行接口 + 未开放能力的说明
        "controlCapabilities": {
            "boost": {
                "available": True,
                "api": "qianchuan/uni_promotion/ad/control_task/create",
                "permission": "工具-全域计划调控工具",
                "realExecute": settings.boost_real_execute,
                "notice": "直播：短视频追投（放量/控成交成本/控净成交ROI）；商品：一键起量、素材追投。单次≤20个视频，预算需 ≥100 元且低于计划预算",
            },
            "smartControl": {
                "available": True,
                "api": "qianchuan/uni_promotion/ad/control_task/smart_control/status/update",
                "notice": "一键调速仅适用于直播全域一键控量计划",
            },
            "costControl": {
                "available": True,
                "api": "qianchuan/roi/goal/update + 计划更新",
                "notice": "开放平台没有「一键控本」scene，按计划批量改 ROI 目标/预算近似实现",
            },
            "searchFirstScreen": {
                "available": False,
                "reason": "开放平台未提供搜索抢首屏写接口；商品计划页已按后台截图建模，当前仅模拟执行",
                "fallbackUrl": "https://qianchuan.jinritemai.com",
            },
            "crowdBoost": {
                "available": False,
                "reason": "人群不是独立追投类型，而是控成本追投里的定向参数（年龄/性别/地域/达人/新客/粉丝）",
                "fallbackUrl": "https://qianchuan.jinritemai.com",
            },
        },
    }


@router.get("/system/contract")
def report_contract(
    force: bool = Query(default=False, description="忽略进程内缓存，强制回源"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """乘方报表契约自检：4 个 topic 的 metrics / dimensions / query_limit.max_day。

    只读；上游失败时返回 status=error + reason，不猜测字段、不造假数据。
    """
    return fetch_contract(db, force=force)


@router.get("/meta/permissions")
def permission_meta(user: User = Depends(get_current_user)):
    return {"catalog": PERMISSION_CATALOG, "roles": ROLE_DEFINITIONS}


@router.get("/system/report-periods")
def report_period_options(
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
):
    """可选报表分区字典。

    C-2（全域期间截止日）未定：这里刻意不返回默认分区，前端必须让用户显式选择。
    """
    return report_period_service.options()


@router.get("/system/report-period")
def report_period_query(
    data_period: str = Query(default="", description="必填：OVER_ALL_DATA / UNI_DATA / ALL_DATA"),
    startDate: date = Query(..., description="开始日期（含）"),
    endDate: date = Query(..., description="结束日期（含）"),
    advertiserId: str = Query(default="", description="账户，留空=全部可见账户"),
    promotionScope: str = Query(default="", description="live / product，留空=两者"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """按显式分区回溯历史全域数据（只读冷备表，不参与默认合计）。

    data_period 未传直接 400 并回可选值：分区决定口径，禁止静默回落默认分区。
    """
    if not advertiserId:
        visible = get_visible_advertiser_ids(db, user)
        if len(visible) == 1:
            advertiserId = visible[0]
    try:
        return report_period_service.query(
            db,
            data_period,
            startDate,
            endDate,
            advertiser_id=advertiserId,
            promotion_scope=promotionScope,
        )
    except report_period_service.ReportPeriodError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/system/report-period/coverage")
def report_period_coverage(
    data_period: str = Query(default="", description="必填：OVER_ALL_DATA / UNI_DATA / ALL_DATA"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """冷备覆盖情况：哪些账户已冻结到哪一天，用于判断是否还要补同步。

    与查询接口一致：分区必须显式传，C-2 未定前不设默认值。
    """
    try:
        return report_period_service.coverage(db, data_period)
    except report_period_service.ReportPeriodError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/system/report-period/sync")
def report_period_sync(
    payload: ReportPeriodSyncRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.SYNC_RUN)),
    db: Session = Depends(get_db),
):
    """历史全域分区冷备同步（只写不读）：data_period 固定 UNI_DATA。"""
    advertiser_ids = payload.advertiserIds or get_visible_advertiser_ids(db, user)
    try:
        return report_period_service.sync_history(
            db,
            advertiser_ids,
            payload.startDate,
            payload.endDate,
            user=user,
            ip=client_ip(request),
        )
    except report_period_service.ReportPeriodError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/sync/metrics")
def sync_metrics(
    payload: SyncRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.SYNC_RUN)),
    db: Session = Depends(get_db),
):
    if payload.days > 1:
        result = sync_recent_days(db, min(payload.days, 30))
    else:
        result = sync_date(db, payload.targetDate or date.today())
    write_audit(
        db,
        user,
        action="sync.metrics",
        resource_type="metrics",
        resource_id=payload.targetDate.isoformat() if payload.targetDate else "today",
        detail={"days": payload.days},
        ip=client_ip(request),
    )
    return result
