"""直播计划状态探测与本场起止时间解析。

口径（2026-11-14 实测）：
- 千川开放接口没有「直播间开播时间」字段，ad_info 只有 create_time / start_time /
  end_time / modify_time / status。直播计划开播时 status 转 DELIVERY_OK、下播时转
  LIVE_ROOM_OFF，因此**状态变更时间就是开播/下播时间**。
- 探测频率单独提到 60 秒一轮（与素材 5 分钟快照解耦）。实测 5 个账户 × 每 60 秒：
  首击约 1/3 概率 40100，按 3s → 6s → 12s 重试后 3 轮全部成功（最坏 [40100, 40100, 0]）。
  故观测精度写死为 ±60 秒，并随接口一起返回，不把 ±5 分钟糊上去。
- modify_time 只做交叉校准：账户 1772821825448963 转 LIVE_ROOM_OFF 时 modify_time 正好
  等于变更时刻；但账户 1721805372122123 的 modify_time 19:43:19 与后台开播时间
  19:44:18 差 59 秒，说明它是「计划最后修改时间」而非状态变更时间，不能当事实口径。

调用量：5 账户 × 1 次/分钟 = 5 请求/分钟（重试最坏 +10 次/分钟）。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.clock import utcnow
from app.datasource import limiter
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.db.session import run_write
from app.models.advertising import Advertiser
from app.models.live import LivePlanStatusEvent

logger = logging.getLogger(__name__)

# 状态探测间隔：用户明确要求开播/下播精确到分钟
STATUS_PROBE_INTERVAL_SECONDS = 60
# 40100 重试节奏（实测 3s 必恢复，最坏 9s），单次探测最多重试 2 次
PROBE_RETRY_DELAYS = (3, 6)
# 超过 3×探测间隔没有观测到该账户，就视为「观测缺口」：
# 此时本地事件流里可能漏掉了完整的一轮下播→开播，不能再拿缺口前的旧事件推断本场开始。
OBSERVATION_GAP_THRESHOLD_SECONDS = STATUS_PROBE_INTERVAL_SECONDS * 3
LIVE_STATUS = "DELIVERY_OK"
# 语义明确「直播间断流/下播」的状态；其它非投放态同样视为下播，但标注不同
LIVE_ROOM_OFF = "LIVE_ROOM_OFF"

STATUS_LABELS = {
    "DELIVERY_OK": "投放中",
    "LIVE_ROOM_OFF": "直播间未开播/已下播",
    "DELIVERY_PAUSED": "已暂停",
    "ADVERTISER_OFFLINE_BUDGET": "账户预算不足",
    "ADVERTISER_OFFLINE_BALANCE": "账户余额不足",
    "ADVERTISER_AUDIT_DENY": "审核不通过",
    "ADVERTISER_DELETED": "计划已删除",
    "ADVERTISER_FROZEN": "计划已冻结",
    "TIME_NO_REACH": "未到投放时间",
    "TIME_DONE": "已过投放时间",
    "NO_SCHEDULE": "不在投放时段",
}
STATUS_LABEL_FALLBACK = "其他非投放态"


def status_label(status: str) -> str:
    if not status:
        return "未知"
    return STATUS_LABELS.get(status, status)


def _beijing_to_utc(text: str) -> datetime | None:
    """接口 modify_time 是北京时间字符串，转成库内统一的无时区 UTC。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt) - timedelta(hours=8)
        except ValueError:
            continue
    return None


def beijing_day_start_utc() -> datetime:
    """北京今日 00:00 对应的库内 UTC 时间（无时区）。

    本场窗口跨天必须按北京日期切：库里事件时间是 UTC，直接比 UTC 日期会晚 8 小时。
    """
    now_cn = datetime.now(timezone(timedelta(hours=8)))
    day_start_cn = now_cn.replace(hour=0, minute=0, second=0, microsecond=0)
    return (day_start_cn - timedelta(hours=8)).replace(tzinfo=None)


def _platform_modify_utc(
    db, advertiser_id: str, fallback: str = ""
) -> tuple[str, datetime | None]:
    """平台侧时间：advertisers.delivery_modify_time（每轮探测原样落库）。

    接口 ad_info 没有「状态变更时间」专用字段，modify_time 是计划最后修改时间，
    只有在观测缺口时才作为本场起点的近似值使用。
    """
    value = db.scalar(
        select(Advertiser.delivery_modify_time).where(
            Advertiser.advertiser_id == str(advertiser_id)
        )
    )
    text = str(value or fallback or "").strip()
    return text, _beijing_to_utc(text)


def _last_event(db, advertiser_id: str) -> LivePlanStatusEvent | None:
    return db.scalars(
        select(LivePlanStatusEvent)
        .where(LivePlanStatusEvent.advertiser_id == advertiser_id)
        .order_by(LivePlanStatusEvent.observed_at.desc(), LivePlanStatusEvent.id.desc())
    ).first()


def live_account_ids(db, advertiser_ids: list[str] | None = None) -> set[str]:
    """当前在播账户：每账户取最后一条状态事件，status=LIVE_STATUS 即在播。

    与 resolve_session 的 isLive 同口径（最后一条事件仍是投放中且其后无下播事件），
    但不回溯全天事件，只做一次 limit 1 查询，适合作分钟级刷新的门槛判断。
    """
    query = select(Advertiser.advertiser_id)
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    ids = set(db.scalars(query).all())
    return {aid for aid in ids if (event := _last_event(db, aid)) and event.status == LIVE_STATUS}


def record_event(
    db,
    account: Advertiser,
    observed_at: datetime,
    retry_count: int = 0,
    gap_seconds: int = 0,
) -> LivePlanStatusEvent | None:
    """状态发生变化时只追加一条事件；无变化返回 None。

    首次见到该账户写一条 is_baseline 基线，基线不是状态变更，不能当开播时间。
    若本轮探测距上次成功探测超过缺口阈值，即使状态没变也补一条「观测缺口」事件
    （observation_gap_seconds>0），把停机期间的下播→开播变化显式标记出来。
    """
    status = str(account.delivery_status or "")
    if not status:
        return None
    last = _last_event(db, account.advertiser_id)
    if last is not None and last.status == status:
        if gap_seconds > OBSERVATION_GAP_THRESHOLD_SECONDS and status == LIVE_STATUS:
            gap_event = LivePlanStatusEvent(
                advertiser_id=account.advertiser_id,
                plan_id=str(account.delivery_plan_id or ""),
                plan_name=str(account.delivery_plan_name or "")[:200],
                status=status,
                opt_status=str(account.delivery_opt_status or ""),
                prev_status=status,
                observed_at=observed_at,
                plan_modify_time=str(account.delivery_modify_time or ""),
                probe_interval_seconds=STATUS_PROBE_INTERVAL_SECONDS,
                is_baseline=False,
                retry_count=retry_count,
                observation_gap_seconds=gap_seconds,
            )
            db.add(gap_event)
            return gap_event
        # 状态没变：只更新计划名等易变字段不必要，保持只追加
        return None

    event = LivePlanStatusEvent(
        advertiser_id=account.advertiser_id,
        plan_id=str(account.delivery_plan_id or ""),
        plan_name=str(account.delivery_plan_name or "")[:200],
        status=status,
        opt_status=str(account.delivery_opt_status or ""),
        prev_status=str(last.status) if last else "",
        observed_at=observed_at,
        plan_modify_time=str(account.delivery_modify_time or ""),
        probe_interval_seconds=STATUS_PROBE_INTERVAL_SECONDS,
        is_baseline=last is None,
        retry_count=retry_count,
        observation_gap_seconds=gap_seconds,
    )
    db.add(event)
    return event


def probe_accounts(db, advertiser_ids: list[str] | None = None) -> dict:
    """一轮状态探测：每个账户调一次 uni_promotion/list，命中 40100 短重试。

    直接复用 metrics source 的 fetch_delivery_status（内部已有 2^n 秒退避），
    这里再补一层 3s/6s 重试，把「1 分钟一次」的精度做实。
    """
    import time

    if limiter.circuit_open():
        # 熔断期跳过本轮探测：保留上次状态，不继续撞线
        logging.getLogger(__name__).warning("千川限流熔断中，跳过一次直播状态探测")
        return {"probed": 0, "changed": 0, "failed": 0, "skipped": 0}

    query = select(Advertiser).where(Advertiser.status == "active")
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = list(db.scalars(query.order_by(Advertiser.id)).all())
    source = get_metrics_source(db)
    if not accounts or not hasattr(source, "fetch_delivery_status"):
        return {"probed": 0, "changed": 0, "failed": 0, "skipped": len(accounts)}

    observed_at = utcnow()
    probed_ids: list[tuple[Advertiser, dict, int]] = []
    failed_accounts: list[tuple[Advertiser, str]] = []
    failures: dict[str, str] = {}
    for account in accounts:
        result = source.fetch_delivery_status(account.advertiser_id)
        retries = 0
        for delay in PROBE_RETRY_DELAYS:
            if result.get("status") == SourceStatus.OK:
                break
            message = str(result.get("message") or "")
            if "40100" not in message and "频率" not in message:
                break
            time.sleep(delay)
            retries += 1
            result = source.fetch_delivery_status(account.advertiser_id)

        if result.get("status") == SourceStatus.OK and result.get("data"):
            probed_ids.append((account, result["data"], retries))
        else:
            # 失败保留上次成功状态，只记录原因，不写事件
            message = (result.get("message") or "投放状态不可用")[:255]
            failed_accounts.append((account, message))
            failures[account.advertiser_id] = message

    changed = 0
    baselines = 0
    # 本轮「非投放态 → DELIVERY_OK」的账户：调度器据此立即跑一轮素材池/加素材/追投，
    # 不用等 5 分钟快照（下播不触发，仍由 5 分钟轮次兜底）
    opened_ids: list[str] = []

    def _apply() -> None:
        nonlocal changed, baselines
        from app.services.sync_service import _apply_delivery_status

        changed = 0
        baselines = 0
        opened_ids.clear()
        for account, data, retries in probed_ids:
            # 先算缺口：_apply_delivery_status 会覆盖 delivery_synced_at
            previous_synced = account.delivery_synced_at
            gap_seconds = (
                max(int((observed_at - previous_synced).total_seconds()), 0)
                if previous_synced is not None
                else 0
            )
            _apply_delivery_status(account, data)
            event = record_event(db, account, observed_at, retries, gap_seconds)
            if event is not None:
                if event.is_baseline:
                    baselines += 1
                else:
                    changed += 1
                    # 开播：延迟一次任务对账，提前对齐「调控中任务」与「可恢复池」。
                    # 只排一次/场；失败或漏检由 5 分钟周期对账兜底。
                    opened = (
                        str(account.delivery_status or "") == LIVE_STATUS
                        and (
                            str(event.prev_status or "") != LIVE_STATUS
                            or int(event.observation_gap_seconds or 0) > 0
                        )
                    )
                    if opened:
                        opened_ids.append(str(account.advertiser_id))
                        from app.services import control_task_reconcile_service

                        control_task_reconcile_service.schedule_on_live_reconcile(
                            account.advertiser_id,
                            event.observed_at.isoformat(timespec="seconds"),
                        )
        for account, message in failed_accounts:
            account.delivery_error = message
            account.delivery_synced_at = utcnow()

    run_write(db, _apply, label="直播状态写 advertisers")
    probed = len(probed_ids)
    failed = len(failed_accounts)
    return {
        "probed": probed,
        "changed": changed,
        "baselines": baselines,
        "failed": failed,
        # 开播账户：调度器立即触发一轮自动化（素材池 → 加素材 → 追投）
        "opened": opened_ids,
        "skipped": len(accounts) - probed - failed,
        "failures": failures,
        "observedAt": observed_at.isoformat(timespec="seconds"),
    }


def _calibration(event: LivePlanStatusEvent, prev: LivePlanStatusEvent | None) -> dict:
    """modify_time 与观测时间的交叉校准（只展示，不改事实口径）。"""
    modify_utc = _beijing_to_utc(event.plan_modify_time)
    if modify_utc is None:
        return {
            "planModifyTime": event.plan_modify_time or None,
            "deltaSeconds": None,
            "note": "接口未返回可解析的 modify_time，无法交叉校准",
        }
    delta = int((event.observed_at - modify_utc).total_seconds())
    inside_window = True
    if prev is not None:
        inside_window = prev.observed_at - timedelta(seconds=60) <= modify_utc <= event.observed_at
    note = (
        "modify_time 是「计划最后修改时间」而非状态变更专用时间（实测与后台开播时间相差 59 秒），"
        "仅作交叉校准参考，本场起止仍以状态首次变更的观测时间为准。"
    )
    return {
        "planModifyTime": event.plan_modify_time,
        "deltaSeconds": delta,
        "insideProbeWindow": inside_window,
        "note": note,
    }


def _last_delivery_ok_event(db, advertiser_id: str) -> LivePlanStatusEvent | None:
    """最近一条「非基线 DELIVERY_OK」观测：本地兜底开播时间。"""
    return db.scalars(
        select(LivePlanStatusEvent)
        .where(
            LivePlanStatusEvent.advertiser_id == advertiser_id,
            LivePlanStatusEvent.status == LIVE_STATUS,
            LivePlanStatusEvent.is_baseline.is_(False),
        )
        .order_by(LivePlanStatusEvent.observed_at.desc(), LivePlanStatusEvent.id.desc())
    ).first()


def _apply_platform_detail(db, advertiser_id: str, payload: dict) -> dict:
    """今日在播场次：起点优先取 today_live/room/detail 的平台实际开播时间。

    用户实测：detail 的 start_time 与本地最后一条 DELIVERY_OK 相差 0.1~0.2 分钟。
    因此只要今日平台场次是 LIVING，就把 startAt 换成平台实际开播（startBasis=
    platform_detail，精确到秒），本地观测值保留在 sessionStartOriginalAt /
    platformDetailDiffSeconds 里；没有平台场次时完全保持原来的状态事件口径。
    """
    from app.services import today_live_service

    payload.update(
        {
            "platformDetailStartAt": None,
            "platformDetailRoomId": "",
            "platformDetailStatus": "",
            "platformDetailDiffSeconds": None,
            "platformDetailLocalStartAt": None,
            "platformDetailNote": "",
        }
    )
    row = today_live_service.platform_session_row(db, advertiser_id)
    if row is None:
        return payload
    start_local = row.room_start_at + timedelta(hours=8)
    start_text = start_local.strftime("%Y-%m-%d %H:%M:%S")
    payload["platformDetailStartAt"] = start_text
    payload["platformDetailRoomId"] = row.room_id
    payload["platformDetailStatus"] = row.room_status
    local_event = _last_delivery_ok_event(db, advertiser_id)
    diff_seconds = None
    if local_event is not None:
        diff_seconds = int((row.room_start_at - local_event.observed_at).total_seconds())
    payload["platformDetailDiffSeconds"] = diff_seconds
    if not (payload.get("isLive") and row.room_status == "LIVING"):
        payload["platformDetailNote"] = "今日场次非在播状态，本场起点仍按状态事件口径"
        return payload

    original_start = payload.get("startAt")
    day_start = beijing_day_start_utc()
    cross_day = bool(row.room_start_at < day_start)
    payload["startAt"] = row.room_start_at.isoformat(timespec="seconds")
    payload["startBasis"] = "platform_detail"
    # 平台实际开播就是展示用的真实开播时间；本地观测值单独保留，便于核对差值
    payload["sessionStartOriginalAt"] = payload["startAt"]
    payload["platformDetailLocalStartAt"] = original_start
    payload["sessionWindowStartAt"] = payload["startAt"]
    payload["crossDay"] = cross_day
    payload["liveDurationSeconds"] = max(
        int((utcnow() - row.room_start_at).total_seconds()), 0
    )
    payload["startPrecisionSeconds"] = 1
    payload["startPrecisionNote"] = "平台 today_live/room/detail 返回的实际开播时间，精确到秒"
    payload["platformStartAt"] = start_text
    payload["note"] = (
        "本场起点取今日直播场次接口（today_live/room/detail）的平台实际开播时间；"
        "本地 DELIVERY_OK 状态观测仅作兜底"
        + (f"（与平台相差 {diff_seconds} 秒）" if diff_seconds is not None else "")
    )
    if diff_seconds is not None:
        logger.info(
            "直播盯盘本场起点改用平台实际开播 advertiser_id=%s room_id=%s 平台=%s "
            "本地最后一条 DELIVERY_OK=%s 差=%s 秒",
            advertiser_id,
            row.room_id,
            start_text,
            (local_event.observed_at + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
            diff_seconds,
        )
    return payload


def resolve_session(db, advertiser_id: str) -> dict:
    """本场起止：最近一次转入 DELIVERY_OK → 之后首次转出。

    返回 basis=status_change 表示事实口径；basis=none 表示历史不足，
    调用方需要回落到小时桶推定并明确标注「推定」。
    """
    events = list(
        db.scalars(
            select(LivePlanStatusEvent)
            .where(LivePlanStatusEvent.advertiser_id == advertiser_id)
            .order_by(LivePlanStatusEvent.observed_at.asc(), LivePlanStatusEvent.id.asc())
        ).all()
    )
    base = {
        "advertiserId": advertiser_id,
        "startAt": None,
        "startBasis": "none",
        "crossDay": False,
        "sessionStartOriginalAt": None,
        "sessionWindowStartAt": beijing_day_start_utc().isoformat(timespec="seconds"),
        "startPrecisionSeconds": STATUS_PROBE_INTERVAL_SECONDS,
        "startPrecisionNote": "状态探测间隔 60 秒，观测精度 ±1 分钟",
        "endAt": None,
        "endBasis": "none",
        "endStatus": "",
        "endStatusLabel": "",
        "endPrecisionNote": "状态探测间隔 60 秒，观测精度 ±1 分钟",
        "startPlanId": "",
        "isLive": False,
        "liveDurationSeconds": None,
        "startCalibration": None,
        "endCalibration": None,
        "gapDetected": False,
        "gapSeconds": None,
        "gapStartAt": None,
        "platformStartAt": None,
        "eventCount": len(events),
        "lastEventAt": events[-1].observed_at.isoformat(timespec="seconds") if events else None,
        "lastStatus": events[-1].status if events else "",
        "note": "",
    }
    if not events:
        return _apply_platform_detail(
            db,
            advertiser_id,
            {
                **base,
                "note": "尚无状态变更记录（服务刚上线只写了基线），本场起止需回落到小时桶推定",
            },
        )

    day_start_utc = beijing_day_start_utc()
    start_index = -1
    for index, event in enumerate(events):
        if (
            event.status == LIVE_STATUS
            and not event.is_baseline
            and event.prev_status != LIVE_STATUS
        ):
            start_index = index
    if start_index < 0:
        current_status = str(events[-1].status or "")
        if current_status == LIVE_STATUS:
            # 没有开播观测，但账户正在投放：优先用平台 modify_time，否则今日 00:00 兜底
            platform_text, platform_utc = _platform_modify_utc(db, advertiser_id)
            if platform_utc is not None and platform_utc >= day_start_utc:
                return _apply_platform_detail(
                    db,
                    advertiser_id,
                    {
                        **base,
                        "startAt": platform_utc.isoformat(timespec="seconds"),
                        "startBasis": "platform_modify_time",
                        "platformStartAt": platform_text,
                        "gapDetected": True,
                        "isLive": True,
                        "liveDurationSeconds": max(
                            int((utcnow() - platform_utc).total_seconds()), 0
                        ),
                        "note": (
                            "状态历史里没有开播观测，改用平台计划最后修改时间近似开播时刻"
                        ),
                    },
                )
            return _apply_platform_detail(
                db,
                advertiser_id,
                {
                    **base,
                    "startAt": day_start_utc.isoformat(timespec="seconds"),
                    "startBasis": "gap_fallback_day_start",
                    "gapDetected": True,
                    "isLive": True,
                    "liveDurationSeconds": max(
                        int((utcnow() - day_start_utc).total_seconds()), 0
                    ),
                    "note": "状态历史里没有开播观测，且平台时间不可用，本场按今日 00:00 兜底",
                },
            )
        return _apply_platform_detail(
            db,
            advertiser_id,
            {
                **base,
                "note": (
                    "状态历史里没有「非投放态 → 投放中」的变更（当前可能一直在播，"
                    "或服务是在开播后才上线），本场起止需回落到小时桶推定"
                ),
            },
        )

    start_event = events[start_index]
    end_event = None
    for event in events[start_index + 1 :]:
        if event.prev_status == LIVE_STATUS and event.status != LIVE_STATUS:
            end_event = event
            break

    current_status = str(events[-1].status or "")
    is_live = current_status == LIVE_STATUS and end_event is None

    # 找出本场内的观测缺口：缺口期间可能发生完整的下播→开播，旧事件不能代表本场起点
    gap_event = None
    gap_prev_event = None
    gap_seconds = None
    for index in range(start_index + 1, len(events)):
        event = events[index]
        if int(event.observation_gap_seconds or 0) > OBSERVATION_GAP_THRESHOLD_SECONDS:
            gap_event = event
            gap_prev_event = events[index - 1] if index > 0 else None

    gap_detected = bool(is_live and gap_event is not None)
    effective_start = start_event.observed_at
    start_basis = "status_change"
    platform_start_text = None
    if gap_detected:
        gap_seconds = int(gap_event.observation_gap_seconds or 0)
        platform_text, platform_utc = _platform_modify_utc(
            db, advertiser_id, fallback=gap_event.plan_modify_time
        )
        # 平台时间必须落在缺口内才有资格当起点；否则退回今日 00:00
        if (
            platform_utc is not None
            and start_event.observed_at < platform_utc
            <= gap_event.observed_at + timedelta(seconds=STATUS_PROBE_INTERVAL_SECONDS)
        ):
            effective_start = platform_utc
            start_basis = "platform_modify_time"
            platform_start_text = platform_text
        else:
            effective_start = day_start_utc
            start_basis = "gap_fallback_day_start"

    duration = None
    if end_event is not None:
        duration = int((end_event.observed_at - start_event.observed_at).total_seconds())
    elif is_live:
        duration = int((utcnow() - effective_start).total_seconds())

    # 本场 = 开播时间 → 现在（未下播）或下播时间，跨天整段累计。
    # 不再按北京自然日切割：昨日开播、今天仍在播的场次，昨日消耗与成交同样属于本场。
    # 日预算使用率 /「日消耗即将达上限」预警另按自然日口径计算，不在本窗口内处理。
    cross_day = bool(is_live and effective_start < day_start_utc)
    window_start = effective_start
    original_start_cn = (
        (effective_start + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
        if cross_day
        else None
    )
    gap_hours = round((gap_seconds or 0) / 3600, 1)

    if gap_detected and start_basis == "platform_modify_time":
        note = (
            f"本地观测缺口 {gap_hours} 小时，期间可能已重新开播；"
            f"本场起点改用平台计划最后修改时间 {platform_start_text} 近似"
        )
    elif gap_detected:
        note = (
            f"本地观测缺口 {gap_hours} 小时，且平台时间不可用；"
            "本场起点按今日 00:00 兜底"
        )
    elif cross_day:
        note = (
            f"本场跨天：{original_start_cn} 开播后一直未下播，"
            "本场按开播时间 → 现在整段累计（含昨日）"
        )
    else:
        note = "本场起点取「非投放态 → DELIVERY_OK」的首次观测时间（精度 ±1 分钟）"

    prev_of_start = events[start_index - 1] if start_index > 0 else None
    result = {
        **base,
        "startAt": window_start.isoformat(timespec="seconds"),
        "startBasis": start_basis,
        "startPlanId": start_event.plan_id,
        "startCalibration": _calibration(start_event, prev_of_start)
        if start_basis == "status_change"
        else None,
        "isLive": is_live,
        "crossDay": cross_day,
        "sessionStartOriginalAt": effective_start.isoformat(timespec="seconds")
        if cross_day or gap_detected
        else None,
        "sessionWindowStartAt": window_start.isoformat(timespec="seconds"),
        "gapDetected": gap_detected,
        "gapSeconds": gap_seconds,
        "gapStartAt": gap_prev_event.observed_at.isoformat(timespec="seconds")
        if gap_prev_event is not None
        else None,
        "platformStartAt": platform_start_text,
        "liveDurationSeconds": max(duration, 0) if duration is not None else None,
        "note": note,
    }
    if end_event is not None:
        prev_of_end = events[events.index(end_event) - 1] if events.index(end_event) > 0 else None
        result.update(
            {
                "endAt": end_event.observed_at.isoformat(timespec="seconds"),
                "endBasis": "status_change",
                "endStatus": end_event.status,
                "endStatusLabel": status_label(end_event.status),
                "endCalibration": _calibration(end_event, prev_of_end),
                "note": (
                    f"本场起点取首次转 DELIVERY_OK 的观测时间、下播时间取首次转 "
                    f"{status_label(end_event.status)} 的观测时间（精度 ±1 分钟）"
                ),
            }
        )
    return _apply_platform_detail(db, advertiser_id, result)


__all__ = [
    "STATUS_PROBE_INTERVAL_SECONDS",
    "LIVE_STATUS",
    "LIVE_ROOM_OFF",
    "status_label",
    "record_event",
    "probe_accounts",
    "resolve_session",
    "beijing_day_start_utc",
]
