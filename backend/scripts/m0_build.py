"""M0 建表 + 真实数据绑定率校验，输出 docs 下的 Markdown / JSON 报告。

用法（backend 目录）：
    .venv\\Scripts\\python.exe scripts\\m0_build.py

不会调用千川写接口，只读本地库并重建 M0 四张表。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.init_db import create_schema
from app.db.session import SessionLocal
from app.services import m0_service

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
JSON_PATH = DOCS / "M0_绑定率校验报告.json"
MD_PATH = DOCS / "M0_绑定率校验报告.md"


def _fmt_rate(value: float) -> str:
    return f"{value * 100:.2f}%"


def _render_markdown(report: dict, stats: dict) -> str:
    lines: list[str] = []
    window = report.get("window") or {}
    binding = report["binding"]
    readiness = report["readiness"]
    registry = report["registry"]

    lines.append("# M0 口径契约与四要素绑定校验报告")
    lines.append("")
    lines.append(f"> 生成时间（UTC）：{report['generatedAt']} ｜ 数据窗口：{window.get('start', '—')} ~ {window.get('end', '—')}")
    lines.append("> 数据来源：本地真实库 `backend/data/qianchuan_ops.db` 的场次状态事件与 5 分钟快照差分，未使用任何假数据。")
    lines.append("")
    lines.append("## 1. 结论")
    lines.append("")
    lines.append(f"- **口径状态：{readiness['label']}**（{readiness['state']}）")
    lines.append(f"- **四要素绑定率：{_fmt_rate(binding['rate'])}**（{binding['allFour']} / {binding['denominator']} 条在投素材）")
    lines.append(
        f"- 三要素（素材ID+计划ID+场次ID，不含 SKU）：{_fmt_rate(binding['threeOfFour']['rate'])}"
        f"（{binding['threeOfFour']['bound']} / {binding['denominator']}）"
    )
    session_conf = binding.get("sessionConfidence") or {}
    lines.append(
        f"- 场次绑定置信度：高置信（≥0.8）{session_conf.get('highConfidence', 0)} 条，"
        f"推断对齐 {session_conf.get('inferred', 0)} 条；推断对齐不能单独支撑强归因。"
    )
    lines.append(f"- {readiness['message']}")
    lines.append(f"- 指标登记完整性：{registry['complete']}/{registry['total']}（{_fmt_rate(registry['completenessRate'])}），其中 ready {registry['ready']} 项、pending {registry['pending']} 项。")
    lines.append(f"- 混合口径：{report['mixedScope']['count']} 条素材-日跨 ≥2 个场次。")
    placeholders = report.get("materialIdPlaceholders") or {}
    if placeholders.get("snapshotRows"):
        lines.append(
            f"- 素材ID 占位符：{placeholders['snapshotRows']} 行快照的素材ID为 {placeholders['ids']}，"
            "不属于可绑定素材，已从分母剔除（见缺口表）。"
        )
    lines.append("")
    lines.append("### 分要素绑定情况")
    lines.append("")
    lines.append("| 要素 | 已绑定 | 绑定率 |")
    lines.append("|---|---:|---:|")
    for item in binding["elements"].values():
        lines.append(f"| {item['name']} | {item['bound']} | {_fmt_rate(item['rate'])} |")
    lines.append("")
    lines.append("### 分账户绑定情况")
    lines.append("")
    lines.append("| 账户 | 在投素材 | 四要素齐全 | 绑定率 | 素材ID | 计划ID | 场次ID | SKU版本 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for row in binding["byAdvertiser"]:
        elements = row["elements"]
        lines.append(
            f"| {row['advertiserId']} | {row['materials']} | {row['allFour']} | {_fmt_rate(row['rate'])} "
            f"| {elements['materialId']} | {elements['planId']} | {elements['sessionId']} | {elements['skuVersion']} |"
        )
    lines.append("")
    lines.append("### 四要素绑定规则")
    lines.append("")
    lines.append("| 要素 | 来源 | 绑定方式 | 绑不上怎么办 |")
    lines.append("|---|---|---|---|")
    for rule in report.get("bindingRules", []):
        lines.append(
            f"| {rule['element']} | {rule['source']} | {rule['method']} | {rule['fallback']} |"
        )
    lines.append("")
    lines.append("## 2. 15 个在用字段的可得性（真实库核验）")
    lines.append("")
    lines.append("| # | 字段 | 状态 | 粒度 | 来源 | 缺口 |")
    lines.append("|---:|---|---|---|---|---|")
    for index, item in enumerate(report["fieldInventory"], start=1):
        status = "可用" if item["available"] else "缺失/待接入"
        lines.append(
            f"| {index} | {item['field']} | {status} | {item['granularity']} | {item['source']} | {item['gap'] or '—'} |"
        )
    lines.append("")
    lines.append("### 口径登记明细（metric_registry v1.0）")
    lines.append("")
    lines.append("| 字段 | 业务定义 | 分子 | 分母 | 统计窗口 | 更新时点 | 可比范围 | 版本 | 负责人 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for item in report["registry"]["details"]:
        lines.append(
            f"| {item['metricName']} | {item['businessDef']} | {item['numerator']} | {item['denominator']} "
            f"| {item['statWindow']} | {item['updateTime']} | {item['comparability']} | {item['version']} | {item['owner']} |"
        )
    lines.append("")
    lines.append("## 3. 30 条抽样明细（按消耗倒序）")
    lines.append("")
    lines.append("| # | 账户 | 素材ID | 消耗 | 素材ID | 计划ID | 场次ID | SKU版本 | 缺失项 | 置信度 |")
    lines.append("|---:|---|---|---:|---|---|---|---|---|---|")
    for index, row in enumerate(binding["samples"], start=1):
        elements = row["elements"]
        mark = lambda ok: "✅" if ok else "❌"
        conf = f"{row['confidence'][0]:.2f}~{row['confidence'][1]:.2f}" if row["sessions"] else "—"
        lines.append(
            f"| {index} | {row['advertiserId']} | {row['materialId']} | {row['cost']:.2f} "
            f"| {mark(elements['materialId'])} | {mark(elements['planId'])} | {mark(elements['sessionId'])} "
            f"| {mark(elements['skuVersion'])} | {'、'.join(row['missing']) or '—'} | {conf} |"
        )
    lines.append("")
    lines.append("## 4. 缺口与根因")
    lines.append("")
    lines.append("| 编号 | 缺口 | 影响 | 说明 |")
    lines.append("|---|---|---|---|")
    for gap in report["gaps"]:
        lines.append(f"| {gap['code']} | {gap['item']} | {gap['impact']} | {gap['detail']} |")
    lines.append("")
    lines.append("## 5. 混合口径明细（Top 20）")
    lines.append("")
    if report["mixedScope"]["top"]:
        lines.append("| 账户 | 素材ID | 日期 | 场次数 | 消耗 | GMV |")
        lines.append("|---|---|---|---:|---:|---:|")
        for row in report["mixedScope"]["top"]:
            lines.append(
                f"| {row['advertiserId']} | {row['materialId']} | {row['date']} | {row['sessionCount']} "
                f"| {row['cost']:.2f} | {row['gmv']:.2f} |"
            )
    else:
        lines.append("未检出同素材同日跨多个场次的情况。")
    lines.append("")
    lines.append("## 6. 验收项（R0.1–R0.5）")
    lines.append("")
    lines.append("| 规则 | 名称 | 目标 | 实际 | 是否通过 |")
    lines.append("|---|---|---|---|---|")
    for item in report["acceptance"]:
        lines.append(
            f"| {item['rule']} | {item['name']} | {item['target']} | {item['actual']} | {'通过' if item['passed'] else '未通过'} |"
        )
    lines.append("")
    lines.append("## 7. 表产出与新鲜度")
    lines.append("")
    lines.append("| 表 | 行数 |")
    lines.append("|---|---:|")
    lines.append(f"| metric_registry | {report['tableStats']['metric_registry']} |")
    lines.append(f"| dim_session_hour | {report['tableStats']['dim_session_hour']} |")
    lines.append(f"| dim_session_hour（含 PV） | {report['tableStats']['dim_session_hour_with_pv']} |")
    lines.append(f"| dim_sku_version | {report['tableStats']['dim_sku_version']} |")
    lines.append(f"| bridge_material_session | {report['tableStats']['bridge_material_session']} |")
    lines.append(f"| fact_attribution | {report['tableStats']['fact_attribution']}（M0 只建结构） |")
    lines.append("")
    lines.append(
        f"- 桥表构建：直接时间窗命中，另有 {stats['bridge'].get('inferredBound', 0)} 条"
        f"「当日首张快照」推断绑定记录（金额不参与归因，置信度 ≤0.5）。"
    )
    lines.append("")
    freshness = report["freshness"]
    lines.append(f"- 最新素材快照：{freshness['latestSnapshotAt'] or '—'}（滞后 {freshness['lagMinutes']} 分钟）")
    lines.append(f"- 素材日报：{freshness['materialDailyReport']}")
    lines.append(f"- 场次小时表：{freshness['sessionHourTable']}")
    lines.append(f"- 变更日志：{freshness['changeLog']}")
    lines.append("")
    lines.append("## 8. 结论边界")
    lines.append("")
    lines.append("- SKU 版本时间线为 0，四要素整体绑定率因此为 0；这是主数据缺口，不是校验脚本故障。")
    lines.append("- 计划ID只能按「每账户唯一直播全域计划」绑定，素材报表本身不返回计划维度。")
    lines.append("- 场次ID由状态事件时间窗 + 快照增量落点推断，置信度 <0.8 的已在桥表标 `tolerance`/低置信度。")
    lines.append("- 本报告只覆盖 M0；未生成任何生命周期状态、归因结论或调控建议。")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    create_schema()
    db = SessionLocal()
    try:
        result = m0_service.rebuild_all(db)
        report = result["report"]
        DOCS.mkdir(parents=True, exist_ok=True)
        payload = {
            "generatedAt": report["generatedAt"],
            "window": report.get("window"),
            "readiness": report["readiness"],
            "binding": report["binding"],
            "mixedScope": report["mixedScope"],
            "materialIdPlaceholders": report["materialIdPlaceholders"],
            "bindingRules": report.get("bindingRules", []),
            "gaps": report["gaps"],
            "freshness": report["freshness"],
            "registry": report["registry"],
            "fieldInventory": report["fieldInventory"],
            "tableStats": report["tableStats"],
            "acceptance": report["acceptance"],
            "build": {
                "registrySeeded": result["registrySeeded"],
                "sessionHour": result["sessionHour"],
                "bridge": result["bridge"],
            },
        }
        JSON_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        MD_PATH.write_text(
            _render_markdown(report, result), encoding="utf-8"
        )

        print("=== M0 构建完成 ===")
        print(f"口径登记：{result['registrySeeded']} 项")
        print(
            f"场次：{result['sessionHour']['sessions']} 个，场次-小时行：{result['sessionHour']['sessionHours']}"
        )
        print(
            f"素材-场次桥：{result['bridge']['bridgeRows']} 行，覆盖素材：{result['bridge']['materials']}，"
            f"未匹配增量：{result['bridge']['unmatchedIncrements']}"
        )
        print(
            f"四要素绑定率：{report['binding']['rate']:.2%}"
            f"（{report['binding']['allFour']}/{report['binding']['denominator']}）"
        )
        print(f"口径状态：{report['readiness']['label']}")
        print(f"报告：{MD_PATH}")
        print(f"JSON：{JSON_PATH}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
