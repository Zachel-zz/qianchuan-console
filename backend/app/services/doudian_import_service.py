"""抖店后台导出 Excel 导入（周汇总，手动导出 → 导入）。

用法：
    from app.services.doudian_import_service import import_doudian_workbook
    import_doudian_workbook(db, r"D:\\...\\新建任务12_14+20_19_36.xlsx")

识别方式：按表头组合判断是哪张表（店铺×类目×载体 / 商品×载体 / 直播间×商品场次 / 挂车短视频 / 非挂车短视频），
不依赖文件名。店铺名 → 千川 advertiser_id 用 SHOP_NAME_KEYWORDS 匹配，匹配不到就拒绝导入并提示。
同一「账户 + 周期」重复导入：先删后插，保证幂等。
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path

import openpyxl
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.doudian import (
    DoudianLiveRoomProductWeekly,
    DoudianProductCarrierWeekly,
    DoudianShopCarrierWeekly,
    DoudianVideoCartWeekly,
    DoudianVideoNoCartWeekly,
)

logger = logging.getLogger(__name__)

# 抖店导出的店铺名 → 千川 advertiser_id（按关键词匹配，大小写不敏感）
SHOP_NAME_KEYWORDS: list[tuple[str, str]] = [
    ("开间KEIGAN服饰旗舰店", "1750433182156815"),  # 先匹配更长的，避免被「开间KEIGAN旗舰店」截胡
    ("开间KEIGAN旗舰店", "1721805372122123"),
    ("NANS", "1772821825448963"),
    ("独束", "1800998531129353"),
    ("Flower says wonderful", "1866351496458307"),
]

_DATE_RE = re.compile(r"(\d{4})[-/.年]?(\d{1,2})[-/.月]?(\d{1,2})")
_DT_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})[日T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?")


def _cell(value) -> str:
    return "" if value is None else str(value).strip()


def _num(value) -> float | None:
    """'9,505,975.86' → 9505975.86；'29.38%' → 29.38；空/— → None（不冒充 0）。"""
    text = _cell(value).replace(",", "").replace("%", "")
    if text in ("", "-", "—", "None", "null"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _int_str(value) -> str:
    """ID 列常被 Excel 存成科学计数法或浮点：统一成整数字符串。"""
    text = _cell(value)
    if not text:
        return ""
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".")[0]
    if re.fullmatch(r"\d+(\.\d+)?[eE]\+?\d+", text):
        try:
            return str(int(float(text)))
        except ValueError:
            return text
    return text


def _parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    text = _cell(value)
    m = _DT_RE.search(text)
    if m:
        y, mo, d, hh, mm, ss = m.groups()
        try:
            return datetime(int(y), int(mo), int(d), int(hh), int(mm), int(ss or 0))
        except ValueError:
            return None
    return None


def _parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _cell(value)
    m = _DATE_RE.search(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def _period(header: list[str], rows: list[tuple]) -> tuple[date, date] | None:
    """统计日期列形如 '20261207-20261213'；也兼容单日。"""
    if "统计日期" not in header:
        return None
    idx = header.index("统计日期")
    for row in rows:
        text = _cell(row[idx])
        m = re.search(r"(\d{4})(\d{2})(\d{2})\s*[-~—至]\s*(\d{4})(\d{2})(\d{2})", text)
        if m:
            y1, m1, d1, y2, m2, d2 = (int(x) for x in m.groups())
            return date(y1, m1, d1), date(y2, m2, d2)
        single = _parse_date(text)
        if single:
            return single, single
    return None


def _resolve_advertiser(db: Session, shop_name: str) -> str:
    """店铺名 → advertiser_id；匹配不到时抛错，不猜。"""
    name = shop_name.replace(" ", "").lower()
    for keyword, advertiser_id in SHOP_NAME_KEYWORDS:
        if keyword.replace(" ", "").lower() in name:
            return advertiser_id
    # 退路：按千川账户名反查
    from app.models.advertising import Advertiser

    for adv in db.query(Advertiser).all():
        if adv.name and adv.name.replace(" ", "").lower() in name:
            return adv.advertiser_id
    raise ValueError(f"无法识别店铺「{shop_name}」对应的千川账户，请先在 SHOP_NAME_KEYWORDS 里补映射")


def _detect_kind(header: list[str]) -> str:
    h = set(header)
    if "直播间ID" in h and "商品ID" in h:
        return "room_product"
    if "短视频ID" in h and "绑定商品ID" in h:
        return "video_cart"
    if "短视频ID" in h:
        return "video_nocart"
    if "商品ID" in h and "载体类型" in h:
        return "product_carrier"
    if "店铺名称" in h and "载体类型" in h:
        return "shop_carrier"
    raise ValueError(f"无法识别这张抖店导出表（表头：{list(header)[:8]}…）")


def _read(path: str | Path) -> tuple[list[str], list[tuple]]:
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    ws.reset_dimensions()
    it = ws.iter_rows(values_only=True)
    header = [_cell(c) for c in next(it)]
    rows = [tuple(r) for r in it if any(_cell(c) for c in r)]
    wb.close()
    return header, rows


def _common(adv: str, shop: str, period: tuple[date, date], src: str) -> dict:
    return {
        "advertiser_id": adv,
        "shop_name": shop[:128],
        "period_start": period[0],
        "period_end": period[1],
        "source_file": Path(src).name[:255],
    }


def import_doudian_workbook(db: Session, path: str | Path, advertiser_id: str | None = None) -> dict:
    """advertiser_id 可显式指定（直播间场次表没有店铺名，建议显式传）。"""
    header, rows = _read(path)
    kind = _detect_kind(header)
    ix = {name: i for i, name in enumerate(header)}

    def g(row, name):
        i = ix.get(name)
        return row[i] if i is not None and i < len(row) else None

    def resolve(shop_name: str) -> str:
        if advertiser_id:
            return advertiser_id
        return _resolve_advertiser(db, shop_name)

    period = _period(header, rows)
    if period is None:
        raise ValueError("表里没有可解析的「统计日期」区间")

    if kind == "room_product":
        advs = {advertiser_id} if advertiser_id else set()
    else:
        shop_name = _cell(g(rows[0], "店铺名称"))
        advs = {resolve(shop_name)}

    inserted = 0
    skipped = 0
    if kind == "shop_carrier":
        model = DoudianShopCarrierWeekly
        shop_name = _cell(g(rows[0], "店铺名称"))
        adv = resolve(shop_name)
        db.execute(delete(model).where(model.advertiser_id == adv, model.period_start == period[0], model.period_end == period[1]))
        for r in rows:
            db.add(model(
                **_common(adv, shop_name, period, path),
                carrier=_cell(g(r, "载体类型"))[:32], account_type=_cell(g(r, "账号类型"))[:32],
                cat1=_cell(g(r, "一级类目"))[:64], cat2=_cell(g(r, "二级类目"))[:64],
                cat3=_cell(g(r, "三级类目"))[:64], cat4=_cell(g(r, "四级类目"))[:64],
                gmv=_num(g(r, "成交金额")), pay_amount=_num(g(r, "用户支付金额")),
                orders=_num(g(r, "成交订单数")), items=_num(g(r, "成交件数")), buyers=_num(g(r, "成交人数")),
                aov=_num(g(r, "客单价")), net_gmv=_num(g(r, "净成交金额")), net_orders=_num(g(r, "净成交订单量")),
                ad_gmv=_num(g(r, "投放贡献成交金额")), ad_share=_num(g(r, "投放贡献成交占比")),
                settle_amount=_num(g(r, "结算金额")), refund_amount=_num(g(r, "成交退款金额")),
            ))
            inserted += 1
    elif kind == "product_carrier":
        model = DoudianProductCarrierWeekly
        shop_name = _cell(g(rows[0], "店铺名称")) or ""
        adv = next(iter(advs))
        db.execute(delete(model).where(model.advertiser_id == adv, model.period_start == period[0], model.period_end == period[1]))
        for r in rows:
            pid = _int_str(g(r, "商品ID"))
            if not pid:
                skipped += 1
                continue
            db.add(model(
                **_common(adv, shop_name, period, path),
                product_id=pid, product_name=_cell(g(r, "商品名称"))[:255],
                carrier=_cell(g(r, "载体类型"))[:32], account_type=_cell(g(r, "账号类型"))[:32],
                cat1=_cell(g(r, "一级类目"))[:64], cat2=_cell(g(r, "二级类目"))[:64],
                cat3=_cell(g(r, "三级类目"))[:64], cat4=_cell(g(r, "四级类目"))[:64],
                pay_amount=_num(g(r, "用户支付金额")), orders=_num(g(r, "成交订单数")), items=_num(g(r, "成交件数")),
                buyers=_num(g(r, "成交人数")), new_buyers=_num(g(r, "新客成交人数")), old_buyers=_num(g(r, "老客成交人数")),
                gpm=_num(g(r, "千次曝光用户支付金额")),
                # 抖店比率是小数（0.1628 = 16.28%），原样存，展示时 ×100
                show_cnt=_num(g(r, "商品曝光次数")), click_cnt=_num(g(r, "商品点击次数")), cart_cnt=_num(g(r, "商品加购次数")),
                show_persons=_num(g(r, "商品曝光人数")), click_persons=_num(g(r, "商品点击人数")), cart_persons=_num(g(r, "商品加购人数")),
                ctr=_num(g(r, "商品曝光点击率")), click_cvr=_num(g(r, "商品点击成交转化率")),
                refund_amount=_num(g(r, "退款金额（退款时间）")), refund_orders=_num(g(r, "退款订单数（退款时间）")),
            ))
            inserted += 1
    elif kind == "room_product":
        model = DoudianLiveRoomProductWeekly
        # 先收集，按账户分组删
        per_adv: dict[str, list] = {}
        for r in rows:
            start = _parse_dt(g(r, "直播开始时间"))
            room_id = _int_str(g(r, "直播间ID"))
            pid = _int_str(g(r, "商品ID"))
            if not (start and room_id and pid):
                skipped += 1
                continue
            adv = resolve(_cell(g(r, "直播间名称")) + " " + _cell(g(r, "账号类型")))
            per_adv.setdefault(adv, []).append((r, start, room_id, pid))
        for adv, items in per_adv.items():
            db.execute(delete(model).where(model.advertiser_id == adv, model.period_start == period[0], model.period_end == period[1]))
            for r, start, room_id, pid in items:
                db.add(model(
                    **_common(adv, "", period, path),
                    room_id=room_id, room_name=_cell(g(r, "直播间名称"))[:128],
                    product_id=pid, product_name=_cell(g(r, "商品名称"))[:255],
                    anchor_id=_int_str(g(r, "达人ID")), anchor_name=_cell(g(r, "达人昵称"))[:64],
                    account_type=_cell(g(r, "账号类型"))[:32],
                    start_at=start, end_at=_parse_dt(g(r, "直播结束时间")),
                    duration_min=_num(g(r, "直播时长")),
                    buyers=_num(g(r, "成交人数")), orders=_num(g(r, "成交订单数")), items=_num(g(r, "成交件数")),
                    pay_amount=_num(g(r, "用户支付金额")),
                    show_persons=_num(g(r, "商品曝光人数")), click_persons=_num(g(r, "商品点击人数")),
                    ctr=_num(g(r, "商品曝光点击率（人数）")), cvr=_num(g(r, "商品点击成交转化率（人数）")),
                ))
                inserted += 1
    elif kind in ("video_cart", "video_nocart"):
        model = DoudianVideoCartWeekly if kind == "video_cart" else DoudianVideoNoCartWeekly
        adv = next(iter(advs))
        shop_name = _cell(g(rows[0], "店铺名称")) or ""
        db.execute(delete(model).where(model.advertiser_id == adv, model.period_start == period[0], model.period_end == period[1]))
        for r in rows:
            vid = _int_str(g(r, "短视频ID"))
            if not vid:
                skipped += 1
                continue
            base = dict(
                **_common(adv, shop_name, period, path),
                video_id=vid, title=_cell(g(r, "视频标题"))[:512],
                account_type=_cell(g(r, "账号类型"))[:32], anchor_id=_int_str(g(r, "达人ID")), anchor_name=_cell(g(r, "达人昵称"))[:64],
                publish_at=_parse_dt(g(r, "发布时间")), duration_sec=_num(g(r, "视频时长(秒)")),
                video_url=_cell(g(r, "视频链接"))[:512],
                views=_num(g(r, "观看次数")), live_entries=_num(g(r, "引流直播间次数")),
                live_entry_ctr=_num(g(r, "直播入口点击率")), avg_watch_sec=_num(g(r, "次均观看时长")),
                likes=_num(g(r, "点赞次数") or g(r, "点赞")), comments=_num(g(r, "评论次数") or g(r, "评论")),
                follows=_num(g(r, "关注次数") or g(r, "关注")), finish_rate=_num(g(r, "完播率(次数)")),
            )
            if kind == "video_cart":
                base.update(
                    product_id=_int_str(g(r, "绑定商品ID")), product_name=_cell(g(r, "绑定商品名称"))[:255],
                    product_clicks=_num(g(r, "商品点击次数")), pay_amount=_num(g(r, "短视频用户支付金额")),
                    orders=_num(g(r, "成交订单数")), gpm=_num(g(r, "千次观看用户支付金额")),
                    product_shows=_num(g(r, "商品曝光次数")), product_ctr=_num(g(r, "商品曝光点击率")),
                    commission=_num(g(r, "预估佣金支出")),
                )
            db.add(model(**base))
            inserted += 1
    db.commit()
    result = {"kind": kind, "advertiserIds": sorted(advs), "period": [period[0].isoformat(), period[1].isoformat()],
              "inserted": inserted, "skipped": skipped, "source": Path(path).name}
    logger.info("抖店导入完成 %s", result)
    return result
