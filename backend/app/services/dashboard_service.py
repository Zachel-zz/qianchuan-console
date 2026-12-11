"""盯盘聚合：汇总卡、账户列表、趋势、异常提示。

口径约束：
1. 指标只取 source=qianchuan + metric_scope=ad_attributed。
2. 全域推广分「直播全域 / 商品全域」两个互斥口径；「合计」由两者相加，不落库。
3. 合计视图的「账户综合成本（含达人佣金）」= 乘方计划综合成本（直播 + 商品）+ 品牌投放消耗。
   品牌投放消耗来自 qianchuan/brand/report/ad/get（计划维度，翻页求和），
   拿不到时返回 None 并附原因，不得中断合计视图。
4. 统计周期支持今天 / 昨天 / 最近3天 / 最近7天 / 最近15天 / 最近30天 / 上周 / 本月 / 上月，
   「最近 N 天」不含今天，上周按自然周、月按自然月；真实源按区间汇总接口取数；
   接口异常时回落到本地日数据，并回传 costSource / costError 供界面标注。
5. 成本统一用综合成本 stat_cost_for_overall_roi2（含达人佣金）；
   ROI 统一用「1h净成交综合ROI」（total_prepay_and_pay_settle_overall_roi2_1h），
   分母不含品牌投放消耗；
   乘方「综合营销ROI」在含达人佣金出价时分母还包含佣金与团长服务费，界面不得混用同一标签。
6. 字段缺失一律返回 None，前端显示「— 不可用」，禁止用 0 顶替。
7. 预算 / ROI 目标 / 在投计划只属于直播主计划（每抖音号一条）；商品侧是多计划模型且尚未接入
   计划级预算，商品视图与合计视图不得展示直播计划字段，也不得把两套预算相加。
   预算使用率只对「今日 + 直播视图」计算，历史周期不拿区间消耗对比日预算。
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.metric_fields import NET_SETTLE_ROI_LABEL
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import AdPlan, Advertiser, Creative
from app.models.metrics import MetricPoint

VIEW_SCOPES = {
    "live": ("live",),
    "product": ("product",),
    "total": ("live", "product"),
}
DEFAULT_VIEW = "live"  # 与后台「整体消耗」默认只勾「仅直播间」一致
ROI_AVAILABLE = True  # 净成交/退款字段已接入 uni_promotion/data/get

# 统计周期：含首尾最多 181 天（最早只能查 180 天前）；品牌跨度上限 180 天，接口内部会再切分
MAX_RANGE_LOOKBACK_DAYS = 180
PERIOD_LABELS = {
    "today": "今天",
    "yesterday": "昨天",
    "last3": "最近3天",
    "last7": "最近7天",
    "last15": "最近15天",
    "last30": "最近30天",
    "lastWeek": "上周",
    "thisMonth": "本月",
    "lastMonth": "上月",
    # 自定义区间（startDate/endDate）：前端「统计周期 → 自定义」入口使用
    "custom": "自定义",
}

DATA_STATE_LABELS = {
    "has_data": "有数据",
    "no_data": "有权限 / 当日无数据",
    "no_permission": "无权限",
}

# 官方投放状态中文文案（uni_promotion/list 的 status 枚举原文直译）
DELIVERY_STATUS_LABELS = {
    "DELIVERY_OK": "投放中",
    "DISABLE": "已暂停",
    "LIVE_ROOM_OFF": "关联直播间未开播",
    "OFFLINE_BALANCE": "账户余额不足",
    "OFFLINE_BUDGET": "营销超出预算",
    "NO_SCHEDULE": "不在投放时段",
    "AUDIT": "新建审核中",
    "REAUDIT": "修改审核中",
    "OFFLINE_AUDIT": "审核不通过",
    "FROZEN": "已终止",
    "TIME_NO_REACH": "未到达投放时间",
    "TIME_DONE": "已完成",
    "EXTERNAL_URL_DISABLE": "落地页暂不可用",
    "ROI2_DISABLE": "ROI2 关闭",
    "QUOTA_DISABLE": "配额关闭",
    "SYSTEM_DISABLE": "系统关闭",
}

# 展示文案：转乘方后每账户仅一条直播计划，单计划 status 可代表开播情况。
# 只有这两个状态带开播语义；DISABLE / OFFLINE_BALANCE / OFFLINE_BUDGET 等属非开播原因，
# 保持官方文案，不得显示成「未开播」，否则会把人工关计划和下播混为一谈。
DELIVERY_STATUS_DISPLAY = {
    "DELIVERY_OK": "直播中 / 投放中",
    "LIVE_ROOM_OFF": "未开播",
}
# 仅这两个状态允许标注开播结论
LIVE_STATUS_CODES = ("DELIVERY_OK", "LIVE_ROOM_OFF")


def latest_stat_date(db: Session, advertiser_ids: list[str] | None = None) -> date:
    """最新有账户级日数据的日期。

    千川报表 T+1，当天往往还没有数据；页面默认落到最新可取数日，
    避免默认「今天」时统计卡与后台核对窗口对不上。
    """
    query = select(func.max(MetricPoint.stat_date)).where(
        MetricPoint.dimension_type == "account",
        MetricPoint.granularity == "day",
        MetricPoint.source == "qianchuan",
    )
    if advertiser_ids:
        query = query.where(MetricPoint.advertiser_id.in_(advertiser_ids))
    value = db.scalar(query)
    return value or date.today()


def resolve_period(
    period: str | None,
    start_date: date | None,
    end_date: date | None,
    default_date: date,
) -> tuple[date, date, str, str]:
    """把统计周期参数解析为起止日期（含首尾）。

    口径：
    - 今天 / 昨天 / 最近3天 / 最近7天 / 最近15天 / 最近30天 / 上周 / 本月 / 上月 / custom
    - 「最近 N 天」不含今天：今天 13 日时，最近 7 天 = 6 日 ~ 12 日
    - 「上周」按自然周（周一至周日），不是往前推 7 天
    - 「本月」= 本月 1 日 ~ 今天；「上月」= 上月 1 日 ~ 上月最后一天，不是近 30 天
    - 不传 period 且不传日期时，保持旧行为：落到最新可取数日
    - 接口限制：汇总最早只能查 180 天前，超出截断并回传提示，不直接报错中断页面；
      现有选项最长 30 天，天然满足「按天维度 end − start ≤ 90 天」
    """
    today = date.today()
    notice = ""
    period = (period or "").strip()

    if not period and not (start_date and end_date):
        return default_date, default_date, "最新可取数日", ""

    if period == "custom" or (not period and start_date and end_date):
        if not start_date or not end_date:
            raise ValueError("自定义统计周期需要同时传 startDate 与 endDate")
        begin, finish = start_date, end_date
        label = PERIOD_LABELS["custom"]
    elif period == "today":
        begin = finish = today
        label = PERIOD_LABELS["today"]
    elif period == "yesterday":
        begin = finish = today - timedelta(days=1)
        label = PERIOD_LABELS["yesterday"]
    elif period in ("last3", "last7", "last15", "last30"):
        # 不含今天：最近 N 天 = 昨天往前数 N 天
        days = int(period[4:])
        begin, finish = today - timedelta(days=days), today - timedelta(days=1)
        label = PERIOD_LABELS[period]
    elif period == "lastWeek":
        # 自然周：本周一往前推一周的周一 ~ 上周日
        this_monday = today - timedelta(days=today.weekday())
        begin = this_monday - timedelta(days=7)
        finish = this_monday - timedelta(days=1)
        label = PERIOD_LABELS[period]
    elif period == "thisMonth":
        # 自然月：本月 1 日 ~ 今天（仍在累计，盘中值）
        begin, finish = today.replace(day=1), today
        label = PERIOD_LABELS[period]
    elif period == "lastMonth":
        # 自然月：上月 1 日 ~ 上月最后一天
        finish = today.replace(day=1) - timedelta(days=1)
        begin = finish.replace(day=1)
        label = PERIOD_LABELS[period]
    else:
        raise ValueError(f"不支持的统计周期：{period}")

    if begin > finish:
        begin, finish = finish, begin
        if period == "custom":
            notice = "起止日期颠倒，已自动对调"
    if finish > today:
        finish = today
        notice = "结束日期晚于今天，已截断到今天"
    earliest = today - timedelta(days=MAX_RANGE_LOOKBACK_DAYS)
    if finish < earliest:
        # 整个区间都早于可查询范围：夹到最早可查那一天，不直接报错
        begin = finish = earliest
        notice = (
            f"所选区间早于可查询范围，区间汇总接口最早只能查 {earliest.isoformat()}，"
            "已调整为该日"
        )
    elif begin < earliest:
        notice = (
            f"区间汇总接口最早只能查 {earliest.isoformat()}，"
            f"已从 {begin.isoformat()} 截断"
        )
        begin = earliest
    if begin > finish:
        raise ValueError("统计周期没有可查询的日期")
    return begin, finish, label, notice


def _view_rows(
    db: Session, start_date: date, end_date: date, advertiser_ids: list[str], granularity: str
):
    if not advertiser_ids:
        return []
    date_filter = (
        MetricPoint.stat_date == start_date
        if start_date == end_date
        else MetricPoint.stat_date.between(start_date, end_date)
    )
    return db.execute(
        select(
            MetricPoint.advertiser_id.label("advertiser_id"),
            MetricPoint.promotion_scope.label("promotion_scope"),
            func.sum(MetricPoint.cost).label("cost"),
            func.sum(MetricPoint.revenue).label("revenue"),
            func.sum(MetricPoint.order_count).label("order_count"),
            func.sum(MetricPoint.settle_amount).label("settle_amount"),
            func.sum(MetricPoint.settle_order_count).label("settle_order_count"),
            func.sum(MetricPoint.refund_amount).label("refund_amount"),
            func.sum(MetricPoint.refund_order_count).label("refund_order_count"),
        )
        .where(
            date_filter,
            MetricPoint.dimension_type == "account",
            MetricPoint.granularity == granularity,
            MetricPoint.source == "qianchuan",
            MetricPoint.metric_scope == "ad_attributed",
            MetricPoint.advertiser_id.in_(advertiser_ids),
        )
        .group_by(MetricPoint.advertiser_id, MetricPoint.promotion_scope)
    ).all()


def _row_metrics(row) -> dict:
    cost = float(row.cost or 0)
    revenue = float(row.revenue) if row.revenue is not None else None
    settle = float(row.settle_amount) if row.settle_amount is not None else None
    refund = float(row.refund_amount) if row.refund_amount is not None else None
    # 汇总结算 ROI = 1h 净成交金额 ÷ 综合成本，与千川后台口径一致；
    # 不用逐行 roi × cost 加权（逐行 ROI 与汇总口径可能不一致）。
    return {
        "cost": cost,
        "revenue": revenue,
        "orders": int(row.order_count or 0),
        "settleAmount": settle,
        "settleOrders": int(row.settle_order_count or 0),
        "refundAmount": refund,
        "refundOrders": int(row.refund_order_count or 0),
        "roi": settle / cost if settle is not None and cost > 0 else None,
        # 原始数值直接返回，展示层统一做「两位截断」，后端不提前取整
        "payRoi": revenue / cost if revenue is not None and cost > 0 else None,
    }


def _sum_scope_rows(scope_rows: dict[str, dict], view: str) -> dict:
    """把 live/product 明细按视图合并；任一构成口径缺失时金额返回 None。"""
    scopes = VIEW_SCOPES.get(view, VIEW_SCOPES[DEFAULT_VIEW])
    picked = [scope_rows[scope] for scope in scopes if scope in scope_rows]

    cost = sum(item["cost"] for item in picked)

    def _sum_optional(key: str):
        values = [item[key] for item in picked]
        if not values or any(value is None for value in values):
            return None
        return sum(values)

    revenue = _sum_optional("revenue")
    settle_amount = _sum_optional("settleAmount")
    refund_amount = _sum_optional("refundAmount")
    orders = sum(item["orders"] for item in picked)
    settle_orders = sum(item["settleOrders"] for item in picked)
    refund_orders = sum(item["refundOrders"] for item in picked)
    # 汇总结算 ROI = 1h 净成交金额 ÷ 综合成本；任一构成口径缺失时不硬凑
    roi = settle_amount / cost if settle_amount is not None and cost > 0 else None
    return {
        "cost": cost,
        "revenue": revenue,
        "orders": orders,
        "settleAmount": settle_amount,
        "settleOrders": settle_orders,
        "refundAmount": refund_amount,
        "refundOrders": refund_orders,
        "roi": roi,
        "payRoi": revenue / cost if revenue is not None and cost > 0 else None,
        # 1h 退款率自算：1h 退款额 ÷ 整体成交金额（官方 refund_rate 字段恒为 0，不可用）
        "refundRate": refund_amount / revenue * 100
        if refund_amount is not None and revenue
        else None,
    }


def _account_metrics(
    db: Session, start_date: date, end_date: date, advertiser_ids: list[str]
) -> dict:
    grouped: dict[str, dict[str, dict]] = {}
    for row in _view_rows(db, start_date, end_date, advertiser_ids, "day"):
        grouped.setdefault(row.advertiser_id, {})[row.promotion_scope] = _row_metrics(row)
    return grouped


def _external_account_metrics(
    db: Session,
    accounts: list[Advertiser],
    start_date: date,
    end_date: date,
    include_brand: bool = False,
) -> dict[str, dict]:
    """真实源下并发拉取区间汇总与品牌投放消耗。

    - 区间汇总：一次请求覆盖直播 + 商品两个口径（dimensions=[]），并遵守 180 天回溯限制；
    - 品牌投放：仅合计视图需要，计划维度报表翻页求和，账号级缓存避免 10 秒轮询放大调用量；
    - 单个账户失败只影响自己，不抛异常，由上层回落到本地日数据并标注原因。
    """
    if settings.data_source.lower() != "qianchuan" or not accounts:
        return {}
    source = get_metrics_source(db)

    def task(account):
        try:
            summary = source.fetch_range_summary(
                account.advertiser_id, start_date, end_date
            )
        except Exception as exc:  # 网络/解析异常都不能中断合计视图
            summary = {"status": SourceStatus.ERROR, "message": f"区间汇总异常: {exc}"}

        brand_status = None
        brand_cost = None
        brand_error = ""
        if include_brand:
            try:
                brand = source.fetch_brand_cost(account.advertiser_id, start_date, end_date)
            except Exception as exc:
                brand = {"status": SourceStatus.ERROR, "message": f"品牌投放取数异常: {exc}"}
            brand_status = brand.get("status")
            if brand_status == SourceStatus.OK:
                brand_cost = float((brand.get("data") or {}).get("cost") or 0.0)
            elif brand_status == SourceStatus.PERMISSION_DENIED:
                brand_error = brand.get("message") or "无品牌投放数据权限（code=40002）"
            else:
                brand_error = brand.get("message") or "品牌投放数据拉取失败"

        return account.advertiser_id, {
            "summaryStatus": summary.get("status"),
            "summaryMessage": summary.get("message") or "",
            "summaryNotice": summary.get("notice") or "",
            "scopes": summary.get("scopes") or {},
            "brandCost": brand_cost,
            "brandError": brand_error,
        }

    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=min(5, len(accounts))) as pool:
        for advertiser_id, payload in pool.map(task, accounts):
            results[advertiser_id] = payload
    return results


def _active_plan_counts(db: Session, advertiser_ids: list[str]) -> dict:
    if not advertiser_ids:
        return {}
    rows = db.execute(
        select(AdPlan.advertiser_id, func.count(AdPlan.id))
        .where(AdPlan.advertiser_id.in_(advertiser_ids), AdPlan.status == "enable")
        .group_by(AdPlan.advertiser_id)
    ).all()
    return {row[0]: int(row[1]) for row in rows}


def _rejected_plans(db: Session, advertiser_ids: list[str]) -> list[AdPlan]:
    if not advertiser_ids:
        return []
    return list(
        db.scalars(
            select(AdPlan).where(
                AdPlan.advertiser_id.in_(advertiser_ids), AdPlan.audit_status == "rejected"
            )
        ).all()
    )


def build_overview(
    db: Session,
    advertiser_ids: list[str],
    start_date: date,
    end_date: date | None = None,
    view: str = DEFAULT_VIEW,
    period_label: str = "",
    period_notice: str = "",
) -> dict:
    view = view if view in VIEW_SCOPES else DEFAULT_VIEW
    end_date = end_date or start_date
    is_single_day = start_date == end_date
    range_days = (end_date - start_date).days + 1
    accounts = db.scalars(
        select(Advertiser)
        .where(Advertiser.advertiser_id.in_(advertiser_ids) if advertiser_ids else False)
        .order_by(Advertiser.id)
    ).all()
    metrics = _account_metrics(db, start_date, end_date, advertiser_ids)
    real_source = settings.data_source.lower() == "qianchuan"
    is_total_view = view == "total"
    external = _external_account_metrics(
        db, accounts, start_date, end_date, include_brand=is_total_view
    )
    plan_counts = _active_plan_counts(db, advertiser_ids)
    rejected = _rejected_plans(db, advertiser_ids)
    rejected_map: dict[str, int] = {}
    for plan in rejected:
        rejected_map[plan.advertiser_id] = rejected_map.get(plan.advertiser_id, 0) + 1

    now = datetime.now()
    # 只有「今日且单日」才做盘中节奏 / 预算判断，区间统计拿区间消耗对比日预算没有意义
    is_today = is_single_day and end_date == date.today()
    elapsed_hours = max(now.hour, 1) if is_today else 24
    is_live_view = view == "live"
    range_notice = period_notice

    items = []
    for account in accounts:
        db_scopes = metrics.get(account.advertiser_id, {})
        ext = external.get(account.advertiser_id)
        scope_rows = db_scopes
        cost_source = "db"
        cost_error = ""
        if ext is not None:
            summary_status = ext.get("summaryStatus")
            if summary_status in (SourceStatus.OK, SourceStatus.EMPTY):
                # 区间汇总成功（含「有权限但无数据」）：以接口为准
                scope_rows = ext.get("scopes") or {}
                cost_source = "qianchuan_range"
                if summary_status == SourceStatus.EMPTY and ext.get("summaryMessage"):
                    cost_error = ext["summaryMessage"]
            else:
                cost_source = "db_fallback"
                cost_error = ext.get("summaryMessage") or "区间汇总取数失败，已回落到本地日数据"
            if ext.get("summaryNotice") and ext["summaryNotice"] not in range_notice:
                range_notice = (
                    f"{range_notice}；{ext['summaryNotice']}" if range_notice else ext["summaryNotice"]
                )

        picked = _sum_scope_rows(scope_rows, view)
        live_cost = float(scope_rows.get("live", {}).get("cost", 0.0))
        product_cost = float(scope_rows.get("product", {}).get("cost", 0.0))
        cost_total = live_cost + product_cost
        cost = picked["cost"]

        brand_cost = None
        brand_error = ""
        if is_total_view:
            if not real_source:
                brand_error = "模拟数据源不提供品牌投放消耗（DATA_SOURCE=mock）"
            elif ext is None:
                brand_error = "未能获取品牌投放数据"
            else:
                brand_cost = ext.get("brandCost")
                brand_error = ext.get("brandError") or ""
        account_cost_total = (
            cost_total + brand_cost
            if is_total_view and brand_cost is not None
            else None
        )

        if real_source:
            live_budget = float(account.delivery_plan_budget or 0)
            live_roi_target = account.delivery_plan_roi_goal
            balance_value = account.balance
        else:
            live_budget = float(account.daily_budget or 0)
            live_roi_target = account.roi_target
            balance_value = account.balance
        # 预算 / ROI / 在投计划只属于直播主计划；商品侧多计划且未接入，合计不合并
        budget = live_budget if is_live_view else None
        budget_unlimited = (
            bool(account.budget_unlimited) if (is_live_view and not real_source) else False
        )
        roi_target = live_roi_target if is_live_view else None
        budget_usage = (
            live_cost / live_budget
            if is_live_view and is_today and live_budget > 0
            else None
        )

        if account.auth_status == "pending" or account.last_sync_status == "permission_denied":
            data_state, reason = "no_permission", account.last_sync_message or "无账户权限（code=40002）"
        elif cost <= 0:
            data_state = "no_data"
            if cost_error:
                reason = cost_error
            elif is_single_day:
                reason = account.last_sync_message or (
                    "权限正常，当日暂无直播全域投放数据"
                    if is_live_view
                    else "权限正常，当日暂无商品全域投放数据"
                    if view == "product"
                    else "权限正常，当日暂无投放数据"
                )
            else:
                reason = (
                    "权限正常，统计周期内暂无直播全域投放数据"
                    if is_live_view
                    else "权限正常，统计周期内暂无商品全域投放数据"
                    if view == "product"
                    else "权限正常，统计周期内暂无投放数据"
                )
        else:
            data_state, reason = "has_data", ""

        active_plan_count = (
            (1 if account.delivery_plan_id else 0)
            if (real_source and is_live_view)
            else plan_counts.get(account.advertiser_id, 0)
            if (not real_source and is_live_view)
            else None
        )

        items.append(
            {
                "advertiserId": account.advertiser_id,
                "name": account.name,
                "industry": account.industry,
                "authStatus": account.auth_status,
                "dailyBudget": budget,
                "budgetUnlimited": budget_unlimited,
                "balance": balance_value,
                "balanceError": (account.balance_error or "") if real_source else "",
                # 消耗节奏：今日已过窗口实际消耗、近 N 天同窗口日均、有效样本天数
                "paceTodayCost": account.pace_today_cost,
                "paceBaselineCost": account.pace_baseline_cost,
                "paceSampleDays": account.pace_sample_days or 0,
                "paceWindowHours": account.pace_window_hours or 0,
                "paceError": account.pace_error or "",
                "roiTarget": roi_target,
                "shopId": account.shop_id,
                "cost": cost,
                "costLive": live_cost,
                "costProduct": product_cost,
                "costTotal": cost_total,
                # 合计视图：品牌投放单独展示，账户综合成本 = 乘方计划合计 + 品牌投放
                "brandCost": brand_cost if is_total_view else None,
                "brandError": brand_error,
                "brandAvailable": brand_cost is not None if is_total_view else False,
                "accountCostTotal": account_cost_total,
                "costSource": cost_source,
                "costError": cost_error,
                "revenue": picked["revenue"],
                "roi": picked["roi"],
                "payRoi": picked["payRoi"],
                "orderCount": picked["orders"],
                "settleAmount": picked["settleAmount"],
                "settleOrderCount": picked["settleOrders"],
                "refundAmount": picked["refundAmount"],
                "refundOrderCount": picked["refundOrders"],
                "refundRate": picked["refundRate"],
                "activePlanCount": active_plan_count,
                "budgetUsage": budget_usage,
                "rejectedPlanCount": 0 if real_source else rejected_map.get(account.advertiser_id, 0),
                "dataState": data_state,
                "dataStateLabel": DATA_STATE_LABELS[data_state],
                "reason": reason,
                "lastSyncStatus": account.last_sync_status or "",
                "lastSyncAt": account.last_sync_at.isoformat() if account.last_sync_at else None,
                # 投放状态：官方 status 原文 + 判断依据（计划 ID/名称/预算/ROI/主播/modify_time）
                "deliveryStatus": account.delivery_status or "",
                "deliveryStatusLabel": DELIVERY_STATUS_LABELS.get(
                    account.delivery_status or "", account.delivery_status or "—"
                ),
                # 页面展示文案：仅 DELIVERY_OK / LIVE_ROOM_OFF 使用业务别名，其余保持官方文案
                "deliveryStatusDisplay": DELIVERY_STATUS_DISPLAY.get(
                    account.delivery_status or "",
                    DELIVERY_STATUS_LABELS.get(
                        account.delivery_status or "", account.delivery_status or "—"
                    ),
                ),
                "deliveryStatusIsLive": account.delivery_status in LIVE_STATUS_CODES,
                "deliveryOptStatus": account.delivery_opt_status or "",
                "deliveryPlanId": account.delivery_plan_id or "",
                "deliveryPlanName": account.delivery_plan_name or "",
                "deliveryPlanBudget": account.delivery_plan_budget,
                "deliveryPlanRoiGoal": account.delivery_plan_roi_goal,
                "deliveryAnchorName": account.delivery_anchor_name or "",
                "deliveryModifyTime": account.delivery_modify_time or "",
                "deliverySyncedAt": account.delivery_synced_at.isoformat()
                if account.delivery_synced_at
                else None,
                "deliveryError": account.delivery_error or "",
                "isLiveRoomOff": account.delivery_status == "LIVE_ROOM_OFF",
            }
        )

    authorized = [item for item in items if item["dataState"] != "no_permission"]
    total_cost = sum(item["cost"] for item in authorized)
    total_live = sum(item["costLive"] for item in authorized)
    total_product = sum(item["costProduct"] for item in authorized)

    def _sum_or_none(values: list):
        if not values or any(value is None for value in values):
            return None
        return sum(values)

    total_revenue = _sum_or_none([item["revenue"] for item in authorized])
    total_settle = _sum_or_none([item["settleAmount"] for item in authorized])
    total_refund = _sum_or_none([item["refundAmount"] for item in authorized])
    total_orders = sum(item["orderCount"] for item in authorized)
    total_settle_orders = sum(item["settleOrderCount"] for item in authorized)
    total_refund_orders = sum(item["refundOrderCount"] for item in authorized)

    brand_items = [item for item in authorized if item["brandCost"] is not None]
    brand_missing = [item for item in authorized if item["brandCost"] is None] if is_total_view else []
    total_brand = (
        sum(item["brandCost"] for item in brand_items)
        if is_total_view and authorized and not brand_missing
        else None
    )
    account_cost_total = total_cost + total_brand if total_brand is not None else None
    brand_errors = list(
        dict.fromkeys(item["brandError"] for item in authorized if item["brandError"])
    )
    fallback_accounts = [item for item in authorized if item["costSource"] == "db_fallback"]

    alerts = build_alerts(items, elapsed_hours, is_today, end_date, view)
    overspend = sum(1 for alert in alerts if alert["type"] == "overspend")
    underpace = sum(1 for alert in alerts if alert["type"] == "underpace")

    return {
        "date": end_date.isoformat(),
        "startDate": start_date.isoformat(),
        "endDate": end_date.isoformat(),
        "period": period_label,
        "periodLabel": period_label or ("今天" if is_today else f"{start_date} ~ {end_date}"),
        "rangeDays": range_days,
        # 区间包含今天时数据仍在累计，属于盘中值
        "isIntraday": end_date == date.today(),
        "periodNotice": range_notice,
        "dataSource": settings.data_source.lower(),
        "view": view,
        "accountCostBasis": "账户综合成本（含达人佣金）= 乘方计划综合成本（直播 + 商品）+ 品牌投放消耗",
        "costSource": "db_fallback" if fallback_accounts else "qianchuan_range"
        if real_source
        else "mock",
        "costError": fallback_accounts[0]["costError"] if fallback_accounts else "",
        "summary": {
            "cost": total_cost,
            "costLive": total_live,
            "costProduct": total_product,
            "costTotal": total_live + total_product,
            "costBrand": total_brand,
            "costAccountTotal": account_cost_total,
            "brandAvailableCount": len(brand_items) if is_total_view else 0,
            "brandUnavailableCount": len(brand_missing) if is_total_view else 0,
            "brandError": brand_errors[0] if brand_errors else "",
            "revenue": total_revenue,
            "roi": total_settle / total_cost
            if total_settle is not None and total_cost > 0
            else None,
            "payRoi": total_revenue / total_cost
            if total_revenue is not None and total_cost > 0
            else None,
            "orderCount": total_orders,
            "settleAmount": total_settle,
            "settleOrderCount": total_settle_orders,
            "refundAmount": total_refund,
            "refundOrderCount": total_refund_orders,
            # 1h 退款率自算：1h 退款额 ÷ 整体成交金额（官方 refund_rate 字段恒为 0）
            "refundRate": total_refund / total_revenue * 100
            if total_refund is not None and total_revenue
            else None,
            "roiAvailable": ROI_AVAILABLE,
            "roiBasis": "settle",
            "roiLabel": NET_SETTLE_ROI_LABEL,
            "roiBasisNote": "品牌投放不含成交数据，ROI 仅按乘方计划消耗计算"
            if is_total_view
            else "净成交综合ROI = 1小时净成交综合ROI（分母含达人佣金）",
            "activePlanCount": (
                sum(item["activePlanCount"] for item in authorized)
                if view == "live"
                else None
            ),
            "accountCount": len(items),
            "authorizedCount": len(authorized),
            "hasDataCount": sum(1 for item in items if item["dataState"] == "has_data"),
            "noDataCount": sum(1 for item in items if item["dataState"] == "no_data"),
            "noPermissionCount": sum(1 for item in items if item["dataState"] == "no_permission"),
            "overspendAccountCount": overspend,
            "underpaceAccountCount": underpace,
            "alertCount": len(alerts),
        },
        "accounts": items,
    }


def build_alerts(
    accounts: list[dict],
    elapsed_hours: int,
    is_today: bool,
    stat_date: date,
    view: str = DEFAULT_VIEW,
) -> list[dict]:
    alerts: list[dict] = []
    is_live_view = view == "live"
    for account in accounts:
        base = {
            "advertiserId": account["advertiserId"],
            "advertiserName": account["name"],
            "date": stat_date.isoformat(),
        }
        if account["dataState"] == "no_permission":
            alerts.append(
                {
                    **base,
                    "level": "warning",
                    "type": "no_permission",
                    "title": "账户无授权",
                    "detail": account["reason"] or "需重新授权后才能拉取数据",
                }
            )
            continue
        if account["dataState"] == "no_data":
            if account.get("lastSyncStatus") == "zero_cost":
                alerts.append(
                    {
                        **base,
                        "level": "warning",
                        "type": "zero_cost",
                        "title": "报表口径疑似不匹配",
                        "detail": account["reason"]
                        or "全域接口返回成功但消耗为 0，请确认接口口径",
                    }
                )
            else:
                alerts.append(
                    {
                        **base,
                        "level": "info",
                        "type": "no_data",
                        "title": "有权限但当日无投放",
                        "detail": "接口返回 code=0 且列表为空，不是权限问题",
                    }
                )
            continue
        if not is_today:
            continue

        budget = account["dailyBudget"]
        # 预算 / 节奏只对直播主计划有意义；商品视图与合计视图不拿直播预算做比较
        cost_for_budget = account["costLive"]
        expected = budget * elapsed_hours / 24 if budget else 0
        if is_live_view and expected > 0 and cost_for_budget > expected * settings.overspend_ratio:
            alerts.append(
                {
                    **base,
                    "level": "danger",
                    "type": "overspend",
                    "title": "消耗过快",
                    "detail": (
                        f"直播全域已消耗 {cost_for_budget:.0f}，"
                        f"按当前时段应消耗约 {expected:.0f}"
                    ),
                }
            )
        # 「消耗偏慢」：与账户自身近 N 天同一时段日均消耗比较（基线由 pacing_service 刷新）
        # 保护：只有 DELIVERY_OK（在投放时段）才判定；有效样本不足 min_samples 天不报。
        # 注意：基线口径是账户「直播+商品」合计小时消耗，商品视图不展示这条，避免串口径。
        pace_baseline = account.get("paceBaselineCost")
        pace_today = account.get("paceTodayCost")
        pace_samples = account.get("paceSampleDays") or 0
        pace_window = account.get("paceWindowHours") or 0
        if (
            view in ("live", "total")
            and account.get("deliveryStatus") == "DELIVERY_OK"
            and pace_today is not None
            and pace_baseline
            and pace_window > 0
            and pace_samples >= settings.underpace_min_samples
            and pace_today < pace_baseline * settings.underpace_ratio
        ):
            alerts.append(
                {
                    **base,
                    "level": "warning",
                    "type": "underpace",
                    "title": "消耗偏慢",
                    "detail": (
                        f"账户合计 00:00~{pace_window:02d}:00 已消耗 {pace_today:.0f}，"
                        f"低于近 {settings.underpace_history_days} 天同时段日均 "
                        f"{pace_baseline:.0f}（{settings.underpace_ratio:.0%} 阈值，"
                        f"样本 {pace_samples} 天）"
                    ),
                }
            )
        roi = account.get("roi")
        if roi is not None and roi < settings.roi_threshold:
            alerts.append(
                {
                    **base,
                    "level": "danger",
                    "type": "roi_low",
                    "title": "ROI 跌破阈值",
                    "detail": f"当前 ROI {roi:.2f}，阈值 {settings.roi_threshold:.2f}",
                }
            )
        if is_live_view and budget and cost_for_budget >= budget * settings.budget_alert_ratio:
            alerts.append(
                {
                    **base,
                    "level": "warning",
                    "type": "budget_low",
                    "title": "预算将耗尽",
                    "detail": f"日预算 {budget:.0f}，已使用 {account['budgetUsage'] * 100:.0f}%",
                }
            )
        if account["rejectedPlanCount"]:
            alerts.append(
                {
                    **base,
                    "level": "danger",
                    "type": "plan_rejected",
                    "title": "存在被拒审计划",
                    "detail": f"{account['rejectedPlanCount']} 条计划审核未通过",
                }
            )
    return alerts


def build_trend(
    db: Session,
    advertiser_ids: list[str],
    stat_date: date,
    granularity: str = "day",
    view: str = DEFAULT_VIEW,
) -> dict:
    view = view if view in VIEW_SCOPES else DEFAULT_VIEW
    scopes = VIEW_SCOPES[view]
    granularity = "hour" if granularity == "hour" else "day"

    if granularity == "day":
        dates = [stat_date - timedelta(days=offset) for offset in range(6, -1, -1)]
        start_date, end_date = dates[0], dates[-1]
        buckets = [item.isoformat() for item in dates]
    else:
        start_date, end_date = stat_date, stat_date
        buckets = [str(hour) for hour in range(24)]

    points: list[dict] = []
    accounts_meta: list[dict] = []
    if advertiser_ids:
        if granularity == "day":
            bucket_col = MetricPoint.stat_date
            date_filter = MetricPoint.stat_date.between(start_date, end_date)
        else:
            bucket_col = MetricPoint.stat_hour
            date_filter = MetricPoint.stat_date == stat_date

        rows = db.execute(
            select(
                MetricPoint.advertiser_id,
                bucket_col,
                MetricPoint.promotion_scope,
                func.sum(MetricPoint.cost),
                func.sum(MetricPoint.revenue),
                func.sum(MetricPoint.settle_amount),
            )
            .where(
                date_filter,
                MetricPoint.dimension_type == "account",
                MetricPoint.granularity == granularity,
                MetricPoint.source == "qianchuan",
                MetricPoint.metric_scope == "ad_attributed",
                MetricPoint.promotion_scope.in_(scopes),
                MetricPoint.advertiser_id.in_(advertiser_ids),
            )
            .group_by(MetricPoint.advertiser_id, bucket_col, MetricPoint.promotion_scope)
        ).all()

        grouped: dict[tuple[str, str], dict] = {}
        for row in rows:
            bucket = row[1].isoformat() if granularity == "day" else str(row[1])
            key = (row[0], bucket)
            bucket_item = grouped.setdefault(
                key, {"cost": 0.0, "revenue": None, "settle": None}
            )
            bucket_item["cost"] += float(row[3] or 0)
            if row[4] is not None:
                bucket_item["revenue"] = (bucket_item["revenue"] or 0) + float(row[4])
            if row[5] is not None:
                bucket_item["settle"] = (bucket_item["settle"] or 0) + float(row[5])

        for (advertiser_id, bucket), value in grouped.items():
            cost = value["cost"]
            revenue = value["revenue"]
            settle = value["settle"]
            points.append(
                {
                    "advertiserId": advertiser_id,
                    "bucket": bucket,
                    "cost": cost,
                    "revenue": revenue,
                    "settleAmount": settle,
                    "roi": settle / cost if settle is not None and cost > 0 else None,
                }
            )

        accounts_meta = [
            {"advertiserId": item.advertiser_id, "name": item.name}
            for item in db.scalars(
                select(Advertiser)
                .where(Advertiser.advertiser_id.in_(advertiser_ids))
                .order_by(Advertiser.id)
            ).all()
        ]

    return {
        "date": stat_date.isoformat(),
        "granularity": granularity,
        "promotionScope": view,
        "roiAvailable": ROI_AVAILABLE,
        "buckets": buckets,
        "points": points,
        "accounts": accounts_meta,
    }


def build_plan_trend(db: Session, advertiser_id: str, plan_id: str, stat_date: date) -> list[dict]:
    rows = db.execute(
        select(
            MetricPoint.stat_hour,
            func.sum(MetricPoint.cost),
            func.sum(MetricPoint.revenue),
            func.sum(MetricPoint.settle_amount),
        )
        .where(
            MetricPoint.advertiser_id == advertiser_id,
            MetricPoint.dimension_type == "plan",
            MetricPoint.dimension_id == plan_id,
            MetricPoint.granularity == "hour",
            MetricPoint.stat_date == stat_date,
            MetricPoint.source == "qianchuan",
            MetricPoint.metric_scope == "ad_attributed",
        )
        .group_by(MetricPoint.stat_hour)
    ).all()
    by_hour = {
        int(row[0]): (float(row[1] or 0), row[2], row[3]) for row in rows
    }
    result = []
    for hour in range(24):
        cost, revenue, settle = by_hour.get(hour, (0.0, None, None))
        settle_value = float(settle) if settle is not None else None
        result.append(
            {
                "hour": hour,
                "cost": cost,
                "revenue": float(revenue) if revenue is not None else None,
                "settleAmount": settle_value,
                "roi": settle_value / cost
                if settle_value is not None and cost > 0
                else None,
            }
        )
    return result


def build_creative_ranking(
    db: Session,
    advertiser_ids: list[str],
    stat_date: date,
    sort_by: str = "cost",
    limit: int = 20,
    view: str = DEFAULT_VIEW,
) -> list[dict]:
    if not advertiser_ids:
        return []
    view = view if view in VIEW_SCOPES else DEFAULT_VIEW
    rows = db.execute(
        select(
            MetricPoint.advertiser_id,
            MetricPoint.dimension_id,
            func.sum(MetricPoint.cost),
            func.sum(MetricPoint.revenue),
            func.sum(MetricPoint.order_count),
            func.sum(MetricPoint.settle_amount),
        )
        .where(
            MetricPoint.stat_date == stat_date,
            MetricPoint.dimension_type == "creative",
            MetricPoint.granularity == "day",
            MetricPoint.source == "qianchuan",
            MetricPoint.metric_scope == "ad_attributed",
            MetricPoint.promotion_scope.in_(VIEW_SCOPES[view]),
            MetricPoint.advertiser_id.in_(advertiser_ids),
        )
        .group_by(MetricPoint.advertiser_id, MetricPoint.dimension_id)
    ).all()
    creatives = db.scalars(
        select(Creative).where(Creative.advertiser_id.in_(advertiser_ids))
    ).all()
    meta = {(item.advertiser_id, item.creative_id): item for item in creatives}
    items = []
    for row in rows:
        cost = float(row[2] or 0)
        revenue = float(row[3]) if row[3] is not None else None
        settle = float(row[5]) if row[5] is not None else None
        creative = meta.get((row[0], row[1]))
        items.append(
            {
                "advertiserId": row[0],
                "creativeId": row[1],
                "name": creative.name if creative else row[1],
                "materialType": creative.material_type if creative else "video",
                "promotionScope": creative.promotion_scope if creative else "live",
                "tags": creative.tags if creative else "",
                "cost": cost,
                "revenue": revenue,
                "settleAmount": settle,
                "roi": settle / cost if settle is not None and cost > 0 else None,
                "orderCount": int(row[4] or 0),
            }
        )
    # ROI 暂不可用时按消耗排序，避免整列 None 造成顺序随机
    if sort_by == "roi" and any(item["roi"] is not None for item in items):
        items.sort(key=lambda item: item["roi"], reverse=True)
    else:
        items.sort(key=lambda item: item["cost"], reverse=True)
    return items[:limit]


def build_creative_trend(db: Session, advertiser_id: str, creative_id: str, days: int = 7) -> list[dict]:
    rows = db.execute(
        select(
            MetricPoint.stat_date,
            func.sum(MetricPoint.cost),
            func.sum(MetricPoint.revenue),
            func.sum(MetricPoint.settle_amount),
        )
        .where(
            MetricPoint.advertiser_id == advertiser_id,
            MetricPoint.dimension_type == "creative",
            MetricPoint.dimension_id == creative_id,
            MetricPoint.granularity == "day",
            MetricPoint.source == "qianchuan",
            MetricPoint.metric_scope == "ad_attributed",
        )
        .group_by(MetricPoint.stat_date)
        .order_by(MetricPoint.stat_date.desc())
        .limit(days)
    ).all()
    result = []
    for row in reversed(rows):
        cost = float(row[1] or 0)
        revenue = float(row[2]) if row[2] is not None else None
        settle = float(row[3]) if row[3] is not None else None
        result.append(
            {
                "date": row[0].isoformat(),
                "cost": cost,
                "revenue": revenue,
                "settleAmount": settle,
                "roi": settle / cost
                if settle is not None and cost > 0
                else None,
            }
        )
    return result


__all__ = [
    "build_overview",
    "build_alerts",
    "build_trend",
    "build_plan_trend",
    "build_creative_ranking",
    "build_creative_trend",
    "latest_stat_date",
    "resolve_period",
    "VIEW_SCOPES",
    "DEFAULT_VIEW",
    "ROI_AVAILABLE",
    "PERIOD_LABELS",
]
