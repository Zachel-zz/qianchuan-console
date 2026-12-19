"""素材诊断分析（自然周维度，S5/S6 方法论的规则化落地）。

定位：把「投放数据 → 结构化诊断结论」固化成确定性规则引擎，直接供
经营分析面板渲染与周报/月报导出。结论分两层：
- 数据层（本文件，确定性规则）：诊断、环比、新素材、类型占比；
- 内容层（llm_video_insight_service，多模态拉片）：人群、内容类型、脚本结构，
  需要配置 LLM 与原片通道，缺数据时显式标注而非编造。

口径约束（与 catalog_library_service 完全一致，不重复实现）：
- 数据源 fact_material_daily，plan_type=product 乘方商品（直接成交）、live 乘方直播间；
- roi = 1h 净成交金额 ÷ 综合成本（含达人佣金），payRoi = 整体成交 ÷ 综合成本；
- 自然周 = 周一 ~ 周日（北京日）；「本周」默认取上一个完整自然周，
  正在进行的周不参与默认诊断（盘中值会导致环比失真），但允许手动选择。

诊断规则（借鉴 S5 单条诊断与 S6 好差组对比的结构）：
- 分两个板块分别诊断：乘方直播间 / 乘方商品，样本互不混算；
- 每板块先算基准（板块中位 ROI、平均成本），再给每条素材贴标签、给板块出结论；
- 每条素材至少 1 个「可改问题」；样本 < 5 时明确标注样本不足。
- 新素材 = 素材首次产生消耗的日期落在诊断周内（fact_material_daily 首次出现），
  即「自然周期内新创建进投放池的素材」；存量素材首次出现日期早于诊断周。
"""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.catalog import FactMaterialDaily
from app.services.catalog_library_service import (
    build_material_library,
)
from app.services.llm_video_insight_service import (
    aggregate_audience,
    build_breakpoint_alignment,
    llm_configured,
    week_insight_map,
)

logger = logging.getLogger(__name__)

# 参与诊断的成本门槛：太小的样本是全域自动测试探出来的，不进诊断
MIN_COST = 30.0
# 每板块最多诊断的素材数（按成本降序），控制面板长度与计算量
MAX_MATERIALS = 40
# 面板可选的诊断周数量（含进行中的周）
WEEK_OPTIONS = 8

# 板块结构：key 与 fact_material_daily.plan_type 对齐
SECTIONS = (
    {"key": "product", "label": "乘方商品", "planType": "product"},
    {"key": "live", "label": "乘方直播间", "planType": "live"},
)

# 标题高频词 → 选题/拍法标签（S6 对比线的内容维度，规则化提取）
TOPIC_PATTERNS = (
    (r"大码|胖|微胖|显瘦|遮肉", "大码/显瘦"),
    (r"羽绒服|羽绒|棉服|棉衣", "羽绒服"),
    (r"大衣|毛呢|呢子", "大衣/毛呢"),
    (r"针织|毛衣|羊毛|羊绒", "针织/羊绒"),
    (r"马甲|背心", "马甲"),
    (r"套装|两件套|一套", "套装"),
    (r"通勤|职场|上班|气质", "通勤/气质"),
    (r"贵|便宜|划算|性价比|价格", "价格话术"),
    (r"直播|直播间", "直播间引流"),
    (r"反季|清仓|断码|特价", "反季/清仓"),
)

# 时长分段（秒）：数据层的「素材类型」代理维度，拉片 contentType 为二期增强
DURATION_BUCKETS = (
    ("≤10s", 0, 10),
    ("10~30s", 10, 30),
    ("30~60s", 30, 60),
    (">60s", 60, 10**9),
)


def _topic_tags(name: str) -> list[str]:
    text = name or ""
    return [label for pattern, label in TOPIC_PATTERNS if re.search(pattern, text)]


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _fmt_pct(value: float | None) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


# ---------------------------------------------------------------------------
# 自然周工具：周一 ~ 周日（北京日）
# ---------------------------------------------------------------------------

def week_start_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_bounds(week_start: date) -> tuple[date, date]:
    return week_start, week_start + timedelta(days=6)


def last_complete_week(today: date | None = None) -> tuple[date, date]:
    """上一个完整自然周（正在进行的周不算）。"""
    today = today or date.today()
    start = week_start_of(today) - timedelta(days=7)
    return week_bounds(start)


def available_weeks(today: date | None = None) -> list[dict]:
    """面板周选择器选项：本周（进行中，标注）往前数 WEEK_OPTIONS 周，倒序。"""
    today = today or date.today()
    this_week = week_start_of(today)
    options = []
    for index in range(WEEK_OPTIONS):
        start = this_week - timedelta(days=7 * index)
        bounds = week_bounds(start)
        options.append(
            {
                "start": start.isoformat(),
                "end": bounds[1].isoformat(),
                "label": f"{start.month}/{start.day} - {bounds[1].month}/{bounds[1].day}"
                + ("（进行中）" if index == 0 else ""),
                "isComplete": index != 0,
            }
        )
    return options


def _first_cost_dates(db: Session, advertiser_ids: list[str]) -> dict[tuple[str, str], date]:
    """素材首次产生消耗的日期（全历史 MIN(stat_date)）→「新进投放池」判定依据。"""
    if not advertiser_ids:
        return {}
    rows = db.execute(
        select(
            FactMaterialDaily.advertiser_id,
            FactMaterialDaily.material_id,
            func.min(FactMaterialDaily.stat_date),
        )
        .where(FactMaterialDaily.advertiser_id.in_(advertiser_ids))
        .group_by(FactMaterialDaily.advertiser_id, FactMaterialDaily.material_id)
    ).all()
    return {
        (str(adv), str(mid)): first for adv, mid, first in rows if first is not None
    }


# ---------------------------------------------------------------------------
# 规则引擎（沿用上一版，行增加 isNew / firstDate）
# ---------------------------------------------------------------------------

def _section_rows(items: list[dict], plan_type: str, first_dates: dict, week: tuple[date, date]) -> list[dict]:
    """板块内素材行：按该板块自己的消耗取数（live 或 product 侧）。"""
    rows = []
    for item in items:
        bucket = item.get(plan_type) or {}
        cost = float(bucket.get("cost") or 0)
        if cost < MIN_COST:
            continue
        key = (item["advertiserId"], item["materialId"])
        first_date = first_dates.get(key)
        rows.append(
            {
                "advertiserId": item["advertiserId"],
                "advertiserName": item.get("advertiserName") or "",
                "materialId": item["materialId"],
                "name": item.get("name") or "",
                "duration": int(item.get("duration") or 0),
                "awemeItemId": item.get("awemeItemId") or "",
                "hasProduct": bool(item.get("hasProduct")),
                "productCount": len(item.get("products") or []),
                "sessions": item.get("sessions") or [],
                "cost": cost,
                "gmv": float(bucket.get("gmv") or 0),
                "settleAmount": float(bucket.get("settleAmount") or 0),
                "orderCount": int(float(bucket.get("orderCount") or 0)),
                "settleOrderCount": int(float(bucket.get("settleOrderCount") or 0)),
                "refundAmount": float(bucket.get("refundAmount") or 0),
                "roi": bucket.get("roi"),
                "payRoi": bucket.get("payRoi"),
                "refundRate": bucket.get("refundRate"),
                "days": int(item.get("days") or 0),
                "topics": _topic_tags(item.get("name") or ""),
                "isNew": bool(first_date and week[0] <= first_date <= week[1]),
                "firstDate": first_date.isoformat() if first_date else "",
                # 千川播放/点击（本板块对应侧；该侧无数据时回落到合计）
                "play": (item.get("playSides") or {}).get(plan_type) or item.get("play") or {},
                "materialAdvice": item.get("materialAdvice") or "",
                "materialVideoType": item.get("materialVideoType") or "",
                "materialCreateTime": item.get("materialCreateTime") or "",
            }
        )
    rows.sort(key=lambda row: row["cost"], reverse=True)
    return rows


def _grade(row: dict, benchmark: dict) -> dict:
    """单条素材诊断：状态 + 证据 + 至少一条可改问题。"""
    roi = row.get("roi")
    issues: list[str] = []
    verdict = "观察"
    good_reasons: list[str] = []

    if roi is None:
        verdict = "亏损观察"
        issues.append(
            f"已消耗 ¥{row['cost']:.2f} 但 1h 净成交为 0：先确认商品/直播间承接是否正常，"
            "连续两天无成交建议降预算或停投"
        )
    elif benchmark["roiMedian"] and roi >= benchmark["roiMedian"] * 1.5 and row["cost"] >= benchmark["costMedian"]:
        verdict = "跑量优质"
        good_reasons.append(f"ROI {roi:.2f} 高于板块中位（{benchmark['roiMedian']:.2f}）1.5 倍且消耗足量")
        if not row["hasProduct"] and row["settleOrderCount"] > 0:
            issues.append("素材未挂车但有成交（来自直播间）：把该素材同时建商品计划承接直接成交")
    elif roi < benchmark["roiMedian"] * 0.5:
        verdict = "低效"
        issues.append(f"ROI {roi:.2f} 低于板块中位一半：检查是否素材与商品价格带不符，或开场与卖点错位")

    if row["refundRate"] is not None and row["refundRate"] >= 0.3:
        issues.append(f"1h 退款率 {_fmt_pct(row['refundRate'])} 偏高：核对尺码/色差/价格预期是否在视频里说清")
    if row["duration"] and row["duration"] <= 8:
        issues.append(f"时长仅 {row['duration']} 秒：信息量过短，建议补一版 15~30 秒讲清卖点与价格")
    if row["duration"] and row["duration"] > 60:
        issues.append(f"时长 {row['duration']} 秒偏长：前 15 秒若无钩子会被划走，建议剪出 30 秒精华版")
    if row["payRoi"] and row["payRoi"] >= 2 and (roi is None or roi < 1):
        issues.append(
            f"支付 ROI {row['payRoi']:.2f} 但 1h 净成交 ROI 低：退款/结算周期在吃利润，优先查 1h 退款率"
        )
    if not row["hasProduct"] and row["settleOrderCount"] == 0 and row["cost"] >= benchmark["costMedian"]:
        issues.append("无挂车且无成交：纯引流素材消耗已超板块中位，评估是否直接建商品计划")
    if row["days"] <= 2 and row["cost"] >= benchmark["costMedian"] * 0.8:
        issues.append("投放天数 ≤2 天且消耗不小：还在起量期，先别下结论，观察满 3 天")

    if not issues:
        issues.append("当前无硬伤：可复制该素材的信息顺序拍 2~3 条变体测跑量上限")

    return {
        **row,
        "verdict": verdict,
        "goodReasons": good_reasons,
        "issues": issues,
    }


def _bucket_totals(rows: list[dict]) -> dict:
    cost = sum(row["cost"] for row in rows)
    settle = sum(row["settleAmount"] for row in rows)
    refund = sum(row["refundAmount"] for row in rows)
    gmv = sum(row["gmv"] for row in rows)
    return {
        "materials": len(rows),
        "cost": round(cost, 2),
        "settleAmount": round(settle, 2),
        "roi": round(settle / cost, 4) if cost else None,
        "refundRate": round(refund / gmv, 4) if gmv else None,
    }


def _wow(cur_rows: list[dict], prev_rows: list[dict]) -> dict:
    """环比：本诊断周 vs 上一个自然周（同板块同口径求和对比）。"""
    cur, prev = _bucket_totals(cur_rows), _bucket_totals(prev_rows)
    deltas = {}
    for field in ("cost", "settleAmount", "roi", "refundRate", "materials"):
        cur_value, prev_value = cur.get(field), prev.get(field)
        if cur_value is None or prev_value in (None, 0):
            deltas[field] = None
            continue
        if field == "materials":
            deltas[field] = cur_value - prev_value
        else:
            deltas[field] = round((cur_value - prev_value) / prev_value, 4)
    return {"current": cur, "previous": prev, "deltas": deltas}


def _new_materials(rows: list[dict]) -> dict:
    """自然周内新进投放池的素材：投放数据 + 占比。"""
    news = [row for row in rows if row["isNew"]]
    total_cost = sum(row["cost"] for row in rows) or 1.0
    total_settle = sum(row["settleAmount"] for row in rows)
    new_cost = sum(row["cost"] for row in news)
    new_settle = sum(row["settleAmount"] for row in news)
    return {
        "count": len(news),
        "total": len(rows),
        "cost": round(new_cost, 2),
        "costShare": round(new_cost / total_cost, 4),
        "settleAmount": round(new_settle, 2),
        "settleShare": round(new_settle / total_settle, 4) if total_settle else None,
        "roi": round(new_settle / new_cost, 4) if new_cost else None,
        "top": news[:10],
    }


def _type_mix(rows: list[dict]) -> dict:
    """内容维度占比：时长分段 / 挂车 / 选题，各桶内拆新素材（cost 加权）。"""
    total_cost = sum(row["cost"] for row in rows) or 1.0

    def _bucket(key: str, subset: list[dict]) -> dict:
        cost = sum(row["cost"] for row in subset)
        new_cost = sum(row["cost"] for row in subset if row["isNew"])
        settle = sum(row["settleAmount"] for row in subset)
        return {
            "label": key,
            "count": len(subset),
            "newCount": sum(1 for row in subset if row["isNew"]),
            "costShare": round(cost / total_cost, 4),
            "newCostShare": round(new_cost / total_cost, 4),
            "settleAmount": round(settle, 2),
            "roi": round(settle / cost, 4) if cost else None,
        }

    duration = []
    for label, low, high in DURATION_BUCKETS:
        subset = [row for row in rows if low <= (row["duration"] or 0) < high]
        if subset:
            duration.append(_bucket(label, subset))
    attached = [
        _bucket("挂车", [row for row in rows if row["hasProduct"]]),
        _bucket("未挂车", [row for row in rows if not row["hasProduct"]]),
    ]
    topics: dict[str, list[dict]] = {}
    for row in rows:
        for topic in row["topics"]:
            topics.setdefault(topic, []).append(row)
    ranked_topics = sorted(
        topics.items(), key=lambda pair: sum(row["cost"] for row in pair[1]), reverse=True
    )[:5]
    return {
        "durationBuckets": duration,
        "attachedBuckets": [item for item in attached if item["count"]],
        "topicBuckets": [_bucket(topic, subset) for topic, subset in ranked_topics],
    }


def _section_insights(rows: list[dict], label: str, wow: dict) -> list[dict]:
    """板块级结论（S6 共性分析规则化）：从样本聚合出「该板块这周怎么打」。"""
    insights: list[dict] = []
    if not rows:
        return insights

    total_cost = sum(row["cost"] for row in rows)
    # 1. 环比解读（自然周新增）
    deltas = wow.get("deltas") or {}
    if deltas.get("cost") is not None:
        cost_delta, roi_delta = deltas["cost"], deltas.get("roi")
        pieces = [f"消耗环比 {_fmt_pct(cost_delta)}"]
        if roi_delta is not None:
            pieces.append(f"板块 ROI 环比 {_fmt_pct(roi_delta)}")
        direction = "放量" if cost_delta >= 0 else "缩量"
        efficiency = (
            "效率同步变好"
            if roi_delta is not None and roi_delta >= 0
            else "但效率在掉，注意衰退素材拖累" if roi_delta is not None
            else ""
        )
        insights.append(
            {
                "title": f"环比：本周 {direction}（{pieces[0]}{('，' + pieces[1]) if len(pieces) > 1 else ''}）",
                "detail": f"对比上一自然周同板块。{efficiency}。".replace("。，", "。"),
            }
        )

    # 2. 成本集中度
    top3_cost = sum(row["cost"] for row in rows[:3])
    if total_cost:
        share = top3_cost / total_cost
        insights.append(
            {
                "title": f"预算集中度：TOP3 素材占板块消耗 {_fmt_pct(share)}",
                "detail": (
                    f"「{label}」共 {len(rows)} 条有效素材（成本 ≥ ¥{MIN_COST:.0f}），"
                    f"消耗 TOP3 合计 ¥{top3_cost:.2f}。"
                    + (
                        "集中度高：跑量依赖少数素材，需补新素材测试，避免单条衰退拖垮板块。"
                        if share >= 0.6
                        else "分布健康：多素材共同承担消耗，继续按现有节奏补量。"
                    )
                ),
            }
        )

    # 3. 无成交素材占比
    dead = [row for row in rows if row["settleAmount"] <= 0]
    if dead:
        dead_share = len(dead) / len(rows)
        dead_cost = sum(row["cost"] for row in dead)
        insights.append(
            {
                "title": f"无成交素材：{len(dead)} 条 / 占比 {_fmt_pct(dead_share)}，占用 ¥{dead_cost:.2f}",
                "detail": (
                    "这些素材消耗已达标但 1h 净成交为 0。"
                    + (
                        "占比偏高：说明板块整体素材-承接链路有问题（价格带 / 尺码 / 开场话术），"
                        "优先排查 TOP 消耗无成交的那几条。"
                        if dead_share >= 0.4
                        else "属正常试错范围：保留表现好的，低效的及时止损。"
                    )
                ),
            }
        )

    # 4. 退款率
    refund_rows = [row for row in rows if row["refundRate"] is not None and row["gmv"] > 0]
    if len(refund_rows) >= 2:
        weighted = sum(row["refundAmount"] for row in refund_rows) / max(
            sum(row["gmv"] for row in refund_rows), 0.01
        )
        insights.append(
            {
                "title": f"板块加权 1h 退款率 {_fmt_pct(weighted)}",
                "detail": (
                    "按成交金额加权。"
                    + (
                        "高于 30%：利润被退款吃掉，优先查尺码表、色差展示与「贵」类话术是否拉高预期。"
                        if weighted >= 0.3
                        else "在可接受范围，继续观察高消耗素材的个体退款率。"
                    )
                ),
            }
        )

    # 5. 选题共性
    topic_stat: dict[str, dict] = {}
    for row in rows:
        for topic in row["topics"]:
            stat = topic_stat.setdefault(topic, {"count": 0, "cost": 0.0, "settled": 0, "new": 0})
            stat["count"] += 1
            stat["cost"] += row["cost"]
            stat["new"] += 1 if row["isNew"] else 0
            if row["settleAmount"] > 0:
                stat["settled"] += 1
    for topic, stat in sorted(topic_stat.items(), key=lambda item: item[1]["cost"], reverse=True)[:3]:
        rate = stat["settled"] / stat["count"] if stat["count"] else 0
        insights.append(
            {
                "title": f"选题「{topic}」：{stat['count']} 条（新素材 {stat['new']}），占板块成本 {_fmt_pct(stat['cost'] / total_cost if total_cost else None)}",
                "detail": (
                    f"其中有成交 {stat['settled']} 条（{_fmt_pct(rate)}）。"
                    + (
                        "该选题已被验证，值得批量复拍变体。"
                        if rate >= 0.6 and stat["count"] >= 2
                        else "该选题样本尚少或转化一般，先小成本测，别直接放量。"
                    )
                ),
            }
        )

    # 6. 新素材健康度
    news = [row for row in rows if row["isNew"]]
    if news:
        new_cost = sum(row["cost"] for row in news)
        new_settle = sum(row["settleAmount"] for row in news)
        new_roi = new_settle / new_cost if new_cost else None
        insights.append(
            {
                "title": f"新素材：本周新进投放池 {len(news)} 条，占板块成本 {_fmt_pct(new_cost / total_cost if total_cost else None)}",
                "detail": (
                    f"新素材整体 ROI {_fmt_pct(new_roi)}"
                    + (
                        "，高于/接近板块均值，测试预算花得值。"
                        if new_roi and rows and new_roi >= (sum(r["settleAmount"] for r in rows) / total_cost)
                        else "，低于板块均值属正常（测试期），观察满一周再判生死。"
                        if new_roi
                        else "。新素材暂无成交，给满一周测试期再判断。"
                    )
                ),
            }
        )
    return insights


def _section_payload(
    rows: list[dict],
    prev_rows: list[dict],
    label: str,
    db: Session,
    week: tuple[date, date],
    insights: dict | None = None,
) -> dict:
    benchmark = {
        "roiMedian": _median([row["roi"] for row in rows if row["roi"] is not None]),
        "costMedian": _median([row["cost"] for row in rows]),
        "sample": len(rows),
    }
    diagnosed = [_grade(row, benchmark) for row in rows]
    verdict_count: dict[str, int] = {}
    for row in diagnosed:
        verdict_count[row["verdict"]] = verdict_count.get(row["verdict"], 0) + 1
    top = sorted(
        diagnosed,
        key=lambda row: (row["roi"] if row["roi"] is not None else -1, row["cost"]),
        reverse=True,
    )[:5]
    worry = sorted(
        (row for row in diagnosed if row["verdict"] in ("低效", "亏损观察")),
        key=lambda row: row["cost"],
        reverse=True,
    )[:5]
    wow = _wow(rows, prev_rows)
    insights = insights if insights is not None else week_insight_map(db, week[0])
    return {
        "label": label,
        "benchmark": {
            **benchmark,
            "sampleNote": (
                f"有效样本 {len(rows)} 条（成本 ≥ ¥{MIN_COST:.0f}）"
                + ("" if len(rows) >= 5 else "，样本不足 5 条，结论仅供参考")
            ),
        },
        "verdictSummary": verdict_count,
        "materials": diagnosed[:MAX_MATERIALS],
        "topMaterials": top,
        "worryMaterials": worry,
        "insights": _section_insights(rows, label, wow),
        "wow": wow,
        "newMaterials": _new_materials(rows),
        "typeMix": _type_mix(rows),
        "audience": aggregate_audience(db, week[0], rows, insights),
        # 拉片断点 vs 千川播放曲线落差：校准「模型说断在第 N 秒」是否有数据支撑
        "breakpointAlignment": build_breakpoint_alignment(rows, insights),
    }


# ---------------------------------------------------------------------------
# 对外入口：诊断周 / 任意区间（月报复用）
# ---------------------------------------------------------------------------

def build_range_diagnosis(
    db: Session,
    advertiser_ids: list[str],
    *,
    begin: date,
    finish: date,
    prev_begin: date | None = None,
    prev_finish: date | None = None,
    keyword: str = "",
) -> dict:
    """任意区间诊断（周报传周区间，月报传月区间）；环比区间缺省为等长前移。"""
    first_dates = _first_cost_dates(db, advertiser_ids)
    library = build_material_library(
        db,
        advertiser_ids,
        period="custom",
        start_date=begin,
        end_date=finish,
        keyword=keyword,
        page_size=200,
        all_pages=True,  # 全量进诊断，分页会让中位数偏高、低消耗素材被漏掉
    )
    if prev_begin and prev_finish:
        prev_library = build_material_library(
            db,
            advertiser_ids,
            period="custom",
            start_date=prev_begin,
            end_date=prev_finish,
            keyword=keyword,
            page_size=200,
            all_pages=True,
        )
        prev_items = prev_library.get("items") or []
    else:
        prev_items = []

    week = (begin, finish)
    insights = week_insight_map(db, week[0])
    sections = {}
    for section in SECTIONS:
        rows = _section_rows(library.get("items") or [], section["planType"], first_dates, week)
        prev_rows = _section_rows(prev_items, section["planType"], first_dates, week)
        sections[section["key"]] = _section_payload(
            rows, prev_rows, section["label"], db, week, insights
        )

    summary_cur = _bucket_totals(
        [row for key in sections for row in sections[key].get("materials", [])]
    )
    return {
        "advertiserIds": advertiser_ids,
        "window": {
            "startDate": begin.isoformat(),
            "endDate": finish.isoformat(),
        },
        "summary": summary_cur,
        "sections": sections,
        "generatedNote": "数据层结论由规则引擎生成（确定性规则）；人群/内容类型来自原片拉片，未拉片素材不参与",
    }


def build_weekly_diagnosis(
    db: Session,
    advertiser_ids: list[str],
    *,
    week_start: date | None = None,
    keyword: str = "",
) -> dict:
    """按自然周出素材诊断：默认上一个完整自然周，环比上一周。"""
    today = date.today()
    if week_start is None:
        begin, finish = last_complete_week(today)
    else:
        begin, finish = week_bounds(week_start_of(week_start))
    prev_begin, prev_finish = begin - timedelta(days=7), finish - timedelta(days=7)

    payload = build_range_diagnosis(
        db,
        advertiser_ids,
        begin=begin,
        finish=finish,
        prev_begin=prev_begin,
        prev_finish=prev_finish,
        keyword=keyword,
    )
    payload["week"] = {
        "start": begin.isoformat(),
        "end": finish.isoformat(),
        "isComplete": finish < today,
    }
    payload["prevWeek"] = {
        "start": prev_begin.isoformat(),
        "end": prev_finish.isoformat(),
    }
    payload["weeks"] = available_weeks(today)
    payload["llm"] = {
        "configured": llm_configured(),
        "model": settings.material_llm_model,
        "proModel": settings.material_llm_pro_model,
    }
    payload["generatedNote"] = (
        "自然周口径（周一~周日，北京日）；新素材 = 本周首次产生消耗的素材；"
        "数据层结论由规则引擎生成，人群/内容类型来自原片拉片"
    )
    return payload
