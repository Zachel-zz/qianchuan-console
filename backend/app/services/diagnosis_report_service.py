"""素材诊断周报 / 月报 HTML 导出（自包含单文件，浏览器直接打开）。

设计：
- 复用 diagnosis_service 的板块结构（结论 / 环比 / 新素材 / 类型占比 / 人群 /
  TOP 素材表），HTML 只做排版不做二次计算，保证面板与导出口径一致；
- 周报：一个自然周；月报：自然月内各周求和（区间诊断 + 上月环比）；
- 无 LLM 拉片数据时人群区显示引导文案；缺数据列显示「—」，不用 0 冒充。
"""
from __future__ import annotations

import html
from calendar import monthrange
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.services.diagnosis_service import build_range_diagnosis

_STYLE = """
body{font-family:'PingFang SC','Microsoft YaHei',sans-serif;max-width:1200px;margin:24px auto;padding:0 20px;color:#1f2937;background:#f8fafc}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px;border-left:4px solid #2563eb;padding-left:10px}
h3{font-size:14px;margin:16px 0 8px;color:#334155}
.sub{color:#64748b;font-size:12.5px;margin-bottom:20px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:10px;margin:14px 0}
.card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:12px 14px}
.card .k{font-size:11.5px;color:#64748b}.card .v{font-size:19px;font-weight:600;margin-top:4px}
.up{color:#dc2626}.down{color:#16a34a}
.insight{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px 14px;margin-bottom:8px}
.insight .t{font-weight:600;font-size:13px}.insight .d{font-size:12px;color:#475569;margin-top:4px;line-height:1.6}
table{width:100%;border-collapse:collapse;background:#fff;font-size:12px;border:1px solid #e2e8f0}
th{background:#f1f5f9;color:#475569;font-weight:500;text-align:left;padding:7px 10px;white-space:nowrap}
td{padding:7px 10px;border-top:1px solid #f1f5f9;vertical-align:top}
.num{text-align:right;font-variant-numeric:tabular-nums}
.tag{display:inline-block;background:#eff6ff;color:#1d4ed8;border-radius:4px;padding:1px 7px;font-size:11px;margin-right:4px}
.tag.ok{background:#ecfdf5;color:#047857}.tag.warn{background:#fffbeb;color:#b45309}.tag.bad{background:#fef2f2;color:#b91c1c}
.new{color:#1d4ed8;font-weight:600}b.warn{color:#b91c1c;font-weight:600}
.foot{margin-top:32px;padding-top:14px;border-top:1px solid #e2e8f0;color:#94a3b8;font-size:11px;line-height:1.7}
"""


def _esc(value) -> str:
    return html.escape(str(value if value is not None else "—"))


def _pct(value) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


def _money(value) -> str:
    return f"¥{value:,.2f}" if value is not None else "—"


def _delta_html(delta, kind: str = "pct") -> str:
    if delta is None:
        return "—"
    text = f"{delta * 100:+.1f}%" if kind == "pct" else f"{delta:+d}"
    if delta > 0:
        return f'<span class="up">{text} ↑</span>'
    if delta < 0:
        return f'<span class="down">{text} ↓</span>'
    return "持平"


def _verdict_tag(verdict: str) -> str:
    mapping = {"跑量优质": "ok", "低效": "bad", "亏损观察": "warn", "观察": ""}
    cls = mapping.get(verdict, "")
    return f'<span class="tag {cls}">{_esc(verdict)}</span>'


def _summary_cards(summary: dict, prev: dict, deltas: dict, title: str) -> str:
    cards = [
        ("有效素材", f"{summary.get('materials', 0)}", _delta_html(deltas.get("materials"), "int")),
        ("消耗", _money(summary.get("cost")), _delta_html(deltas.get("cost"))),
        ("1h净成交", _money(summary.get("settleAmount")), _delta_html(deltas.get("settleAmount"))),
        (
            "1h净成交综合ROI",
            f"{summary['roi']:.2f}" if summary.get("roi") is not None else "—",
            _delta_html(deltas.get("roi")),
        ),
        (
            "加权1h退款率",
            _pct(summary.get("refundRate")),
            _delta_html(deltas.get("refundRate")),
        ),
    ]
    body = "".join(
        f'<div class="card"><div class="k">{label}{("（" + title + "）") if title else ""}</div>'
        f'<div class="v">{value}</div><div>{delta}</div></div>'
        for label, value, delta in cards
    )
    return f'<div class="cards">{body}</div>'


def _type_mix_html(mix: dict) -> str:
    rows = []
    for group, buckets in (
        ("时长", mix.get("durationBuckets") or []),
        ("挂车", mix.get("attachedBuckets") or []),
        ("选题", mix.get("topicBuckets") or []),
    ):
        for bucket in buckets:
            roi_text = f"{bucket['roi']:.2f}" if bucket.get("roi") is not None else "—"
            rows.append(
                f"<tr><td>{_esc(group)}</td><td>{_esc(bucket['label'])}</td>"
                f'<td class="num">{bucket["count"]}</td>'
                f'<td class="num"><span class="new">{bucket["newCount"]}</span></td>'
                f'<td class="num">{_pct(bucket["costShare"])}</td>'
                f'<td class="num">{_pct(bucket["newCostShare"])}</td>'
                f'<td class="num">{_money(bucket["settleAmount"])}</td>'
                f'<td class="num">{roi_text}</td></tr>'
            )
    if not rows:
        return "<p class='sub'>本周无满足成本门槛的素材，类型占比不可用。</p>"
    return (
        "<table><tr><th>维度</th><th>类型</th><th class='num'>条数</th><th class='num'>其中新素材</th>"
        "<th class='num'>消耗占比</th><th class='num'>新素材消耗占比</th><th class='num'>1h净成交</th>"
        "<th class='num'>ROI</th></tr>" + "".join(rows) + "</table>"
        "<p class='sub'>ROI = 1h净成交 ÷ 综合成本；「新素材」= 本诊断周内首次产生消耗的素材。</p>"
    )


def _retention_html(audience: dict) -> str:
    """千川留存曲线：整体一行 + 按拉片形态分组。没有播放数据时返回空串。"""
    overall = audience.get("retention") if audience else None
    if not overall:
        return ""

    def _v(value, suffix=""):
        return "—" if value is None else f"{value}{suffix}"

    head = (
        "<table><tr><th>分组</th><th class='num'>条数</th><th class='num'>播放数</th><th class='num'>CTR</th>"
        "<th class='num'>2秒跳出</th><th class='num'>3秒播放</th><th class='num'>5秒播放</th><th class='num'>10秒播放</th>"
        "<th class='num'>均播(秒)</th><th class='num'>完播率</th><th class='num'>综合成本</th></tr>"
    )

    def _line(label: str, item: dict) -> str:
        bounce = item.get("bounce2sRate")
        bounce_html = f"<b class='warn'>{_v(bounce, '%')}</b>" if bounce is not None and bounce >= 75 else _v(bounce, "%")
        return (
            f"<tr><td>{_esc(label)}</td><td class='num'>{item.get('materials', '—')}</td>"
            f"<td class='num'>{item.get('playCount', '—')}</td><td class='num'>{_v(item.get('ctr'), '%')}</td>"
            f"<td class='num'>{bounce_html}</td><td class='num'>{_v(item.get('play3sRate'), '%')}</td>"
            f"<td class='num'>{_v(item.get('play5sRate'), '%')}</td><td class='num'>{_v(item.get('play10sRate'), '%')}</td>"
            f"<td class='num'>{_v(item.get('avgWatchSec'))}</td><td class='num'>{_v(item.get('playFinishRate'), '%')}</td>"
            f"<td class='num'>{_money(item.get('cost'))}</td></tr>"
        )

    rows = [_line("板块整体", overall)]
    rows.extend(_line(item["label"], item) for item in audience.get("retentionByForm") or [])
    return (
        "<h3>留存曲线（千川素材报表，按播放次数加权）</h3>"
        + head
        + "".join(rows)
        + "</table>"
        + f"<p class='sub'>{_esc(audience.get('retentionNote') or '')}分组标签来自拉片，只统计既有拉片又有播放数据的素材。</p>"
    )


def _audience_html(audience: dict) -> str:
    retention = _retention_html(audience)
    if not audience or not audience.get("covered"):
        note = _esc((audience or {}).get("note") or "本板块暂无拉片数据。")
        return f"<p class='sub'>{note}</p>{retention}"

    def _list(items: list[dict]) -> str:
        if not items:
            return "—"
        return "、".join(f"{_esc(i['label'])}（{_pct(i['costShare'])}）" for i in items)

    def _row(label: str, items) -> str:
        return f"<tr><td>{label}</td><td>{_list(items)}</td></tr>"

    rows = [
        _row("内容形态", audience.get("forms") or audience.get("contentTypes")),
        _row("进房理由", audience.get("entryReasons")),
        _row("购买断点", audience.get("breakPoints")),
        _row("主导动能", audience.get("dynamics")),
        _row("人群画像", audience.get("audienceLabels")),
        _row("年龄段", audience.get("ageRanges")),
        _row("消费层级", audience.get("consumptionLevels")),
    ]
    return (
        f"<p class='sub'>拉片覆盖 {audience['covered']}/{audience['total']} 条（占板块消耗 {_pct(audience.get('coveredCostShare'))}）。{(_esc(audience.get('note')) if audience.get('covered') < audience.get('total') else '')}</p>"
        "<table><tr><th>维度</th><th>分布（按素材消耗加权）</th></tr>"
        + "".join(rows)
        + "</table>"
        + retention
    )


def _materials_table(materials: list[dict], limit: int = 20) -> str:
    if not materials:
        return "<p class='sub'>本板块无满足成本门槛（¥30）的素材。</p>"
    rows = []
    for row in materials[:limit]:
        topics = "".join(f'<span class="tag">{_esc(t)}</span>' for t in row.get("topics") or []) or "—"
        issues = "<br>".join(f"· {_esc(i)}" for i in row.get("issues") or [])
        goods = "<br>".join(f"✓ {_esc(g)}" for g in row.get("goodReasons") or [])
        new_tag = ' <span class="new">[新]</span>' if row.get("isNew") else ""
        roi_text = f"{row['roi']:.2f}" if row.get("roi") is not None else "无成交"
        verdict_html = _verdict_tag(row["verdict"]) if row.get("verdict") else "—"
        rows.append(
            f"<tr><td>{_esc(row['name'])}{new_tag}<br><span class='sub'>{_esc(row['advertiserName'])}</span></td>"
            f"<td>{verdict_html}</td>"
            f'<td class="num">{_money(row["cost"])}</td>'
            f'<td class="num">{roi_text}</td>'
            f'<td class="num">{_money(row["settleAmount"])}</td>'
            f'<td class="num">{_pct(row.get("refundRate"))}</td>'
            f"<td>{topics}</td><td>{issues}{goods}</td></tr>"
        )
    return (
        "<table><tr><th>素材</th><th>诊断</th><th class='num'>综合成本</th><th class='num'>1h净成交综合ROI</th>"
        "<th class='num'>1h净成交</th><th class='num'>1h退款率</th><th>选题标签</th><th>可改问题 / 复制点</th></tr>"
        + "".join(rows)
        + "</table>"
    )


def _section_html(section: dict) -> str:
    parts = [f"<h2>{_esc(section['label'])}</h2>"]
    parts.append(f"<p class='sub'>{_esc(section['benchmark'].get('sampleNote', ''))}；板块中位 ROI：{section['benchmark'].get('roiMedian') or '—'}；中位成本：{_money(section['benchmark'].get('costMedian'))}。</p>")
    wow = section.get("wow") or {}
    parts.append(_summary_cards(wow.get("current") or {}, wow.get("previous") or {}, wow.get("deltas") or {}, "本周（对比上周）"))
    for insight in section.get("insights") or []:
        parts.append(f'<div class="insight"><div class="t">{_esc(insight["title"])}</div><div class="d">{_esc(insight["detail"])}</div></div>')
    new_materials = section.get("newMaterials") or {}
    new_roi_text = (
        f"{new_materials['roi']:.2f}" if new_materials.get("roi") is not None else "—"
    )
    parts.append(
        f"<h3>新素材（本周新进投放池）</h3><p class='sub'>"
        f"{new_materials.get('count', 0)} 条 / 共 {new_materials.get('total', 0)} 条，消耗 {_money(new_materials.get('cost'))}（占板块 {_pct(new_materials.get('costShare'))}），"
        f"1h净成交 {_money(new_materials.get('settleAmount'))}（占板块 {_pct(new_materials.get('settleShare'))}），"
        f"ROI {new_roi_text}。</p>"
    )
    parts.append(_materials_table(new_materials.get("top") or [], limit=10))
    parts.append("<h3>内容类型占比（含新素材拆分）</h3>")
    parts.append(_type_mix_html(section.get("typeMix") or {}))
    parts.append("<h3>人群分析（原片拉片）</h3>")
    parts.append(_audience_html(section.get("audience") or {}))
    parts.append("<h3>TOP 素材（按 1h净成交综合ROI）</h3>")
    parts.append(_materials_table(section.get("topMaterials") or []))
    parts.append("<h3>重点关注（低效 / 无成交）</h3>")
    parts.append(_materials_table(section.get("worryMaterials") or []))
    return "".join(parts)


def _month_bounds(month: str) -> tuple[date, date]:
    year, mon = (int(part) for part in month.split("-")[:2])
    return date(year, mon, 1), date(year, mon, monthrange(year, mon)[1])


def render_report(
    db: Session,
    advertiser_ids: list[str],
    *,
    kind: str = "week",
    week_start: date | None = None,
    month: str | None = None,
    advertiser_names: dict[str, str] | None = None,
) -> str:
    """生成自包含 HTML 报告字符串。kind=week 用 week_start；kind=month 用 'YYYY-MM'。"""
    if kind == "month":
        begin, finish = _month_bounds(month or date.today().strftime("%Y-%m"))
        prev_finish = begin - timedelta(days=1)
        prev_begin = prev_finish.replace(day=1)
        title = f"素材诊断月报 · {begin.year}年{begin.month}月"
        subtitle = f"统计区间 {begin.isoformat()} ~ {finish.isoformat()}（自然月）；环比上一自然月"
    else:
        begin = week_start or (date.today() - timedelta(days=date.today().weekday() + 7))
        begin = begin - timedelta(days=begin.weekday())
        finish = begin + timedelta(days=6)
        prev_begin, prev_finish = begin - timedelta(days=7), finish - timedelta(days=7)
        title = f"素材诊断周报 · {begin.month}/{begin.day} - {finish.month}/{finish.day}"
        subtitle = f"统计区间 {begin.isoformat()} ~ {finish.isoformat()}（自然周，周一~周日）；环比上一自然周"

    payload = build_range_diagnosis(
        db,
        advertiser_ids,
        begin=begin,
        finish=finish,
        prev_begin=prev_begin,
        prev_finish=prev_finish,
    )
    summary = payload.get("summary") or {}
    wow_total = {"cost": None, "settleAmount": None, "roi": None, "refundRate": None, "materials": None}

    sections_html = []
    for key in ("product", "live"):
        section = payload["sections"].get(key)
        if section:
            sections_html.append(_section_html(section))

    account_label = "、".join(
        (advertiser_names or {}).get(adv, adv) for adv in advertiser_ids
    ) or "全部可见账户"

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)}</title><style>{_STYLE}</style></head><body>
<h1>{_esc(title)}</h1>
<p class="sub">{_esc(subtitle)} · 账户范围：{_esc(account_label)} · 生成时间 {date.today().isoformat()}</p>
{_summary_cards(summary, {}, wow_total, "")}
{''.join(sections_html)}
<div class="foot">
口径说明：ROI = 1h净成交综合ROI（净成交 ÷ 综合成本，分母含达人佣金），与素材库/经营分析完全一致，禁止与其他 ROI 口径混用；
数据源 fact_material_daily（仅视频素材 roi2_material_type_v3=3）；「新素材」= 诊断区间内首次产生消耗的素材；
成本门槛 ¥30（低于门槛的全域自动测试素材不进诊断）；1h退款率 = 1h退款金额 ÷ 整体成交金额。
本报告由 qianchuan-console 素材诊断引擎自动生成：数据层结论为确定性规则，人群/内容类型来自原片拉片（多模态模型按画面与话术推断）。
</div></body></html>"""
