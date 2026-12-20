"""直播大屏诊断：逐账户打印在播判定、场次时间与卡片结果（只读，不写库）。

运行机用法（在 backend 目录或仓库根目录均可）：

    python backend/scripts/probe_live_board.py
    python backend/scripts/probe_live_board.py --advertiser-id 1772821825448963
    python backend/scripts/probe_live_board.py --skip-card     # 只看在播判定，不建卡

输出每行含：advertiser_id / room_id / 平台 room_status / start / end /
是否计入在播 / 原因 / 30 秒缓存年龄 / 本地 DB 当天的 LIVING 场次。
对照页面即可判断是「平台返回陈旧 LIVING」「DB 未收尾」还是「前端/参数问题」。
"""
from __future__ import annotations

import argparse
import sys
from datetime import timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

from app.core.clock import utcnow  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.advertising import Advertiser  # noqa: E402
from app.models.live_analysis import DimLiveRoomSession  # noqa: E402
from app.services import live_board_service, today_live_service  # noqa: E402


def _print_local_sessions(db, advertiser_id: str, day) -> None:
    rows = db.scalars(
        select(DimLiveRoomSession)
        .where(
            DimLiveRoomSession.advertiser_id == advertiser_id,
            DimLiveRoomSession.stat_date == day,
        )
        .order_by(DimLiveRoomSession.room_start_at.desc())
    ).all()
    if not rows:
        print("  本地 DB：当天无场次")
        return
    for row in rows:
        print(
            "  本地 DB：room_id={} status={} start={} end={} fetched_at={} raw={}".format(
                row.room_id,
                row.room_status or "-",
                row.room_start_at or "-",
                row.room_end_at or "-",
                row.fetched_at or "-",
                row.end_time_raw or "-",
            )
        )


def _print_account(db, advertiser_id: str, *, skip_card: bool) -> None:
    day = today_live_service.bj_today()
    print(f"\n=== advertiser_id={advertiser_id} 北京日={day} ===")
    payload = today_live_service.live_board_accounts(db, [advertiser_id], refresh=True)
    print(
        "  在播列表：cacheHit={} cacheAge={}s stale={} accounts={} errors={}".format(
            payload.get("cacheHit"),
            payload.get("cacheAgeSeconds"),
            payload.get("stale"),
            len(payload.get("accounts") or []),
            len(payload.get("errors") or []),
        )
    )
    for item in payload.get("accounts") or []:
        print(
            "  计入在播：room_id={} platform_status={} start={} end={} degraded={} "
            "cachedAt={}".format(
                item.get("roomId"),
                item.get("platformRoomStatus") or item.get("status"),
                item.get("startAt"),
                item.get("endAt"),
                item.get("degraded"),
                item.get("cachedAt"),
            )
        )
    if not payload.get("accounts"):
        print("  计入在播：无（已下播 / 平台未返回 LIVING）")
    for err in payload.get("errors") or []:
        print(
            "  平台错误：{}: {} request_id={}".format(
                err.get("stage"), err.get("message"), err.get("requestId") or "-"
            )
        )
    _print_local_sessions(db, advertiser_id, day)

    gate = live_board_service._room_live_gate(db, advertiser_id)
    print(
        "  卡片判定：live={} degraded={} reason={} entry.room_id={}".format(
            gate.get("live"),
            gate.get("degraded"),
            gate.get("reason") or "-",
            (gate.get("entry") or {}).get("roomId") or "-",
        )
    )
    if skip_card:
        return
    card = live_board_service.build_room_card(db, advertiser_id, refresh=True)
    room = card.get("room")
    print(
        "  卡片结果：room={} notLive={} stale={} cacheHit={} cacheAge={}s reason={}".format(
            "有" if room else "null",
            card.get("notLive"),
            card.get("stale"),
            card.get("cacheHit"),
            card.get("cacheAgeSeconds"),
            card.get("reason") or "-",
        )
    )
    for err in card.get("errors") or []:
        print("  卡片错误：{}: {}".format(err.get("stage"), err.get("message")))
    screen = card.get("screenStatus") or {}
    print(
        "  画面：available={} rowCount={} error={} cooldownUntil={}".format(
            screen.get("available"),
            screen.get("rowCount"),
            (screen.get("error") or "-")[:160],
            screen.get("cooldownUntil") or "-",
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="直播大屏逐账户诊断（只读）")
    parser.add_argument(
        "--advertiser-id",
        action="append",
        default=[],
        help="账户 ID，可重复；不传则取本地 active 账户",
    )
    parser.add_argument("--skip-card", action="store_true", help="不构建卡片，只看在播判定")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        ids = [item for item in args.advertiser_id if item]
        if not ids:
            ids = list(
                db.scalars(
                    select(Advertiser.advertiser_id)
                    .where(Advertiser.status == "active")
                    .order_by(Advertiser.id)
                ).all()
            )
        print(
            "直播大屏诊断 开始={} 账户数={}（30 秒缓存，refresh=true 10 秒节流）".format(
                utcnow() + timedelta(hours=8), len(ids)
            )
        )
        for advertiser_id in ids:
            _print_account(db, str(advertiser_id), skip_card=args.skip_card)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
