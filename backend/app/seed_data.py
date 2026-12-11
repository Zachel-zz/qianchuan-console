"""种子常量：全域推广账户、已验证的 7 天真实消耗、计划/素材命名池。

账户事实（千川侧已切「全域推广」，标准推广报表对这批账户返回全零）：
- 1721805372122123 开间KEIGAN旗舰店（女装）
- 1750433182156815 开间KEIGAN服饰旗舰店（女装）
- 1772821825448963 上海桉牧诗实业发展有限公司（男装）
- 1800998531129353 独束女装（女装）
- 1866351496458307 Flower says wonderful服饰旗舰店（其他服装配饰）

真实消耗（2026-11-05 ~ 2026-11-11，7 天）来自 `report/uni_promotion/get`：
直播全域 × 商品全域 两个口径互斥、可相加；后台「整体消耗」默认只勾「仅直播间」。
成交/净成交/退款（仅账户 1721805372122123 的直播全域）来自
`report/uni_promotion/data/get`，已逐项与后台核对；其余账户为确定性模拟值。
"""

from datetime import date, timedelta

WEIGHTS_7D = [0.11, 0.10, 0.19, 0.13, 0.16, 0.14, 0.17]

REAL_STAT_WINDOW = [date(2026, 11, 5) + timedelta(days=i) for i in range(7)]

# 演示数据截止日：与后台核对窗口的最后一天。之后日期按「报表 T+1」处理为无数据，
# 避免用生成值污染 7 天累计，导致和后台数字对不上。
DEMO_DATA_END = REAL_STAT_WINDOW[-1]

ACCOUNT_SEEDS = [
    {
        "advertiser_id": "1721805372122123",
        "name": "开间KEIGAN旗舰店",
        "industry": "女装",
        "auth_status": "authorized",
        "daily_budget": 23000,
        "balance": 6101.59,
        "roi_target": 110.0,
        "shop_id": None,
    },
    {
        "advertiser_id": "1750433182156815",
        "name": "开间KEIGAN服饰旗舰店",
        "industry": "女装",
        "auth_status": "authorized",
        "daily_budget": 6000,
        "balance": 3820.45,
        "roi_target": 105.0,
        "shop_id": None,
    },
    {
        "advertiser_id": "1772821825448963",
        "name": "上海桉牧诗实业发展有限公司",
        "industry": "男装",
        "auth_status": "authorized",
        "daily_budget": 5000,
        "balance": 12450.8,
        "roi_target": 98.0,
        "shop_id": None,
    },
    {
        "advertiser_id": "1800998531129353",
        "name": "独束女装",
        "industry": "女装",
        "auth_status": "authorized",
        "daily_budget": 2200,
        "balance": 860.32,
        "roi_target": 92.0,
        "shop_id": None,
    },
    {
        "advertiser_id": "1866351496458307",
        "name": "Flower says wonderful服饰旗舰店",
        "industry": "其他服装配饰",
        "auth_status": "authorized",
        "daily_budget": 700,
        "balance": 214.77,
        "roi_target": 88.0,
        "shop_id": None,
    },
]

# 投放状态：直接取 uni_promotion/list 返回的官方 status 原文。
# 转乘方后每个千川账户有且只有一条直播计划，单计划 status 可代表开播情况。
# 以下为 2026-11-13 16:03~16:04 实测快照（5/5 与人工真值一致）。
DELIVERY_STATUS_SEEDS = {
    "1721805372122123": {
        "status": "DELIVERY_OK",
        "opt_status": "ENABLE",
        "plan_id": "1765504695170052",
        "plan_name": "全域推广_2458160859451767_1683716484250",
        "budget": 50000.0,
        "roi_goal": 87.67,
        "anchor_name": "开间KEIGAN旗舰店",
        "modify_time": "2026-11-13 14:43:53",
    },
    "1750433182156815": {
        "status": "DELIVERY_OK",
        "opt_status": "ENABLE",
        "plan_id": "1765583559262259",
        "plan_name": "全域推广_2564474217961454_1683791694616",
        "budget": 30000.0,
        "roi_goal": 89.11,
        "anchor_name": "开间KEIGAN服饰旗舰店",
        "modify_time": "2026-11-13 14:25:01",
    },
    "1772821825448963": {
        "status": "LIVE_ROOM_OFF",
        "opt_status": "ENABLE",
        "plan_id": "1786413582471259",
        "plan_name": "全域推广_2212671022441556_1703656756709",
        "budget": 5500.0,
        "roi_goal": 18.87,
        "anchor_name": "NANS STUDIO男装旗舰店",
        "modify_time": "2026-11-13 12:34:14",
    },
    "1800998531129353": {
        "status": "DELIVERY_OK",
        "opt_status": "ENABLE",
        "plan_id": "1851023752486292",
        "plan_name": "2025-12-09_直播全域推广_17:50:19",
        "budget": 30000.0,
        "roi_goal": 40.0,
        "anchor_name": "独束女装旗舰店",
        "modify_time": "2026-11-13 14:13:29",
    },
    "1866351496458307": {
        "status": "LIVE_ROOM_OFF",
        "opt_status": "ENABLE",
        "plan_id": "1866437968889319",
        "plan_name": "2026-05-28_直播全域投放_21:12:36",
        "budget": 1000.0,
        "roi_goal": 30.22,
        "anchor_name": "Flower says wonderful官方旗舰店",
        "modify_time": "2026-11-12 23:43:53",
    },
}

# 7 天累计消耗（直播全域 / 商品全域），已与后台核对
REAL_7D_TOTALS = {
    "1721805372122123": {"live": 113484.12, "product": 25559.06},
    "1750433182156815": {"live": 27079.66, "product": 9730.82},
    "1772821825448963": {"live": 16599.12, "product": 13585.61},
    "1800998531129353": {"live": 12766.99, "product": 539.97},
    "1866351496458307": {"live": 4048.20, "product": 346.50},
}

# 开间KEIGAN旗舰店逐日直播全域消耗（与真实数据一致）
REAL_DAILY_LIVE = {
    "1721805372122123": [
        9291.84,
        8686.57,
        27951.27,
        12381.19,
        18625.90,
        15528.39,
        21018.96,
    ]
}


def _distribute(total: float, weights: list[float]) -> list[float]:
    values = [round(total * w, 2) for w in weights[:-1]]
    values.append(round(total - sum(values), 2))
    return values


def _build_real_daily() -> dict[tuple[str, date], dict[str, float]]:
    table: dict[tuple[str, date], dict[str, float]] = {}
    for seed in ACCOUNT_SEEDS:
        advertiser_id = seed["advertiser_id"]
        totals = REAL_7D_TOTALS[advertiser_id]
        live_days = REAL_DAILY_LIVE.get(advertiser_id) or _distribute(totals["live"], WEIGHTS_7D)
        product_days = _distribute(totals["product"], WEIGHTS_7D)
        for index, stat_date in enumerate(REAL_STAT_WINDOW):
            table[(advertiser_id, stat_date)] = {
                "live": live_days[index],
                "product": product_days[index],
            }
    return table


REAL_DAILY_COST = _build_real_daily()

# 7 天成交/净成交/退款累计（仅账户 1721805372122123 直播全域，已对账到分）
# ROI = 净成交 / 消耗；退款金额 = 整体成交 - 净成交；退款率 = 退款金额 / 整体成交
REAL_7D_TRADE = {
    "1721805372122123": {
        "live": {
            "revenue": 14775520.72,
            "order_count": 8458,
            "settle_amount": 11084835.86,
            "settle_order_count": 6440,
            "refund_amount": 3690684.86,
            "refund_order_count": 2018,
        }
    }
}


def _distribute_int(total: int, weights: list[float]) -> list[int]:
    values = [int(round(total * w)) for w in weights[:-1]]
    values.append(total - sum(values))
    return values


def _build_real_trade() -> dict[tuple[str, date, str], dict]:
    table: dict[tuple[str, date, str], dict] = {}
    for advertiser_id, scopes in REAL_7D_TRADE.items():
        live_days = REAL_DAILY_LIVE.get(advertiser_id) or _distribute(
            REAL_7D_TOTALS[advertiser_id]["live"], WEIGHTS_7D
        )
        total_live = sum(live_days) or 1
        weights = [value / total_live for value in live_days]
        for scope, totals in scopes.items():
            revenue_days = _distribute(totals["revenue"], weights)
            settle_days = _distribute(totals["settle_amount"], weights)
            refund_days = _distribute(totals["refund_amount"], weights)
            order_days = _distribute_int(totals["order_count"], weights)
            settle_order_days = _distribute_int(totals["settle_order_count"], weights)
            refund_order_days = _distribute_int(totals["refund_order_count"], weights)
            for index, stat_date in enumerate(REAL_STAT_WINDOW):
                revenue = revenue_days[index]
                refund = refund_days[index]
                table[(advertiser_id, stat_date, scope)] = {
                    "revenue": revenue,
                    "order_count": order_days[index],
                    "settle_amount": settle_days[index],
                    "settle_order_count": settle_order_days[index],
                    "refund_amount": refund,
                    "refund_order_count": refund_order_days[index],
                    "refund_rate": round(refund / revenue * 100, 2) if revenue else None,
                }
    return table


REAL_DAILY_TRADE = _build_real_trade()

PLAN_NAME_POOL = [
    "直播间成交-智能放量",
    "控成本投放-支付ROI",
    "放量投放-日常稳投",
    "短视频引流-成交",
    "新品起量-极速版",
    "达人相似-拉新",
    "商品卡-猜你喜欢",
    "图文种草-商品全域",
]

CREATIVE_NAME_POOL = [
    "口播种草-高光混剪",
    "上身展示-A版本",
    "直播切片-福利款",
    "模特试穿-B版本",
    "买家秀合集",
    "价格对比-种草",
    "商品卡-主图视频",
    "场景穿搭-秋冬",
]

ROOM_NAME_POOL = [
    "KEIGAN 旗舰自播间",
    "KEIGAN 服饰自播间",
    "桉牧诗男装自播间",
    "独束女装自播间",
    "Flower says wonderful 自播间",
]

DEMO_USERS = [
    {
        "username": "admin",
        "name": "系统管理员",
        "password": "Admin@123",
        "role": "admin",
        "data_scope": "all",
    },
    {
        "username": "buyer01",
        "name": "张投手",
        "password": "Buyer@123",
        "role": "buyer",
        "data_scope": "all",
    },
    {
        "username": "operator01",
        "name": "李运营",
        "password": "Operator@123",
        "role": "operator",
        "data_scope": "bound",
    },
    {
        "username": "editor01",
        "name": "王剪辑",
        "password": "Editor@123",
        "role": "editor",
        "data_scope": "bound",
    },
]
