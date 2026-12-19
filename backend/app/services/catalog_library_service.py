"""商品库 / 素材库查询服务：按日期口径聚合投放数据并打通归因链路。

口径（与 product_catalog_service 保持一致）：
- 事实表只含视频素材（同步时筛 roi2_material_type_v3=3，图片素材不纳入）；
- fact_material_daily.plan_type=product 的视频素材消耗/成交 = 商品计划直接成交；
- fact_material_daily.plan_type=live 的视频素材消耗/成交 = 推直播；
- 同一素材行的 cost/gmv/settle_amount 同基数，ROI 由该行净成交/消耗计算；
- 素材 → 计划 → 商品：bridge_plan_material.product_ids / product_info_json；
- 素材 → 直播间场次：bridge_material_session（快照增量落点对齐场次时间窗）；
- 直播间 ID：live_rooms（账户维度映射），场次 ID 沿用 M0 的 session_id。

拿不到的字段一律返回 None / 空数组，不造数。
"""
from __future__ import annotations

import json
import logging
import statistics
import time as _time
from datetime import date, datetime, time, timedelta

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.models.advertising import Advertiser, LiveRoom
from app.models.catalog import (
    BridgePlanMaterial,
    DimProduct,
    FactMaterialDaily,
    FactPlanProductDaily,
)
from app.core.config import settings
from app.core.metric_fields import (
    NET_SETTLE_ROI_FIELD,
    NET_SETTLE_ROI_LABEL,
    OVERALL_COST_FIELD,
)
from app.models.m0 import BridgeMaterialSession
from app.models.doudian import DoudianLiveRoomProductWeekly, DoudianProductCarrierWeekly, DoudianVideoCartWeekly
from app.services import baseline_service, material_pool_service
from app.services.dashboard_service import resolve_period
from app.services.manual_backend_service import summarize as summarize_manual_backend

logger = logging.getLogger(__name__)

# 区间未补全时，用千川区间汇总估算缺口金额；缓存 5 分钟避免轮询反复打接口。
_REPORT_TOTALS_CACHE: dict[tuple, tuple[float, dict]] = {}
_REPORT_GAP_FIELDS = [
    OVERALL_COST_FIELD,
    "total_pay_order_gmv_include_coupon_for_roi2",
    "total_order_settle_amount_for_roi2_1h",
]


def _report_range_totals(
    db, advertiser_ids: list[str], begin: date, finish: date
) -> dict | None:
    from app.services import material_board_service as mbs

    key = (
        tuple(sorted(str(item) for item in advertiser_ids)),
        begin.isoformat(),
        finish.isoformat(),
    )
    now = _time.time()
    cached = _REPORT_TOTALS_CACHE.get(key)
    if cached and now - cached[0] < 300:
        return cached[1]
    totals = {field: 0.0 for field in _REPORT_GAP_FIELDS}
    try:
        token = mbs._access_token(db)
        for advertiser_id in advertiser_ids:
            body, _err = mbs._get(
                "/open_api/v1.0/qianchuan/report/uni_promotion/data/get/",
                {
                    "advertiser_id": str(advertiser_id),
                    "data_topic": "OVERALL_ROI_PRODUCT_PROJECT",
                    "data_period": settings.report_data_period,
                    "dimensions": "[]",
                    "metrics": json.dumps(_REPORT_GAP_FIELDS),
                    "filters": "[]",
                    "order_by": "[]",
                    "start_time": f"{begin.isoformat()} 00:00:00",
                    "end_time": f"{finish.isoformat()} 23:59:59",
                    "page": 1,
                    "page_size": 10,
                },
                token,
            )
            if not body:
                return None
            for row in (body.get("data") or {}).get("rows") or []:
                for field in _REPORT_GAP_FIELDS:
                    totals[field] += float(
                        ((row.get("metrics") or {}).get(field) or {}).get("Value") or 0
                    )
    except Exception:
        logger.debug("区间缺口金额估算失败", exc_info=True)
        return None
    _REPORT_TOTALS_CACHE[key] = (now, totals)
    return totals

BEIJING_OFFSET = timedelta(hours=8)
MAX_PAGE_SIZE = 200

# fact_plan_product_daily.source：区分商品自选计划与全店托管计划
PLAN_SOURCE_LABELS = {
    "ad_product_get": "商品自选计划",
    "promshop_product_get": "全店托管计划",
    "bridge_plan_material": "商品自选计划",
}

METRIC_FIELDS = (
    "cost",
    "gmv",
    "order_count",
    "settle_amount",
    "settle_order_count",
    "refund_amount",
    "refund_order_count",
)

# 事实表只接入了视频素材：同步时固定筛 roi2_material_type_v3=3（图片素材 1/2 不纳入）
METRIC_SCOPE = {
    "factTable": "fact_material_daily",
    "materialType": "video",
    "materialTypeFilter": "roi2_material_type_v3=3",
    "productPlanType": "product",
    "costField": OVERALL_COST_FIELD,
    "gmvField": "total_pay_order_gmv_include_coupon_for_roi2",
    "settleField": "total_order_settle_amount_for_roi2_1h",
    "roiField": NET_SETTLE_ROI_FIELD,
    "roiLabel": NET_SETTLE_ROI_LABEL,
    "overallTable": "fact_plan_product_daily",
    "overallSource": "uni_promotion/ad/product/get stats_info",
    "overallNote": (
        "商品库收起行 = 计划商品整体口径（fact_plan_product_daily），"
        "包含该商品计划下全部素材类型；展开行再拆视频素材直接成交与非视频差额。"
    ),
    "note": (
        "视频素材口径来自 fact_material_daily，仅含 roi2_material_type_v3=3 的视频素材；"
        "消耗/成交/净成交/ROI 取自同一批素材行，不包含图片素材。"
    ),
    "productNote": (
        "收起行 = fact_plan_product_daily（ad/product/get 计划商品 stats_info，"
        "自选商品计划与全店托管计划均已纳入），含视频与非视频全部素材；"
        "展开行视频素材来自 fact_material_daily，非视频为整体减视频的差额；"
        "「整体成交金额」为毛口径（total_pay_order_gmv_include_coupon_for_roi2，含券、"
        "未剔除异常交易）；后台口径还会剔除直播间支付后 ≤60 秒退款、支付同日异常关单、"
        "购物车凑单 ≤60 秒退款，这部分需对照后台页面人工录入；"
        "「1h 净成交」为 1 小时结算口径（total_order_settle_amount_for_roi2_1h），"
        "「1h 退款率」= 1h 退款金额 ÷ 整体成交金额（毛），两者不能与后台整体成交互相减；"
        "后台素材报表含 material_id=- 的无 ID 汇总行，无法归属到具体素材，计入非视频差额；"
        "两套口径分别标注，不混用。"
    ),
}


def empty_metrics() -> dict:
    return {field: 0.0 for field in METRIC_FIELDS}


# 千川素材播放/点击指标（fact_material_daily 新增列）。次数直接求和；比率是百分数，
# 跨天/跨侧合并时按「播放次数」加权，不能简单平均。老数据列为 NULL → 合并后仍为 None（显示「—」）。
PLAY_COUNT_FIELDS = ("show_cnt", "click_cnt", "play_cnt", "like_cnt", "comment_cnt", "follow_cnt")
PLAY_RATE_FIELDS = (
    "play_2s_rate", "play_3s_rate", "play_5s_rate", "play_10s_rate",
    "avg_watch_sec", "play_finish_rate",
)


def empty_play() -> dict:
    return {field: 0.0 for field in PLAY_COUNT_FIELDS + PLAY_RATE_FIELDS}


def _add_play(target: dict, source: dict) -> None:
    """合并播放桶：source 里比率已是「率×播放次数」的加权累加值。"""
    for field in PLAY_COUNT_FIELDS + PLAY_RATE_FIELDS:
        value = source.get(field)
        if value is not None:
            target[field] += float(value)


def _finalize_play(bucket: dict) -> dict:
    play_cnt = float(bucket.get("play_cnt") or 0)
    show_cnt = float(bucket.get("show_cnt") or 0)
    click_cnt = float(bucket.get("click_cnt") or 0)
    has_play = play_cnt > 0
    rates = {
        field: (round(float(bucket.get(field) or 0) / play_cnt, 2) if has_play else None)
        for field in PLAY_RATE_FIELDS
    }
    return {
        "showCount": int(show_cnt) if show_cnt else None,
        "clickCount": int(click_cnt) if click_cnt else None,
        "playCount": int(play_cnt) if play_cnt else None,
        "likeCount": int(float(bucket.get("like_cnt") or 0)),
        "commentCount": int(float(bucket.get("comment_cnt") or 0)),
        "followCount": int(float(bucket.get("follow_cnt") or 0)),
        "ctr": round(click_cnt / show_cnt * 100, 2) if show_cnt else None,
        "play2sRate": rates["play_2s_rate"],
        "play3sRate": rates["play_3s_rate"],
        "play5sRate": rates["play_5s_rate"],
        "play10sRate": rates["play_10s_rate"],
        # 2 秒跳出率 = 100% − 2 秒播放率
        "bounce2sRate": round(100 - rates["play_2s_rate"], 2) if rates["play_2s_rate"] is not None else None,
        "avgWatchSec": rates["avg_watch_sec"],
        "playFinishRate": rates["play_finish_rate"],
        "available": has_play or show_cnt > 0,
    }


def _ecpm_block(cost: float, order_count: float, play: dict) -> dict:
    """eCPM 分解：eCPM = 出价 × CTR × CVR × 1000。

    字段来源全部是 fact_material_daily 同一批素材行：
    - eCPM = 综合成本 ÷ 展示次数 × 1000（千次展现成本）
    - 出价（反推）= 综合成本 ÷ 订单数，即实际转化成本；计划里填的目标出价不在库里
    - CTR = 点击次数 ÷ 展示次数；CVR = 订单数 ÷ 点击次数
    推直播侧展示/点击取直播间展现与直播间观看次数（即进房口径），推商品侧取商品曝光/点击。
    展示缺失时 eCPM、CTR 为 None；点击为 0 时 CVR 为 None；无订单时出价为 None。
    一律返回 None（前端显示「—」），不拿 0 冒充。
    """
    show = play.get("showCount")
    click = play.get("clickCount")
    ecpm = round(cost / show * 1000, 2) if show else None
    ctr = round(click / show * 100, 2) if show and click is not None else None
    cvr = round(order_count / click * 100, 2) if click else None
    bid = round(cost / order_count, 2) if order_count else None
    check = (
        round(bid * (ctr / 100) * (cvr / 100) * 1000, 2)
        if bid is not None and ctr is not None and cvr is not None
        else None
    )
    return {
        "ecpm": ecpm,
        "bid": bid,
        "ctr": ctr,
        "cvr": cvr,
        # 用 出价×CTR×CVR×1000 还原的 eCPM，与 ecpm 的差异只来自中间值四舍五入
        "ecpmCheck": check,
        "showCount": show,
        "clickCount": click,
        "orderCount": round(order_count, 2),
        "cost": cost,
    }


def _add_metrics(target: dict, source: dict) -> None:
    for field in METRIC_FIELDS:
        target[field] += float(source.get(field) or 0)


def _finalize_metrics(bucket: dict) -> dict:
    cost = round(float(bucket.get("cost") or 0), 2)
    gmv = round(float(bucket.get("gmv") or 0), 2)
    settle = round(float(bucket.get("settle_amount") or 0), 2)
    refund_amount = round(float(bucket.get("refund_amount") or 0), 2)
    order_count = round(float(bucket.get("order_count") or 0), 2)
    refund_order_count = round(float(bucket.get("refund_order_count") or 0), 2)
    return {
        "cost": cost,
        "gmv": gmv,
        "orderCount": order_count,
        "settleAmount": settle,
        "settleOrderCount": round(float(bucket.get("settle_order_count") or 0), 2),
        "refundAmount": refund_amount,
        "refundOrderCount": refund_order_count,
        # 千川后台 1h 退款率 = 1h 退款金额 ÷ 整体成交金额（毛）
        "refundRate": round(refund_amount / gmv, 4) if gmv else None,
        # 订单口径仅用于核对，不替代金额口径
        "refundOrderRate": round(refund_order_count / order_count, 4) if order_count else None,
        # 1h净成交综合ROI = 1h 净成交金额 ÷ 综合成本，与千川后台口径一致
        "roi": round(settle / cost, 4) if cost else None,
        "payRoi": round(gmv / cost, 4) if cost else None,
    }


def resolve_window(
    db: Session,
    advertiser_ids: list[str],
    period: str | None,
    start_date: date | None,
    end_date: date | None,
) -> dict:
    """复用经营分析的日期口径；默认回落到素材事实表最新一天。"""
    fallback = date.today()
    query = select(func.max(FactMaterialDaily.stat_date))
    if advertiser_ids:
        query = query.where(FactMaterialDaily.advertiser_id.in_(advertiser_ids))
    latest = db.scalar(query)
    if latest:
        fallback = latest
    begin, finish, label, notice = resolve_period(period, start_date, end_date, fallback)
    return {
        "period": period or ("custom" if start_date and end_date else "latest"),
        "periodLabel": label,
        "startDate": begin.isoformat(),
        "endDate": finish.isoformat(),
        "notice": notice,
        "begin": begin,
        "finish": finish,
    }


def _window_utc(begin: date, finish: date) -> tuple[datetime, datetime]:
    """北京自然日窗口 → UTC naive 时间（库内 session 时间均为 UTC）。"""
    start = datetime.combine(begin, time.min) - BEIJING_OFFSET
    end = datetime.combine(finish + timedelta(days=1), time.min) - BEIJING_OFFSET
    return start, end


def _material_metrics(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
    baseline: dict | None = None,
    baseline_first: date | None = None,
) -> dict[tuple[str, str], dict]:
    """按账户 + 素材聚合事实表，同时拆出推直播 / 推商品（直接成交）两侧。

    素材级后台导出只覆盖推商品视频素材：命中「账户+日期+素材」且日期在
    11 天以前时，推商品（直接成交）一侧改用导出基准；0~10 天一律用接口最新值。
    推直播一侧与未出现在导出中的素材仍用接口。总计 = 推商品 + 推直播。
    """
    if not advertiser_ids:
        return {}
    baseline = baseline or {"days": set(), "rows": {}}
    baseline_first = baseline_first or baseline_service.interface_first_date()
    baseline_rows: dict[tuple[str, date, str], dict] = baseline.get("rows") or {}
    columns = [
        func.coalesce(func.sum(getattr(FactMaterialDaily, field)), 0)
        for field in METRIC_FIELDS
    ]
    rows = db.execute(
        select(
            FactMaterialDaily.advertiser_id,
            FactMaterialDaily.material_id,
            FactMaterialDaily.plan_type,
            FactMaterialDaily.stat_date,
            func.max(FactMaterialDaily.material_name),
            *columns,
        )
        .where(
            FactMaterialDaily.advertiser_id.in_(advertiser_ids),
            FactMaterialDaily.stat_date >= begin,
            FactMaterialDaily.stat_date <= finish,
        )
        .group_by(
            FactMaterialDaily.advertiser_id,
            FactMaterialDaily.material_id,
            FactMaterialDaily.plan_type,
            FactMaterialDaily.stat_date,
        )
    ).all()

    result: dict[tuple[str, str], dict] = {}

    def _ensure(advertiser_id: str, material_id: str) -> dict:
        return result.setdefault(
            (advertiser_id, material_id),
            {
                "advertiserId": advertiser_id,
                "materialId": material_id,
                "name": "",
                "days": set(),
                "total": empty_metrics(),
                "live": empty_metrics(),
                "product": empty_metrics(),
            },
        )

    for row in rows:
        advertiser_id, material_id, plan_type, stat_date = (
            str(row[0]),
            str(row[1]),
            row[2],
            row[3],
        )
        item = _ensure(advertiser_id, material_id)
        if row[4] and not item["name"]:
            item["name"] = str(row[4])
        values = {
            field: float(row[5 + index] or 0)
            for index, field in enumerate(METRIC_FIELDS)
        }
        if plan_type == "product":
            # 11 天以前的导出覆盖素材，推商品一侧改用基准值（下方基准循环写入）；
            # 0~10 天保持接口最新值。
            if (
                stat_date < baseline_first
                and (advertiser_id, stat_date, material_id) in baseline_rows
            ):
                continue
            _add_metrics(item["product"], values)
            item["days"].add(stat_date)
        elif plan_type == "live":
            _add_metrics(item["live"], values)
            item["days"].add(stat_date)

    for (advertiser_id, stat_date, material_id), payload in baseline_rows.items():
        if stat_date >= baseline_first:
            continue
        item = _ensure(advertiser_id, material_id)
        if payload.get("material_name") and not item["name"]:
            item["name"] = str(payload["material_name"])
        item["days"].add(stat_date)
        _add_metrics(item["product"], payload.get("metrics") or {})

    for item in result.values():
        item["days"] = len(item["days"])
        item["total"] = {
            field: float(item["product"].get(field, 0) or 0)
            + float(item["live"].get(field, 0) or 0)
            for field in METRIC_FIELDS
        }
    _attach_play_metrics(db, result, advertiser_ids, begin, finish)
    return result


def _attach_play_metrics(
    db: Session,
    result: dict[tuple[str, str], dict],
    advertiser_ids: list[str],
    begin: date,
    finish: date,
) -> None:
    """给每个素材补「播放/点击」桶（按 plan_type 分 live/product），以及千川官方素材标签与创建时间。"""
    if not advertiser_ids:
        return
    M = FactMaterialDaily
    count_cols = [func.coalesce(func.sum(getattr(M, f)), 0) for f in PLAY_COUNT_FIELDS]
    rate_cols = [
        func.coalesce(func.sum(getattr(M, f) * func.coalesce(M.play_cnt, 0)), 0)
        for f in PLAY_RATE_FIELDS
    ]
    rows = db.execute(
        select(
            M.advertiser_id, M.material_id, M.plan_type,
            *count_cols, *rate_cols,
            func.max(M.material_advice), func.max(M.material_video_type), func.max(M.material_create_time),
        )
        .where(
            M.advertiser_id.in_(advertiser_ids),
            M.stat_date >= begin,
            M.stat_date <= finish,
        )
        .group_by(M.advertiser_id, M.material_id, M.plan_type)
    ).all()
    for row in rows:
        item = result.get((str(row[0]), str(row[1])))
        if item is None:
            continue
        bucket = item.setdefault("play", {"live": empty_play(), "product": empty_play()})
        side = bucket.get(str(row[2])) or bucket.setdefault(str(row[2]), empty_play())
        offset = 3
        values = {}
        for index, field in enumerate(PLAY_COUNT_FIELDS):
            values[field] = float(row[offset + index] or 0)
        for index, field in enumerate(PLAY_RATE_FIELDS):
            values[field] = float(row[offset + len(PLAY_COUNT_FIELDS) + index] or 0)
        _add_play(side, values)
        tail = offset + len(PLAY_COUNT_FIELDS) + len(PLAY_RATE_FIELDS)
        for attr, raw in (("materialAdvice", row[tail]), ("materialVideoType", row[tail + 1]), ("materialCreateTime", row[tail + 2])):
            if raw and not item.get(attr):
                item[attr] = raw


def _advertiser_meta(db: Session, advertiser_ids: list[str]) -> dict[str, dict]:
    if not advertiser_ids:
        return {}
    rows = db.execute(
        select(
            Advertiser.advertiser_id,
            Advertiser.name,
            Advertiser.delivery_anchor_name,
            Advertiser.delivery_plan_id,
            Advertiser.delivery_plan_name,
            Advertiser.shop_id,
        ).where(Advertiser.advertiser_id.in_(advertiser_ids))
    ).all()
    return {
        str(row[0]): {
            "advertiserId": str(row[0]),
            "advertiserName": row[1] or "",
            "anchorName": row[2] or "",
            "livePlanId": row[3] or "",
            "livePlanName": row[4] or "",
            "shopId": row[5] or "",
        }
        for row in rows
    }


def _room_map(db: Session, advertiser_ids: list[str]) -> dict[str, dict]:
    if not advertiser_ids:
        return {}
    rows = db.scalars(
        select(LiveRoom).where(LiveRoom.advertiser_id.in_(advertiser_ids))
    ).all()
    mapping: dict[str, dict] = {}
    for row in rows:
        mapping.setdefault(
            str(row.advertiser_id),
            {"roomId": row.room_id or "", "roomName": row.name or ""},
        )
    return mapping


def _product_meta(db: Session, advertiser_ids: list[str], product_ids: set[str]) -> dict[tuple[str, str], dict]:
    if not advertiser_ids or not product_ids:
        return {}
    rows = db.scalars(
        select(DimProduct).where(
            DimProduct.advertiser_id.in_(advertiser_ids),
            DimProduct.product_id.in_(product_ids),
        )
    ).all()
    return {
        (str(row.advertiser_id), str(row.product_id)): {
            "productId": str(row.product_id),
            "name": row.name or "",
            "imageUrl": row.image_url or "",
            "categoryName": row.category_name or "",
            "shopId": row.shop_id or "",
            "shopName": row.shop_name or "",
            "stockNum": row.stock_num,
            "sellNum": row.sell_num,
            "sources": row.sources or "",
            "firstSeenAt": row.first_seen_at.isoformat() if row.first_seen_at else None,
            "lastSeenAt": row.last_seen_at.isoformat() if row.last_seen_at else None,
        }
        for row in rows
    }


def _relation_meta(
    db: Session,
    advertiser_ids: list[str],
    material_keys: set[tuple[str, str]],
) -> dict[tuple[str, str], dict]:
    """素材当前归属：计划、自选/自动、商品绑定、封面与来源。"""
    if not advertiser_ids or not material_keys:
        return {}
    material_ids = {material_id for _, material_id in material_keys}
    rows = db.scalars(
        select(BridgePlanMaterial)
        .where(
            BridgePlanMaterial.advertiser_id.in_(advertiser_ids),
            BridgePlanMaterial.material_id.in_(material_ids),
        )
        .order_by(BridgePlanMaterial.last_seen_at.desc())
    ).all()

    raw: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (str(row.advertiser_id), str(row.material_id))
        item = raw.setdefault(
            key,
            {
                "name": "",
                "coverUrl": "",
                "duration": 0,
                "materialSource": "",
                "materialSelectType": "",
                "materialStatus": "",
                "auditStatus": "",
                "awemeItemId": "",
                "awemeIds": "",
                "plans": {},
                "productIds": set(),
                "productInfo": {},
            },
        )
        # 推商品计划里的素材信息优先（挂车信息更完整），其余字段取第一个非空值
        prefer = row.plan_type == "product"
        for field, value in (
            ("name", row.material_name),
            ("coverUrl", row.cover_url),
            ("materialSource", row.material_source),
            ("materialSelectType", row.material_select_type),
            ("materialStatus", row.material_status),
            ("auditStatus", row.audit_status),
            ("awemeItemId", row.aweme_item_id),
            ("awemeIds", row.aweme_ids),
        ):
            if not value:
                continue
            if prefer or not item[field]:
                item[field] = value
        if row.duration and (prefer or not item["duration"]):
            item["duration"] = int(row.duration)

        plan_key = (row.plan_id, row.plan_type)
        plan = item["plans"].get(plan_key) or {
            "planId": row.plan_id or "",
            "planType": row.plan_type or "",
            "planName": row.plan_name or "",
            "materialSelectType": row.material_select_type or "",
            "materialStatus": row.material_status or "",
            "auditStatus": row.audit_status or "",
            "statsCost": 0.0,
            "productIds": [],
        }
        if row.plan_name and not plan.get("planName"):
            plan["planName"] = row.plan_name
        plan["statsCost"] = max(plan["statsCost"], float(row.stats_cost or 0))
        ids = {item_id for item_id in (row.product_ids or "").split(",") if item_id}
        if ids:
            plan["productIds"] = sorted(ids)
        item["plans"][plan_key] = plan

        if ids:
            item["productIds"].update(ids)
        try:
            info = json.loads(row.product_info_json or "[]")
        except (TypeError, ValueError):
            info = []
        if isinstance(info, list):
            for product in info:
                if not isinstance(product, dict):
                    continue
                product_id = str(product.get("product_id") or product.get("id") or "")
                if not product_id:
                    continue
                item["productIds"].add(product_id)
                item["productInfo"].setdefault(
                    product_id,
                    {
                        "productId": product_id,
                        "name": str(product.get("product_name") or product.get("name") or ""),
                        "imageUrl": str(
                            product.get("product_image") or product.get("img") or ""
                        ),
                    },
                )

    all_product_ids = {
        product_id for item in raw.values() for product_id in item["productIds"]
    }
    product_lookup = _product_meta(db, advertiser_ids, all_product_ids)

    for (advertiser_id, _), item in raw.items():
        products = []
        for product_id in sorted(item["productIds"]):
            info = dict(item["productInfo"].get(product_id) or {})
            catalog = product_lookup.get((advertiser_id, product_id)) or {}
            products.append(
                {
                    "productId": product_id,
                    "name": info.get("name") or catalog.get("name") or "",
                    "imageUrl": info.get("imageUrl") or catalog.get("imageUrl") or "",
                    "categoryName": catalog.get("categoryName") or "",
                    "stockNum": catalog.get("stockNum"),
                    "sellNum": catalog.get("sellNum"),
                }
            )
        item["products"] = products
        item["plans"] = sorted(
            item["plans"].values(), key=lambda plan: (plan["planType"], plan["planId"])
        )

    # 抖音主页视频链接：计划素材/主页池里有 aweme_item_id 才能拼
    # https://www.douyin.com/video/<aweme_item_id>；本地素材保持空。
    links = material_pool_service.aweme_link_map(db, set(raw))
    for key, item in raw.items():
        item["awemeUrl"] = links.get(key, "")
    return raw


def _session_map(
    db: Session,
    advertiser_ids: list[str],
    material_keys: set[tuple[str, str]],
    begin: date,
    finish: date,
) -> dict[tuple[str, str], list[dict]]:
    """素材在所选时间段内命中的直播场次（时间窗重叠即算）。"""
    if not advertiser_ids or not material_keys:
        return {}
    material_ids = {material_id for _, material_id in material_keys}
    start_utc, end_utc = _window_utc(begin, finish)
    rows = db.scalars(
        select(BridgeMaterialSession)
        .where(
            BridgeMaterialSession.advertiser_id.in_(advertiser_ids),
            BridgeMaterialSession.material_id.in_(material_ids),
            BridgeMaterialSession.session_start_at <= end_utc,
            or_(
                BridgeMaterialSession.session_end_at.is_(None),
                BridgeMaterialSession.session_end_at >= start_utc,
            ),
        )
        .order_by(BridgeMaterialSession.session_start_at)
    ).all()
    # 一场直播不会超过 36 小时：结束时间为空、且开播早于窗口前 36 小时的场次是旧版重建留下的
    # 陈旧「未结束」场次，不能当成还在播把后面几天的素材都吸进来
    stale_before = start_utc - timedelta(hours=36)
    rows = [
        row
        for row in rows
        if row.session_end_at is not None or row.session_start_at >= stale_before
    ]
    rooms = _room_map(db, advertiser_ids)
    anchors = _advertiser_meta(db, advertiser_ids)
    # 抖店导出的真实场次：开播时间相差 ≤15 分钟且时间窗重叠即视为同一场，用它的 room_id / 直播间名
    doudian_rooms = _doudian_room_sessions(db, advertiser_ids, begin, finish)

    def _real_room(adv: str, start_utc_at, end_utc_at) -> tuple[str, str]:
        for item in doudian_rooms.get(adv) or []:
            d_start = item["startAt"] - BEIJING_OFFSET if item["startAt"] else None
            d_end = item["endAt"] - BEIJING_OFFSET if item["endAt"] else None
            if d_start is None:
                continue
            if abs((d_start - start_utc_at).total_seconds()) <= 900 and (
                end_utc_at is None or d_end is None or d_start <= end_utc_at
            ):
                return item["roomId"], item["roomName"]
        return "", ""

    result: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        key = (str(row.advertiser_id), str(row.material_id))
        advertiser = anchors.get(str(row.advertiser_id)) or {}
        room = rooms.get(str(row.advertiser_id)) or {}
        real_room_id, real_room_name = _real_room(str(row.advertiser_id), row.session_start_at, row.session_end_at)
        start_at = row.session_start_at + BEIJING_OFFSET if row.session_start_at else None
        end_at = row.session_end_at + BEIJING_OFFSET if row.session_end_at else None
        result.setdefault(key, []).append(
            {
                "sessionId": row.session_id or "",
                "livePlanId": row.plan_id or "",
                # 有抖店真实场次就用真实直播间；没有则保留占位（room_01）并标注来源
                "roomId": real_room_id or room.get("roomId") or "",
                "roomName": real_room_name or room.get("roomName") or "",
                "roomSource": "doudian" if real_room_id else ("placeholder" if room.get("roomId") else ""),
                "anchorName": advertiser.get("anchorName") or room.get("roomName") or "",
                "startAt": start_at.strftime("%Y-%m-%d %H:%M:%S") if start_at else "",
                "endAt": end_at.strftime("%Y-%m-%d %H:%M:%S") if end_at else "",
                "cost": round(float(row.cost or 0), 2),
                "gmv": round(float(row.gmv or 0), 2),
                "orderCount": round(float(row.order_count or 0), 2),
                "snapshotCount": int(row.snapshot_count or 0),
                "confidence": float(row.confidence or 0),
                "alignMethod": row.align_method or "",
                "evidence": row.evidence or "",
            }
        )
    return result


def _doudian_room_sessions(
    db: Session, advertiser_ids: list[str], begin: date, finish: date
) -> dict[str, list[dict]]:
    """抖店导出的真实直播场次（每场一个 room_id）。按账户分组，供场次桥对照真实直播间。"""
    if not advertiser_ids:
        return {}
    M = DoudianLiveRoomProductWeekly
    start_utc, end_utc = _window_utc(begin, finish)
    rows = db.execute(
        select(
            M.advertiser_id, M.room_id, M.room_name, M.start_at, M.end_at, M.anchor_name,
            func.count().label("products"), func.sum(M.pay_amount).label("pay"),
        )
        .where(
            M.advertiser_id.in_(advertiser_ids),
            M.start_at < end_utc,
            or_(M.end_at.is_(None), M.end_at >= start_utc),
        )
        .group_by(M.advertiser_id, M.room_id, M.start_at)
        .order_by(M.start_at)
    ).all()
    result: dict[str, list[dict]] = {}
    for adv, room_id, room_name, start_at, end_at, anchor, products, pay in rows:
        adv = str(adv)
        if not result.get(adv):
            result[adv] = []
        result[adv].append(
            {
                "roomId": str(room_id),
                "roomName": room_name or "",
                "anchorName": anchor or "",
                # 抖店导出的时间本身就是北京时间（naive），不要再加时区偏移
                "startAt": start_at,
                "endAt": end_at,
                "products": int(products or 0),
                "pay": round(float(pay or 0), 2),
            }
        )
    return result


def _doudian_video_map(
    db: Session, advertiser_ids: list[str], aweme_ids: set[str], begin: date, finish: date
) -> dict[tuple[str, str], dict]:
    """抖店挂车短视频（店铺口径）按 (advertiser_id, 短视频ID=aweme_item_id) 索引；取与所选窗口重叠的最新周期。"""
    if not advertiser_ids or not aweme_ids:
        return {}
    M = DoudianVideoCartWeekly
    rows = db.scalars(
        select(M)
        .where(
            M.advertiser_id.in_(advertiser_ids),
            M.video_id.in_(aweme_ids),
            M.period_start <= finish,
            M.period_end >= begin,
        )
        .order_by(M.period_end.desc())
    ).all()
    result: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (str(row.advertiser_id), str(row.video_id))
        if key in result:
            continue
        result[key] = {
            "period": f"{row.period_start.isoformat()}~{row.period_end.isoformat()}",
            "productId": row.product_id or "",
            "productName": row.product_name or "",
            "views": row.views,
            # 抖店比率是小数，统一换成百分数给前端（与千川 play.* 口径一致）
            "finishRate": round(row.finish_rate * 100, 2) if row.finish_rate is not None else None,
            "liveEntries": row.live_entries,
            "liveEntryCtr": round(row.live_entry_ctr * 100, 2) if row.live_entry_ctr is not None else None,
            "avgWatchSec": row.avg_watch_sec,
            "likes": row.likes,
            "comments": row.comments,
            "follows": row.follows,
            "productClicks": row.product_clicks,
            "productShows": row.product_shows,
            "productCtr": round(row.product_ctr * 100, 2) if row.product_ctr is not None else None,
            "payAmount": row.pay_amount,
            "orders": row.orders,
            "gpm": row.gpm,
            "commission": row.commission,
            "videoUrl": row.video_url or "",
        }
    return result


def _material_base_rows(metrics: dict[tuple[str, str], dict], advertisers: dict[str, dict]) -> list[dict]:
    rows = []
    for key, item in metrics.items():
        total = _finalize_metrics(item["total"])
        live = _finalize_metrics(item["live"])
        product = _finalize_metrics(item["product"])
        advertiser = advertisers.get(item["advertiserId"]) or {}
        play = item.get("play") or {}
        merged = empty_play()
        for side in play.values():
            _add_play(merged, side)
        play_total = _finalize_play(merged)
        play_sides = {side: _finalize_play(bucket) for side, bucket in play.items()}
        created = item.get("materialCreateTime")
        rows.append(
            {
                "key": f"{item['advertiserId']}-{item['materialId']}",
                "advertiserId": item["advertiserId"],
                "advertiserName": advertiser.get("advertiserName") or "",
                "shopId": advertiser.get("shopId") or "",
                "materialId": item["materialId"],
                "name": item["name"],
                "days": item["days"],
                "total": total,
                "live": live,
                "product": product,
                "isDirectDeal": product["cost"] > 0,
                "hasProduct": product["cost"] > 0,
                # 千川播放/点击：合并推直播+推商品两侧；live/product 分侧在 playSides
                "play": play_total,
                "playSides": play_sides,
                # eCPM = 出价 × CTR × CVR × 1000：合计与分侧各一份，缺字段为 None
                "ecpm": {
                    "total": _ecpm_block(total["cost"], total["orderCount"], play_total),
                    "live": _ecpm_block(live["cost"], live["orderCount"], play_sides.get("live") or {}),
                    "product": _ecpm_block(
                        product["cost"], product["orderCount"], play_sides.get("product") or {}
                    ),
                },
                "materialAdvice": item.get("materialAdvice") or "",
                "materialVideoType": item.get("materialVideoType") or "",
                "materialCreateTime": created.isoformat() if created else None,
            }
        )
    return rows


def _contains(row: dict, keyword: str) -> bool:
    if not keyword:
        return True
    text = keyword.lower()
    return any(
        text in str(row.get(field) or "").lower()
        for field in ("materialId", "name", "advertiserName")
    )


def build_material_library(
    db: Session,
    advertiser_ids: list[str],
    *,
    period: str | None,
    start_date: date | None,
    end_date: date | None,
    keyword: str = "",
    sort_by: str = "cost",
    attached: str = "all",
    ecpm_filter: str = "all",
    page: int = 1,
    page_size: int = 50,
    all_pages: bool = False,
) -> dict:
    window = resolve_window(db, advertiser_ids, period, start_date, end_date)
    begin, finish = window.pop("begin"), window.pop("finish")
    if not advertiser_ids:
        return {
            "advertiserIds": [],
            "window": window,
            "metricScope": METRIC_SCOPE,
            "summary": {},
            "total": 0,
            "page": page,
            "pageSize": page_size,
            "items": [],
        }

    advertisers = _advertiser_meta(db, advertiser_ids)
    material_baseline = baseline_service.material_range_metrics(
        db, advertiser_ids, begin, finish
    )
    material_baseline_first = baseline_service.interface_first_date()
    metrics = _material_metrics(
        db, advertiser_ids, begin, finish, material_baseline, material_baseline_first
    )
    rows = [row for row in _material_base_rows(metrics, advertisers) if _contains(row, keyword)]

    # 挂车 = 有商品绑定（bridge_plan_material.product_ids），或确实在推商品计划产生消耗；
    # 非挂车 = 没有商品绑定、只投直播的素材。
    _, material_to_products = _product_material_map(db, advertiser_ids)

    def _is_attached(row: dict) -> bool:
        return bool(
            material_to_products.get((row["advertiserId"], row["materialId"]))
        ) or row["isDirectDeal"]

    if attached == "attached":
        rows = [row for row in rows if _is_attached(row)]
    elif attached == "unattached":
        rows = [row for row in rows if not _is_attached(row)]

    # eCPM 诊断：中位数按「当前账户 + 时间范围 + 关键词 + 挂车筛选」后的全部素材算。
    # CTR 用全部有展示的素材；CVR 只取有成交的素材 —— 全量素材里零成交占比过半，
    # 直接取中位数会得到 0，「低于中位数」永远不成立。零成交属于「不转化」，不参与 CVR 基线，
    # 也不进「高点击低转化」（那条素材要给调出价，先得确实有转化）。
    ctr_values = [row["ecpm"]["total"]["ctr"] for row in rows if row["ecpm"]["total"]["ctr"] is not None]
    cvr_values = [
        row["ecpm"]["total"]["cvr"]
        for row in rows
        if row["ecpm"]["total"]["cvr"]
    ]
    ecpm_values = [row["ecpm"]["total"]["ecpm"] for row in rows if row["ecpm"]["total"]["ecpm"] is not None]
    ecpm_baseline = {
        "ctr": round(statistics.median(ctr_values), 2) if ctr_values else None,
        "cvr": round(statistics.median(cvr_values), 2) if cvr_values else None,
        "ecpm": round(statistics.median(ecpm_values), 2) if ecpm_values else None,
        "ctrSamples": len(ctr_values),
        "cvrSamples": len(cvr_values),
        "ecpmSamples": len(ecpm_values),
        "materials": len(rows),
    }

    # 高点击低转化：CTR 高于中位数、CVR 低于中位数（且确有成交）—— 素材吸量但承接不足，用于调低出价。
    quick_filter = ecpm_filter if ecpm_filter in ("all", "highClickLowCvr") else "all"
    if quick_filter == "highClickLowCvr":
        median_ctr, median_cvr = ecpm_baseline["ctr"], ecpm_baseline["cvr"]
        if median_ctr is None or median_cvr is None:
            rows = []
        else:
            rows = [
                row
                for row in rows
                if row["ecpm"]["total"]["ctr"] is not None
                and row["ecpm"]["total"]["ctr"] > median_ctr
                and row["ecpm"]["total"]["cvr"]
                and row["ecpm"]["total"]["cvr"] < median_cvr
            ]

    sort_key = {
        "cost": lambda row: row["total"]["cost"],
        "gmv": lambda row: row["total"]["gmv"],
        "settle": lambda row: row["total"]["settleAmount"],
        "roi": lambda row: row["total"]["roi"] or -1,
        "ecpm": lambda row: row["ecpm"]["total"]["ecpm"] if row["ecpm"]["total"]["ecpm"] is not None else -1,
    }.get(sort_by, lambda row: row["total"]["cost"])
    rows.sort(key=lambda row: (sort_key(row), row["total"]["cost"]), reverse=True)

    total = len(rows)
    if all_pages:
        # 诊断用：不分页，一次返回全量（否则板块中位数只基于 TOP200，低消耗素材进不了诊断）
        size = max(1, total)
    else:
        size = max(1, min(int(page_size or 50), MAX_PAGE_SIZE))
    current = max(1, int(page or 1))
    page_rows = rows[(current - 1) * size : current * size]
    page_keys = {(row["advertiserId"], row["materialId"]) for row in page_rows}

    relation = _relation_meta(db, advertiser_ids, page_keys)
    sessions = _session_map(db, advertiser_ids, page_keys, begin, finish)
    # 抖店挂车视频（店铺口径）：按 aweme_item_id 对上千川素材
    doudian_videos = _doudian_video_map(
        db,
        advertiser_ids,
        {(meta.get("awemeItemId") or "").strip() for meta in relation.values() if meta.get("awemeItemId")},
        begin,
        finish,
    )

    items = []
    for row in page_rows:
        key = (row["advertiserId"], row["materialId"])
        meta = relation.get(key) or {}
        session_rows = sessions.get(key) or []
        products = meta.get("products") or []
        plans = meta.get("plans") or []
        row = {
            **row,
            "name": meta.get("name") or row["name"],
            "coverUrl": meta.get("coverUrl") or "",
            "duration": meta.get("duration") or 0,
            "materialSource": meta.get("materialSource") or "",
            "materialSelectType": meta.get("materialSelectType") or "",
            "materialStatus": meta.get("materialStatus") or "",
            "auditStatus": meta.get("auditStatus") or "",
            "awemeItemId": meta.get("awemeItemId") or "",
            "awemeUrl": meta.get("awemeUrl") or "",
            "awemeIds": meta.get("awemeIds") or "",
            # 抖店口径的挂车视频数据（观看/完播/引流直播间/绑定商品/支付）；没导过抖店表时为 None
            "doudian": doudian_videos.get((row["advertiserId"], (meta.get("awemeItemId") or "").strip())),
            "hasProduct": bool(products) or row["isDirectDeal"],
            "products": products,
            "productIds": [item["productId"] for item in products],
            "plans": plans,
            "sessions": session_rows,
            "roomIds": sorted({item["roomId"] for item in session_rows if item["roomId"]}),
            "sessionStartAt": session_rows[0]["startAt"] if session_rows else "",
            "sessionEndAt": session_rows[-1]["endAt"] if session_rows else "",
            "sessionCount": len(session_rows),
            "liveCost": row["live"]["cost"],
            "productCost": row["product"]["cost"],
        }
        items.append(row)

    summary_cost = sum(row["total"]["cost"] for row in rows)
    summary_gmv = sum(row["total"]["gmv"] for row in rows)
    summary_settle = sum(row["total"]["settleAmount"] for row in rows)
    summary_orders = sum(row["total"]["orderCount"] for row in rows)
    direct_cost = sum(row["product"]["cost"] for row in rows)
    direct_gmv = sum(row["product"]["gmv"] for row in rows)
    live_cost = sum(row["live"]["cost"] for row in rows)
    # 整体 eCPM 只按有展示次数的素材汇总，另给有展示素材的消耗占比，避免拿部分样本当整体
    show_cost = sum(row["ecpm"]["total"]["cost"] for row in rows if row["ecpm"]["total"]["showCount"])
    show_total = sum(row["ecpm"]["total"]["showCount"] or 0 for row in rows)
    return {
        "advertiserIds": advertiser_ids,
        "window": window,
        "metricScope": METRIC_SCOPE,
        "materialBaseline": _material_baseline_meta(material_baseline, begin, finish),
        "summary": {
            "materials": total,
            "cost": round(summary_cost, 2),
            "gmv": round(summary_gmv, 2),
            "settleAmount": round(summary_settle, 2),
            "orderCount": round(summary_orders, 2),
            "roi": round(summary_settle / summary_cost, 4)
            if summary_cost
            else None,
            "directCost": round(direct_cost, 2),
            "directGmv": round(direct_gmv, 2),
            "directMaterials": sum(1 for row in rows if row["isDirectDeal"]),
            "liveCost": round(live_cost, 2),
            "withProduct": sum(1 for row in rows if _is_attached(row)),
            "ecpm": round(show_cost / show_total * 1000, 2) if show_total else None,
            "ecpmCoveredCost": round(show_cost, 2),
        },
        "ecpmBaseline": {**ecpm_baseline, "quickFilter": quick_filter},
        "attached": attached,
        "total": total,
        "page": current,
        "pageSize": size,
        "items": items,
    }


def _product_material_map(
    db: Session,
    advertiser_ids: list[str],
) -> tuple[dict[tuple[str, str], set[str]], dict[tuple[str, str], set[str]]]:
    """返回 (商品 → 素材集合, 素材 → 商品集合)，只认推商品计划里明确绑定的商品。"""
    if not advertiser_ids:
        return {}, {}
    rows = db.execute(
        select(
            BridgePlanMaterial.advertiser_id,
            BridgePlanMaterial.material_id,
            BridgePlanMaterial.product_ids,
        ).where(
            BridgePlanMaterial.advertiser_id.in_(advertiser_ids),
            BridgePlanMaterial.plan_type == "product",
        )
    ).all()
    product_to_materials: dict[tuple[str, str], set[str]] = {}
    material_to_products: dict[tuple[str, str], set[str]] = {}
    for advertiser_id, material_id, product_ids in rows:
        ids = {item for item in (product_ids or "").split(",") if item}
        if not ids:
            continue
        adv = str(advertiser_id)
        mid = str(material_id)
        material_to_products.setdefault((adv, mid), set()).update(ids)
        for product_id in ids:
            product_to_materials.setdefault((adv, product_id), set()).add(mid)
    return product_to_materials, material_to_products


def _plan_product_metrics(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
) -> tuple[
    dict[tuple[str, str], dict],
    dict[tuple[str, str], set[str]],
    dict[tuple[str, str], dict[str, dict]],
]:
    """计划商品整体口径：按账户 + 商品汇总 ad/product/get 的日快照。

    该快照包含计划下该商品的全部素材类型，且逐商品之和等于计划整体报表。
    第三个返回值是 商品 → {计划 ID: {source, planName}}，用于区分商品自选计划与全店托管计划。
    """
    if not advertiser_ids:
        return {}, {}, {}
    columns = [
        func.coalesce(func.sum(getattr(FactPlanProductDaily, field)), 0)
        for field in METRIC_FIELDS
    ]
    rows = db.execute(
        select(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.product_id,
            *columns,
        )
        .where(
            FactPlanProductDaily.advertiser_id.in_(advertiser_ids),
            FactPlanProductDaily.stat_date >= begin,
            FactPlanProductDaily.stat_date <= finish,
        )
        .group_by(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.product_id,
        )
    ).all()
    buckets: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (str(row[0]), str(row[1]))
        bucket = buckets.setdefault(key, empty_metrics())
        for index, field in enumerate(METRIC_FIELDS):
            bucket[field] += float(row[2 + index] or 0)

    # 每个计划在本区间的最后有消耗日期：用于判定商品当前归属。
    # 同一商品在自选/托管快照里都可能出现（另一方为零消耗），不能按行数判断归属。
    plan_rows = db.execute(
        select(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.product_id,
            FactPlanProductDaily.plan_id,
            FactPlanProductDaily.source,
            FactPlanProductDaily.plan_name,
            func.max(
                case(
                    (FactPlanProductDaily.cost > 0, FactPlanProductDaily.stat_date),
                    else_=None,
                )
            ),
            func.sum(FactPlanProductDaily.cost),
        )
        .where(
            FactPlanProductDaily.advertiser_id.in_(advertiser_ids),
            FactPlanProductDaily.stat_date >= begin,
            FactPlanProductDaily.stat_date <= finish,
        )
        .group_by(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.product_id,
            FactPlanProductDaily.plan_id,
            FactPlanProductDaily.source,
            FactPlanProductDaily.plan_name,
        )
    ).all()
    plan_ids: dict[tuple[str, str], set[str]] = {}
    plan_meta: dict[tuple[str, str], dict[str, dict]] = {}
    for advertiser_id, product_id, plan_id, source, plan_name, last_active, cost in plan_rows:
        if not plan_id:
            continue
        key = (str(advertiser_id), str(product_id))
        plan_id = str(plan_id)
        plan_ids.setdefault(key, set()).add(plan_id)
        item = plan_meta.setdefault(key, {}).setdefault(plan_id, {})
        if source:
            item["source"] = str(source)
        if plan_name and not item.get("planName"):
            item["planName"] = str(plan_name)
        if last_active:
            item["lastActive"] = last_active.isoformat()
        item["cost"] = round(float(cost or 0), 2)
    return buckets, plan_ids, plan_meta


def _prefer_baseline_metrics(
    range_data: dict, baseline_first: date | None = None
) -> dict[tuple[str, str], dict]:
    """按数据时效选口径：0~10 天用接口，11 天以前用后台导出基准。

    商品级基准只覆盖 11 天以前的日期；近 10 天即使有导出基准也不覆盖，
    刷新接口后页面必须跟着变。未导入基准的日期仍回落接口。
    """
    baseline_first = baseline_first or baseline_service.interface_first_date()
    covered = {
        (advertiser_id, stat_date)
        for (advertiser_id, stat_date) in (range_data.get("baseline_product_total") or {})
        if stat_date < baseline_first
    }
    selected: dict[tuple[str, str], dict] = {}
    for (advertiser_id, stat_date, product_id), values in (
        range_data.get("interface_product_rows") or {}
    ).items():
        if (advertiser_id, stat_date) in covered:
            continue
        bucket = selected.setdefault((advertiser_id, product_id), empty_metrics())
        _add_metrics(bucket, values)
    for (advertiser_id, stat_date, product_id), payload in (
        range_data.get("baseline_product_rows") or {}
    ).items():
        if stat_date >= baseline_first:
            continue
        bucket = selected.setdefault((advertiser_id, product_id), empty_metrics())
        _add_metrics(bucket, payload.get("metrics") or {})
    return selected


def _baseline_meta(range_data: dict, begin: date, finish: date) -> dict:
    today = baseline_service.beijing_today()
    fresh_first = baseline_service.interface_first_date(today)
    dynamic_first = baseline_service.dynamic_first_date(today)
    product_total = range_data.get("baseline_product_total") or {}
    plan_total = range_data.get("baseline_plan_total") or {}
    product_dates = {stat_date for (_adv, stat_date) in product_total}
    baseline_dates = {
        stat_date for (_adv, stat_date) in (set(product_total) | set(plan_total))
    }
    plan_only = {
        stat_date
        for (_advertiser_id, stat_date) in plan_total
        if (_advertiser_id, stat_date) not in product_total
    }

    window = [begin + timedelta(days=index) for index in range((finish - begin).days + 1)]
    fresh_dates = [day for day in window if day >= fresh_first]
    dynamic_days = [day for day in window if dynamic_first <= day < fresh_first]
    fixed_days = [day for day in window if day < dynamic_first]
    dynamic_covered = [day for day in dynamic_days if day in baseline_dates]
    fixed_covered = [day for day in fixed_days if day in baseline_dates]
    dynamic_fallback = len(dynamic_days) - len(dynamic_covered)
    fixed_fallback = len(fixed_days) - len(fixed_covered)
    used_dates = set(dynamic_covered) | set(fixed_covered)
    applied = bool(used_dates)
    data_basis = (
        "mixed" if fresh_dates and applied else "backend_export" if applied else "interface"
    )

    # 差额只对 11~50 天档；商品库只能落商品级基准，计划级只汇总。
    product_scope = {
        **range_data,
        "baseline_product_total": {
            key: value for key, value in product_total.items() if key[1] < fresh_first
        },
        "baseline_plan_total": {
            key: value
            for key, value in plan_total.items()
            if key[1] < fresh_first and key in product_total
        },
    }
    payload = baseline_service.build_diff(product_scope)

    source_by_date: dict[date, str] = {}
    for (_advertiser_id, stat_date), items in (
        range_data.get("baseline_sources") or {}
    ).items():
        if stat_date not in used_dates:
            continue
        if "chengfang" in items:
            source_by_date[stat_date] = "chengfang"
        else:
            source_by_date.setdefault(stat_date, "quanyu")
    source_counts: dict[str, int] = {}
    source_ranges: list[dict] = []
    for source in ("quanyu", "chengfang"):
        days = sorted(day for day, value in source_by_date.items() if value == source)
        if not days:
            continue
        source_counts[source] = len(days)
        source_ranges.append(
            {
                "source": source,
                "dateCount": len(days),
                "startDate": days[0].isoformat(),
                "endDate": days[-1].isoformat(),
            }
        )

    note_parts: list[str] = []
    if fresh_dates:
        note_parts.append(f"近 10 天以接口为准（{len(fresh_dates)} 天）")
    if dynamic_covered:
        note_parts.append(f"11~50 天以后台导出为准（{len(dynamic_covered)} 天）")
    if dynamic_fallback:
        note_parts.append(f"11~50 天中 {dynamic_fallback} 天无导出基准，回落接口")
    if fixed_covered:
        note_parts.append(f"50 天以前固定导出（{len(fixed_covered)} 天）")
    if fixed_fallback:
        note_parts.append(f"50 天以前 {fixed_fallback} 天无导出基准，回落接口")
    note = "；".join(note_parts)
    if note:
        note += "。差额 = 接口 − 后台导出，仅对 11~50 天比对。"

    return {
        "applied": applied,
        "dataBasis": data_basis,
        "freshDateCount": len(fresh_dates),
        "dynamicDateCount": len(dynamic_covered),
        "dynamicFallbackDays": dynamic_fallback,
        "fixedDateCount": len(fixed_covered),
        "fixedFallbackDays": fixed_fallback,
        "baselineDateCount": len(used_dates),
        "productDateCount": len(product_dates & used_dates),
        "checkedDateCount": payload.get("checkedDateCount") or 0,
        "diffs": payload.get("dates") or [],
        "planOnlyDates": sorted(item.isoformat() for item in plan_only),
        "sourceCounts": source_counts,
        "sourceRanges": source_ranges,
        "hasQuanyu": "quanyu" in source_counts,
        "excludedQuanyuDateCount": payload.get("excludedQuanyuDateCount") or 0,
        "note": note or payload.get("note") or "",
    }


def _material_baseline_meta(baseline: dict, begin: date, finish: date) -> dict:
    """素材级基准覆盖信息：0~10 天接口、11 天以前导出，按区间真实构成提示。"""
    today = baseline_service.beijing_today()
    fresh_first = baseline_service.interface_first_date(today)
    dynamic_first = baseline_service.dynamic_first_date(today)
    covered_days = {stat_date for (_adv, stat_date) in (baseline.get("days") or set())}
    used_days = {day for day in covered_days if day < fresh_first}

    window = [begin + timedelta(days=index) for index in range((finish - begin).days + 1)]
    fresh_days = [day for day in window if day >= fresh_first]
    dynamic_days = [day for day in window if dynamic_first <= day < fresh_first]
    fixed_days = [day for day in window if day < dynamic_first]
    dynamic_covered = [day for day in dynamic_days if day in used_days]
    fixed_covered = [day for day in fixed_days if day in used_days]
    dynamic_fallback = len(dynamic_days) - len(dynamic_covered)
    fixed_fallback = len(fixed_days) - len(fixed_covered)
    actual_days = sorted(set(dynamic_covered) | set(fixed_covered))

    source_counts: dict[str, int] = {}
    for (advertiser_id, stat_date), items in (baseline.get("sources") or {}).items():
        if stat_date not in used_days:
            continue
        source = "quanyu" if items and items <= {"quanyu"} else "chengfang"
        source_counts[source] = source_counts.get(source, 0) + 1

    note_parts: list[str] = []
    if fresh_days:
        note_parts.append(f"近 10 天以接口为准（{len(fresh_days)} 天）")
    if dynamic_covered:
        note_parts.append(f"11~50 天以后台素材导出为准（{len(dynamic_covered)} 天）")
    if dynamic_fallback:
        note_parts.append(f"11~50 天中 {dynamic_fallback} 天无素材导出，回落接口")
    if fixed_covered:
        note_parts.append(f"50 天以前固定导出（{len(fixed_covered)} 天）")
    note_parts.append(
        "素材导出只含推商品视频素材：命中日期的推商品（直接成交）一侧用导出值，"
        "推直播与未出现在导出中的素材仍来自接口，总计 = 推商品 + 推直播。"
    )
    if not actual_days:
        return {
            "applied": False,
            "dataBasis": "interface",
            "freshDateCount": len(fresh_days),
            "dynamicDateCount": 0,
            "dynamicFallbackDays": dynamic_fallback,
            "fixedDateCount": 0,
            "fixedFallbackDays": fixed_fallback,
            "dateCount": 0,
            "sourceCounts": {},
            "note": "；".join(note_parts),
        }
    return {
        "applied": True,
        "dataBasis": "mixed" if fresh_days else "backend_export",
        "freshDateCount": len(fresh_days),
        "dynamicDateCount": len(dynamic_covered),
        "dynamicFallbackDays": dynamic_fallback,
        "fixedDateCount": len(fixed_covered),
        "fixedFallbackDays": fixed_fallback,
        "dateCount": len(actual_days),
        "startDate": actual_days[0].isoformat(),
        "endDate": actual_days[-1].isoformat(),
        "sourceCounts": source_counts,
        "note": "；".join(note_parts),
    }


def _residual_metrics(overall: dict, video: dict) -> dict:
    """非视频差额 = 整体口径 − 已归属商品的视频素材口径，负数按 0 收口。"""
    raw = {}
    for field in METRIC_FIELDS:
        raw[field] = max(
            float(overall.get(field, 0) or 0) - float(video.get(field, 0) or 0),
            0.0,
        )
    return _finalize_metrics(raw)


def build_product_library(
    db: Session,
    advertiser_ids: list[str],
    *,
    period: str | None,
    start_date: date | None,
    end_date: date | None,
    keyword: str = "",
    sort_by: str = "cost",
    sort_order: str = "desc",
    only_with_data: bool = False,
    plan_type: str = "all",
    has_cost: str = "all",
    available_only: bool = False,
    run_good_only: bool = False,
    include_excluded: bool = False,
    tag: str = "",
    plan_id: str = "",
    page: int = 1,
    page_size: int = 50,
) -> dict:
    from app.services import product_catalog_service as pcs

    # 先校验用户原始起始日，避免 resolve_window 把超 180 天的区间静默截断。
    if start_date:
        pcs.validate_product_report_lookback(start_date)
    window = resolve_window(db, advertiser_ids, period, start_date, end_date)
    # 查询只读本地快照与后台导出基准，允许 180 天回溯（跨 8-01 全域/乘方断点需要）；
    # 单次接口回补仍按「单日」请求，不会产生 >90 天跨度的接口调用。
    # 刷新入口 start_catalog_refresh 单独保持 90 天限制。
    span_days = (date.fromisoformat(window["endDate"]) - date.fromisoformat(window["startDate"])).days
    if span_days > pcs.PRODUCT_REPORT_MAX_LOOKBACK_DAYS:
        raise ValueError(
            f"推商品数据最多支持近 {pcs.PRODUCT_REPORT_MAX_LOOKBACK_DAYS} 天（含首尾最多 "
            f"{pcs.PRODUCT_REPORT_MAX_LOOKBACK_DAYS + 1} 天），当前跨度 {span_days} 天，请缩小日期范围"
        )
    begin, finish = window.pop("begin"), window.pop("finish")
    if not advertiser_ids:
        return {
            "advertiserIds": [],
            "window": window,
            "metricScope": METRIC_SCOPE,
            "summary": {},
            "total": 0,
            "page": page,
            "pageSize": page_size,
            "items": [],
        }

    # 查询区间早于已有快照时，后台按天补采；本次先返回已有数据并带上 coverage，
    # 前端据此提示「补采中/缺失」并在补采完成后自动刷新。
    coverage = None
    material_coverage = None
    try:
        from app.services import product_catalog_service as pcs

        coverage = pcs.ensure_plan_product_coverage(db, advertiser_ids, begin, finish)
        material_coverage = pcs.ensure_material_coverage(
            db, advertiser_ids, begin, finish
        )
    except Exception:  # 补采检查失败不影响商品库本身
        logger.exception("商品库区间补采检查失败")

    advertisers = _advertiser_meta(db, advertiser_ids)
    metrics = _material_metrics(db, advertiser_ids, begin, finish)
    plan_metrics, plan_product_plan_ids, plan_product_meta = _plan_product_metrics(
        db, advertiser_ids, begin, finish
    )
    # 后台导出基准优先：商品级基准覆盖的日期不再使用接口值；
    # 未导入基准的日期仍回落 fact_plan_product_daily。
    baseline_range = baseline_service.range_metrics(db, advertiser_ids, begin, finish)
    baseline_first = baseline_service.interface_first_date()
    plan_metrics = _prefer_baseline_metrics(baseline_range, baseline_first)
    baseline_meta = _baseline_meta(baseline_range, begin, finish)
    # 关系表里的商品计划（自选计划）名称；全店托管计划名接口不返回，前端按类型兜底
    relation_plan_rows = db.execute(
        select(BridgePlanMaterial.plan_id, BridgePlanMaterial.plan_name)
        .where(
            BridgePlanMaterial.advertiser_id.in_(advertiser_ids),
            BridgePlanMaterial.plan_type == "product",
        )
        .distinct()
    ).all()
    relation_plan_names: dict[str, str] = {}
    for relation_plan_id, relation_plan_name in relation_plan_rows:
        if relation_plan_id and relation_plan_name and not relation_plan_names.get(
            str(relation_plan_id)
        ):
            relation_plan_names[str(relation_plan_id)] = str(relation_plan_name)
    product_to_materials, material_to_products = _product_material_map(db, advertiser_ids)

    # 商品维度聚合：只把推商品计划（直接成交）的素材数据计入商品
    product_buckets: dict[tuple[str, str], dict] = {}
    plans_by_product: dict[tuple[str, str], set[str]] = {}
    attributed_material_keys: set[tuple[str, str]] = set()
    unmapped_cost = 0.0
    unmapped_gmv = 0.0
    unmapped_materials = 0
    for (advertiser_id, material_id), item in metrics.items():
        product = _finalize_metrics(item["product"])
        product_ids = material_to_products.get((advertiser_id, material_id)) or set()
        if product["cost"] <= 0 and product["gmv"] <= 0:
            continue
        if not product_ids:
            unmapped_materials += 1
            unmapped_cost += product["cost"]
            unmapped_gmv += product["gmv"]
            continue
        attributed_material_keys.add((advertiser_id, material_id))
        for product_id in product_ids:
            bucket = product_buckets.setdefault(
                (advertiser_id, product_id),
                {
                    "bucket": empty_metrics(),
                    "materials": set(),
                    "sharedMaterials": 0,
                },
            )
            _add_metrics(bucket["bucket"], item["product"])
            bucket["materials"].add(material_id)
            if len(product_ids) > 1:
                bucket["sharedMaterials"] += 1
    # 计划集合由关系表补齐：商品 → 素材 → 商品计划
    rel_plans = db.execute(
        select(
            BridgePlanMaterial.advertiser_id,
            BridgePlanMaterial.material_id,
            BridgePlanMaterial.plan_id,
            BridgePlanMaterial.product_ids,
        ).where(
            BridgePlanMaterial.advertiser_id.in_(advertiser_ids),
            BridgePlanMaterial.plan_type == "product",
        )
    ).all()
    material_plan_map: dict[tuple[str, str], set[str]] = {}
    for advertiser_id, material_id, rel_plan_material_id, product_ids in rel_plans:
        if not rel_plan_material_id or not (product_ids or "").strip():
            continue
        material_plan_map.setdefault((str(advertiser_id), str(material_id)), set()).add(
            str(rel_plan_material_id)
        )
    for (advertiser_id, product_id), bucket in product_buckets.items():
        plan_ids = set()
        for material_id in bucket["materials"]:
            plan_ids.update(material_plan_map.get((advertiser_id, material_id)) or set())
        plans_by_product[(advertiser_id, product_id)] = plan_ids

    # 计划下钻：只看该计划下的商品，且指标按「本计划」口径重算。
    # 商品视图是跨计划汇总；计划展开必须回到该计划的消耗/成交，否则收起行数字
    # 会和计划行对不上（同一个商品可能同时跑多个计划）。
    plan_buckets: dict[tuple[str, str], dict] = {}
    plan_name_hint = ""
    plan_source_hint = ""
    if plan_id:
        fact_rows = db.execute(
            select(
                FactPlanProductDaily.advertiser_id,
                FactPlanProductDaily.product_id,
                FactPlanProductDaily.plan_name,
                FactPlanProductDaily.source,
                FactPlanProductDaily.cost,
                FactPlanProductDaily.gmv,
                FactPlanProductDaily.order_count,
                FactPlanProductDaily.settle_amount,
                FactPlanProductDaily.settle_order_count,
                FactPlanProductDaily.refund_amount,
                FactPlanProductDaily.refund_order_count,
            ).where(
                FactPlanProductDaily.advertiser_id.in_(advertiser_ids),
                FactPlanProductDaily.plan_id == str(plan_id),
                FactPlanProductDaily.stat_date >= begin,
                FactPlanProductDaily.stat_date <= finish,
            )
        ).all()
        for fact in fact_rows:
            key = (str(fact[0]), str(fact[1]))
            if fact[2] and not plan_name_hint:
                plan_name_hint = str(fact[2])
            if fact[3] and not plan_source_hint:
                plan_source_hint = str(fact[3])
            _add_metrics(
                plan_buckets.setdefault(key, empty_metrics()),
                {
                    "cost": fact[4],
                    "gmv": fact[5],
                    "order_count": fact[6],
                    "settle_amount": fact[7],
                    "settle_order_count": fact[8],
                    "refund_amount": fact[9],
                    "refund_order_count": fact[10],
                },
            )
    catalog_rows = db.scalars(
        select(DimProduct).where(DimProduct.advertiser_id.in_(advertiser_ids))
    ).all()
    def _plan_bundle(key: tuple[str, str]) -> dict:
        """计划范围内的商品指标：整体=本计划该商品，视频=本计划挂车素材，其余=差额。"""
        overall_raw = plan_buckets.get(key) or empty_metrics()
        video_raw = empty_metrics()
        # 素材沿用商品视图口径（该商品已归属的挂车短视频）；全店托管由系统生成创意，
        # 只能靠商品归属回捞，不能按计划关系表筛。
        materials = set((product_buckets.get(key) or {}).get("materials") or set())
        for material_id in materials:
            metric = metrics.get((key[0], material_id)) or {}
            _add_metrics(video_raw, metric.get("product") or empty_metrics())
        video_capped = False
        capped = {}
        for field in METRIC_FIELDS:
            value = float(video_raw.get(field) or 0)
            ceiling = float(overall_raw.get(field) or 0)
            if value > ceiling + 0.005:
                video_capped = True
            capped[field] = min(value, ceiling)
        return {
            "metrics": _finalize_metrics(overall_raw),
            "videoMetrics": _finalize_metrics(capped),
            "nonVideoMetrics": _residual_metrics(overall_raw, capped),
            "planOverallAvailable": True,
            "videoCapped": video_capped,
            "basis": "plan_product",
            "planIds": [str(plan_id)],
            "plans": [
                {
                    "planId": str(plan_id),
                    "planName": plan_name_hint
                    or relation_plan_names.get(str(plan_id), ""),
                    "source": plan_source_hint or "ad_product_get",
                    "label": PLAN_SOURCE_LABELS.get(
                        plan_source_hint or "ad_product_get", "来源未标注"
                    ),
                }
            ],
            "materialCount": len(materials),
            "sharedMaterialCount": 0,
            "materialKeys": sorted(materials),
        }

    def _metric_bundle(key: tuple[str, str]) -> dict:
        if plan_id:
            return _plan_bundle(key)
        bucket = product_buckets.get(key)
        raw_video = (bucket or {}).get("bucket") or empty_metrics()
        overall_raw = plan_metrics.get(key)
        has_overall = bool(
            overall_raw and any(float(overall_raw.get(field) or 0) > 0 for field in METRIC_FIELDS)
        )
        video_capped = False
        if has_overall:
            # 多商品共用视频素材时，视频行可能超过该商品整体口径；按整体上限收口，
            # 差额进入非视频行，保证 视频 + 非视频 = 整体，不出现负数或子项大于合计。
            capped = {}
            for field in METRIC_FIELDS:
                value = float(raw_video.get(field) or 0)
                ceiling = float(overall_raw.get(field) or 0)
                if value > ceiling + 0.005:
                    video_capped = True
                capped[field] = min(value, ceiling)
            video = _finalize_metrics(capped)
            overall = _finalize_metrics(overall_raw)
            basis = "plan_product"
            non_video = _residual_metrics(overall_raw, capped)
        elif any(
            float(_finalize_metrics(raw_video).get(field) or 0) > 0
            for field in ("cost", "gmv", "settleAmount", "orderCount", "settleOrderCount")
        ):
            # 收起行严格使用计划商品整体口径；整体快照缺失时宁可留空，
            # 也不把视频素材口径冒充成整体口径。
            video = _finalize_metrics(raw_video)
            overall = _finalize_metrics(empty_metrics())
            basis = "missing_overall"
            non_video = _finalize_metrics(empty_metrics())
        else:
            video = _finalize_metrics(empty_metrics())
            overall = _finalize_metrics(empty_metrics())
            basis = "plan_product"
            non_video = _finalize_metrics(empty_metrics())
        meta_map = plan_product_meta.get(key) or {}
        all_ids = set(plans_by_product.get(key) or set())
        all_ids.update(plan_product_plan_ids.get(key) or set())
        # 商品归属唯一化：以「最近一个有消耗的日期」为准，只展示当天真正在投的计划。
        # 同一商品在自选和托管快照里都出现时，另一方通常是零消耗行，不能算第二条计划；
        # 若同一天有多个自选计划都有消耗，则视为多抖音号授权，保留 N 条。
        active_ids = [
            plan_id for plan_id in all_ids if (meta_map.get(plan_id) or {}).get("lastActive")
        ]
        if active_ids:
            latest = max(
                str(meta_map[plan_id]["lastActive"]) for plan_id in active_ids
            )
            candidates = [
                plan_id
                for plan_id in active_ids
                if str(meta_map[plan_id]["lastActive"]) == latest
            ]
            self_owned = [
                plan_id
                for plan_id in candidates
                if meta_map[plan_id].get("source") != "promshop_product_get"
            ]
            owner_ids = self_owned or candidates
        else:
            self_owned = [
                plan_id
                for plan_id in all_ids
                if (meta_map.get(plan_id) or {}).get("source") != "promshop_product_get"
            ]
            owner_ids = self_owned or list(all_ids)
        plan_ids = set(owner_ids)
        plans = []
        for owner_plan in sorted(plan_ids):
            info = meta_map.get(owner_plan) or {}
            source = str(info.get("source") or "")
            # 只在关系表出现、没有计划商品快照的计划，必然是自选商品计划
            if not source:
                source = "bridge_plan_material"
            plans.append(
                {
                    "planId": owner_plan,
                    "planName": str(
                        info.get("planName") or relation_plan_names.get(owner_plan) or ""
                    ),
                    "source": source,
                    "label": PLAN_SOURCE_LABELS.get(source, "来源未标注"),
                }
            )
        return {
            "metrics": overall,
            "videoMetrics": video,
            "nonVideoMetrics": non_video,
            "planOverallAvailable": has_overall,
            "videoCapped": video_capped,
            "basis": basis,
            "planIds": sorted(plan_ids),
            "plans": plans,
            "materialCount": len((bucket or {}).get("materials") or []),
            "sharedMaterialCount": int((bucket or {}).get("sharedMaterials") or 0),
            "materialKeys": sorted((bucket or {}).get("materials") or []),
        }

    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for product in catalog_rows:
        key = (str(product.advertiser_id), str(product.product_id))
        seen.add(key)
        advertiser = advertisers.get(str(product.advertiser_id)) or {}
        rows.append(
            {
                "key": f"{key[0]}-{key[1]}",
                "advertiserId": key[0],
                "advertiserName": advertiser.get("advertiserName") or "",
                "shopId": product.shop_id or advertiser.get("shopId") or "",
                "shopName": product.shop_name or "",
                "productId": key[1],
                "name": product.name or "",
                "imageUrl": product.image_url or "",
                "categoryName": product.category_name or "",
                "stockNum": product.stock_num,
                "sellNum": product.sell_num,
                "saleTime": product.sale_time or "",
                "sources": product.sources or "",
                "tags": product.tags or "",
                "firstSeenAt": product.first_seen_at.isoformat() if product.first_seen_at else None,
                "lastSeenAt": product.last_seen_at.isoformat() if product.last_seen_at else None,
                **_metric_bundle(key),
            }
        )
    # 计划商品快照里出现、但商品库尚未落表的商品：只有确实产生投放数据时才保留，
    # 避免全店托管计划里大量零消耗商品把「商品数」撑大。
    for key in sorted(set(product_buckets) | set(plan_metrics)):
        advertiser_id, product_id = key
        if key in seen:
            continue
        if key not in product_buckets:
            overall_raw = plan_metrics.get(key) or {}
            if not any(
                float(overall_raw.get(field) or 0) > 0
                for field in ("cost", "gmv", "settle_amount", "order_count")
            ):
                continue
        advertiser = advertisers.get(advertiser_id) or {}
        rows.append(
            {
                "key": f"{advertiser_id}-{product_id}",
                "advertiserId": advertiser_id,
                "advertiserName": advertiser.get("advertiserName") or "",
                "shopId": advertiser.get("shopId") or "",
                "shopName": "",
                "productId": product_id,
                "name": "",
                "imageUrl": "",
                "categoryName": "",
                "stockNum": None,
                "sellNum": None,
                "saleTime": "",
                "sources": "",
                "tags": "",
                "firstSeenAt": None,
                "lastSeenAt": None,
                **_metric_bundle(key),
            }
        )

    # 当前在投商品集合：用最新快照日期的 is_del=false，商品列表不随所选日期变化。
    # 商品视图固定展示「当前在投」的商品（自选在投 + 全店托管在投），已排除的不展示；
    # 所选日期只影响指标（消耗/成交），不影响商品列表。
    latest_date = db.scalar(
        select(func.max(FactPlanProductDaily.stat_date)).where(
            FactPlanProductDaily.advertiser_id.in_(advertiser_ids)
        )
    )
    in_delivery_ids = set()
    in_delivery_source: dict[str, set[str]] = {}
    in_delivery_adv: dict[str, str] = {}
    if latest_date:
        src_rows = db.execute(
            select(
                FactPlanProductDaily.advertiser_id,
                FactPlanProductDaily.product_id,
                FactPlanProductDaily.source,
            ).where(
                FactPlanProductDaily.advertiser_id.in_(advertiser_ids),
                FactPlanProductDaily.stat_date == latest_date,
                FactPlanProductDaily.is_del.is_(False),
            )
        ).all()
        for adv, pid, src in src_rows:
            key = str(pid)
            in_delivery_ids.add(key)
            in_delivery_adv.setdefault(key, str(adv))
            in_delivery_source.setdefault(key, set()).add(str(src))
    # 补齐「在投但未落商品维度表」的商品：fact 快照 is_del=false（在投）但尚未 upsert 到
    # dim_products 的商品（例如无 product_tag 的托管商品），也要在商品视图展示，
    # 对齐千川后台「在投 296 = 自选 30 + 托管 266」口径，不漏掉零投放数据的在投商品。
    if latest_date and not include_excluded and not plan_id:
        dim_by_pid: dict[str, DimProduct] = {}
        for p in catalog_rows:
            dim_by_pid.setdefault(str(p.product_id), p)
        existing_pids = {row["productId"] for row in rows}
        for pid in sorted(in_delivery_ids - existing_pids):
            dim = dim_by_pid.get(pid)
            adv_id = (
                str(dim.advertiser_id)
                if dim
                else in_delivery_adv.get(pid)
                or (advertiser_ids[0] if advertiser_ids else "")
            )
            adv_meta = advertisers.get(adv_id) or {}
            rows.append(
                {
                    "key": f"{adv_id}-{pid}",
                    "advertiserId": adv_id,
                    "advertiserName": adv_meta.get("advertiserName") or "",
                    "shopId": (dim.shop_id if dim else "") or adv_meta.get("shopId") or "",
                    "shopName": dim.shop_name if dim else "",
                    "productId": pid,
                    "name": dim.name if dim else "",
                    "imageUrl": dim.image_url if dim else "",
                    "categoryName": dim.category_name if dim else "",
                    "stockNum": dim.stock_num if dim else None,
                    "sellNum": dim.sell_num if dim else None,
                    "saleTime": dim.sale_time if dim else "",
                    "sources": dim.sources if dim else "",
                    "tags": dim.tags if dim else "",
                    "firstSeenAt": dim.first_seen_at.isoformat() if dim and dim.first_seen_at else None,
                    "lastSeenAt": dim.last_seen_at.isoformat() if dim and dim.last_seen_at else None,
                    **_metric_bundle((adv_id, pid)),
                }
            )
    # 新建计划「选择商品」：include_excluded=true 时跳过「在投」过滤，展示全部可投商品
    # （含全店托管系统排除但可投的商品），商品视图默认只在投。
    # 计划下钻：只看所选区间内该计划出现过的商品（含已移出在投的历史商品），
    # 不再套在投过滤，否则计划明细会和计划行对不上。
    if plan_id:
        rows = [
            row
            for row in rows
            if (row["advertiserId"], row["productId"]) in plan_buckets
        ]
    elif not include_excluded:
        rows = [row for row in rows if row["productId"] in in_delivery_ids]
    rows = [row for row in rows if _contains_product(row, keyword)]
    if only_with_data:
        rows = [row for row in rows if row["metrics"]["cost"] > 0 or row["metrics"]["gmv"] > 0]
    if plan_type in ("self", "full"):
        rows = [
            row
            for row in rows
            if plan_type == "self"
            and "ad_product_get" in (in_delivery_source.get(row["productId"]) or set())
            or plan_type == "full"
            and "promshop_product_get" in (in_delivery_source.get(row["productId"]) or set())
        ]
    if has_cost == "has_cost":
        rows = [row for row in rows if (row["metrics"]["cost"] or 0) > 0]
    elif has_cost == "no_cost":
        rows = [row for row in rows if not (row["metrics"]["cost"] or 0) > 0]
    # 可投商品 = 出现在 product/available/get 可售列表内（sources 含 available）；
    # 跑量优选 = 千川 product_tag 命中「破圈尖货/跑量优选」标签
    if available_only:
        rows = [row for row in rows if "available" in (row.get("sources") or "")]
    if run_good_only:
        rows = [
            row for row in rows
            if "跑量优选" in (row.get("tags") or "") or "破圈尖货" in (row.get("tags") or "")
        ]
    # 标签筛选（选择商品弹窗按商品标签精确筛选）
    if tag:
        rows = [row for row in rows if tag in (row.get("tags") or "")]

    # 抖店商品口径（店铺后台导出，周粒度）：曝光/点击/加购/成交/退款 + 分载体（直播/短视频/商品卡）
    _attach_doudian_products(db, rows, begin, finish)

    sort_key = {
        "cost": lambda row: row["metrics"]["cost"],
        "gmv": lambda row: row["metrics"]["gmv"],
        "settle": lambda row: row["metrics"]["settleAmount"],
        "roi": lambda row: row["metrics"]["roi"] or -1,
        "sell_num": lambda row: row.get("sellNum") or 0,
        "stock_num": lambda row: row.get("stockNum") or 0,
        "sale_time": lambda row: row.get("saleTime") or "",
    }.get(sort_by, lambda row: row["metrics"]["cost"])
    reverse = sort_order != "asc"
    rows.sort(key=lambda row: (sort_key(row), row["metrics"]["cost"]), reverse=reverse)

    total = len(rows)
    size = max(1, min(int(page_size or 50), MAX_PAGE_SIZE))
    current = max(1, int(page or 1))
    page_rows = rows[(current - 1) * size : current * size]

    page_material_keys = {
        (row["advertiserId"], material_id)
        for row in page_rows
        for material_id in row["materialKeys"]
    }
    relation = _relation_meta(db, advertiser_ids, page_material_keys)
    all_metrics = metrics

    items = []
    for row in page_rows:
        row_plan_map = {
            item["planId"]: item for item in (row.get("plans") or [])
        }
        materials = []
        for material_id in row["materialKeys"]:
            key = (row["advertiserId"], material_id)
            item = all_metrics.get(key) or {}
            meta = relation.get(key) or {}
            metrics_product = _finalize_metrics(item.get("product") or empty_metrics())
            metrics_total = _finalize_metrics(item.get("total") or empty_metrics())
            # 素材自身被采集到的计划（bridge_plan_material）× 商品所属计划：
            # 两者合并去重，前端以「N 个计划」弹层展示全部计划名与 ID。
            material_plan_names = {
                str(plan["planId"]): str(plan.get("planName") or "")
                for plan in (meta.get("plans") or [])
                if plan.get("planId")
                and plan.get("planType") == "product"
                and float(plan.get("statsCost") or 0) > 0
            }
            # 商品已有唯一归属计划时，素材直接归属该计划，不再把零消耗的历史计划
            # 一起展示成「N 个计划」；只有商品无快照时才回落到素材采集到的计划。
            plan_ids = sorted(row_plan_map) if row_plan_map else sorted(material_plan_names)
            plans = []
            for plan_id in plan_ids:
                base = row_plan_map.get(plan_id)
                if base:
                    plans.append(
                        {
                            **base,
                            "planName": base.get("planName")
                            or material_plan_names.get(plan_id)
                            or "",
                        }
                    )
                else:
                    plans.append(
                        {
                            "planId": plan_id,
                            "planName": material_plan_names.get(plan_id) or "",
                            "source": "bridge_plan_material",
                            "label": "商品自选计划",
                        }
                    )
            materials.append(
                {
                    "materialId": material_id,
                    "name": meta.get("name") or item.get("name") or "",
                    "coverUrl": meta.get("coverUrl") or "",
                    "materialSource": meta.get("materialSource") or "",
                    "materialSelectType": meta.get("materialSelectType") or "",
                    "materialStatus": meta.get("materialStatus") or "",
                    "auditStatus": meta.get("auditStatus") or "",
                    "duration": meta.get("duration") or 0,
                    "advertiserId": row["advertiserId"],
                    "metrics": metrics_product,
                    "totalMetrics": metrics_total,
                    "overallCost": metrics_total["cost"],
                    "planIds": plan_ids,
                    "plans": plans,
                }
            )
        materials.sort(key=lambda item: item["metrics"]["cost"], reverse=True)
        items.append({**row, "materials": materials})

    visible_material_keys = {
        (row["advertiserId"], material_id)
        for row in rows
        for material_id in row["materialKeys"]
    }
    shared_material_keys = {
        key
        for key in visible_material_keys
        if len(material_to_products.get(key) or set()) > 1
    }
    # 收起行是计划商品整体口径（逐商品精确拆分），汇总直接按商品求和即可
    summary_cost = sum(row["metrics"]["cost"] for row in rows)
    summary_gmv = sum(row["metrics"]["gmv"] for row in rows)
    summary_settle = sum(row["metrics"]["settleAmount"] for row in rows)
    summary_refund = sum(row["metrics"]["refundAmount"] for row in rows)
    summary_refund_orders = sum(row["metrics"]["refundOrderCount"] for row in rows)
    video_cost = sum(row["videoMetrics"]["cost"] for row in rows)
    video_gmv = sum(row["videoMetrics"]["gmv"] for row in rows)
    video_settle = sum(row["videoMetrics"]["settleAmount"] for row in rows)
    video_refund = sum(row["videoMetrics"]["refundAmount"] for row in rows)
    video_refund_orders = sum(row["videoMetrics"]["refundOrderCount"] for row in rows)
    non_video_cost = sum(row["nonVideoMetrics"]["cost"] for row in rows)
    non_video_gmv = sum(row["nonVideoMetrics"]["gmv"] for row in rows)
    non_video_settle = sum(row["nonVideoMetrics"]["settleAmount"] for row in rows)
    manual_backend = summarize_manual_backend(
        db, advertiser_ids, begin, finish, summary_gmv
    )
    if coverage and coverage.get("complete") is False:
        totals = _report_range_totals(db, advertiser_ids, begin, finish)
        if totals:
            coverage["gap"] = {
                "cost": round(totals[_REPORT_GAP_FIELDS[0]] - summary_cost, 2),
                "gmv": round(totals[_REPORT_GAP_FIELDS[1]] - summary_gmv, 2),
                "settleAmount": round(
                    totals[_REPORT_GAP_FIELDS[2]] - summary_settle, 2
                ),
            }
    return {
        "advertiserIds": advertiser_ids,
        "window": window,
        "metricScope": METRIC_SCOPE,
        "summary": {
            "products": total,
            "withData": sum(
                1 for row in rows if row["metrics"]["cost"] > 0 or row["metrics"]["gmv"] > 0
            ),
            "cost": round(summary_cost, 2),
            "gmv": round(summary_gmv, 2),
            # 明确毛口径，避免被读成「已扣退款」
            "grossGmv": round(summary_gmv, 2),
            "refundAmount": round(summary_refund, 2),
            "refundOrderCount": round(summary_refund_orders, 2),
            "refundRate": round(summary_refund / summary_gmv, 4) if summary_gmv else None,
            "backendOverallGmv": manual_backend["backendOverallGmv"],
            "abnormalExclusion": manual_backend["abnormalExclusion"],
            "backendOverallComplete": manual_backend["complete"],
            "backendOverallEntries": manual_backend["entries"],
            "backendOverallMissingAdvertiserIds": manual_backend[
                "missingAdvertiserIds"
            ],
            "settleAmount": round(summary_settle, 2),
            "orderCount": round(sum(row["metrics"]["orderCount"] for row in rows), 2),
            "settleOrderCount": round(
                sum(row["metrics"]["settleOrderCount"] for row in rows), 2
            ),
            "roi": round(summary_settle / summary_cost, 4)
            if summary_cost
            else None,
            "dataBasis": baseline_meta["dataBasis"],
            "baselineDateCount": baseline_meta["baselineDateCount"],
            "videoCost": round(video_cost, 2),
            "videoGmv": round(video_gmv, 2),
            "videoSettleAmount": round(video_settle, 2),
            "videoRefundAmount": round(video_refund, 2),
            "videoRefundOrderCount": round(video_refund_orders, 2),
            "videoRefundRate": round(video_refund / video_gmv, 4) if video_gmv else None,
            "videoRoi": round(video_settle / video_cost, 4) if video_cost else None,
            "nonVideoCost": round(non_video_cost, 2),
            "nonVideoGmv": round(non_video_gmv, 2),
            "nonVideoSettleAmount": round(non_video_settle, 2),
            "nonVideoRoi": round(non_video_settle / non_video_cost, 4)
            if non_video_cost
            else None,
            "overallMissingProducts": sum(
                1 for row in rows if row["basis"] == "missing_overall"
            ),
            "videoCappedProducts": sum(1 for row in rows if row["videoCapped"]),
            "materials": len(visible_material_keys),
            "sharedMaterials": len(shared_material_keys),
            "unmappedMaterials": unmapped_materials,
            "unmappedCost": round(unmapped_cost, 2),
            "unmappedGmv": round(unmapped_gmv, 2),
            "multiProductNote": (
                "计划商品整体口径来自 ad/product/get，逐商品精确拆分；"
                "视频素材口径中同一素材绑定多个商品时会在多个商品下重复出现，"
                "仅用于展开行参考。"
            ),
        },
        "coverage": coverage,
        "materialCoverage": material_coverage,
        "baseline": baseline_meta,
        "total": total,
        "page": current,
        "pageSize": size,
        "items": items,
    }


def _attach_doudian_products(db: Session, rows: list[dict], begin: date, finish: date) -> None:
    """给商品库行补 doudian = {period, total{...}, carriers{直播:{...}, 短视频:{...}}}。

    抖店比率是小数（0.1628），这里换成百分数；只取与所选窗口重叠的最新一个导出周期。
    没导过抖店表 → doudian = None，前端显示「—」。
    """
    keys = {(row["advertiserId"], row["productId"]) for row in rows}
    if not keys:
        return
    M = DoudianProductCarrierWeekly
    items = db.scalars(
        select(M).where(M.period_start <= finish, M.period_end >= begin).order_by(M.period_end.desc())
    ).all()
    by_key: dict[tuple[str, str], list] = {}
    for item in items:
        k = (str(item.advertiser_id), str(item.product_id))
        if k in keys:
            by_key.setdefault(k, []).append(item)
    for row in rows:
        found = by_key.get((row["advertiserId"], row["productId"]))
        if not found:
            row["doudian"] = None
            continue
        period_end = max(item.period_end for item in found)
        latest = [item for item in found if item.period_end == period_end and item.period_start == found[0].period_start]

        def _sum(field: str) -> float | None:
            values = [getattr(item, field) for item in latest]
            values = [v for v in values if v is not None]
            return round(sum(values), 2) if values else None

        show, click, cart = _sum("show_cnt"), _sum("click_cnt"), _sum("cart_cnt")
        carriers = {}
        for item in latest:
            carriers[item.carrier or "其他"] = {
                "payAmount": item.pay_amount,
                "orders": item.orders,
                "showCnt": item.show_cnt,
                "clickCnt": item.click_cnt,
                "cartCnt": item.cart_cnt,
                "ctr": round(item.ctr * 100, 2) if item.ctr is not None else None,
                "clickCvr": round(item.click_cvr * 100, 2) if item.click_cvr is not None else None,
                "refundAmount": item.refund_amount,
            }
        row["doudian"] = {
            "period": f"{latest[0].period_start.isoformat()}~{period_end.isoformat()}",
            "payAmount": _sum("pay_amount"),
            "orders": _sum("orders"),
            "buyers": _sum("buyers"),
            "newBuyers": _sum("new_buyers"),
            "showCnt": show,
            "clickCnt": click,
            "cartCnt": cart,
            "ctr": round(click / show * 100, 2) if show and click is not None else None,
            "clickCvr": round(_sum("orders") / click * 100, 2) if click and _sum("orders") is not None else None,
            "cartRate": round(cart / click * 100, 2) if click and cart is not None else None,
            "refundAmount": _sum("refund_amount"),
            "gpm": _sum("gpm"),
            "carriers": carriers,
        }


def _contains_product(row: dict, keyword: str) -> bool:
    if not keyword:
        return True
    text = keyword.lower()
    return any(
        text in str(row.get(field) or "").lower()
        for field in ("productId", "name", "categoryName", "advertiserName")
    )


# 商品计划类型：plans[].source == promshop_product_get 为全店托管，其余为商品自选；
# 一个商品可能同时关联自选与托管计划（多抖音号），筛选按「至少包含某类」判断。
FULL_SHOP_SOURCE = "promshop_product_get"


def _match_plan_type(row: dict, plan_type: str) -> bool:
    sources = {str(p.get("source") or "") for p in (row.get("plans") or [])}
    is_full = FULL_SHOP_SOURCE in sources
    has_self = any(s and s != FULL_SHOP_SOURCE for s in sources)
    if plan_type == "full":
        return is_full
    if plan_type == "self":
        return has_self
    return True


# 乘方商品计划（overall_video/create）的成本项枚举：契约 v1.1 §2.3 的
# delivery_setting.overall_cost_items，每项 = 一个成本项 + 取值；按现有创编输入映射。
OVERALL_COST_ITEM_BUDGET = "BUDGET"
OVERALL_COST_ITEM_ROI2 = "ROI2_GOAL"


def _overall_creative_list(
    product_ids: list[str], creative_list: list[dict] | None
) -> list[dict]:
    """把前端选中的素材/视频映射成 multi_product_creative_list。

    只接受已有输入能表达的形状：每条创意归属一个商品，带视频/标题素材 ID。
    纯 ID 列表（字符串/数字）在多品场景无法归属，直接拒绝而不是猜。
    """
    entries: list[dict] = []
    for raw in creative_list or []:
        if isinstance(raw, (str, int)):
            if len(product_ids) != 1:
                raise ValueError(
                    "多商品场景下创意素材需按商品归属提交（creativeList 每项需带 productId）"
                )
            entries.append(
                {
                    "product_id": int(product_ids[0]),
                    "video_material_ids": [int(raw)],
                    "title_material_ids": [],
                }
            )
            continue
        if not isinstance(raw, dict):
            continue
        product_id = raw.get("productId") or raw.get("product_id") or ""
        if not product_id and len(product_ids) == 1:
            product_id = product_ids[0]
        video_ids = (
            raw.get("videoMaterialIds")
            or raw.get("video_material_ids")
            or raw.get("materialIds")
            or raw.get("material_ids")
            or []
        )
        title_ids = raw.get("titleMaterialIds") or raw.get("title_material_ids") or []
        if not product_id or not video_ids:
            continue
        entries.append(
            {
                "product_id": int(product_id),
                "video_material_ids": [int(item) for item in video_ids],
                "title_material_ids": [int(item) for item in title_ids],
            }
        )
    return entries


def _overall_video_payload(
    product_ids: list[str],
    *,
    aweme_id: str,
    name: str,
    delivery_setting: dict,
    creative_list: list[dict] | None,
) -> dict:
    """契约 v1.1 §2.3 请求体：现有创编输入 → overall_video/create。

    只映射已有输入；必填项没有来源时抛 ValueError 列出缺哪一项，绝不下发空值。
    创意列表允许为空：当前创编页走智能优选，不强制选素材；空值时不传该字段，
    由平台按商品自动匹配（需真实环境验证一次）。
    """
    missing: list[str] = []
    if not aweme_id:
        missing.append("投放抖音号（awemeId）")
    roi2_goal = delivery_setting.get("roi2_goal")
    if roi2_goal is None:
        missing.append("支付ROI目标（deliverySetting.roi2_goal）")
    creatives = _overall_creative_list(product_ids, creative_list)
    if missing:
        raise ValueError("新建乘方商品计划缺少必要输入：请补充 " + "、".join(missing))

    bid_type = str(delivery_setting.get("smart_bid_type") or "").strip()
    if bid_type and bid_type != "SMART_BID_CUSTOM":
        # 放量投放无法用乘方商品创编表达，前置拒绝而不是静默降级
        raise ValueError(
            f"乘方商品计划不支持放量投放（smart_bid_type={bid_type}），请改为控成本投放"
        )

    overall_cost_items = [
        {"cost_item": OVERALL_COST_ITEM_ROI2, "roi2_goal": float(roi2_goal)}
    ]
    budget = delivery_setting.get("budget")
    if budget is not None:
        overall_cost_items.insert(
            0, {"cost_item": OVERALL_COST_ITEM_BUDGET, "budget": float(budget)}
        )
    new_delivery: dict = {"overall_cost_items": overall_cost_items}
    # 以下都是现有表单已有的开关/排期，字段名与旧接口一致，原样带上
    for key in ("qcpx_mode", "video_schedule_type", "start_time", "end_time"):
        if delivery_setting.get(key) not in (None, ""):
            new_delivery[key] = delivery_setting[key]

    payload: dict = {
        "marketing_goal": "VIDEO_PROM_GOODS",
        "aweme_id": int(aweme_id),
        "product_ids": [int(pid) for pid in product_ids],
        "delivery_setting": new_delivery,
    }
    if creatives:
        payload["multi_product_creative_list"] = creatives
    if name:
        payload["name"] = name
    return payload


def create_product_plan(
    db: Session,
    user,
    advertiser_id: str,
    product_ids: list[str],
    *,
    aweme_id: str = "",
    name: str = "",
    delivery_setting: dict | None = None,
    creative_list: list[dict] | None = None,
) -> dict:
    """创建商品全域推广计划（预留批量：product_ids 一次 1~30 个）。

    写接口按 settings.product_plan_create_api 切换：
    - overall_video（默认，乘方主线）：契约 v1.1 §2.3 请求体；
    - uni_aweme（回滚/本地验证）：旧全域创编，delivery_setting 原样透传。
    """
    from app.datasource.base import SourceStatus
    from app.datasource.factory import get_metrics_source
    from app.services.scope_service import get_visible_advertiser_ids

    if advertiser_id not in get_visible_advertiser_ids(db, user):
        raise PermissionError("无权操作该账户")
    if not product_ids or len(product_ids) > 30:
        raise ValueError("商品数量需在 1~30 之间")
    source = get_metrics_source(db)
    api = (settings.product_plan_create_api or "").strip().lower()
    if api == "uni_aweme":
        if not hasattr(source, "create_product_plan"):
            raise RuntimeError("当前数据源（mock）不支持创建商品计划")
        payload: dict = {
            "advertiser_id": int(advertiser_id),
            "marketing_goal": "VIDEO_PROM_GOODS",
            "product_ids": [int(pid) for pid in product_ids],
            "delivery_setting": delivery_setting or {},
        }
        if aweme_id:
            payload["aweme_id"] = int(aweme_id)
        if name:
            payload["name"] = name
        result = source.create_product_plan(payload)
        message = "已创建商品推广计划"
    elif api == "overall_video":
        if not hasattr(source, "create_overall_video_plan"):
            raise RuntimeError("当前数据源（mock）不支持创建乘方商品计划")
        payload = _overall_video_payload(
            product_ids,
            aweme_id=aweme_id,
            name=name,
            delivery_setting=delivery_setting or {},
            creative_list=creative_list,
        )
        result = source.create_overall_video_plan(advertiser_id, payload)
        message = "已创建乘方商品推广计划"
    else:
        raise RuntimeError(
            f"PRODUCT_PLAN_CREATE_API 取值不支持：{api}（可选 overall_video / uni_aweme）"
        )
    if result.get("status") != SourceStatus.OK:
        raise RuntimeError(result.get("message") or "创建商品计划失败")
    data = result.get("data") or {}
    return {
        "advertiserId": advertiser_id,
        "adId": data.get("adId") or "",
        "requestId": result.get("requestId", ""),
        "message": message,
    }


__all__ = [
    "resolve_window",
    "build_material_library",
    "build_product_library",
    "create_product_plan",
]
