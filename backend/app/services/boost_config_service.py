"""自动追投规则配置：场景化 + 账户维度。

设计约束（用户 2026-11-15 明确要求）：
1. 场景可枚举扩展：新增场景只需要在 SCENARIOS 里加一个场景定义（含规则 schema），
   `live_auto_boost_rules` 表结构不用改；
2. 规则体按 JSON 存，落库前后都用 pydantic schema 校验，不给每个场景加列；
3. 配置、审计、判定流水都带场景维度；
4. 账户维度一套配置，未配置回落全局默认，返回 source 说明用的是哪一层：
   - account        该账户有自己的配置
   - custom         该账户没配，用的是被改过的全局配置
   - global_default 该账户没配，全局也是出厂默认值
"""
from __future__ import annotations

import json
import logging

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.live import LiveAutomationRule, LiveAutoBoostSettingAudit
from app.schemas import NewMaterialRules, SessionLowRoiStopRules, SessionStartRules

logger = logging.getLogger(__name__)

NEW_MATERIAL = "NEW_MATERIAL"
SESSION_START = "SESSION_START"
BIG_EVENT = "BIG_EVENT"
STOP_SESSION_LOW_ROI = "STOP_SESSION_LOW_ROI"

# 场景注册表：新增场景只改这里（+ 一个规则 schema）
# domain 用于区分能力域：BOOST=自动追投，STOP=自动停投，BIG_EVENT=大场
SCENARIOS: dict[str, dict] = {
    NEW_MATERIAL: {
        "key": NEW_MATERIAL,
        "label": "新素材自动追投",
        "domain": "BOOST",
        "enabled": True,
        "model": NewMaterialRules,
        "note": "素材 add 成功后按本场 ROI 判定是否追投",
    },
    SESSION_START: {
        "key": SESSION_START,
        "label": "刚开播自动追投",
        "domain": "BOOST",
        "enabled": True,
        "model": SessionStartRules,
        "note": "开播后按近 3 天素材表现筛选存量素材，本场只判定一次",
    },
    STOP_SESSION_LOW_ROI: {
        "key": STOP_SESSION_LOW_ROI,
        "label": "低 ROI 自动停投",
        "domain": "STOP",
        "enabled": True,
        "model": SessionLowRoiStopRules,
        "note": "超过起判时长判第一次，之后每 30 分钟判一次；命中后无成交任务结束、有成交任务暂停",
    },
    BIG_EVENT: {
        "key": BIG_EVENT,
        "label": "大场活动",
        "domain": "BIG_EVENT",
        "enabled": False,
        "model": None,
        "note": "当前只保留大场窗口管理，规则等产品给；窗口接口仍走 /batch/big-event-windows",
    },
}


class ScenarioError(ValueError):
    """场景不存在 / 未启用 / 规则校验失败。"""


def list_scenarios(domain: str | None = None) -> list[dict]:
    return [
        {
            "key": item["key"],
            "label": item["label"],
            "domain": item["domain"],
            "enabled": item["enabled"],
            "note": item["note"],
        }
        for item in SCENARIOS.values()
        if domain is None or item["domain"] == domain
    ]


def scenario_def(scenario: str) -> dict:
    item = SCENARIOS.get(str(scenario or "").strip())
    if item is None:
        raise ScenarioError(f"未知场景 {scenario}，可选：{'/'.join(SCENARIOS)}")
    return item


def _model(scenario: str):
    item = scenario_def(scenario)
    model = item["model"]
    if model is None:
        raise ScenarioError(f"场景 {scenario} 暂未开放规则配置（{item['note']}）")
    return model


def _validate_audiences(scenario: str, settings: dict) -> None:
    """保存前做人群定向的平台强校验，避免跑批时才在千川侧 40000。

    延时导入避免与 boost_service 形成模块级循环依赖。
    """
    from app.services.boost_service import clean_audience, validate_audience_fields

    for key, block in settings.items():
        if not isinstance(block, dict) or "audience" not in block:
            continue
        error = validate_audience_fields(clean_audience(block.get("audience")))
        if error:
            raise ScenarioError(f"{scenario} 规则校验失败：{key} {error}")


def defaults(scenario: str) -> dict:
    return _model(scenario)().model_dump()


# 新素材自动追投已改为 P0 / P1-条件一 / P1-条件二 三块独立配置；
# 老库里存的是扁平字段（roiRatio / budget / minSessionHours ...），读出来时升级成三块，
# 保证升级前改过的账户参数不丢：旧值同时落到三块（等价于升级前「一套参数共用」）。
_NEW_MATERIAL_TIER_KEYS = ("p0", "p1High", "p1Low")
_NEW_MATERIAL_TIER_FIELDS = (
    "boostMode",
    "budget",
    "durationHours",
    "stopCostRatio",
    "maxMaterialsPerRound",
    "costRoiTarget",
    "costBid",
    "audience",
)


def upgrade_new_material_rules(raw: dict) -> dict:
    """把旧版扁平 NEW_MATERIAL 规则升级成三块结构；已是新结构则原样返回。"""
    if not isinstance(raw, dict):
        return raw
    if any(key in raw for key in _NEW_MATERIAL_TIER_KEYS):
        return raw
    tier = {key: raw[key] for key in _NEW_MATERIAL_TIER_FIELDS if key in raw}
    p0 = {**tier}
    if "minSessionHours" in raw:
        p0["minSessionHours"] = raw["minSessionHours"]
    p1_high, p1_low = {**tier}, {**tier}
    if "roiRatio" in raw:
        p1_high["roiRatio"] = raw["roiRatio"]
        p1_low["roiRatio"] = raw["roiRatio"]
    return {"enabled": raw.get("enabled", True), "p0": p0, "p1High": p1_high, "p1Low": p1_low}


def _parse(row: LiveAutomationRule | None, scenario: str) -> dict:
    """把 JSON 规则补齐默认值并重新校验，剔除历史遗留/未知字段。"""
    model = _model(scenario)
    base = model().model_dump()
    if row is None:
        return base
    try:
        raw = json.loads(row.rules or "{}")
    except ValueError:
        logger.warning("规则 JSON 解析失败，回落默认值：scenario=%s advertiser=%s", scenario, row.advertiser_id)
        return base
    if not isinstance(raw, dict):
        return base
    if scenario == NEW_MATERIAL:
        raw = upgrade_new_material_rules(raw)
    merged = {**base, **raw}
    try:
        return model.model_validate(merged).model_dump()
    except ValidationError as exc:
        logger.warning("规则校验失败，回落默认值：scenario=%s advertiser=%s %s", scenario, row.advertiser_id, exc)
        return base


def _row(db: Session, advertiser_id: str, scenario: str) -> LiveAutomationRule | None:
    return db.scalars(
        select(LiveAutomationRule).where(
            LiveAutomationRule.advertiser_id == str(advertiser_id or ""),
            LiveAutomationRule.scenario == scenario,
        )
    ).first()


def effective(db: Session, advertiser_id: str = "", scenario: str = NEW_MATERIAL) -> dict:
    """取某账户在某场景下的生效配置（账户优先，回落全局，再回落出厂默认）。"""
    scenario_def(scenario)
    adv = str(advertiser_id or "")
    base = defaults(scenario)
    account_row = _row(db, adv, scenario) if adv else None
    if account_row is not None:
        data, source, used = _parse(account_row, scenario), "account", account_row
    else:
        global_row = _row(db, "", scenario)
        if global_row is not None:
            data = _parse(global_row, scenario)
            source = "custom" if data != base else "global_default"
            used = global_row
        else:
            data, source, used = base, "global_default", None
    return {
        "advertiserId": adv,
        "scenario": scenario,
        "source": source,
        "settings": data,
        "defaults": base,
        "updatedBy": (used.updated_by if used is not None else ""),
        "updatedAt": (used.updated_at.isoformat(timespec="seconds") if used is not None else None),
    }


def _rules_from_payload(payload: dict, scenario: str) -> dict:
    """规则字段兼容两种写法：顶层平铺 或 settings 对象。"""
    model = _model(scenario)
    allowed = set(model.model_fields.keys())
    nested = payload.get("settings")
    source = nested if isinstance(nested, dict) else payload
    if scenario == NEW_MATERIAL:
        source = upgrade_new_material_rules(source)
    return {k: v for k, v in source.items() if k in allowed}


def update(db: Session, advertiser_id: str, scenario: str, payload: dict, operator: str) -> dict:
    """写入某账户（或全局）某场景的规则，返回 settings/changed/source。

    NEW_MATERIAL 支持分块保存：只传 p0 / p1High / p1Low 中的一块时，其余块保持不变。
    """
    model = _model(scenario)
    adv = str(advertiser_id or "")
    incoming = _rules_from_payload(payload, scenario)
    current = effective(db, adv, scenario)["settings"]
    if incoming:
        merged = {**current}
        for key, value in incoming.items():
            # 三块配置内部做深合并，避免前端只提交块内部分字段时把其它字段冲回默认值
            if key in _NEW_MATERIAL_TIER_KEYS and isinstance(value, dict) and isinstance(current.get(key), dict):
                merged[key] = {**current[key], **value}
            else:
                merged[key] = value
        # P1 两条条件共用同一个 ROI 系数（首尾相接、不留空档）；保存任意一块都联动另一块
        if scenario == NEW_MATERIAL and any(key in incoming for key in ("p1High", "p1Low")):
            ratio = None
            for key in ("p1High", "p1Low"):
                block = incoming.get(key)
                if isinstance(block, dict) and block.get("roiRatio") is not None:
                    ratio = block["roiRatio"]
                    break
            if ratio is not None:
                for key in ("p1High", "p1Low"):
                    if isinstance(merged.get(key), dict):
                        merged[key]["roiRatio"] = ratio
        try:
            settings = model.model_validate(merged).model_dump()
        except ValidationError as exc:
            details = "；".join(
                f"{'.'.join(str(part) for part in err['loc'])} {err['msg']}"
                for err in exc.errors()
            )
            raise ScenarioError(f"{scenario} 规则校验失败：{details}") from exc
        _validate_audiences(scenario, settings)
    else:
        settings = current

    changed = {
        key: {"before": current.get(key), "after": settings.get(key)}
        for key in settings
        if current.get(key) != settings.get(key)
    }
    if changed:
        row = _row(db, adv, scenario)
        before_json = json.dumps(current, ensure_ascii=False, sort_keys=True)
        after_json = json.dumps(settings, ensure_ascii=False, sort_keys=True)
        if row is None:
            row = LiveAutomationRule(
                advertiser_id=adv, scenario=scenario, rules=after_json
            )
            db.add(row)
        else:
            row.rules = after_json
        row.updated_by = operator or ""
        row.updated_at = utcnow()
        db.add(
            LiveAutoBoostSettingAudit(
                advertiser_id=adv,
                scenario=scenario,
                operator=operator or "",
                before=before_json,
                after=after_json,
            )
        )
        db.commit()
        logger.info(
            "自动追投规则更新：scenario=%s advertiser=%s operator=%s 字段=%s",
            scenario, adv or "(全局)", operator, ",".join(changed),
        )

    result = effective(db, adv, scenario)
    result["changed"] = changed
    return result


def list_audits(
    db: Session,
    limit: int = 50,
    scenario: str | None = None,
    advertiser_id: str | None = None,
) -> list[dict]:
    stmt = select(LiveAutoBoostSettingAudit)
    if scenario:
        stmt = stmt.where(LiveAutoBoostSettingAudit.scenario == scenario)
    if advertiser_id is not None:
        stmt = stmt.where(LiveAutoBoostSettingAudit.advertiser_id == str(advertiser_id))
    rows = db.scalars(stmt.order_by(LiveAutoBoostSettingAudit.id.desc()).limit(limit)).all()
    items = []
    for row in rows:
        def _loads(text: str) -> dict:
            try:
                value = json.loads(text or "{}")
                return value if isinstance(value, dict) else {}
            except ValueError:
                return {}

        before, after = _loads(row.before), _loads(row.after)
        items.append(
            {
                "id": row.id,
                "advertiserId": row.advertiser_id,
                "scenario": row.scenario,
                "operator": row.operator,
                "changed": {
                    key: {"before": before.get(key), "after": after.get(key)}
                    for key in after
                    if before.get(key) != after.get(key)
                },
                "createdAt": row.created_at.isoformat(timespec="seconds"),
            }
        )
    return items


__all__ = [
    "BIG_EVENT",
    "NEW_MATERIAL",
    "SCENARIOS",
    "SESSION_START",
    "ScenarioError",
    "defaults",
    "effective",
    "list_audits",
    "list_scenarios",
    "scenario_def",
    "update",
]
