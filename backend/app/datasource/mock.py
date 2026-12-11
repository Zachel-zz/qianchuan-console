"""MockSource：确定性的模拟指标，用于在拿不到真实授权时把页面与链路跑通。

与真实源的差异只在实现，不在语义：
- 同时产出直播全域（live）与商品全域（product）两个口径，合计视图由上层相加
- 2026-11-05 ~ 11-11 使用已验证的真实消耗；其余日期按预算确定性生成
- 账户 1721805372122123 的直播全域成交/净成交/退款使用后台核对值；
  其余账户与商品全域为确定性模拟值，口径一致但非真实
- 缺失字段一律 None（前端显示「—」），拒绝用 0 冒充
- pending 账户返回 permission_denied（对应千川 code=40002）
"""
import random
from datetime import date, datetime

from sqlalchemy import select

from app.datasource.base import MetricRow, MetricsSource, SourceResult, SourceStatus
from app.models.advertising import AdPlan, Advertiser, Creative
from app.seed_data import (
    ACCOUNT_SEEDS,
    DELIVERY_STATUS_SEEDS,
    DEMO_DATA_END,
    REAL_DAILY_COST,
    REAL_DAILY_TRADE,
)

# 自播间全天流量曲线（小时权重）
HOUR_CURVE = [
    0.50, 0.30, 0.20, 0.15, 0.10, 0.10, 0.20, 0.45,
    0.90, 1.25, 1.60, 1.90, 2.00, 1.50, 1.05, 0.90,
    1.00, 1.25, 1.70, 2.20, 2.50, 2.30, 1.80, 1.00,
]

PROMOTION_SCOPES = ("live", "product")


def _seeded(*parts) -> random.Random:
    return random.Random("|".join(str(item) for item in parts))


def _weights(keys: list[str], salt: str) -> list[float]:
    if not keys:
        return []
    rnd = _seeded(salt)
    raw = [rnd.uniform(0.55, 1.65) for _ in keys]
    total = sum(raw)
    return [value / total for value in raw]


def _revenue_weights(keys: list[str], salt: str, cost_weights: list[float]) -> list[float]:
    """按素材/计划的投放效率拆分成交，让各单元 ROI 有差异。

    逐项乘一个效率系数后再归一化，保证成交合计仍等于账户口径，
    不会因为「每个素材 ROI 完全相同」让 ROI 筛选失去意义。
    """
    if not keys:
        return []
    rnd = _seeded("rev", salt)
    count = len(keys)
    raw = []
    for index, weight in enumerate(cost_weights):
        # 越靠前的素材越像「爆款」，成交效率更高；再叠加少量抖动避免过于整齐
        position = 1 - (2 * index / (count - 1)) if count > 1 else 0
        raw.append(weight * (1 + 0.35 * position) * rnd.uniform(0.9, 1.1))
    total = sum(raw)
    if not total:
        return cost_weights
    return [value / total for value in raw]


class MockSource(MetricsSource):
    name = "mock"
    supports_hourly = True
    report_name = "mock_uni_promotion"

    def __init__(self, db=None, now: datetime | None = None):
        self.db = db
        self.now = now or datetime.now()

    # ---------- 账户注册表 ----------
    def _accounts(self) -> list[dict]:
        if self.db is not None:
            rows = self.db.scalars(select(Advertiser)).all()
            if rows:
                return [
                    {
                        "advertiser_id": row.advertiser_id,
                        "name": row.name,
                        "auth_status": row.auth_status,
                    }
                    for row in rows
                ]
        return [
            {
                "advertiser_id": item["advertiser_id"],
                "name": item["name"],
                "auth_status": item["auth_status"],
            }
            for item in ACCOUNT_SEEDS
        ]

    def list_advertisers(self) -> list[dict]:
        return self._accounts()

    # ---------- 投放状态 ----------
    def fetch_delivery_status(self, advertiser_id: str) -> dict:
        """模拟源：返回已实测的官方 status 原文（含计划 ID/预算/ROI/主播）。"""
        seed = DELIVERY_STATUS_SEEDS.get(advertiser_id)
        if seed is None:
            return {"status": SourceStatus.EMPTY, "message": "模拟源无该账户投放状态"}
        return {"status": SourceStatus.OK, "data": dict(seed)}

    # ---------- 指标 ----------
    def fetch_metrics(
        self,
        advertiser_id: str,
        stat_date: date,
        granularity: str = "hour",
        dimension: str = "account",
    ) -> SourceResult:
        account = next(
            (item for item in self._accounts() if item["advertiser_id"] == advertiser_id), None
        )
        if account is None:
            return SourceResult(
                status=SourceStatus.PERMISSION_DENIED,
                code=40002,
                message="账户未在注册表中，需重新授权",
            )
        if account["auth_status"] == "pending":
            return SourceResult(
                status=SourceStatus.PERMISSION_DENIED,
                code=40002,
                message="无账户权限（code=40002），需业务方补充授权",
            )
        if stat_date > DEMO_DATA_END:
            return SourceResult(
                status=SourceStatus.EMPTY,
                code=0,
                message=f"演示数据截止 {DEMO_DATA_END.isoformat()}（千川报表 T+1，当日数据次日可用）",
            )

        scope_hourly = self._account_hourly(advertiser_id, stat_date)
        if not any(scope_hourly.values()):
            return SourceResult(status=SourceStatus.EMPTY, code=0, message="当日暂无投放数据")

        if granularity == "day":
            return SourceResult(
                status=SourceStatus.OK,
                rows=self._aggregate_daily(scope_hourly, dimension, advertiser_id),
            )
        return SourceResult(
            status=SourceStatus.OK,
            rows=self._split_dimension(scope_hourly, dimension, advertiser_id),
        )

    # ---------- 内部生成 ----------
    def _daily_cost(self, advertiser_id: str, stat_date: date) -> dict[str, float]:
        real = REAL_DAILY_COST.get((advertiser_id, stat_date))
        if real:
            return dict(real)

        budget = next(
            (item["daily_budget"] for item in ACCOUNT_SEEDS if item["advertiser_id"] == advertiser_id),
            15000,
        )
        rnd = _seeded(advertiser_id, stat_date, "scope")
        product_share = rnd.uniform(0.12, 0.24)
        if stat_date == self.now.date():
            elapsed = max(self.now.hour + 1, 1) / 24
            total_cost = budget * elapsed * rnd.uniform(0.75, 1.24)
        else:
            total_cost = budget * rnd.uniform(0.58, 0.96)
        return {
            "live": round(total_cost * (1 - product_share), 2),
            "product": round(total_cost * product_share, 2),
        }

    def _daily_trade(self, advertiser_id: str, stat_date: date, daily: dict[str, float]) -> dict[str, dict]:
        """当日各口径的成交/净成交/退款池；真实账户优先用核对值。"""
        result: dict[str, dict] = {}
        for scope, cost in daily.items():
            real = REAL_DAILY_TRADE.get((advertiser_id, stat_date, scope))
            if real:
                result[scope] = {
                    **real,
                    "pay_roi": round(real["revenue"] / cost, 4) if cost else None,
                }
                continue
            rnd = _seeded(advertiser_id, stat_date, scope, "trade")
            # 直播全域 ROI 通常高于商品全域；这里只用于演示，非真实数据
            target_roi = rnd.uniform(78, 118) if scope == "live" else rnd.uniform(55, 95)
            revenue = round(cost * target_roi, 2)
            aov = rnd.uniform(1400, 2800)
            order_count = int(revenue / aov) if aov else 0
            refund_rate = round(rnd.uniform(18, 30), 2)
            refund_amount = round(revenue * refund_rate / 100, 2)
            settle_amount = round(revenue - refund_amount, 2)
            settle_order_count = int(round(order_count * (1 - refund_rate / 100)))
            result[scope] = {
                "revenue": revenue,
                "order_count": order_count,
                "settle_amount": settle_amount,
                "settle_order_count": settle_order_count,
                "refund_amount": refund_amount,
                "refund_order_count": max(order_count - settle_order_count, 0),
                "refund_rate": refund_rate,
                "pay_roi": round(revenue / cost, 4) if cost else None,
            }
        return result

    def _account_hourly(self, advertiser_id: str, stat_date: date) -> dict[str, list[dict]]:
        is_today = stat_date == self.now.date()
        if is_today:
            hours = list(range(0, self.now.hour + 1))
        else:
            hours = list(range(24))
        if not hours:
            return {}
        curve = {hour: HOUR_CURVE[hour] for hour in hours}
        curve_total = sum(curve.values()) or 1

        daily = self._daily_cost(advertiser_id, stat_date)
        trade = self._daily_trade(advertiser_id, stat_date, daily)
        result: dict[str, list[dict]] = {}
        for scope in PROMOTION_SCOPES:
            rnd = _seeded(advertiser_id, stat_date, scope)
            cpc = rnd.uniform(0.8, 2.4)
            ctr = rnd.uniform(0.03, 0.09)
            scope_trade = trade[scope]
            total_cost = daily[scope] or 0
            revenue_ratio = scope_trade["revenue"] / total_cost if total_cost else 0
            settle_ratio = scope_trade["settle_amount"] / total_cost if total_cost else 0
            refund_ratio = scope_trade["refund_amount"] / total_cost if total_cost else 0
            order_ratio = scope_trade["order_count"] / total_cost if total_cost else 0
            settle_order_ratio = scope_trade["settle_order_count"] / total_cost if total_cost else 0
            refund_order_ratio = scope_trade["refund_order_count"] / total_cost if total_cost else 0
            rows = []
            allocated = 0.0
            allocated_revenue = 0.0
            allocated_settle = 0.0
            allocated_refund = 0.0
            allocated_orders = 0
            allocated_settle_orders = 0
            allocated_refund_orders = 0
            for index, hour in enumerate(hours):
                # 最后一个小时用差额兜底，保证小时求和与日值精确一致（分位不漂移）
                is_last = index == len(hours) - 1
                if is_last:
                    hour_cost = round(daily[scope] - allocated, 2)
                    hour_revenue = round(scope_trade["revenue"] - allocated_revenue, 2)
                    hour_settle = round(scope_trade["settle_amount"] - allocated_settle, 2)
                    hour_refund = round(scope_trade["refund_amount"] - allocated_refund, 2)
                    hour_orders = scope_trade["order_count"] - allocated_orders
                    hour_settle_orders = (
                        scope_trade["settle_order_count"] - allocated_settle_orders
                    )
                    hour_refund_orders = (
                        scope_trade["refund_order_count"] - allocated_refund_orders
                    )
                else:
                    hour_cost = round(daily[scope] * curve[hour] / curve_total, 2)
                    hour_revenue = round(hour_cost * revenue_ratio, 2)
                    hour_settle = round(hour_cost * settle_ratio, 2)
                    hour_refund = round(hour_cost * refund_ratio, 2)
                    hour_orders = int(round(hour_cost * order_ratio))
                    hour_settle_orders = int(round(hour_cost * settle_order_ratio))
                    hour_refund_orders = int(round(hour_cost * refund_order_ratio))
                allocated = round(allocated + hour_cost, 2)
                allocated_revenue = round(allocated_revenue + hour_revenue, 2)
                allocated_settle = round(allocated_settle + hour_settle, 2)
                allocated_refund = round(allocated_refund + hour_refund, 2)
                allocated_orders += hour_orders
                allocated_settle_orders += hour_settle_orders
                allocated_refund_orders += hour_refund_orders
                click_count = int(hour_cost / cpc) if cpc else 0
                rows.append(
                    {
                        "stat_hour": hour,
                        "cost": hour_cost,
                        "revenue": hour_revenue,
                        "order_count": max(hour_orders, 0),
                        "settle_amount": hour_settle,
                        "settle_order_count": max(hour_settle_orders, 0),
                        "refund_amount": hour_refund,
                        "refund_order_count": max(hour_refund_orders, 0),
                        "refund_rate": scope_trade["refund_rate"],
                        "real_settle_amount": None,
                        "roi": round(hour_settle / hour_cost, 4) if hour_cost else None,
                        "pay_roi": scope_trade["pay_roi"],
                        "click_count": click_count,
                        "show_count": int(click_count / ctr) if ctr else 0,
                        "convert_count": 0,
                    }
                )
            result[scope] = rows
        return result

    def _dimension_items(self, advertiser_id: str, dimension: str) -> list[tuple[str, str, str]]:
        if dimension == "account":
            # 账户维度必须同时产出直播全域与商品全域，否则商品口径会被算成 0
            name = next(
                (
                    item["name"]
                    for item in self._accounts()
                    if item["advertiser_id"] == advertiser_id
                ),
                advertiser_id,
            )
            return [("", name, "live"), ("", name, "product")]
        if dimension == "plan" and self.db is not None:
            plans = self.db.scalars(
                select(AdPlan).where(AdPlan.advertiser_id == advertiser_id).order_by(AdPlan.id)
            ).all()
            if plans:
                return [(plan.plan_id, plan.name, plan.promotion_scope) for plan in plans]
        if dimension == "creative" and self.db is not None:
            creatives = self.db.scalars(
                select(Creative).where(Creative.advertiser_id == advertiser_id).order_by(Creative.id)
            ).all()
            if creatives:
                return [
                    (item.creative_id, item.name, item.promotion_scope) for item in creatives
                ]
        fallback_id = f"{advertiser_id}-{dimension}-1"
        return [(fallback_id, "默认单元", "live")]

    def _split_dimension(
        self, scope_hourly: dict[str, list[dict]], dimension: str, advertiser_id: str
    ) -> list[MetricRow]:
        items = self._dimension_items(advertiser_id, dimension)
        rows: list[MetricRow] = []
        for scope, hourly in scope_hourly.items():
            scope_items = [item for item in items if item[2] == scope]
            if not scope_items or not hourly:
                continue
            weights = _weights([item[0] for item in scope_items], f"{advertiser_id}:{dimension}:{scope}")
            rev_weights = _revenue_weights(
                [item[0] for item in scope_items],
                f"{advertiser_id}:{dimension}:{scope}",
                weights,
            )
            for index, (dimension_id, name, _) in enumerate(scope_items):
                share = weights[index]
                rev_share = rev_weights[index]
                for hour_row in hourly:
                    cost = round(hour_row["cost"] * share, 2)
                    revenue = (
                        round(hour_row["revenue"] * rev_share, 2)
                        if hour_row["revenue"] is not None
                        else None
                    )
                    settle_amount = (
                        round(hour_row["settle_amount"] * rev_share, 2)
                        if hour_row["settle_amount"] is not None
                        else None
                    )
                    refund_amount = (
                        round(hour_row["refund_amount"] * rev_share, 2)
                        if hour_row["refund_amount"] is not None
                        else None
                    )
                    rows.append(
                        MetricRow(
                            dimension_type=dimension,
                            dimension_id=dimension_id,
                            name=name,
                            promotion_scope=scope,
                            stat_hour=hour_row["stat_hour"],
                            cost=cost,
                            revenue=revenue,
                            order_count=int(round(hour_row["order_count"] * rev_share)),
                            settle_amount=settle_amount,
                            settle_order_count=int(
                                round(hour_row["settle_order_count"] * rev_share)
                            ),
                            refund_amount=refund_amount,
                            refund_order_count=int(
                                round(hour_row["refund_order_count"] * rev_share)
                            ),
                            refund_rate=hour_row["refund_rate"],
                            roi=(
                                round(settle_amount / cost, 4)
                                if settle_amount is not None and cost > 0
                                else None
                            ),
                            pay_roi=(
                                round(revenue / cost, 4)
                                if revenue is not None and cost > 0
                                else None
                            ),
                            click_count=int(hour_row["click_count"] * share),
                            show_count=int(hour_row["show_count"] * share),
                        )
                    )
        return rows

    def _aggregate_daily(
        self, scope_hourly: dict[str, list[dict]], dimension: str, advertiser_id: str
    ) -> list[MetricRow]:
        split_rows = self._split_dimension(scope_hourly, dimension, advertiser_id)
        buckets: dict[tuple[str, str, str], MetricRow] = {}
        for row in split_rows:
            key = (row.dimension_type, row.dimension_id, row.promotion_scope)
            bucket = buckets.get(key)
            if bucket is None:
                bucket = MetricRow(
                    dimension_type=row.dimension_type,
                    dimension_id=row.dimension_id,
                    name=row.name,
                    promotion_scope=row.promotion_scope,
                    revenue=0.0,
                    settle_amount=0.0,
                    refund_amount=0.0,
                )
                buckets[key] = bucket
            bucket.cost += row.cost
            bucket.revenue = (
                (bucket.revenue or 0) + row.revenue if row.revenue is not None else None
            )
            bucket.order_count += row.order_count
            bucket.settle_amount = (
                (bucket.settle_amount or 0) + row.settle_amount
                if row.settle_amount is not None
                else None
            )
            bucket.settle_order_count += row.settle_order_count
            bucket.refund_amount = (
                (bucket.refund_amount or 0) + row.refund_amount
                if row.refund_amount is not None
                else None
            )
            bucket.refund_order_count += row.refund_order_count
            bucket.click_count += row.click_count
            bucket.show_count += row.show_count
        for bucket in buckets.values():
            bucket.cost = round(bucket.cost, 2)
            if bucket.revenue is not None:
                bucket.revenue = round(bucket.revenue, 2)
            if bucket.settle_amount is not None:
                bucket.settle_amount = round(bucket.settle_amount, 2)
            if bucket.refund_amount is not None:
                bucket.refund_amount = round(bucket.refund_amount, 2)
            bucket.roi = (
                round(bucket.settle_amount / bucket.cost, 4)
                if bucket.settle_amount is not None and bucket.cost > 0
                else None
            )
            bucket.pay_roi = (
                round(bucket.revenue / bucket.cost, 4)
                if bucket.revenue is not None and bucket.cost > 0
                else None
            )
            bucket.refund_rate = (
                round(bucket.refund_amount / bucket.revenue * 100, 2)
                if bucket.refund_amount is not None and bucket.revenue
                else None
            )
        return list(buckets.values())
