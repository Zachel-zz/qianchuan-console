"""直播分析接口：场次列表 + 场次下钻（仅后端，前端下一轮接）。

权限沿用现有 JWT/RBAC：看板权限 dashboard:view + 行级账户范围（越权 403）。
"""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.v1.dashboard import scoped_ids
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.services import live_analysis_service, today_live_service

router = APIRouter(tags=["live-analysis"])

DEFAULT_RANGE_DAYS = 7


@router.get("/live-analysis/aweme-avatar")
def get_aweme_avatar(
    advertiserId: str = Query(..., description="账户 ID"),
    awemeId: str = Query("", description="抖音号 ID；不传时用账户最近同步的那一个"),
    db: Session = Depends(get_db),
):
    """抖音头像代理：302 到最新的签名直链，签名过期由后端回源刷新。

    为什么不需要登录：`<img src>` 无法带 Authorization 头。本接口只做
    「公开抖音头像直链」的跳转，不返回任何经营数据；且只对库里已存在的
    advertiserId 回源，避免被当成任意地址的上游代理。
    """
    payload = today_live_service.resolve_aweme_avatar(db, advertiserId, awemeId)
    if not payload.get("url"):
        raise HTTPException(status_code=404, detail=payload.get("reason") or "暂无抖音头像")
    return RedirectResponse(
        payload["url"],
        status_code=302,
        # 浏览器只缓存 60 秒：真正的刷新由后端 10 分钟缓存控制
        headers={"Cache-Control": "public, max-age=60"},
    )


def _date_range(start_date: date | None, end_date: date | None) -> tuple[date, date]:
    """默认近 7 天（含今天，北京日切）；起止颠倒直接 400，不做静默交换。"""
    today = live_analysis_service.bj_now().date()
    end = end_date or today
    start = start_date or (end - timedelta(days=DEFAULT_RANGE_DAYS - 1))
    if start > end:
        raise HTTPException(status_code=400, detail="startDate 不能晚于 endDate")
    return start, end


@router.get("/live-analysis/sessions")
def list_live_sessions(
    advertiserId: str | None = Query(None, description="账户 ID；不传=当前账号可见的全部账户"),
    startDate: date | None = Query(None, description="开播日期起（北京，YYYY-MM-DD）"),
    endDate: date | None = Query(None, description="开播日期止（北京，YYYY-MM-DD）"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """场次列表：默认按开播时间倒序，分页默认 10。"""
    ids = scoped_ids(db, user, advertiserId)
    start, end = _date_range(startDate, endDate)
    if not ids:
        return {
            "total": 0,
            "page": page,
            "pageSize": pageSize,
            "dateRange": {"startDate": start.isoformat(), "endDate": end.isoformat()},
            "items": [],
            "notes": "当前账号没有可见的投放账户",
        }
    return live_analysis_service.list_sessions(db, ids, start, end, page, pageSize)


@router.get("/live-analysis/sessions/{room_id}")
def get_live_session(
    room_id: str,
    advertiserId: str = Query(..., description="账户 ID（必填，行级权限校验）"),
    statDate: date | None = Query(
        None, description="北京日切日期 YYYY-MM-DD；同一 roomId 跨天多场时用来定位"
    ),
    startAt: str | None = Query(
        None, description="北京开播时间 YYYY-MM-DD HH:MM:SS（列表行的 startAt）；同日多场时用来定位"
    ),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """场次详情：平台场次指标原值 + 素材小时桶整桶归因 + 四类分项/差额/溢出 + 说明。

    statDate / startAt 都可选：都不传时保持原行为取最新一场；
    传了就按「日期 + 开播时间」精确定位，避免同一 roomId 跨天多场时总打开最新那场。
    """
    allowed = scoped_ids(db, user, advertiserId)
    if advertiserId not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该账户")
    try:
        payload = live_analysis_service.session_detail(
            db, advertiserId, str(room_id), stat_date=statDate, start_at=startAt
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload is None:
        raise HTTPException(status_code=404, detail="场次不存在或尚未同步")
    return payload
