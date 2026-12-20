"""绑定抖音号只读诊断：逐账户打印授权抖音号、头像字段、原始 code/request_id 与库内现状。

只读约定：不写库、不建表、不触发同步、不改配置；无 token 时明确说明并跳过 API 调用。

用法（在 backend 目录）：
    python scripts/probe_aweme_binding.py
    python scripts/probe_aweme_binding.py --advertiser-id 172xxxx --advertiser-id 173xxxx
    python scripts/probe_aweme_binding.py --show-db-links

输出要点：
1. token 是否配置（不打印 token 内容）；
2. 每个千川账户调用 qianchuan/aweme/authorized/get 的 status/code/message/request_id；
3. 每个授权抖音号的 aweme_id / aweme_name / aweme_avatar 原文；
4. 该账户在 bridge_advertiser_aweme 中的关联数；
5. 全库 dim_aweme_account、bridge_advertiser_aweme 总量与 aweme-options 条数。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import func, select  # noqa: E402

from app.datasource.auth import resolve_access_token  # noqa: E402
from app.datasource.qianchuan import QianchuanSource  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.advertising import Advertiser  # noqa: E402
from app.models.brand import BridgeAdvertiserAweme, DimAwemeAccount  # noqa: E402
from app.services import brand_service  # noqa: E402


def _probe_user():
    """诊断脚本用全量范围用户；服务层只读取 id/data_scope，不落审计。"""
    return SimpleNamespace(id=0, username="probe", data_scope="all")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


def main() -> int:
    parser = argparse.ArgumentParser(description="绑定抖音号只读诊断（不写库）")
    parser.add_argument(
        "--advertiser-id",
        action="append",
        default=[],
        help="只探测指定千川账户，可重复；不传则探测全部账户",
    )
    parser.add_argument(
        "--show-db-links",
        action="store_true",
        help="额外打印每个账户在 bridge_advertiser_aweme 的明细",
    )
    parser.add_argument(
        "--avatar-limit",
        type=int,
        default=160,
        help="头像 URL 打印长度上限（默认 160）",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        token = ""
        token_error = ""
        try:
            token = resolve_access_token(db) or ""
        except Exception as exc:  # 不因 token 读取失败中断诊断
            token_error = str(exc)

        print("== token ==")
        if token:
            print("千川 access_token：已配置（内容不打印）")
        else:
            print("千川 access_token：未配置")
            if token_error:
                print(f"读取异常：{token_error}")
            print("→ 跳过 API 探测；以下仅打印数据库现状，不使用任何假数据。")

        print("\n== 数据库现状 ==")
        aweme_total = db.scalar(select(func.count(DimAwemeAccount.id))) or 0
        bridge_total = db.scalar(select(func.count(BridgeAdvertiserAweme.id))) or 0
        print(f"dim_aweme_account：{aweme_total} 条")
        print(f"bridge_advertiser_aweme：{bridge_total} 条")
        options = brand_service.aweme_options(db, _probe_user())
        print(f"aweme-options：{options['total']} 条（接口返回口径）")
        for item in options["items"]:
            print(
                "  - aweme_id={aweme} nickname={nickname!r} "
                "advertiserIds={advs} boundBrand={brand}".format(
                    aweme=item["awemeId"],
                    nickname=item["nickname"],
                    advs=",".join(item["advertiserIds"]) or "-",
                    brand=item["boundBrandName"] or "-",
                )
            )
        empty_avatar = [
            item["awemeId"] for item in options["items"] if not item["avatarUrl"]
        ]
        if empty_avatar:
            print(f"  头像为空：{','.join(empty_avatar)}")

        query = select(Advertiser).order_by(Advertiser.id)
        if args.advertiser_id:
            query = query.where(Advertiser.advertiser_id.in_(args.advertiser_id))
        advertisers = db.scalars(query).all()
        print(f"\n== 账户探测（{len(advertisers)} 个）==")
        if not advertisers:
            print("没有匹配的千川账户。")

        source = QianchuanSource(db, access_token=token) if token else None
        for advertiser in advertisers:
            print(
                f"\n[{advertiser.advertiser_id}] {advertiser.name} "
                f"（advertisers.aweme_id={advertiser.aweme_id or '-'}，"
                f"aweme_name={advertiser.aweme_name!r}，"
                f"aweme_avatar={_clip(advertiser.aweme_avatar or '', args.avatar_limit) or '-'}）"
            )
            if source is None:
                print("  API：跳过（无 token）")
            else:
                try:
                    result = source.fetch_aweme_authorized(advertiser.advertiser_id)
                except Exception as exc:
                    print(f"  API：异常 {exc}")
                    result = None
                if result is not None:
                    print(
                        "  API：status={status} code={code} request_id={rid} message={msg}".format(
                            status=result.get("status"),
                            code=result.get("code"),
                            rid=result.get("requestId") or "-",
                            msg=result.get("message") or "-",
                        )
                    )
                    awemes = (result.get("data") or {}).get("awemes") or []
                    if not awemes:
                        print("  API：0 个授权抖音号（将回退 advertisers.aweme_id）")
                    for item in awemes:
                        print(
                            "    · aweme_id={id} name={name!r} avatar={avatar!r}".format(
                                id=item.get("awemeId") or "-",
                                name=item.get("name") or "",
                                avatar=_clip(item.get("avatar") or "", args.avatar_limit) or "",
                            )
                        )

            links = db.scalars(
                select(BridgeAdvertiserAweme).where(
                    BridgeAdvertiserAweme.advertiser_id == advertiser.advertiser_id
                )
            ).all()
            print(f"  DB 关联：{len(links)} 个抖音号")
            for link in links:
                row = db.scalars(
                    select(DimAwemeAccount).where(
                        DimAwemeAccount.aweme_id == link.aweme_id
                    )
                ).first()
                print(
                    "    · {aweme} source={source} name={name!r} avatar={avatar}".format(
                        aweme=link.aweme_id,
                        source=link.source or "-",
                        name=(row.aweme_name if row else "") or "",
                        avatar=("有" if row and row.avatar else "无"),
                    )
                )
                if args.show_db_links:
                    print(
                        "      last_seen_at={seen} brand_id={brand}".format(
                            seen=link.last_seen_at, brand=row.brand_id if row else None
                        )
                    )

        print("\n== 结论提示 ==")
        if not token:
            print("未配置 token：无法判断授权抖音号接口是否可用，请先在运行机配置千川 token 后重跑。")
        elif not options["items"]:
            print("池子为空：检查上面每个账户的 code/request_id，以及 advertisers.aweme_id 兜底是否为空。")
        else:
            print("若账户显示 0 个授权抖音号但 advertisers.aweme_id 有值，说明接口失败且已走兜底；")
            print("若 options 条数大于 0 但昵称/头像为空，核对接口返回的 aweme_name/aweme_avatar 原文。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
