"""直播场次实时性只读探针（不改库、不建表、不触发同步、不改配置）。

目的：判定「今天」能否从开放接口直接拿到「正在直播的场次 + 开播时间 + 本场消耗/GMV/ROI」。
若能，直播盯盘就不用再估算。本脚本只做调用与打印，不写任何业务表、不调 sync_* 函数。

对每个账户依次：
1. 取授权抖音号（QianchuanSource.fetch_aweme_authorized，只读）；
2. 调 A report/live_room/analysis/get（今天，北京日切，filtering.aweme_ids），
   打印 code/message、场次数、每场 room_id/room_status/room_create_time/
   room_finish_time/std_ad_cost_amount_td 原值；
3. 对 A 返回的每个 room_id 调 B uni_promotion/dimension_data/room/get，
   打印 code/message 与 stat_cost_for_roi2/total_pay_order_gmv_for_roi2/
   total_prepay_and_pay_order_roi2 原值，报错原样打印；
4. 打印本地 dim_live_room_session 今天该账户的场次、live_plan_status_events 最后一条
   DELIVERY_OK 变更时间，便于对比平台值 vs 本地估算；
5. 最后输出汇总表：账户 / A 场次数 / 是否有 LIVING / B 是否有值 / 平台开播时间 /
   本地估算开播时间 / 差值分钟。

用法（在仓库根目录）：
    探测直播场次.bat
    探测直播场次.bat --advertiser-id 1772821825448963

缺 token 时会提示去 backend/.env 配置 QC_ACCESS_TOKEN（或完成千川授权写入 credentials）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.datasource.auth import resolve_access_token  # noqa: E402
from app.datasource.qianchuan import QianchuanSource  # noqa: E402
from app.models.advertising import Advertiser  # noqa: E402
from app.models.live import LivePlanStatusEvent  # noqa: E402
from app.models.live_analysis import DimLiveRoomSession  # noqa: E402
from app.services import live_analysis_service as svc  # noqa: E402
from app.services import material_board_service  # noqa: E402

RAW_LIMIT = 2000  # 原始 JSON 只打印前 2000 字符，方便直接复制
DELIVERY_OK = "DELIVERY_OK"


def _dump(payload, limit: int = RAW_LIMIT) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... （已截断，原始共 {len(text)} 字符）"


def _parse_bj(text) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _raw(value):
    """打印接口原值：不做单位换算，缺字段显式标注。"""
    return "（无该字段）" if value is None else value


def _sqlite_path() -> Path | None:
    url = settings.database_url
    if not url.startswith("sqlite:///"):
        return None
    raw = url[len("sqlite:///") :]
    if raw.startswith(":memory:"):
        return None
    path = Path(raw)
    return path if path.is_absolute() else (BACKEND_DIR / raw).resolve()


def _open_db():
    """只读打开本地库：SQLite 文件不存在时直接跳过，避免创建空库文件。"""
    path = _sqlite_path()
    if path is not None and not path.exists():
        return None
    from app.db.session import SessionLocal

    return SessionLocal()


def _local_sessions(db, advertiser_id: str, day: date) -> list[DimLiveRoomSession]:
    if db is None:
        return []
    return list(
        db.scalars(
            select(DimLiveRoomSession)
            .where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.stat_date == day,
            )
            .order_by(DimLiveRoomSession.room_start_at)
        ).all()
    )


def _last_delivery_ok(db, advertiser_id: str) -> LivePlanStatusEvent | None:
    if db is None:
        return None
    return db.scalars(
        select(LivePlanStatusEvent)
        .where(
            LivePlanStatusEvent.advertiser_id == advertiser_id,
            LivePlanStatusEvent.status == DELIVERY_OK,
            LivePlanStatusEvent.is_baseline.is_(False),
        )
        .order_by(LivePlanStatusEvent.observed_at.desc(), LivePlanStatusEvent.id.desc())
    ).first()


def _probe_account(db, account: dict, day: date, token: str) -> dict:
    """单个账户的探测结果（只读）。"""
    advertiser_id = account["advertiserId"]
    name = account["name"]
    result = {
        "advertiserId": advertiser_id,
        "name": name,
        "aCount": 0,
        "hasLiving": False,
        "bState": "未调用",
        "platformStart": "",
        "localStart": "",
        "diffMinutes": None,
    }
    print(f"\n==================== 账户 {advertiser_id} {name} ====================")
    if not token:
        print(
            "[缺 token] 未获取到千川 access_token：请在 backend\\.env 配置 "
            "QC_ACCESS_TOKEN（或完成千川 OAuth 授权写入 credentials 表）后重试。"
        )
        result["bState"] = "缺 token"
        # 缺 token 也把本地口径打出来，方便先对本地估算时间
        _print_local(db, advertiser_id, day, result)
        return result

    # 1) 授权抖音号（只读）
    source = QianchuanSource(db, access_token=token)
    awemes = source.fetch_aweme_authorized(advertiser_id)
    aweme_ids = [
        str(item.get("awemeId") or "")
        for item in ((awemes.get("data") or {}).get("awemes") or [])
        if item.get("awemeId")
    ]
    print(
        f"授权抖音号：status={awemes.get('status')} message={awemes.get('message') or ''} "
        f"ids={aweme_ids}"
    )

    # 2) A：场次发现（今天，逐 aweme 分组）
    rows: list[dict] = []
    a_raw: list[dict] = []
    for offset in range(0, max(len(aweme_ids), 1), svc.AWEME_ID_LIMIT):
        chunk = aweme_ids[offset : offset + svc.AWEME_ID_LIMIT]
        params = {
            "advertiser_id": advertiser_id,
            "start_time": f"{day.isoformat()} 00:00:00",
            "end_time": f"{day.isoformat()} 23:59:59",
            "fields": json.dumps(svc.LIVE_ROOM_FIELDS),
            "filtering": json.dumps({"aweme_ids": chunk} if chunk else {}),
            "order_field": "std_ad_cost_amount_td",
            "order_type": "DESC",
            "page": 1,
            "page_size": svc.ROOM_PAGE_SIZE,
        }
        print(f"\n--- A report/live_room/analysis/get  日期={day}  aweme_ids={chunk} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            svc.LIVE_ROOM_ANALYSIS_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            a_raw.append({"params": params, "error": error or "未知错误"})
            continue
        print(f"code={body.get('code')} message={body.get('message')}")
        page_rows = svc._session_rows(body.get("data") or {})
        print(f"返回场次数={len(page_rows)}")
        for item in page_rows:
            print(
                "  room_id={} room_status={} room_create_time={} room_finish_time={} "
                "std_ad_cost_amount_td={}".format(
                    _raw(item.get("room_id")),
                    _raw(item.get("room_status")),
                    _raw(item.get("room_create_time")),
                    _raw(item.get("room_finish_time")),
                    _raw(item.get("std_ad_cost_amount_td")),
                )
            )
        rows.extend(page_rows)
        a_raw.append({"params": params, "response": body})
    result["aCount"] = len(rows)
    result["hasLiving"] = any(str(r.get("room_status") or "").upper() == "LIVING" for r in rows)
    if a_raw:
        print("\nA 原始返回（前 2000 字符）：")
        print(_dump(a_raw))

    # 3) B：逐场指标（原值）
    b_values = 0
    b_errors = 0
    first_start_local: datetime | None = None
    for item in rows:
        room_id = str(item.get("room_id") or "").strip()
        if not room_id:
            continue
        start_local = _parse_bj(item.get("room_create_time")) or svc.bj_now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end_local = _parse_bj(item.get("room_finish_time")) or svc.bj_now()
        if end_local < start_local:
            end_local = start_local
        if first_start_local is None:
            first_start_local = start_local
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": end_local.strftime("%Y-%m-%d %H:%M:%S"),
            "metrics": json.dumps(svc.ROOM_METRIC_FIELDS),
            "order_field": "stat_cost_for_roi2",
            "order_type": "DESC",
            "page": 1,
            "page_size": 10,
        }
        print(f"\n--- B dimension_data/room  room_id={room_id}  {params['start_time']} ~ {params['end_time']} ---")
        body, error = material_board_service._get(
            svc.ROOM_METRICS_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            b_errors += 1
            print(f"调用失败：{error or '未知错误'}")
            print(f"B 原始返回：{_dump({'params': params, 'error': error or '未知错误'})}")
            continue
        print(f"code={body.get('code')} message={body.get('message')}")
        metric_rows = svc._metric_rows(body.get("data") or {})
        if not metric_rows:
            print("返回行数=0（该 room_id 无乘方数据）")
        for row in metric_rows[:3]:
            print(
                "  stat_cost_for_roi2={} total_pay_order_gmv_for_roi2={} "
                "total_prepay_and_pay_order_roi2={}".format(
                    _raw(row.get("stat_cost_for_roi2")),
                    _raw(row.get("total_pay_order_gmv_for_roi2")),
                    _raw(row.get("total_prepay_and_pay_order_roi2")),
                )
            )
            if any(
                svc._num(row.get(key)) is not None
                for key in (
                    "stat_cost_for_roi2",
                    "total_pay_order_gmv_for_roi2",
                    "total_prepay_and_pay_order_roi2",
                )
            ):
                b_values += 1
        print("B 原始返回（前 2000 字符）：")
        print(_dump(body))
    if rows:
        result["bState"] = "有值" if b_values else ("报错" if b_errors else "无值")
    if first_start_local is not None:
        result["platformStart"] = first_start_local.strftime("%Y-%m-%d %H:%M:%S")

    # 4) 本地口径对比
    _print_local(db, advertiser_id, day, result)
    return result


def _print_local(db, advertiser_id: str, day: date, result: dict) -> None:
    """打印本地场次 + 最后一条 DELIVERY_OK，并回填平台/本地开播差（缺 token 时也打印）。"""
    print(f"\n--- 本地 dim_live_room_session（stat_date={day}） ---")
    local_rows = _local_sessions(db, advertiser_id, day)
    if db is None:
        print("本地库不存在（SQLite 文件缺失），跳过对比")
    elif not local_rows:
        print("无本地场次记录")
    for row in local_rows:
        print(
            "  room_id={} start={} end={} status={} start_basis={}".format(
                row.room_id,
                svc.bj_text(row.room_start_at),
                svc.bj_text(row.room_end_at),
                row.room_status,
                row.start_basis,
            )
        )
    event = _last_delivery_ok(db, advertiser_id)
    print("\n--- 本地 live_plan_status_events 最后一条 DELIVERY_OK ---")
    if event is None:
        print("无 DELIVERY_OK 记录")
    else:
        result["localStart"] = svc.to_bj(event.observed_at).strftime("%Y-%m-%d %H:%M:%S")
        print(
            "  observed_at={} plan_id={} plan_name={} prev_status={} "
            "status={} plan_modify_time={}".format(
                result["localStart"],
                event.plan_id,
                event.plan_name,
                event.prev_status,
                event.status,
                event.plan_modify_time,
            )
        )
    if result["platformStart"] and result["localStart"]:
        platform_dt = _parse_bj(result["platformStart"])
        local_dt = _parse_bj(result["localStart"])
        if platform_dt and local_dt:
            result["diffMinutes"] = round(
                (platform_dt - local_dt).total_seconds() / 60, 1
            )


def _print_summary(results: list[dict]) -> None:
    print("\n==================== 汇总 ====================")
    header = (
        f"{'账户':<20} {'A场次':>5} {'LIVING':>7} {'B':>6} "
        f"{'平台开播':<20} {'本地估算开播':<20} {'差值分钟':>8}"
    )
    print(header)
    print("-" * len(header))
    for item in results:
        print(
            "{:<20} {:>5} {:>7} {:>6} {:<20} {:<20} {:>8}".format(
                item["advertiserId"],
                item["aCount"],
                "是" if item["hasLiving"] else "否",
                item["bState"],
                item["platformStart"] or "-",
                item["localStart"] or "-",
                "-" if item["diffMinutes"] is None else item["diffMinutes"],
            )
        )
    print(
        "\n说明：A 的 std_ad_cost_amount_td 为接口原值（官方未标注单位，不做换算）；"
        "B 的三列为乘方口径原值。本地估算开播时间取最后一条 DELIVERY_OK 的 observed_at。"
    )
    print("本脚本只读：不写库、不建表、不触发同步、不改配置。")


def main() -> int:
    parser = argparse.ArgumentParser(description="直播场次开放接口只读探针")
    parser.add_argument(
        "--advertiser-id",
        default="",
        help="千川投放账户 ID；不传则遍历 advertisers 表里所有账户",
    )
    args = parser.parse_args()

    day: date = svc.bj_now().date()
    db = _open_db()
    try:
        accounts: list[dict] = []
        if args.advertiser_id:
            target = args.advertiser_id.strip()
            row = (
                db.scalars(
                    select(Advertiser).where(Advertiser.advertiser_id == target)
                ).first()
                if db is not None
                else None
            )
            accounts.append(
                {"advertiserId": target, "name": (row.name if row else "")}
            )
        elif db is None:
            print(
                "[无本地库] 未找到本地数据库文件，且未传 --advertiser-id。\n"
                "请用 探测直播场次.bat --advertiser-id <千川ID> 指定账户。"
            )
            return 1
        else:
            rows = db.scalars(select(Advertiser).order_by(Advertiser.advertiser_id)).all()
            accounts = [{"advertiserId": r.advertiser_id, "name": r.name} for r in rows]
            if not accounts:
                print(
                    "[无账户] advertisers 表为空。请用 "
                    "探测直播场次.bat --advertiser-id <千川ID> 指定账户。"
                )
                return 1

        try:
            token = resolve_access_token(db)
        except Exception:  # noqa: BLE001 - 本地库缺失时退化为只读环境变量 token
            token = settings.qc_access_token
        print(
            f"探测日期（北京）：{day}  账户数={len(accounts)}  "
            f"token={'已获取' if token else '缺失'}"
        )
        print(
            "口径：A=report/live_room/analysis/get（今天），"
            "B=uni_promotion/dimension_data/room/get（逐 room_id），均为只读调用。"
        )
        results = []
        for account in accounts:
            try:
                results.append(_probe_account(db, account, day, token))
            except Exception as exc:  # noqa: BLE001 - 单账户异常不影响其它账户
                print(f"[异常] 账户 {account['advertiserId']} 探测失败：{exc}")
                results.append(
                    {
                        "advertiserId": account["advertiserId"],
                        "name": account.get("name") or "",
                        "aCount": 0,
                        "hasLiving": False,
                        "bState": "异常",
                        "platformStart": "",
                        "localStart": "",
                        "diffMinutes": None,
                    }
                )
        _print_summary(results)
    finally:
        if db is not None:
            db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
