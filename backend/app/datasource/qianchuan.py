"""QianchuanSource：全域推广（uni_promotion）真实报表适配器。

口径事实（已与千川侧验证）：
1. 这 5 个账户已从「标准推广」迁移到「全域推广」，
   `/v1.0/qianchuan/report/advertiser/get/` 对它们返回全零，不能用。
2. 成交类字段必须走 `/v1.0/qianchuan/report/uni_promotion/data/get/`。
   旧的 `/v1.0/qianchuan/report/uni_promotion/get/` 只有消耗/成交等基础字段，
   对净成交、退款、结算类字段会「静默返回空」：HTTP 200、code=0，但 data={}。
   这种假成功极易被误判为「当天没有数据」，所以本适配器不再使用旧接口。
3. data_topic 区分口径：
   - 直播全域 OVERALL_ROI_LIVE_AWEME；
   - 商品全域 OVERALL_ROI_PRODUCT_PROJECT；
   转乘方后两个主题的消耗统一取综合成本 stat_cost_for_overall_roi2（含达人佣金）。
4. 返回结构 `data.rows[].metrics.<字段>.Value`；金额单位元；
   比率字段 unit=10，返回 24.98 即 24.98%（退款率），ROI 返回 97.68 即 97.68 倍。
5. dimensions=[] 取区间汇总，["stat_time_day"] 取逐日；
   filters 必填（可为空数组），order_by 必填，不传报 40000。
"""
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.core.metric_fields import NET_SETTLE_ROI_FIELD, OVERALL_COST_FIELD
from app.datasource import limiter
from app.datasource.base import MetricRow, MetricsSource, SourceResult, SourceStatus
from app.models.advertising import Advertiser

UNI_PROMOTION_DATA_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/data/get/"
# 报表字段声明：按 data_topic 返回 metrics / dimensions / query_limit（只读自检用）
UNI_PROMOTION_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/config/get/"
# 全域计划列表：必须传 adlab_scene=OVERALL_PROJECT（默认只查 UNI_PROJECT）与今日时间窗
UNI_PROMOTION_LIST_PATH = "/open_api/v1.0/qianchuan/uni_promotion/list/"
ROOM_MATERIAL_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/"
# 调控任务列表：advertiser_id + marketing_goal + ad_id + scene + start_time/end_time 必填
CONTROL_TASK_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/list/"
CONTROL_TASK_CREATE_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/create/"
CONTROL_TASK_UPDATE_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/update/"
CONTROL_TASK_BUDGET_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/budget/update/"
CONTROL_TASK_DURATION_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/duration/update/"
CONTROL_TASK_STATUS_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/status/update/"
# 新建商品全域推广计划（VIDEO_PROM_GOODS）：uni_aweme/ad/create，product_ids 一次 1~30 个商品
PRODUCT_PLAN_CREATE_PATH = "/open_api/v1.0/qianchuan/uni_aweme/ad/create/"
# 乘方主线新建商品计划：overall_video/create。请求体为契约 v1.1 §2.3
# （product_ids + delivery_setting.overall_cost_items + multi_product_creative_list）
PRODUCT_OVERALL_VIDEO_CREATE_PATH = "/open_api/v1.0/qianchuan/overall_video/create/"
# 千川账户下授权抖音号列表（本店 + 达人），新建计划选择投放抖音号
AWEME_AUTHORIZED_PATH = "/open_api/v1.0/qianchuan/aweme/authorized/get/"
# 一键控量：创建 / 暂停。只读查询接口（smart_control/list|get|detail）实测全部 404，
# 所以控量状态只能本地记账。
SMART_CONTROL_CREATE_PATH = (
    "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/smart_control/create/"
)
SMART_CONTROL_STATUS_PATH = (
    "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/smart_control/status/update/"
)
# 一键起量（SMART_BOOST）固定探索目标：直播间购买
SMART_BOOST_EXTERNAL_ACTION = "AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY"
# 直播全域计划本体：日预算 / ROI 目标
PLAN_BUDGET_UPDATE_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/budget/update/"
PLAN_ROI2_UPDATE_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/roi2_goal/update/"
# 更改乘方&全域投放计划状态（opt_status=DELETE 仅推商品计划支持）
PLAN_STATUS_UPDATE_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/status/update/"
# 全域推广计划详情：全店托管计划不在 uni_promotion/list 里，只能按 ad_id 查详情
PLAN_DETAIL_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/detail/"
# 计划下素材（按 material_type 过滤，page_size 只接受平台枚举值）
PLAN_MATERIAL_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/"
CONTROL_SCENES = ("MATERIAL_ADD_BUDGET", "SMART_BOOST")
CONTROL_SCENE_LABELS = {"MATERIAL_ADD_BUDGET": "素材追投", "SMART_BOOST": "一键起量"}
# 官方枚举：只有 PROCESSING 表示调控中，其余都是已结束/已关停
CONTROL_TASK_STATUS = {
    "DELETED": ("已删除", "info"),
    "DISABLE": ("手动关停", "info"),
    "OFFLINE_BALANCE": ("账户余额不足", "danger"),
    "OFFLINE_BUDGET": ("预算已花完", "warning"),
    "OFFLINE_TIME": ("已到投放结束时间", "info"),
    "PROCESSING": ("调控中", "success"),
    "ROI2_DISABLE": ("全域投放已暂停", "warning"),
    "FROZEN": ("调控结束", "info"),
}
PRODUCT_PLAN_STATUS = {
    "DELIVERY_OK": ("投放中", "success"),
    "DISABLE": ("已暂停", "info"),
    "SYSTEM_DISABLE": ("系统关闭", "info"),
    "ROI2_DISABLE": ("ROI2 关闭", "info"),
    "OFFLINE_BALANCE": ("余额不足", "danger"),
    "OFFLINE_BUDGET": ("超出预算", "danger"),
    "AUDIT": ("新建审核中", "warning"),
    "REAUDIT": ("修改审核中", "warning"),
    "OFFLINE_AUDIT": ("审核不通过", "danger"),
    "FROZEN": ("已终止", "info"),
    "TIME_NO_REACH": ("未到投放时间", "info"),
    "TIME_DONE": ("已完成", "info"),
    "NO_SCHEDULE": ("不在投放时段", "info"),
}
PRODUCT_PLAN_PAGE_SIZE = 50
PRODUCT_PLAN_MAX_PAGES = 20
CONTROL_TASK_PAGE_SIZE = 100
CONTROL_TASK_MAX_PAGES = 10
CONTROL_TASK_ACTIVE = "PROCESSING"
# 调控任务超限/业务拒绝错误码 → 用户可读文案。
# 目前故意留空：C-8（平台超限错误码实测）未完成前不臆造平台口径，
# 未命中映射的错误码统一回「平台拒绝，原因待确认」，只附带 code 与平台原文。
# TODO(C-8): 拿到真实账户后实测 control_task/create 的在投任务超限、可用余额不足、
# 计划状态不符、素材已被调控等拒绝场景，逐项确认 code 后再补映射文案；
# 未拿到实测依据前禁止写「同抖音号已满」这类结论性文案。
CONTROL_TASK_ERROR_CODES: dict[int, str] = {}
# control_task/list 的调控指标字段（官方 27 个 *_assist 指标中的常用子集）。
# 不带 fields 时 metrics 恒为 null；带了才返回任务级调控消耗 / 成交 / 净成交 / ROI。
CONTROL_TASK_HOURLY_FIELDS = ["stat_cost_for_roi2_assist"]
CONTROL_TASK_METRIC_FIELDS = [
    "stat_cost_for_roi2_assist",
    "total_pay_order_count_for_roi2_assist",
    "total_pay_order_gmv_include_coupon_for_roi2_assist",
    "total_order_settle_amount_for_roi2_1h_assist",
    "total_order_settle_count_for_roi2_1h_assist",
    "total_prepay_and_pay_settle_roi2_1h_assist",
    "total_refund_order_gmv_for_roi2_1h_all_assist",
    "show_cnt_for_roi2_assist",
    "click_cnt_for_roi2_assist",
]
# 账户余额：GET + advertiser_id + Access-Token，返回 account_general_total，单位 1/100000 元
BALANCE_PATH = "/open_api/v1.0/qianchuan/account/balance/get/"
BALANCE_UNIT = 100000
# v3.0 账户余额（含共享子钱包口径，金额单位：分）；v1.0 只返回账户自有钱包，
# 共享钱包下的账户会返回全 0，因此 v3.0 失败时才回落到 v1.0
FUND_PATH = "/open_api/v3.0/account/fund/get/"
FUND_UNIT = 100
# 小时粒度：dimensions 传 range_stat_time_hour，报表按小时返回消耗（本地时间桶）
HOURLY_DIMENSION = "range_stat_time_hour"
HOURLY_PAGE_SIZE = 200
HOURLY_MAX_PAGES = 5

# 品牌投放：计划维度报表，账户级需要翻页求和。
# 实测过滤 marketing_goal 必填，ALL / LIVE_PROM_GOODS / VIDEO_PROM_GOODS 可用，传 BRAND 报参数错误；
# page_size 实测上限 500（传 1000 报 40000），时间跨度上限 180 天。
BRAND_REPORT_PATH = "/open_api/v1.0/qianchuan/brand/report/ad/get/"
BRAND_PAGE_SIZE = 500
BRAND_MAX_PAGES = 20
# 日期跨度上限（含首尾）：品牌报表实测 180 天；按小时保守 7 天。
# 按天维度（dimensions=stat_time_day）实测 91 天可过、92 天报 40000，本文件不取日维度。
BRAND_MAX_SPAN_DAYS = 180
HOURLY_MAX_SPAN_DAYS = 7
# 不带维度的汇总最早只能查 180 天前（实测 179 天前可用，181 天前报 40000）
SUMMARY_MAX_LOOKBACK_DAYS = 180

# 区间汇总 / 品牌消耗进程内缓存：首页 10 秒轮询 + overview/alerts 双请求，
# 不做缓存会成倍放大千川调用量。失败结果只缓存 30 秒，避免持续打爆接口。
# 汇总缓存 60 秒，保证轮询拉到新数据后页面不会长时间显示旧值；品牌消耗变化慢，缓存 5 分钟。
RANGE_CACHE_TTL_SECONDS = 60
BRAND_CACHE_TTL_SECONDS = 300
RANGE_ERROR_TTL_SECONDS = 30
_RANGE_CACHE_LOCK = threading.Lock()
_RANGE_SUMMARY_CACHE: dict[tuple, dict] = {}
_BRAND_COST_CACHE: dict[tuple, dict] = {}

# 口径 → data_topic / 消耗字段
# 转乘方后统一用综合成本（含达人佣金）；直播/商品两个主题都已验证该字段可用。
SCOPES = {
    "live": {"data_topic": "OVERALL_ROI_LIVE_AWEME", "cost_field": OVERALL_COST_FIELD},
    "product": {
        "data_topic": "OVERALL_ROI_PRODUCT_PROJECT",
        "cost_field": OVERALL_COST_FIELD,
    },
}

# 除消耗外的公共指标（两个主题字段名一致）
COMMON_METRICS = [
    "total_pay_order_gmv_include_coupon_for_roi2",
    "total_pay_order_count_for_roi2",
    "total_prepay_and_pay_order_roi2",
    "total_order_settle_amount_for_roi2_1h",
    "total_order_settle_count_for_roi2_1h",
    NET_SETTLE_ROI_FIELD,
    "total_order_real_settle_amount_for_roi2_1h",
    "total_refund_order_count_for_roi2_1h",
    "total_refund_order_gmv_for_roi2_1h_all",
    "total_refund_order_gmv_for_roi2_1h_rate",
]

# 只支持账户级；计划/素材在全域推广下的报表路径尚未验证
DIMENSION_PATHS: dict[str, str | None] = {
    "account": UNI_PROMOTION_DATA_PATH,
    "plan": None,
    "creative": None,
}

PERMISSION_DENIED_CODE = 40002
# overall_video/create 的应用级权限缺失码：与 40002（账户无权限）区分，
# 出现该码说明应用没申请「乘方商品计划创编」能力，重试无意义，需走开放平台申请。
OVERALL_VIDEO_PERMISSION_DENIED_CODE = 200000064
RATE_LIMIT_CODE = 40100
MAX_RETRY = 3

logger = logging.getLogger(__name__)


class QianchuanSource(MetricsSource):
    name = "qianchuan"
    supports_hourly = False
    report_name = "uni_promotion_data"

    def __init__(self, db, access_token: str = "", app_id: str = "", secret: str = ""):
        self.db = db
        self.access_token = access_token or ""
        self.app_id = app_id or settings.qc_app_id
        self.secret = secret or settings.qc_app_secret

    # ---------- 账户 ----------
    def list_advertisers(self) -> list[dict]:
        """账户注册表以本地 advertisers 为准，权限状态由报表调用结果回写。"""
        rows = self.db.scalars(select(Advertiser)).all()
        return [
            {
                "advertiser_id": row.advertiser_id,
                "name": row.name,
                "auth_status": row.auth_status,
            }
            for row in rows
        ]

    # ---------- 拉数 ----------
    def fetch_metrics(
        self,
        advertiser_id: str,
        stat_date: date,
        granularity: str = "day",
        dimension: str = "account",
    ) -> SourceResult:
        if not self.access_token:
            return SourceResult(
                status=SourceStatus.ERROR,
                message="缺少千川 access_token：请先完成授权并把 token 写入 credentials 表",
            )
        if granularity == "hour":
            return SourceResult(
                status=SourceStatus.EMPTY,
                code=0,
                message="全域推广报表不支持小时粒度，请使用日粒度",
            )
        if DIMENSION_PATHS.get(dimension) is None:
            return SourceResult(
                status=SourceStatus.EMPTY,
                code=0,
                message=f"全域推广的 {dimension} 级报表接口待确认，本期不写入该维度指标",
            )

        rows: list[MetricRow] = []
        messages: list[str] = []
        for promotion_scope, conf in SCOPES.items():
            payload = self._request_scope(advertiser_id, stat_date, promotion_scope, conf)
            if payload["status"] in (SourceStatus.ERROR, SourceStatus.PERMISSION_DENIED):
                return SourceResult(
                    status=payload["status"],
                    code=payload.get("code"),
                    message=payload["message"],
                )
            if payload["status"] != SourceStatus.OK:
                messages.append(payload["message"])
                continue
            rows.extend(self._normalize(payload["data"], dimension, promotion_scope, conf))

        if not rows:
            return SourceResult(
                status=SourceStatus.EMPTY,
                code=0,
                message="；".join(messages) or "当日无投放数据",
            )

        total_cost = sum(row.cost for row in rows)
        if total_cost == 0:
            # code=0 但消耗全 0：大概率是口径/字段不匹配，不能当成「今天没投」
            logger.warning(
                "uni_promotion/data 返回 0 消耗 advertiser_id=%s date=%s rows=%s",
                advertiser_id,
                stat_date,
                len(rows),
            )
            return SourceResult(
                status=SourceStatus.ZERO_COST,
                code=0,
                message="接口返回成功但消耗为 0，疑似 data_topic/消耗字段不匹配",
            )
        return SourceResult(status=SourceStatus.OK, rows=rows)

    # ---------- 小时粒度消耗（节奏基线用） ----------
    def fetch_hourly_cost(self, advertiser_id: str, start_date: date, end_date: date) -> dict:
        """账户级小时消耗：dimensions=["range_stat_time_hour"]，直播+商品两口径相加。

        返回 data={(date, hour): cost}；日期/小时按报表 ValueStr 原样（北京时间），
        未做时区换算。只用于「消耗偏慢」的账户自身历史基线计算。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}

        buckets: dict[tuple[date, int], float] = {}
        messages: list[str] = []
        for conf in SCOPES.values():
            # 小时维度保守按 ≤7 天切分，避免超过接口跨度限制
            for window_start, window_end in _split_date_windows(
                start_date, end_date, HOURLY_MAX_SPAN_DAYS
            ):
                result = self._request_hourly(advertiser_id, window_start, window_end, conf)
                if result["status"] in (SourceStatus.ERROR, SourceStatus.PERMISSION_DENIED):
                    return result
                if result["status"] != SourceStatus.OK:
                    messages.append(result["message"])
                    continue
                for item in result["rows"]:
                    key = _hour_bucket(item.get("dimensions") or {})
                    if key is None:
                        continue
                    cost = _metric_value(item.get("metrics") or {}, conf["cost_field"])
                    buckets[key] = buckets.get(key, 0.0) + (cost or 0.0)

        if not buckets:
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "；".join(messages) or "无小时粒度数据",
            }
        return {"status": SourceStatus.OK, "data": buckets}

    def _request_hourly(
        self, advertiser_id: str, start_date: date, end_date: date, conf: dict
    ) -> dict:
        """单口径小时消耗，按页拉取（7 天 × 24 小时 = 168 行，一页 200 行足够）。"""
        rows: list[dict] = []
        for page in range(1, HOURLY_MAX_PAGES + 1):
            result = self._request_hourly_page(
                advertiser_id, start_date, end_date, conf, page
            )
            if result["status"] in (SourceStatus.ERROR, SourceStatus.PERMISSION_DENIED):
                return result
            if result["status"] != SourceStatus.OK:
                if rows:
                    break
                return result
            rows.extend(result["rows"])
            if len(result["rows"]) < HOURLY_PAGE_SIZE:
                break
        if not rows:
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": f"{conf['data_topic']} 无小时粒度数据",
            }
        return {"status": SourceStatus.OK, "rows": rows}

    def _request_hourly_page(
        self, advertiser_id: str, start_date: date, end_date: date, conf: dict, page: int
    ) -> dict:
        limiter.set_label("report/hourly")
        cost_field = conf["cost_field"]
        params = {
            "advertiser_id": advertiser_id,
            "data_topic": conf["data_topic"],
            "data_period": settings.report_data_period,
            "dimensions": json.dumps([HOURLY_DIMENSION]),
            "metrics": json.dumps([cost_field]),
            "filters": json.dumps([]),
            "order_by": json.dumps([{"type": 2, "field": cost_field}]),
            "start_time": f"{start_date.isoformat()} 00:00:00",
            "end_time": f"{end_date.isoformat()} 23:59:59",
            "page": page,
            "page_size": HOURLY_PAGE_SIZE,
        }
        url = f"{settings.qc_api_base}{UNI_PROMOTION_DATA_PATH}?{urllib.parse.urlencode(params)}"

        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url,
                    headers={"Access-Token": self.access_token, "Content-Type": "application/json"},
                )
                with limiter.open_url(request, timeout=20) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    data = body.get("data") or {}
                    rows = [item for item in (data.get("rows") or []) if isinstance(item, dict)]
                    return {"status": SourceStatus.OK, "rows": rows, "code": 0}
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无账户权限",
                    }
                last_error = (
                    f"{conf['data_topic']} 小时粒度返回 code={code} message={body.get('message')}"
                )
                if code in (40000, 50000):
                    return {"status": SourceStatus.ERROR, "code": code, "message": last_error}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    # ---------- 区间汇总（首页统计周期） ----------
    def fetch_range_summary(self, advertiser_id: str, start_date: date, end_date: date) -> dict:
        """账户级区间汇总：直播全域 + 商品全域各一次 dimensions=[] 汇总请求。

        口径约束（均已实测）：
        - 不带维度的汇总最早只能查 180 天前（更早会报 40000），超出时截断并回传提示；
        - 因为 dimensions=[]，不受「按天维度 90 天差值」限制；按小时粒度则按 ≤7 天切分；
        - 时间参数只能用 start_time / end_time，start_date / end_date 会被忽略；
        - 该接口不能带 page / page_size，否则报 50000。
        """
        if not self.access_token:
            return {
                "status": SourceStatus.ERROR,
                "message": "缺少千川 access_token：请先完成授权并把 token 写入 credentials 表",
            }

        today = date.today()
        end_date = min(end_date, today)
        earliest = today - timedelta(days=SUMMARY_MAX_LOOKBACK_DAYS)
        notice = ""
        if start_date < earliest:
            notice = (
                f"区间汇总接口最早只能查 {earliest.isoformat()}，"
                f"已从 {start_date.isoformat()} 截断"
            )
            start_date = earliest
        if start_date > end_date:
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "统计周期没有可查询的日期",
            }

        cache_key = ("summary", advertiser_id, start_date.isoformat(), end_date.isoformat())
        cached = _range_cache_get(_RANGE_SUMMARY_CACHE, cache_key)
        if cached is not None:
            return cached

        scopes: dict[str, dict] = {}
        messages: list[str] = []
        status = SourceStatus.OK
        for promotion_scope, conf in SCOPES.items():
            result = self._request_range_scope(
                advertiser_id, start_date, end_date, promotion_scope, conf
            )
            if result["status"] == SourceStatus.PERMISSION_DENIED:
                payload = {
                    "status": SourceStatus.PERMISSION_DENIED,
                    "code": result.get("code"),
                    "message": result.get("message") or "无账户权限",
                }
                _range_cache_set(_RANGE_SUMMARY_CACHE, cache_key, payload, error=True)
                return payload
            if result["status"] == SourceStatus.ERROR:
                payload = {
                    "status": SourceStatus.ERROR,
                    "code": result.get("code"),
                    "message": result.get("message") or "区间汇总拉取失败",
                }
                _range_cache_set(_RANGE_SUMMARY_CACHE, cache_key, payload, error=True)
                return payload
            if result["status"] == SourceStatus.OK:
                scopes[promotion_scope] = result["data"]
            else:
                messages.append(result.get("message") or f"{promotion_scope} 无数据")

        if not scopes:
            payload = {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "；".join(dict.fromkeys(messages)) or "统计周期内无投放数据",
                "notice": notice,
            }
            _range_cache_set(_RANGE_SUMMARY_CACHE, cache_key, payload)
            return payload

        payload = {
            "status": status,
            "code": 0,
            "message": "；".join(dict.fromkeys(messages)),
            "scopes": scopes,
            "notice": notice,
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
        }
        _range_cache_set(_RANGE_SUMMARY_CACHE, cache_key, payload)
        return payload

    def _request_range_scope(
        self,
        advertiser_id: str,
        start_date: date,
        end_date: date,
        promotion_scope: str,
        conf: dict,
        data_period: str | None = None,
    ) -> dict:
        limiter.set_label("report/range")
        cost_field = conf["cost_field"]
        params = {
            "advertiser_id": advertiser_id,
            "data_topic": conf["data_topic"],
            # 默认跟随业务分区；显式传入时用于历史冷备（如 UNI_DATA），不污染默认口径
            "data_period": data_period or settings.report_data_period,
            "dimensions": json.dumps([]),
            "metrics": json.dumps([cost_field] + COMMON_METRICS),
            "filters": json.dumps([]),
            "order_by": json.dumps([{"type": 2, "field": cost_field}]),
            "start_time": f"{start_date.isoformat()} 00:00:00",
            "end_time": f"{end_date.isoformat()} 23:59:59",
        }
        url = f"{settings.qc_api_base}{UNI_PROMOTION_DATA_PATH}?{urllib.parse.urlencode(params)}"

        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url,
                    headers={"Access-Token": self.access_token, "Content-Type": "application/json"},
                )
                with limiter.open_url(request, timeout=20) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    rows = (body.get("data") or {}).get("rows") or []
                    if not rows:
                        return {
                            "status": SourceStatus.EMPTY,
                            "code": 0,
                            "message": f"{promotion_scope} 口径统计周期内无数据",
                        }
                    return {
                        "status": SourceStatus.OK,
                        "data": _scope_metrics(rows[0].get("metrics") or {}, conf),
                        "code": 0,
                    }
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无账户权限",
                    }
                last_error = (
                    f"{promotion_scope} 区间汇总返回 code={code} message={body.get('message')}"
                )
                if code in (40000, 50000):
                    return {"status": SourceStatus.ERROR, "code": code, "message": last_error}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    # ---------- 报表契约自检（config/get） ----------
    def fetch_scope_summary(
        self,
        advertiser_id: str,
        start_date: date,
        end_date: date,
        data_period: str,
        promotion_scope: str,
    ) -> dict:
        """按显式 data_period 取单个口径的区间汇总（P1-4 历史冷备同步专用）。

        与 fetch_range_summary 的区别：
        - 不读 settings.report_data_period，由调用方指定分区（冷备固定写 UNI_DATA）；
        - 不写区间缓存，避免冷备请求挤占默认口径的缓存位；
        - 只做一次范围校验外的原样回传，业务合计仍由调用方决定是否使用。
        """
        conf = SCOPES.get(promotion_scope)
        if not conf:
            return {
                "status": SourceStatus.ERROR,
                "code": None,
                "message": f"不支持的口径：{promotion_scope}",
            }
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "code": None, "message": "缺少千川 access_token"}
        return self._request_range_scope(
            advertiser_id, start_date, end_date, promotion_scope, conf, data_period=data_period
        )

    def fetch_report_config(self, advertiser_id: str, data_topic: str) -> dict:
        """按 data_topic 读取官方字段声明（metrics / dimensions / query_limit）。

        官方文档（获取千川数据报表-可用维度和指标，2026-12-19 核对）：
        - 路径 GET /open_api/v1.0/qianchuan/report/uni_promotion/config/get/
        - 必填 advertiser_id（number）+ data_topics（string[]，数组，不是 data_topic）；
        - Curl 示例 `--data-urlencode "data_topics=[\\"DATA_TOPICS\\"]"`，即按 JSON 数组字符串传；
        - 返回 data.custom_config_datas[]，每条按 data_topic 分块给出 metrics / dimensions / query_limit。
        之前传的是 `data_topic`（单数、裸字符串），平台直接 40000 报 data_topics 缺失，
        四个 topic 全部拿不到声明，自检面板才会显示 metrics 0 / dimensions 0。

        这里一次只传一个 topic：某项参数出错时只让该项失败，其余三项仍能按实际结果统计。

        只做自检：原样返回上游声明，不做字段猜测、不造假数据；
        无 token / 无 advertiser_id / 接口报错一律归一化成 SourceStatus，
        由调用方决定展示为「不可用」，不抛异常。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "code": None, "message": "缺少千川 access_token"}
        if not advertiser_id:
            return {"status": SourceStatus.ERROR, "code": None, "message": "缺少 advertiser_id"}
        if not data_topic:
            return {"status": SourceStatus.ERROR, "code": None, "message": "缺少 data_topic"}
        return self._get_api(
            UNI_PROMOTION_CONFIG_PATH,
            {
                "advertiser_id": advertiser_id,
                # data_topics 是 string[]：urlencode 不会把 Python list 序列化成 JSON 数组，
                # 必须显式 dumps，否则会传成 "['TOPIC']" 这种非法格式
                "data_topics": json.dumps([data_topic], ensure_ascii=False),
            },
        )

    # ---------- 品牌投放消耗 ----------
    def fetch_brand_cost(self, advertiser_id: str, start_date: date, end_date: date) -> dict:
        """品牌投放消耗（账户级）= 品牌计划报表全部计划 stat_cost 之和。

        接口：qianchuan/brand/report/ad/get，参数用 start_date/end_date（YYYY-MM-DD）；
        filtering.marketing_goal 必填且只能传 ALL / LIVE_PROM_GOODS / VIDEO_PROM_GOODS，
        传 BRAND 会报参数错误；返回为计划维度（ad_id + stat_cost），账户级必须翻页求和。
        代理商口径 agent/adv/brand/list/query 返回 40002，不走。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}

        today = date.today()
        end_date = min(end_date, today)
        start_date = max(start_date, today - timedelta(days=SUMMARY_MAX_LOOKBACK_DAYS))
        if start_date > end_date:
            return {"status": SourceStatus.EMPTY, "code": 0, "message": "统计周期没有可查询的日期"}

        cache_key = ("brand", advertiser_id, start_date.isoformat(), end_date.isoformat())
        cached = _range_cache_get(_BRAND_COST_CACHE, cache_key)
        if cached is not None:
            return cached

        total = 0.0
        pages = 0
        saw_rows = False
        saw_field = False
        for window_start, window_end in _split_date_windows(
            start_date, end_date, BRAND_MAX_SPAN_DAYS
        ):
            page = 1
            while page <= BRAND_MAX_PAGES:
                result = self._get_api(
                    BRAND_REPORT_PATH,
                    {
                        "advertiser_id": advertiser_id,
                        "start_date": window_start.isoformat(),
                        "end_date": window_end.isoformat(),
                        "fields": json.dumps(["stat_cost"]),
                        "filtering": json.dumps({"marketing_goal": "ALL"}),
                        "page": page,
                        "page_size": BRAND_PAGE_SIZE,
                    },
                )
                if result["status"] != SourceStatus.OK:
                    payload = {
                        "status": result["status"],
                        "code": result.get("code"),
                        "message": result.get("message") or "品牌投放报表拉取失败",
                    }
                    _range_cache_set(_BRAND_COST_CACHE, cache_key, payload, error=True)
                    return payload

                data = result["data"]
                rows = [item for item in (data.get("list") or []) if isinstance(item, dict)]
                pages += 1
                if rows:
                    saw_rows = True
                for row in rows:
                    value = row.get("stat_cost")
                    if value is None:
                        continue
                    saw_field = True
                    try:
                        total += float(value)
                    except (TypeError, ValueError):
                        continue

                page_info = data.get("page_info") or {}
                total_page = page_info.get("total_page")
                if isinstance(total_page, int) and page >= total_page:
                    break
                if len(rows) < BRAND_PAGE_SIZE:
                    break
                page += 1

        if saw_rows and not saw_field:
            payload = {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "品牌投放报表返回了计划行但缺少 stat_cost 字段",
            }
            _range_cache_set(
                _BRAND_COST_CACHE, cache_key, payload, ttl=BRAND_CACHE_TTL_SECONDS
            )
            return payload

        payload = {
            "status": SourceStatus.OK,
            "code": 0,
            "message": "",
            "data": {"cost": total, "pages": pages},
        }
        _range_cache_set(_BRAND_COST_CACHE, cache_key, payload, ttl=BRAND_CACHE_TTL_SECONDS)
        return payload

    # ---------- 投放状态 ----------
    def fetch_delivery_status(self, advertiser_id: str) -> dict:
        """读取直播全域计划的官方投放状态。

        口径：uni_promotion/list + adlab_scene=OVERALL_PROJECT + 今日时间窗。
        只返回 status 原文，不推断开播情况（LIVE_ROOM_OFF 除外，它本身表达未开播）。
        账户下有多条直播计划时，这里只挑一条代表计划用于展示；
        需要「全部计划」的场景（在投任务汇总）请用 _fetch_live_plan_list。
        展示口径用 strict=False：能取多少用多少，不因第二页失败而整块不可用。
        """
        result = self._fetch_live_plan_list(advertiser_id, strict=False)
        if result["status"] != SourceStatus.OK:
            return {key: value for key, value in result.items() if key != "plans"}
        return {"status": SourceStatus.OK, "data": _pick_delivery_plan(result["plans"])}

    def _fetch_live_plan_list(self, advertiser_id: str, strict: bool = True) -> dict:
        """分页拉全今日直播全域计划（uni_promotion/list + OVERALL_PROJECT，page_size=50）。

        返回 {"status", "plans"[], "partial"?, "message"?}：
        - 全部页取完：OK + 完整 plans；
        - strict=True（在投任务汇总口径）：任一页失败或翻页超过上限 → ERROR + partial=True，
          并带回已取部分，调用方必须按「不可信」处理，不能把部分集合当完整（不得静默截断）；
        - strict=False（展示口径）：能取多少用多少，OK + partial=True 并在 message 说明；
          一条都没取到则回 ERROR，避免界面显示成「今日没有计划」；
        - 今日确实没有计划：EMPTY。
        计划 ID 在 ad_info.id；平台没有「一个抖音号只有一条直播计划」的约束。
        """
        if not self.access_token:
            return {
                "status": SourceStatus.ERROR,
                "message": "缺少千川 access_token",
                "plans": [],
            }

        today = date.today()
        plans: list[dict] = []
        partial = False
        message = ""
        for page in range(1, PRODUCT_PLAN_MAX_PAGES + 1):
            result = self._request_live_plan_page(advertiser_id, today, page)
            if result["status"] != SourceStatus.OK:
                partial = True
                message = (
                    f"直播计划第 {page} 页取数失败："
                    f"{result.get('message') or '接口不可用'}"
                )
                break
            ads = result["plans"]
            plans.extend(ads)
            if len(ads) < PRODUCT_PLAN_PAGE_SIZE:
                break
        else:
            # 翻满上限仍是整页：可能还有下一页，按不完整处理（宁可阻断也不能少算）
            partial = True
            message = (
                f"直播计划翻页超过 {PRODUCT_PLAN_MAX_PAGES} 页，结果可能不完整"
            )

        if partial:
            if strict:
                return {
                    "status": SourceStatus.ERROR,
                    "partial": True,
                    "plans": plans,
                    "message": (
                        f"{message}（已取 {len(plans)} 条计划，结果不完整，"
                        "不能据此判断在投任务数）"
                    ),
                }
            if not plans:
                return {"status": SourceStatus.ERROR, "partial": True, "plans": [], "message": message}
            return {"status": SourceStatus.OK, "partial": True, "plans": plans, "message": message}

        if not plans:
            return {
                "status": SourceStatus.EMPTY,
                "message": "今日无直播全域计划（adlab_scene=OVERALL_PROJECT）",
                "plans": [],
            }
        return {"status": SourceStatus.OK, "plans": plans}

    def _request_live_plan_page(
        self, advertiser_id: str, day: date, page: int
    ) -> dict:
        """直播计划列表单页请求（uni_promotion/list，带重试与错误归一化）。"""
        limiter.set_label("uni_promotion/list")
        params = {
            "advertiser_id": advertiser_id,
            "marketing_goal": "LIVE_PROM_GOODS",
            "adlab_scene": "OVERALL_PROJECT",  # 不传只会查到 UNI_PROJECT，直播计划恒 0
            "start_time": f"{day.isoformat()} 00:00:00",
            "end_time": f"{day.isoformat()} 23:59:59",
            "page": page,
            "page_size": PRODUCT_PLAN_PAGE_SIZE,
        }
        url = f"{settings.qc_api_base}{UNI_PROMOTION_LIST_PATH}?{urllib.parse.urlencode(params)}"

        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url, headers={"Access-Token": self.access_token}
                )
                with limiter.open_url(
                    request, timeout=20, account=advertiser_id
                ) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    limiter.note_ok()
                    ads = (body.get("data") or {}).get("ad_list") or []
                    return {
                        "status": SourceStatus.OK,
                        "plans": [item for item in ads if isinstance(item, dict)],
                    }
                if code == RATE_LIMIT_CODE:
                    limiter.note_rate_limited()
                    last_error = "40100 系统请求频率超限（已全局降速）"
                    continue
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无账户权限",
                    }
                last_error = f"投放状态返回 code={code} message={body.get('message')}"
                if code in (40000, 50000):
                    return {"status": SourceStatus.ERROR, "code": code, "message": last_error}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    # ---------- 商品计划列表 ----------
    def fetch_product_plans(
        self, advertiser_id: str, stat_date: date | None = None, refresh: bool = False
    ) -> dict:
        """拉取账户下全部商品全域计划（VIDEO_PROM_GOODS + OVERALL_PROJECT + 今日窗口）。

        返回 data.plans：计划名/预算/ROI目标/投放状态/在投情况/商品数，按页拉全，
        避免只取第一页导致「一账户多条计划」列不全。
        refresh=True 时跳过 60s 读缓存，供写操作前的强刷校验使用。
        任一页失败或翻满上限仍未短页 → ERROR + partial=True（带回已取部分），
        视为结果不完整；不得静默截断成「只有前几页」的计划集合。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}

        day = stat_date or date.today()
        plans: list[dict] = []
        partial = False
        message = ""
        for page in range(1, PRODUCT_PLAN_MAX_PAGES + 1):
            result = self._get_api(
                UNI_PROMOTION_LIST_PATH,
                {
                    "advertiser_id": advertiser_id,
                    "marketing_goal": "VIDEO_PROM_GOODS",
                    "adlab_scene": "OVERALL_PROJECT",
                    "start_time": f"{day.isoformat()} 00:00:00",
                    "end_time": f"{day.isoformat()} 23:59:59",
                    "page": page,
                    "page_size": PRODUCT_PLAN_PAGE_SIZE,
                },
                ttl=0 if refresh else 60,
            )
            if result["status"] != SourceStatus.OK:
                partial = True
                message = (
                    f"商品计划第 {page} 页取数失败："
                    f"{result.get('message') or '接口不可用'}"
                )
                break
            ads = result["data"].get("ad_list") or []
            plans.extend(_normalize_product_plan(item) for item in ads if isinstance(item, dict))
            if len(ads) < PRODUCT_PLAN_PAGE_SIZE:
                break
        else:
            partial = True
            message = (
                f"商品计划翻页超过 {PRODUCT_PLAN_MAX_PAGES} 页，结果可能不完整"
            )

        if partial:
            return {
                "status": SourceStatus.ERROR,
                "partial": True,
                "message": (
                    f"{message}（已取 {len(plans)} 条计划，结果不完整，"
                    "不能据此判断在投任务数）"
                ),
                "data": {"plans": plans},
            }

        if not plans:
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "今日无商品全域计划（adlab_scene=OVERALL_PROJECT）",
            }
        return {"status": SourceStatus.OK, "data": {"plans": plans}}

    # ---------- 授权抖音号 ----------
    def fetch_aweme_authorized(self, advertiser_id: str) -> dict:
        """拉千川账户下授权抖音号（本店 + 达人），新建计划选择投放抖音号用。"""
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        items: list[dict] = []
        for page in range(1, 6):
            result = self._get_api(
                AWEME_AUTHORIZED_PATH,
                {"advertiser_id": advertiser_id, "page": page, "page_size": 50},
                ttl=300,
            )
            if result["status"] != SourceStatus.OK:
                if items:
                    break
                return result
            awemes = result.get("data", {}).get("aweme_id_list") or []
            items.extend(a for a in awemes if isinstance(a, dict))
            if len(awemes) < 50:
                break
        if not items:
            return {"status": SourceStatus.EMPTY, "code": 0, "message": "无授权抖音号"}
        awemes = [
            {
                "awemeId": str(a.get("aweme_id") or ""),
                "name": str(a.get("aweme_name") or ""),
                "avatar": str(a.get("aweme_avatar") or ""),
                "showId": str(a.get("aweme_show_id") or ""),
                "status": str(a.get("aweme_status") or ""),
                "bindTypes": [str(b) for b in (a.get("bind_type") or [])],
            }
            for a in items
            if a.get("aweme_id")
        ]
        return {"status": SourceStatus.OK, "data": {"awemes": awemes}}

    # ---------- 直播计划 ----------
    def fetch_live_plans(self, advertiser_id: str, stat_date: date | None = None) -> dict:
        """拉取账户下全部直播全域计划（LIVE_PROM_GOODS + OVERALL_PROJECT + 今日窗口）。"""
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}

        day = stat_date or date.today()
        plans: list[dict] = []
        for page in range(1, PRODUCT_PLAN_MAX_PAGES + 1):
            result = self._get_api(
                UNI_PROMOTION_LIST_PATH,
                {
                    "advertiser_id": advertiser_id,
                    "marketing_goal": "LIVE_PROM_GOODS",
                    "adlab_scene": "OVERALL_PROJECT",
                    "start_time": f"{day.isoformat()} 00:00:00",
                    "end_time": f"{day.isoformat()} 23:59:59",
                    "page": page,
                    "page_size": PRODUCT_PLAN_PAGE_SIZE,
                },
                ttl=60,
            )
            if result["status"] != SourceStatus.OK:
                if plans:
                    break
                return result
            ads = result["data"].get("ad_list") or []
            plans.extend(_normalize_product_plan(item) for item in ads if isinstance(item, dict))
            if len(ads) < PRODUCT_PLAN_PAGE_SIZE:
                break

        if not plans:
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "今日无直播全域计划（adlab_scene=OVERALL_PROJECT）",
            }
        return {"status": SourceStatus.OK, "data": {"plans": plans}}

    def fetch_room_material(
        self, advertiser_id: str, ad_id: str, max_wait: float | None = None
    ) -> dict:
        """取计划绑定的直播间画面素材（material_type=LIVE_ROOM）。"""
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        result = self._get_api(
            ROOM_MATERIAL_PATH,
            {
                "advertiser_id": advertiser_id,
                "ad_id": ad_id,
                "marketing_goal": "LIVE_PROM_GOODS",
                "filtering": json.dumps({"material_type": "LIVE_ROOM"}),
                "page": 1,
                "page_size": 20,
            },
            max_wait=max_wait,
        )
        if result["status"] != SourceStatus.OK:
            return result
        infos = (result["data"] or {}).get("ad_material_infos") or []
        if not infos:
            return {"status": SourceStatus.EMPTY, "code": 0, "message": "计划未返回直播间画面素材"}
        material = (infos[0].get("material_info") or {}).get("room_material") or {}
        return {
            "status": SourceStatus.OK,
            "data": {
                "roomMaterialId": str(material.get("material_id") or ""),
                "avatar": material.get("aweme_avatar") or "",
                "anchorName": material.get("aweme_name") or "",
            },
        }

    # ---------- 调控任务列表 ----------
    def fetch_control_tasks(
        self,
        advertiser_id: str,
        plan_id: str | None,
        marketing_goal: str,
        scene: str = "",
        include_inactive: bool = False,
        only_disabled: bool = False,
        include_disabled: bool = True,
        max_wait: float | None = None,
    ) -> dict:
        """拉取某条全域计划下的调控任务。

        scene 官方仅支持 MATERIAL_ADD_BUDGET（素材追投）/ SMART_BOOST（一键起量）；
        不传则两者都查。

        ad_id 必填（P0-5 前提已被数据口径否证）：平台 control_task/list 没有
        「账户/抖音号维度」的任务列表，不传 ad_id 的请求不是合法口径。因此 plan_id
        为空时直接返回 ERROR，由调用方按计划集合逐条查询后自行汇总（见
        count_active_control_tasks / list_control_task_plan_ids）。

        默认口径：只返回当前调控中（task_status=PROCESSING）的任务，不限创建时间。
        控成本追投的 duration 是 87672 这类长期占位值，创建时间可能很早，按创建时间
        过滤会把仍在投的任务漏掉；暂停/结束/删除等非投放态不属于在投列表。
        include_inactive=True 仅供需要非在投任务的场景（任务编辑恢复、素材追投状态
        回查）使用，此时额外并入近 7 天创建的任务。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        if marketing_goal not in ("LIVE_PROM_GOODS", "VIDEO_PROM_GOODS"):
            return {
                "status": SourceStatus.ERROR,
                "message": "marketing_goal 需为 LIVE_PROM_GOODS 或 VIDEO_PROM_GOODS",
            }
        if not str(plan_id or "").strip():
            # 不做「不传 ad_id 按账户查」：平台无此口径，静默降级会返回空列表被当成「没有任务」
            return {
                "status": SourceStatus.ERROR,
                "message": "control_task/list 的 ad_id 必填：请传入计划 ID 后再查询调控任务",
            }
        scenes = [scene] if scene in CONTROL_SCENES else list(CONTROL_SCENES)
        today = date.today()
        tasks: dict[str, dict] = {}
        messages: list[str] = []
        # 交互式读路径的总等待预算：三段查询（近7天/DISABLE/在投）共用，
        # 避免每段各自等一遍接口冷却，把前端超时打满。
        deadline = time.monotonic() + max_wait if max_wait is not None else None

        def _wait_budget() -> float | None:
            if deadline is None:
                return None
            return max(0.0, deadline - time.monotonic())

        for item_scene in scenes:
            base = {
                "advertiser_id": advertiser_id,
                "marketing_goal": marketing_goal,
                "scene": item_scene,
                "start_time": f"{today.isoformat()} 00:00:00",
                "end_time": f"{today.isoformat()} 23:59:59",
            }
            # ad_id 必填：fetch_control_tasks 入口已拒绝空计划 ID（平台无账户维度列表）
            base["ad_id"] = plan_id
            rows: list[dict] = []
            if include_inactive:
                if not only_disabled:
                    # 近 7 天：列表用于人工查看最近调控记录（仅编辑/状态回查场景）
                    recent = self._fetch_task_pages(
                        base,
                        {
                            "create_start_time": (today - timedelta(days=6)).isoformat(),
                            "create_end_time": today.isoformat(),
                        },
                        max_wait=_wait_budget(),
                    )
                    if recent["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                        messages.append(recent["message"])
                    rows.extend(recent.get("rows") or [])
                # 已暂停的长期任务创建时间可能早于 7 天，必须按 DISABLE 状态补查，
                # 否则暂停后无法回查到该任务（恢复/删除都会报「未找到」）
                if include_disabled:
                    disabled = self._fetch_task_pages(
                        base, {"task_status": "DISABLE"}, max_wait=_wait_budget()
                    )
                    if disabled["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                        messages.append(disabled.get("message") or "暂停任务拉取失败")
                    rows.extend(disabled.get("rows") or [])
            if not only_disabled:
                # 调控中：按状态筛选，不限创建时间
                active = self._fetch_task_pages(
                    base, {"task_status": CONTROL_TASK_ACTIVE}, max_wait=_wait_budget()
                )
                if active["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                    messages.append(active["message"])
                rows.extend(active.get("rows") or [])
            for task in rows:
                item = _normalize_control_task(task, item_scene)
                if item["taskId"]:
                    tasks[item["taskId"]] = item

        if not tasks:
            default_message = (
                "该计划近 7 天无调控任务" if include_inactive else "该计划当前没有调控中的任务"
            )
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "；".join(messages) or default_message,
                # EMPTY 也可能是「部分场景拉取失败、其余确实为空」，
                # partial 必须一并回传，调用方不得把不完整结果当「没有任务」
                "data": {"items": [], "activeCount": 0, "partial": bool(messages), "messages": messages},
            }
        items = sorted(
            tasks.values(),
            key=lambda item: (item["active"], item["createTime"]),
            reverse=True,
        )
        return {
            "status": SourceStatus.OK,
            "data": {
                "items": items,
                "activeCount": sum(1 for item in items if item["active"]),
                # 有分页/场景失败时 items 可能不完整，调用方不得据此判定任务「消失」
                "partial": bool(messages),
                # 失败原因回传给交互式读路径，冷却/等待超预算时据此降级或明确报错
                "messages": messages,
            },
        }

    def list_control_task_plan_ids(
        self, advertiser_id: str, marketing_goal: str
    ) -> tuple[list[str], str]:
        """取本账户（=同一抖音号）下需要汇总调控任务的计划 ID 集合。

        control_task/list 的 ad_id 必填，平台没有账户维度任务列表，
        所以「账户在投任务数」只能在客户端逐计划查询后求和。

        返回 (plan_ids, error)：
        - 直播：今日该抖音号下的**全部**直播全域计划（uni_promotion/list + OVERALL_PROJECT）；
          平台接口没有「一个抖音号只能有一条直播计划」的字段/状态约束可依，客户端不假设唯一，
          有多条就逐条汇总（若平台实际只允许一条，结果与只取主计划一致）；
        - 商品：账户下全部商品全域计划；
        - 今日无对应计划：([], "")，即确实没有可挂任务的计划，不是取数失败；
        - 计划列表取数失败：([], 原因)，调用方必须按「不可信」处理，不能当 0 个放行。
        """
        if marketing_goal == "LIVE_PROM_GOODS":
            result = self._fetch_live_plan_list(advertiser_id)
            if result["status"] == SourceStatus.EMPTY:
                return [], ""
            if result["status"] != SourceStatus.OK:
                return [], result.get("message") or "直播计划列表取数失败"
            plan_ids: list[str] = []
            for item in result.get("plans") or []:
                if not isinstance(item, dict):
                    continue
                plan_id = str((item.get("ad_info") or {}).get("id") or "")
                if plan_id and plan_id not in plan_ids:
                    plan_ids.append(plan_id)
            return plan_ids, ""
        result = self.fetch_product_plans(advertiser_id, refresh=True)
        if result["status"] == SourceStatus.EMPTY:
            return [], ""
        if result["status"] != SourceStatus.OK:
            return [], result.get("message") or "商品计划列表取数失败"
        plans = (result.get("data") or {}).get("plans") or []
        return [
            str(item.get("planId"))
            for item in plans
            if isinstance(item, dict) and item.get("planId")
        ], ""

    def count_active_control_tasks(
        self,
        advertiser_id: str,
        marketing_goal: str,
        plan_ids: list[str] | None = None,
        max_wait: float | None = None,
    ) -> tuple[int | None, bool, str]:
        """统计本账户（同一抖音号）下在投（PROCESSING）调控任务数：逐计划查询后求和。

        P0-5 前提已被否证：control_task/list 的 ad_id 必填，平台没有账户/抖音号维度的
        任务列表，所以「账户在投任务数」只能由客户端遍历同抖音号下的计划集合求和。
        plan_ids 由调用方传入（它通常已查过计划列表）；不传则内部解析。

        返回 (count, partial, message)：
        - 完整成功：(任务数, False, "")；
        - 部分计划失败但已拿到部分计数：(已计数, True, 原因)，状态应为「不可信」；
        - 全部失败：(None, True, 原因)。
        partial=True 时调用方不得当作完整计数放行（也不得当作 0）。
        """
        if not self.access_token:
            return None, True, "缺少千川 access_token"
        if marketing_goal not in ("LIVE_PROM_GOODS", "VIDEO_PROM_GOODS"):
            return None, True, "marketing_goal 需为 LIVE_PROM_GOODS 或 VIDEO_PROM_GOODS"
        if plan_ids is None:
            plan_ids, plan_error = self.list_control_task_plan_ids(advertiser_id, marketing_goal)
            if plan_error:
                return None, True, plan_error
        plan_ids = [str(item) for item in (plan_ids or []) if str(item or "").strip()]
        if not plan_ids:
            # 今日没有可挂任务的计划：0 条是可信结果，不算 partial
            return 0, False, ""

        today = date.today()
        deadline = time.monotonic() + max_wait if max_wait is not None else None
        task_keys: set[str] = set()
        messages: list[str] = []
        ok_queries = 0
        for plan_id in plan_ids:
            for item_scene in CONTROL_SCENES:
                page_wait = None
                if deadline is not None:
                    page_wait = max(0.0, deadline - time.monotonic())
                # strict=True：翻页超过上限视为结果不完整，宁可报错也不能少算
                result = self._fetch_task_pages(
                    {
                        "advertiser_id": advertiser_id,
                        "marketing_goal": marketing_goal,
                        "scene": item_scene,
                        # ad_id 必填：按计划逐条查，客户端汇总
                        "ad_id": plan_id,
                        "start_time": f"{today.isoformat()} 00:00:00",
                        "end_time": f"{today.isoformat()} 23:59:59",
                    },
                    {"task_status": CONTROL_TASK_ACTIVE},
                    strict=True,
                    max_wait=page_wait,
                )
                if result["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                    messages.append(
                        f"计划 {plan_id} {item_scene}："
                        f"{result.get('message') or '在投任务拉取失败'}"
                    )
                    continue
                ok_queries += 1
                for index, task in enumerate(result.get("rows") or []):
                    task_key = str(task.get("id") or task.get("task_id") or "")
                    task_keys.add(task_key or f"{plan_id}:{item_scene}:{index}")
        if messages:
            # 一条都没查成功 → 完全没有可信计数；查到一部分 → 回部分计数但标记不可信
            count = len(task_keys) if ok_queries else None
            return count, True, "；".join(messages)
        return len(task_keys), False, ""

    def fetch_control_tasks_with_metrics(
        self,
        advertiser_id: str,
        plan_id: str,
        marketing_goal: str,
        include_inactive: bool = False,
        max_wait: float | None = None,
        start_time: str = "",
        end_time: str = "",
    ) -> dict:
        """查某条计划下的调控任务，并带任务级调控指标。

        与 fetch_control_tasks 的区别：
        - 默认只查 PROCESSING（大屏二级页只关心在投任务）；
        - 传 fields，拿回 metrics（调控消耗 / 成交 / 净成交 / ROI）；
        - 指标是任务口径（精确值）；素材级没有任务归属，调用方需按时间窗近似。

        include_inactive=True 时额外并入近 7 天创建的任务（含 DISABLE / 结束态），
        供「可恢复任务」池按审计记录过滤；状态真伪仍由调用方判定。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        today = date.today()
        # 显式窗口优先：面板把统计窗口写死后传入，避免接口默认「今日」与后台对不上。
        window_start = start_time or f"{today.isoformat()} 00:00:00"
        window_end = end_time or f"{today.isoformat()} 23:59:59"

        def _pull_scene(item_scene: str) -> tuple[list[dict], list[str]]:
            base = {
                "advertiser_id": advertiser_id,
                "marketing_goal": marketing_goal,
                "ad_id": plan_id,
                "scene": item_scene,
                "start_time": window_start,
                "end_time": window_end,
                "fields": json.dumps(CONTROL_TASK_METRIC_FIELDS),
            }
            rows: list[dict] = []
            scene_messages: list[str] = []
            if include_inactive:
                recent = self._fetch_task_pages(
                    base,
                    {
                        "create_start_time": (today - timedelta(days=6)).isoformat(),
                        "create_end_time": today.isoformat(),
                    },
                    max_wait=max_wait,
                )
                if recent["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                    scene_messages.append(recent.get("message") or "调控任务拉取失败")
                rows.extend(recent.get("rows") or [])
                # 长期任务创建时间可能早于 7 天，暂停后只能靠 DISABLE 状态补查
                disabled = self._fetch_task_pages(
                    base, {"task_status": "DISABLE"}, max_wait=max_wait
                )
                if disabled["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                    scene_messages.append(disabled.get("message") or "暂停任务拉取失败")
                rows.extend(disabled.get("rows") or [])
            active = self._fetch_task_pages(
                base, {"task_status": CONTROL_TASK_ACTIVE}, max_wait=max_wait
            )
            if active["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                scene_messages.append(active.get("message") or "调控任务拉取失败")
            rows.extend(active.get("rows") or [])
            scene_items: list[dict] = []
            for task in rows:
                item = _normalize_control_task(task, item_scene)
                if not item["taskId"]:
                    continue
                item["metrics"] = task.get("metrics") or {}
                # 注意：room_info.material_id 不是任务实际使用的 LIVE_ROOM 素材 ID
                # （实测两者不等），画面追投判定需另查计划级 LIVE_ROOM 素材。
                scene_items.append(item)
            return scene_items, scene_messages

        # 两个 scene 相互独立，并发查询，避免串行等待两次上游往返
        with ThreadPoolExecutor(max_workers=len(CONTROL_SCENES)) as pool:
            scene_results = list(pool.map(_pull_scene, CONTROL_SCENES))
        items: list[dict] = []
        messages: list[str] = []
        for scene_items, scene_messages in scene_results:
            items.extend(scene_items)
            messages.extend(scene_messages)
        # 近 7 天窗口与「调控中」查询可能有重叠，按 taskId 去重（后到的调控中结果覆盖）
        deduped: dict[str, dict] = {}
        for item in items:
            deduped[str(item["taskId"])] = item
        items = list(deduped.values())
        if not items:
            return {
                "status": SourceStatus.EMPTY,
                "code": 0,
                "message": "；".join(dict.fromkeys(messages))
                or "该计划当前没有调控中的任务",
            }
        return {"status": SourceStatus.OK, "data": {"items": items}}

    def fetch_control_task_hour_costs(
        self,
        advertiser_id: str,
        plan_id: str,
        marketing_goal: str,
        hour_windows: list[tuple[str, str, str]],
        create_start_time: str = "",
        create_end_time: str = "",
        max_wait: float | None = None,
    ) -> dict:
        """按显式小时窗口查每个调控任务的调控消耗（窗口内增量）。

        hour_windows: [(hour_key, start_time, end_time), ...]，时间均为北京时间字符串；
        start_time/end_time 必须由调用方显式传入，不使用隐式「今日」默认。
        任务查询用 create_start_time 限定创建范围，避免平台扫描全量历史。

        返回 data.costs: {hour_key: {taskId: cost}}，data.errors: 失败原因列表。
        任一窗口失败都返回 ERROR，调用方不得用空值冒充真实值。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        if not hour_windows:
            return {"status": SourceStatus.OK, "data": {"costs": {}, "errors": []}}

        deadline = time.monotonic() + max_wait if max_wait is not None else None

        def _remaining() -> float | None:
            return None if deadline is None else max(0.0, deadline - time.monotonic())

        def _pull(args: tuple[str, str, str]) -> tuple[str, dict[str, float], str]:
            hour_key, start_time, end_time = args
            costs: dict[str, float] = {}
            errors: list[str] = []
            for scene in CONTROL_SCENES:
                filtering = {"task_status": CONTROL_TASK_ACTIVE}
                if create_start_time:
                    filtering["create_start_time"] = create_start_time
                if create_end_time:
                    filtering["create_end_time"] = create_end_time
                result = self._fetch_task_pages(
                    {
                        "advertiser_id": advertiser_id,
                        "marketing_goal": marketing_goal,
                        "ad_id": plan_id,
                        "scene": scene,
                        "start_time": start_time,
                        "end_time": end_time,
                        "fields": json.dumps(CONTROL_TASK_HOURLY_FIELDS),
                    },
                    filtering,
                    max_wait=_remaining(),
                )
                if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
                    errors.append(
                        f"{hour_key} {scene}：{result.get('message') or '调控任务小时消耗拉取失败'}"
                    )
                    continue
                for task in result.get("rows") or []:
                    task_id = str(task.get("id") or "")
                    if not task_id:
                        continue
                    value = _metric_value(
                        task.get("metrics") or {}, CONTROL_TASK_HOURLY_FIELDS[0]
                    )
                    if value is not None:
                        costs[task_id] = costs.get(task_id, 0.0) + value
            return hour_key, costs, "；".join(errors)

        # 2 路并发：小时相互独立，但控制并发避免把接口总频控顶出来
        by_hour: dict[str, dict[str, float]] = {}
        errors: list[str] = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            for hour_key, costs, error in pool.map(_pull, hour_windows):
                by_hour[hour_key] = costs
                if error:
                    errors.append(error)
        if errors:
            return {
                "status": SourceStatus.ERROR,
                "message": "；".join(dict.fromkeys(errors)),
                "data": {"costs": by_hour, "errors": errors},
            }
        return {"status": SourceStatus.OK, "data": {"costs": by_hour, "errors": []}}

    # ---------- 人群定向候选数据 ----------
    def get_country_regions(self, advertiser_id: str) -> dict:
        """查询国家/区域码（人群定向地域下钻的根节点）。"""
        return self._get_api(
            "/open_api/2/tools/country/info/",
            {"advertiser_id": int(advertiser_id), "language": "ZH_CN"},
        )

    def get_admin_regions(
        self, advertiser_id: str, codes: list[str], sub_district: str = "NONE"
    ) -> dict:
        """查询行政信息：codes 为上级编码，sub_district 控制展开层级。"""
        return self._get_api(
            "/open_api/2/tools/admin/info/",
            {
                "advertiser_id": int(advertiser_id),
                "codes": json.dumps(codes),
                "language": "ZH_CN",
                "sub_district": sub_district,
                "version": "V2_3_2",
            },
        )

    def get_aweme_categories(self, advertiser_id: str, behaviors: list[str] | None = None) -> dict:
        """查询抖音达人三级类目树。"""
        params = {"advertiser_id": int(advertiser_id)}
        if behaviors:
            params["behaviors"] = json.dumps(behaviors)
        return self._get_api("/open_api/2/tools/aweme_multi_level_category/get/", params)

    def search_aweme_authors(
        self, advertiser_id: str, keyword: str, behaviors: list[str] | None = None
    ) -> dict:
        """按关键词搜索抖音达人（返回 label_id/author_name 等）。"""
        params = {"advertiser_id": int(advertiser_id), "query_word": keyword}
        if behaviors:
            params["behaviors"] = json.dumps(behaviors)
        return self._get_api("/open_api/2/tools/aweme_info_search/", params)

    def get_aweme_category_authors(
        self, advertiser_id: str, category_id: int, behaviors: list[str] | None = None
    ) -> dict:
        """按抖音类目 id 取推荐达人。"""
        params = {"advertiser_id": int(advertiser_id), "category_id": int(category_id)}
        if behaviors:
            params["behaviors"] = json.dumps(behaviors)
        return self._get_api("/open_api/2/tools/aweme_category_top_author/get/", params)

    # ---------- 调控任务写入 ----------
    def create_overall_video_plan(self, advertiser_id: str, payload: dict) -> dict:
        """新建乘方商品计划（overall_video/create）。

        payload 为契约 v1.1 §2.3 的请求体（不含 advertiser_id，由本方法统一补）。
        失败原样返回平台 code/message，不伪造成功；成功时归一化出 adId。
        """
        result = self._post_api(
            PRODUCT_OVERALL_VIDEO_CREATE_PATH,
            {"advertiser_id": int(advertiser_id), **payload},
        )
        if result["status"] != SourceStatus.OK:
            if result.get("code") == OVERALL_VIDEO_PERMISSION_DENIED_CODE:
                return {
                    **result,
                    "message": (
                        "应用未开通 overall_video/create 接口权限（"
                        f"{OVERALL_VIDEO_PERMISSION_DENIED_CODE}）：请在千川开放平台为应用申请"
                        "「乘方商品计划创编」权限后重试，本次未创建任何计划"
                    ),
                    "platformMessage": str(result.get("message") or ""),
                }
            return result
        data = result.get("data") or {}
        ad_id = data.get("ad_id") or data.get("id")
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {**data, "adId": str(ad_id) if ad_id else ""},
            "requestId": result.get("requestId", ""),
        }

    def create_product_plan(self, payload: dict) -> dict:
        """新建商品全域推广计划。payload 为官方 uni_aweme/ad/create 的原始 JSON 字段。

        product_ids 一次 1~30 个商品（预留批量）；返回创建出的计划 ad_id。
        """
        result = self._post_api(PRODUCT_PLAN_CREATE_PATH, payload)
        if result["status"] != SourceStatus.OK:
            return result
        data = result.get("data") or {}
        ad_id = data.get("ad_id") or data.get("id")
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {**data, "adId": str(ad_id) if ad_id else ""},
            "requestId": result.get("requestId", ""),
        }

    def create_control_task(self, payload: dict) -> dict:
        """创建调控任务。payload 为官方 create 接口的原始 JSON 字段。"""
        result = self._post_api(CONTROL_TASK_CREATE_PATH, payload)
        if result["status"] != SourceStatus.OK:
            if result["status"] == SourceStatus.ERROR:
                # 业务拒绝：统一文案，平台原文另存 platformMessage 供幂等判定/排查
                message, raw = normalize_control_error(result.get("code"), result.get("message"))
                return {**result, "message": message, "platformMessage": raw}
            return {**result, "platformMessage": str(result.get("message") or "")}
        data = result.get("data") or {}
        # 实测 create 应答的数据体是 {"id": 任务ID}；旧文档写作 task_id/control_task_id，三者都兼容
        task_id = data.get("id") or data.get("task_id") or data.get("control_task_id")
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {**data, "taskId": str(task_id) if task_id else ""},
            "requestId": result.get("requestId", ""),
        }

    def update_control_task(self, payload: dict) -> dict:
        """修改调控任务设置（名称/预算/ROI/出价/素材/时长）。"""
        return self._post_api(CONTROL_TASK_UPDATE_PATH, payload)

    def update_control_task_budget(self, advertiser_id: str, infos: list[dict]) -> dict:
        """批量修改调控预算：[{task_id, budget}]。"""
        return self._post_api(
            CONTROL_TASK_BUDGET_PATH,
            {"advertiser_id": int(advertiser_id), "update_budget_infos": infos},
        )

    def update_control_task_duration(self, advertiser_id: str, infos: list[dict]) -> dict:
        """批量修改调控时长：[{task_id, duration}]，单位小时。"""
        return self._post_api(
            CONTROL_TASK_DURATION_PATH,
            {"advertiser_id": int(advertiser_id), "update_duration_infos": infos},
        )

    def update_control_tasks_status(
        self, advertiser_id: str, task_ids: list[str], opt_type: str
    ) -> dict:
        """批量修改调控状态：DISABLE 手动结束 / PAUSE 暂停 / ENABLE 开启 / DELETE 删除。"""
        if opt_type not in ("DISABLE", "PAUSE", "ENABLE", "DELETE"):
            return {"status": SourceStatus.ERROR, "code": None, "message": "不支持的调控状态操作"}
        return self._post_api(
            CONTROL_TASK_STATUS_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "task_ids": [int(item) for item in task_ids],
                "opt_type": opt_type,
            },
        )

    def create_smart_boost(
        self,
        advertiser_id: str,
        ad_id: str,
        name: str,
        budget: float,
        duration: float,
    ) -> dict:
        """一键起量：scene=SMART_BOOST，探索目标固定「直播间购买」。"""
        return self.create_control_task(
            {
                "advertiser_id": int(advertiser_id),
                "ad_id": int(ad_id),
                "scene": "SMART_BOOST",
                "name": name,
                "budget": float(budget),
                "duration": float(duration),
                "external_action": SMART_BOOST_EXTERNAL_ACTION,
            }
        )

    def create_smart_control(self, advertiser_id: str, ad_id: str, budget: float) -> dict:
        """一键控量：只传预算，时长由平台固定为 0.5 小时（不传 duration）。"""
        return self._post_api(
            SMART_CONTROL_CREATE_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "ad_id": int(ad_id),
                "budget": float(budget),
            },
        )

    def update_smart_control_status(
        self, advertiser_id: str, ad_id: str, opt_type: str = "DISABLE"
    ) -> dict:
        """暂停一键控量：官方现状只接受 DISABLE（暂停即结束本次控量）。"""
        if opt_type != "DISABLE":
            return {
                "status": SourceStatus.ERROR,
                "code": None,
                "message": "一键控量只支持 DISABLE（暂停结束）",
            }
        return self._post_api(
            SMART_CONTROL_STATUS_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "ad_id": int(ad_id),
                "opt_type": "DISABLE",
            },
        )

    def update_plan_budget(self, advertiser_id: str, ad_id: str, budget: float) -> dict:
        """修改直播全域计划日预算：官方约束只有「单位元 / 最多两位小数」。"""
        result = self._post_api(
            PLAN_BUDGET_UPDATE_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "update_budget_infos": [{"ad_id": int(ad_id), "budget": float(budget)}],
            },
        )
        return _plan_update_result(result, "预算")

    def update_plan_roi2_goal(self, advertiser_id: str, ad_id: str, roi2_goal: float) -> dict:
        """修改直播全域控成本计划支付 ROI 目标：官方约束同样是「最多两位小数」。"""
        result = self._post_api(
            PLAN_ROI2_UPDATE_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "update_roi2_infos": [{"ad_id": int(ad_id), "roi2_goal": float(roi2_goal)}],
            },
        )
        return _plan_update_result(result, "ROI 目标")

    def update_plan_status(self, advertiser_id: str, ad_id: str, opt_status: str) -> dict:
        """开启 / 暂停全域推广计划（opt_status=ENABLE / DISABLE）。

        全店托管计划同样走该接口；DELETE 只对推商品计划开放，仍只在删除入口使用。
        """
        if opt_status not in ("ENABLE", "DISABLE"):
            return {"status": SourceStatus.ERROR, "message": "opt_status 只支持 ENABLE / DISABLE"}
        result = self._post_api(
            PLAN_STATUS_UPDATE_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "ad_ids": [int(ad_id)],
                "opt_status": opt_status,
            },
        )
        return _plan_update_result(result, "计划状态")

    def fetch_plan_detail(
        self, advertiser_id: str, ad_id: str, refresh: bool = False
    ) -> dict:
        """按 ad_id 取全域推广计划详情。

        全店托管计划不在 uni_promotion/list 返回里（list 只出商品自选），
        名称/预算/ROI目标/状态只能从这里补，避免计划表的这几列恒为空。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        result = self._get_api(
            PLAN_DETAIL_PATH,
            {"advertiser_id": advertiser_id, "ad_id": ad_id},
            ttl=0 if refresh else 60,
        )
        if result.get("status") != SourceStatus.OK:
            return result
        data = result.get("data") or {}
        delivery = data.get("delivery_setting") or {}
        return {
            "status": SourceStatus.OK,
            "data": {
                "planId": str(data.get("ad_id") or ad_id),
                "name": str(data.get("name") or ""),
                "budget": delivery.get("budget"),
                "budgetMode": str(delivery.get("budget_mode") or ""),
                "roiGoal": delivery.get("roi2_goal"),
                "status": str(data.get("status") or ""),
                "optStatus": str(data.get("opt_status") or ""),
                "marketingGoal": str(data.get("marketing_goal") or ""),
                "awemeId": str(data.get("aweme_id") or ""),
                "createTime": str(data.get("create_time") or ""),
            },
        }

    def fetch_plan_material_total(
        self,
        advertiser_id: str,
        ad_id: str,
        material_type: str = "VIDEO",
        marketing_goal: str = "VIDEO_PROM_GOODS",
        refresh: bool = False,
    ) -> dict:
        """计划下某类素材总数（只取 page_info.total_number，不拉素材明细）。

        page_size 平台只接受枚举值（10/20/50/100），传 10 拿一页足够读总数。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        result = self._get_api(
            PLAN_MATERIAL_PATH,
            {
                "advertiser_id": advertiser_id,
                "ad_id": ad_id,
                "marketing_goal": marketing_goal,
                "filtering": json.dumps({"material_type": material_type}),
                "page": 1,
                "page_size": 10,
            },
            ttl=0 if refresh else 60,
        )
        if result.get("status") != SourceStatus.OK:
            return result
        page_info = (result.get("data") or {}).get("page_info") or {}
        return {
            "status": SourceStatus.OK,
            "data": {"total": int(page_info.get("total_number") or 0)},
        }

    def delete_product_plan(self, advertiser_id: str, ad_ids: list[str]) -> dict:
        """删除推商品计划：uni_promotion/ad/status/update，opt_status=DELETE。

        官方说明 opt_status=DELETE 当且仅当 ad_ids 为推商品计划时支持；一次最多 10 个。
        """
        result = self._post_api(
            PLAN_STATUS_UPDATE_PATH,
            {
                "advertiser_id": int(advertiser_id),
                "ad_ids": [int(item) for item in ad_ids],
                "opt_status": "DELETE",
            },
        )
        return _plan_update_result(result, "计划删除")

    def _post_api(self, path: str, payload: dict) -> dict:
        """POST 千川写接口：返回 code=0 或逐条错误信息，不抛异常。"""
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "code": None, "message": "缺少千川 access_token"}
        limiter.set_label(path)
        url = f"{settings.qc_api_base}{path}"
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url,
                    data=body_bytes,
                    headers={
                        "Access-Token": self.access_token,
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with limiter.open_url(request, timeout=30) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    return {
                        "status": SourceStatus.OK,
                        "code": 0,
                        "data": body.get("data") or {},
                        "requestId": body.get("request_id") or "",
                    }
                message = body.get("message") or f"{path} 返回 code={code}"
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": message,
                        "requestId": body.get("request_id") or "",
                    }
                # 参数/业务校验失败不重试，原样回传原因
                return {
                    "status": SourceStatus.ERROR,
                    "code": code,
                    "message": message,
                    "requestId": body.get("request_id") or "",
                }
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                try:
                    body = json.loads(exc.read().decode("utf-8"))
                    last_error = body.get("message") or f"HTTP {exc.code}"
                except (ValueError, AttributeError):
                    last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"
            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)
        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    def _fetch_task_pages(
        self,
        base: dict,
        filtering: dict | None,
        strict: bool = False,
        max_wait: float | None = None,
    ) -> dict:
        rows: list[dict] = []
        deadline = time.monotonic() + max_wait if max_wait is not None else None
        for page in range(1, CONTROL_TASK_MAX_PAGES + 1):
            params = {**base, "page": page, "page_size": CONTROL_TASK_PAGE_SIZE}
            if filtering:
                params["filtering"] = json.dumps(filtering)
            page_wait = None
            if deadline is not None:
                page_wait = max(0.0, deadline - time.monotonic())
            result = self._get_api(CONTROL_TASK_PATH, params, max_wait=page_wait)
            if result["status"] != SourceStatus.OK:
                if rows and not strict:
                    break
                return result
            tasks = result["data"].get("task_list") or []
            rows.extend(item for item in tasks if isinstance(item, dict))
            if len(tasks) < CONTROL_TASK_PAGE_SIZE:
                break
        else:
            if strict:
                # 翻到上限还没翻完：历史不完整，不能当作「从未调控」
                return {
                    "status": SourceStatus.ERROR,
                    "message": f"调控任务分页超过 {CONTROL_TASK_MAX_PAGES} 页，历史不完整",
                }
        return {"status": SourceStatus.OK if rows else SourceStatus.EMPTY, "rows": rows}

    def fetch_control_task_history(
        self,
        advertiser_id: str,
        plan_id: str,
        marketing_goal: str,
        days: int = 90,
    ) -> dict:
        """回查计划下所有状态的调控任务（含暂停/结束），用于素材「是否调控过」去重。

        control_task/list 支持按 create_start_time/create_end_time 回查，单次窗口过长
        容易被平台拒绝，因此按 30 天分段覆盖最近 days 天（平台可稳定回查的窗口）。
        任何一段失败都返回 ERROR：不完整的历史不能当作「从未调控」直接追投。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}
        today = date.today()
        earliest = today - timedelta(days=days)
        tasks: dict[str, dict] = {}
        window_days = 30
        for scene in CONTROL_SCENES:
            cursor_end = today
            while cursor_end > earliest:
                cursor_start = max(earliest, cursor_end - timedelta(days=window_days - 1))
                result = self._fetch_task_pages(
                    {
                        "advertiser_id": advertiser_id,
                        "marketing_goal": marketing_goal,
                        "ad_id": plan_id,
                        "scene": scene,
                        "start_time": f"{cursor_start.isoformat()} 00:00:00",
                        "end_time": f"{cursor_end.isoformat()} 23:59:59",
                    },
                    {
                        "create_start_time": cursor_start.isoformat(),
                        "create_end_time": cursor_end.isoformat(),
                    },
                    strict=True,
                )
                if result["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
                    return {
                        "status": SourceStatus.ERROR,
                        "message": (
                            f"调控任务历史回查失败（{scene} "
                            f"{cursor_start.isoformat()}~{cursor_end.isoformat()}）："
                            f"{result.get('message') or '未知错误'}"
                        ),
                    }
                for task in result.get("rows") or []:
                    item = _normalize_control_task(task, scene)
                    if item["taskId"]:
                        tasks[item["taskId"]] = item
                cursor_end = cursor_start - timedelta(days=1)
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {"items": list(tasks.values())},
            "message": "",
        }

    # ---------- 账户余额 ----------
    def fetch_balance(self, advertiser_id: str) -> dict:
        """账户余额：优先 v3.0 account/fund/get，失败再回落 v1.0 account/balance/get。

        v1.0 只返回账户自有钱包（account_general_total，单位 1/100000 元）；
        挂在共享钱包/子钱包下的账户，自有钱包为 0，但后台「可用余额」不为 0，
        实测账户 1866351496458307 就是这种情况 → 必须先走 v3.0（单位：分）。

        v3.0 字段：valid_balance=可用余额，balance=总余额，
        wallet_id=绑定的共享子钱包 id，wallet_total_balance_valid=子钱包可用共享余额。
        """
        if not self.access_token:
            return {"status": SourceStatus.ERROR, "message": "缺少千川 access_token"}

        v3 = self._fetch_balance_v3(advertiser_id)
        if v3["status"] == SourceStatus.OK:
            return v3
        v1 = self._fetch_balance_v1(advertiser_id)
        if v1["status"] == SourceStatus.OK:
            v1["data"]["source"] = "v1"
            return v1
        # 两个都失败：优先把 v3 的失败原因抛出去，便于区分「权限」与「无数据」
        if v3["status"] in (SourceStatus.PERMISSION_DENIED, SourceStatus.ERROR):
            return v3
        return v1

    def _fetch_balance_v3(self, advertiser_id: str) -> dict:
        """v3.0 批量账户余额（含共享子钱包口径）。金额单位：分。"""
        limiter.set_label("balance/v3")
        params = {
            "account_ids": json.dumps([int(advertiser_id)]),
            "account_type": "QIANCHUAN",
            "grant_type_split": "ON",
        }
        url = f"{settings.qc_api_base}{FUND_PATH}?{urllib.parse.urlencode(params)}"
        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url, headers={"Access-Token": self.access_token}
                )
                with limiter.open_url(request, timeout=20) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    rows = (body.get("data") or {}).get("list") or []
                    row = next(
                        (
                            item
                            for item in rows
                            if str(item.get("account_id")) == str(advertiser_id)
                        ),
                        None,
                    )
                    if row is None:
                        return {
                            "status": SourceStatus.EMPTY,
                            "code": 0,
                            "message": "v3.0 余额接口未返回该账户",
                        }
                    valid = row.get("valid_balance")
                    total = row.get("balance")
                    if valid is None and total is None:
                        return {
                            "status": SourceStatus.EMPTY,
                            "code": 0,
                            "message": "v3.0 余额接口未返回 valid_balance/balance",
                        }
                    valid_yuan = float(valid if valid is not None else total) / FUND_UNIT
                    total_yuan = float(total if total is not None else valid) / FUND_UNIT
                    return {
                        "status": SourceStatus.OK,
                        "data": {
                            "balance": valid_yuan,
                            "total": total_yuan,
                            "frozen": max(total_yuan - valid_yuan, 0.0),
                            "grant": float(row.get("valid_grant") or 0) / FUND_UNIT,
                            "cash": float(row.get("valid_cash") or 0) / FUND_UNIT,
                            "walletId": row.get("wallet_id"),
                            "sharedWalletValid": (
                                float(row["wallet_total_balance_valid"]) / FUND_UNIT
                                if row.get("wallet_total_balance_valid") is not None
                                else None
                            ),
                            "source": "v3",
                        },
                    }
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无资金查询权限",
                    }
                last_error = f"v3.0 余额接口返回 code={code} message={body.get('message')}"
                if code in (40000, 50000):
                    return {"status": SourceStatus.ERROR, "code": code, "message": last_error}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    def _fetch_balance_v1(self, advertiser_id: str) -> dict:
        """v1.0 账户自有钱包余额（account_general_total，单位 1/100000 元）。"""
        limiter.set_label("balance/v1")
        url = (
            f"{settings.qc_api_base}{BALANCE_PATH}?"
            f"{urllib.parse.urlencode({'advertiser_id': advertiser_id})}"
        )
        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url, headers={"Access-Token": self.access_token}
                )
                with limiter.open_url(request, timeout=20) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    data = body.get("data") or {}
                    raw = data.get("account_general_total")
                    if raw is None:
                        return {
                            "status": SourceStatus.EMPTY,
                            "code": 0,
                            "message": "余额接口未返回 account_general_total",
                        }
                    return {
                        "status": SourceStatus.OK,
                        "data": {
                            "balance": float(raw) / BALANCE_UNIT,
                            "generalTotal": raw,
                            "frozen": float(data.get("account_frozen") or 0) / BALANCE_UNIT,
                        },
                    }
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无资金查询权限",
                    }
                last_error = f"余额接口返回 code={code} message={body.get('message')}"
                if code in (40000, 50000):
                    return {"status": SourceStatus.ERROR, "code": code, "message": last_error}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    def _get_api(
        self,
        path: str,
        params: dict,
        ttl: float | None = None,
        max_wait: float | None = None,
    ) -> dict:
        """GET 千川接口：同键并发请求合并为一次，再走统一重试与错误归一化。

        `ttl` 显式给定时启用短期结果复用；计划列表用 60 秒，避免多个页面/线程
        在同一分钟内反复拉同一份计划头。`max_wait` 为交互式读路径的等待预算，
        排队/冷却超出即返回错误，不再让请求线程空等 45 秒接口暂停。
        """
        key = (
            "qc_get_api",
            path,
            tuple(sorted((str(k), str(v)) for k, v in params.items())),
        )
        if ttl is None:
            ttl = float(getattr(settings, "qc_request_dedupe_ttl_seconds", 0.0))
        try:
            return limiter.coalesce(
                key,
                lambda: self._get_api_uncached(path, params, max_wait=max_wait),
                ttl=float(ttl),
                cache_if=lambda result: result.get("status") == SourceStatus.OK,
                max_wait=max_wait,
            )
        except limiter.WaitBudgetExceeded as exc:
            # 等待同键请求合并结果也超预算：按接口失败返回，调用方走缓存/稍后重试
            return {"status": SourceStatus.ERROR, "code": None, "message": str(exc)}

    def _get_api_uncached(
        self, path: str, params: dict, max_wait: float | None = None
    ) -> dict:
        """GET 千川接口，统一重试与错误归一化（列表类接口共用）。"""
        url = f"{settings.qc_api_base}{path}?{urllib.parse.urlencode(params)}"
        account = str(params.get("advertiser_id") or "")
        limiter.set_label(path)
        last_error = ""
        last_request_id = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                request = urllib.request.Request(
                    url, headers={"Access-Token": self.access_token}
                )
                with limiter.open_keepalive(
                    request, timeout=20, account=account, max_wait=max_wait
                ) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                request_id = str(body.get("request_id") or body.get("log_id") or "").strip()
                limiter.note_error(code)
                if code == 0:
                    limiter.note_ok()
                    return {"status": SourceStatus.OK, "data": body.get("data") or {}, "code": 0}
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无账户权限",
                        "requestId": request_id,
                    }
                message = f"{path} 返回 code={code} message={body.get('message')}"
                if code == RATE_LIMIT_CODE:
                    # 40100 = 平台限流：交给全局冷却窗口统一降速，避免每个请求各自 3 秒重试
                    limiter.note_rate_limited()
                    last_error = f"{message}（平台限流，已全局降速重试）"
                    continue
                if code in (40000, 50000):
                    return {
                        "status": SourceStatus.ERROR,
                        "code": code,
                        "message": message,
                        "requestId": request_id,
                    }
                last_error = message
                last_request_id = request_id
            except limiter.WaitBudgetExceeded as exc:
                # 交互式读路径的预算不够等冷却：立即返回，由调用方走缓存或稍后重试
                return {"status": SourceStatus.ERROR, "code": None, "message": str(exc)}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {
            "status": SourceStatus.ERROR,
            "code": None,
            "message": last_error,
            "requestId": last_request_id,
        }

    def _request_scope(
        self, advertiser_id: str, stat_date: date, promotion_scope: str, conf: dict
    ) -> dict:
        """区间汇总：同账户同日期同口径的并发请求合并为一次。"""
        key = ("qc_scope", advertiser_id, stat_date.isoformat(), promotion_scope)
        return limiter.coalesce(
            key,
            lambda: self._request_scope_uncached(advertiser_id, stat_date, promotion_scope, conf),
            ttl=float(getattr(settings, "qc_request_dedupe_ttl_seconds", 0.0)),
            cache_if=lambda result: result.get("status") == SourceStatus.OK,
        )

    def _request_scope_uncached(
        self, advertiser_id: str, stat_date: date, promotion_scope: str, conf: dict
    ) -> dict:
        limiter.set_label("report/scope")
        cost_field = conf["cost_field"]
        params = {
            "advertiser_id": advertiser_id,
            "data_topic": conf["data_topic"],
            "data_period": settings.report_data_period,
            "dimensions": json.dumps([]),
            "metrics": json.dumps([cost_field] + COMMON_METRICS),
            "filters": json.dumps([]),
            "order_by": json.dumps([{"type": 2, "field": cost_field}]),
            "start_time": f"{stat_date.isoformat()} 00:00:00",
            "end_time": f"{stat_date.isoformat()} 23:59:59",
        }
        url = f"{settings.qc_api_base}{UNI_PROMOTION_DATA_PATH}?{urllib.parse.urlencode(params)}"

        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                # 实测：token 必须放 Access-Token 请求头；放 query 会返回 40104 The access_token is empty
                request = urllib.request.Request(
                    url,
                    headers={"Access-Token": self.access_token, "Content-Type": "application/json"},
                )
                with limiter.open_url(request, timeout=20, account=advertiser_id) as response:
                    body = json.loads(response.read().decode("utf-8"))
                code = int(body.get("code", -1))
                limiter.note_error(code)
                if code == 0:
                    limiter.note_ok()
                    return {"status": SourceStatus.OK, "data": body.get("data"), "code": 0}
                if code == PERMISSION_DENIED_CODE:
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "code": code,
                        "message": body.get("message") or "无账户权限",
                    }
                last_error = (
                    f"{promotion_scope} 口径返回 code={code} message={body.get('message')}"
                )
                if code == RATE_LIMIT_CODE:
                    # 交给全局闸门统一降速，不在本请求内单独 sleep
                    limiter.note_rate_limited()
                    last_error = "40100 系统请求频率超限（已全局降速）"
                    continue
                if code in (40000, 50000):
                    # 参数/字段不合法属于快速失败，重试没有意义
                    return {"status": SourceStatus.ERROR, "code": code, "message": last_error}
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    limiter.note_rate_limited()
                    last_error = "触发千川限流 429"
                    continue
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = f"网络异常: {exc}"

            if attempt < MAX_RETRY:
                limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)

        return {"status": SourceStatus.ERROR, "code": None, "message": last_error}

    def _normalize(self, data, dimension: str, promotion_scope: str, conf: dict) -> list[MetricRow]:
        if isinstance(data, dict):
            raw_rows = data.get("rows") or []
        elif isinstance(data, list):
            raw_rows = data
        else:
            raw_rows = []

        rows: list[MetricRow] = []
        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            metrics = item.get("metrics") or item
            cost = _metric_value(metrics, conf["cost_field"])
            revenue = _metric_value(metrics, "total_pay_order_gmv_include_coupon_for_roi2")
            refund = _metric_value(metrics, "total_refund_order_gmv_for_roi2_1h_all")
            rows.append(
                MetricRow(
                    dimension_type=dimension,
                    dimension_id="",
                    promotion_scope=promotion_scope,
                    stat_hour=0,  # 全域报表只有日粒度
                    cost=cost if cost is not None else 0.0,
                    revenue=revenue,
                    order_count=_metric_int(metrics, "total_pay_order_count_for_roi2"),
                    settle_amount=_metric_value(metrics, "total_order_settle_amount_for_roi2_1h"),
                    settle_order_count=_metric_int(metrics, "total_order_settle_count_for_roi2_1h"),
                    refund_amount=refund,
                    refund_order_count=_metric_int(metrics, "total_refund_order_count_for_roi2_1h"),
                    # 官方 1h 退款率字段恒为 0，落库值同样按 1h 退款额 ÷ 整体成交金额自算
                    refund_rate=(refund or 0.0) / revenue * 100 if revenue else None,
                    real_settle_amount=_metric_value(
                        metrics, "total_order_real_settle_amount_for_roi2_1h"
                    ),
                    # 净成交综合ROI 统一取 overall_roi2_{1h|24h}，分母含达人佣金/团长服务费
                    roi=_metric_value(metrics, NET_SETTLE_ROI_FIELD),
                    pay_roi=_metric_value(metrics, "total_prepay_and_pay_order_roi2"),
                )
            )
        return rows


def normalize_control_error(code, message: str) -> tuple[str, str]:
    """把调控写接口失败应答归一化成（给用户看的文案, 平台原文）。

    C-8（平台超限错误码）未实测前，不把任何未经证实的原因写进文案：
    - 命中 CONTROL_TASK_ERROR_CODES 的按映射文案输出；
    - 有业务错误码但未命中映射：统一「平台拒绝，原因待确认」，并保留 code 与平台原文；
    - 没有 code（网络超时/断连）：保留原文，交给上层按「结果未知」回查，不能判成平台拒绝。
    """
    raw = str(message or "").strip()
    try:
        code_int = int(code) if code is not None else None
    except (TypeError, ValueError):
        code_int = None
    if code_int is None:
        return (raw or "写接口调用失败，原因待确认"), raw
    mapped = CONTROL_TASK_ERROR_CODES.get(code_int)
    if mapped:
        text = f"{mapped}（code={code_int}"
        if raw:
            text += f"，原文：{raw}"
        return f"{text}）", raw
    text = f"平台拒绝，原因待确认（code={code_int}"
    if raw:
        text += f"，原文：{raw}"
    return f"{text}）", raw


def _plan_update_result(result: dict, label: str) -> dict:
    """计划预算/ROI 更新：code=0 仍可能逐条 FAILED，把平台 error_message 原样提升。"""
    if result.get("status") != SourceStatus.OK:
        return result
    rows = (result.get("data") or {}).get("results") or []
    failed = next(
        (row for row in rows if str(row.get("status") or "").upper() == "FAILED"), None
    )
    if failed:
        return {
            **result,
            "status": SourceStatus.ERROR,
            "message": failed.get("error_message") or f"{label}更新失败",
        }
    return result


def _normalize_product_plan(item: dict) -> dict:
    """商品全域计划归一化：ad_info 为计划本体，product_info 为关联商品。"""
    info = item.get("ad_info") or {}
    products = [p for p in (item.get("product_info") or []) if isinstance(p, dict)]
    names = [str(p.get("product_name")) for p in products if p.get("product_name")]
    status = info.get("status") or ""
    status_label, status_type = PRODUCT_PLAN_STATUS.get(status, (status or "—", "info"))
    return {
        "planId": str(info.get("id") or ""),
        "name": info.get("name") or "",
        "budget": info.get("budget"),
        "roiGoal": info.get("roi2_goal"),
        "status": status,
        "statusLabel": status_label,
        "statusType": status_type,
        "inDelivery": status == "DELIVERY_OK",
        "optStatus": info.get("opt_status") or "",
        "createTime": info.get("create_time") or "",
        "modifyTime": info.get("modify_time") or "",
        "productCount": len(products),
        "productNames": names[:3],
    }


def _normalize_control_task(task: dict, scene: str) -> dict:
    """调控任务归一化。duration 官方单位为小时，但历史任务返回的是秒，按阈值纠正。"""
    status = task.get("task_status") or ""
    label, tag_type = CONTROL_TASK_STATUS.get(status, (status or "—", "info"))
    materials = [m for m in (task.get("material_list") or []) if isinstance(m, dict)]
    duration_hours = None
    raw_duration = task.get("duration")
    if raw_duration is not None:
        try:
            value = float(raw_duration)
            duration_hours = round(value / 3600, 1) if value > 100 else round(value, 1)
        except (TypeError, ValueError):
            duration_hours = None
    return {
        "taskId": str(task.get("id") or ""),
        "name": task.get("name") or "",
        "scene": scene,
        "sceneLabel": CONTROL_SCENE_LABELS.get(scene, scene),
        "status": status,
        "statusLabel": label,
        "statusType": tag_type,
        "active": status == CONTROL_TASK_ACTIVE,
        "budget": task.get("budget"),
        "bid": task.get("bid"),
        # 综合营销ROI目标：仅控ROI追投任务返回，控成本/放量/一键起量任务为 null
        "roi2Goal": task.get("roi2_goal"),
        # smart_bid_type 区分放量追投（SMART_BID_CONSERVATIVE）与控成本/控ROI追投（SMART_BID_CUSTOM）
        "smartBidType": task.get("smart_bid_type"),
        # 控成本任务的目标类型：deep 有值=净成交ROI，external 有值且 deep 为空=成交出价
        "externalActionName": task.get("external_action_name") or "",
        "deepExternalActionName": task.get("deep_external_action_name") or "",
        "durationHours": duration_hours,
        "createTime": task.get("create_time") or "",
        "materialIds": [
            str(m.get("material_id")) for m in materials if m.get("material_id")
        ],
        # 素材名以任务自带标题为准（material_list[].title）：报表未回传新素材时也能展示，
        # 不再只依赖素材报表的 roi2_material_video_name 反查。
        "materialTitles": {
            str(m.get("material_id")): str(m.get("title") or "")
            for m in materials
            if m.get("material_id")
        },
        "materialCount": len(materials),
    }


def _pick_delivery_plan(plans: list) -> dict:
    """从 ad_list 里选一条代表计划：优先投放中，其次最近修改。"""
    items = [item for item in plans if isinstance(item, dict)]
    if not items:
        return {}

    def _rank(item: dict) -> tuple[bool, str]:
        info = item.get("ad_info") or {}
        return (info.get("status") == "DELIVERY_OK", str(info.get("modify_time") or ""))

    picked = max(items, key=_rank)
    ad_info = picked.get("ad_info") or {}
    rooms = picked.get("room_info") or []
    anchor_name = ""
    anchor_avatar = ""
    if rooms and isinstance(rooms[0], dict):
        anchor_name = rooms[0].get("anchor_name") or ""
        anchor_avatar = rooms[0].get("anchor_avatar") or ""
    return {
        "status": ad_info.get("status") or "",
        "opt_status": ad_info.get("opt_status") or "",
        "plan_id": str(ad_info.get("id") or ""),
        "plan_name": ad_info.get("name") or "",
        "budget": ad_info.get("budget"),
        "roi_goal": ad_info.get("roi2_goal"),
        "anchor_name": anchor_name,
        "anchor_avatar": anchor_avatar,
        "modify_time": ad_info.get("modify_time") or "",
    }


def _hour_bucket(dimensions: dict) -> tuple[date, int] | None:
    """从 dimensions.stat_time_hour 取 (日期, 小时)。

    对齐实测返回：Value 是 UTC 毫秒时间戳，ValueStr 是本地时间「2026-11-13 08:00」，
    这里用 ValueStr，保证与页面展示的北京时间一致。
    """
    if not isinstance(dimensions, dict):
        return None
    item = dimensions.get("stat_time_hour")
    if isinstance(item, dict):
        text = str(item.get("ValueStr") or item.get("Value") or "")
    elif item is not None:
        text = str(item)
    else:
        text = ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            value = datetime.strptime(text[:19], fmt)
            return value.date(), value.hour
        except ValueError:
            continue
    return None


def _metric_value(metrics: dict, field: str) -> float | None:
    """取 data.rows[].metrics.<field>.Value；缺失返回 None（禁止用 0 顶替）。"""
    if not isinstance(metrics, dict):
        return None
    item = metrics.get(field)
    if isinstance(item, dict):
        value = item.get("Value", item.get("value"))
    else:
        value = item
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _metric_int(metrics: dict, field: str) -> int:
    value = _metric_value(metrics, field)
    return int(round(value)) if value is not None else 0


def _scope_metrics(metrics: dict, conf: dict) -> dict:
    """把区间汇总接口返回的 metrics 归一化为与 MetricRow 一致的字段。"""
    cost = _metric_value(metrics, conf["cost_field"])
    settle = _metric_value(metrics, "total_order_settle_amount_for_roi2_1h")
    refund = _metric_value(metrics, "total_refund_order_gmv_for_roi2_1h_all")
    revenue = _metric_value(metrics, "total_pay_order_gmv_include_coupon_for_roi2")
    return {
        "cost": cost if cost is not None else 0.0,
        "revenue": revenue,
        "orders": _metric_int(metrics, "total_pay_order_count_for_roi2"),
        "settleAmount": settle,
        "settleOrders": _metric_int(metrics, "total_order_settle_count_for_roi2_1h"),
        "refundAmount": refund,
        "refundOrders": _metric_int(metrics, "total_refund_order_count_for_roi2_1h"),
        # 官方 total_refund_order_gmv_for_roi2_1h_rate 恒为 0，1h 退款率一律自算
        "refundRate": refund / revenue * 100 if refund is not None and revenue else None,
        "realSettleAmount": _metric_value(
            metrics, "total_order_real_settle_amount_for_roi2_1h"
        ),
        "settleRoi": _metric_value(metrics, NET_SETTLE_ROI_FIELD),
        "overallRoi": _metric_value(metrics, NET_SETTLE_ROI_FIELD),
        # 展示层统一读 roi；与 overallRoi 同值，保留旧键兼容
        "roi": _metric_value(metrics, NET_SETTLE_ROI_FIELD),
        "payRoi": _metric_value(metrics, "total_prepay_and_pay_order_roi2"),
    }


def _split_date_windows(start_date: date, end_date: date, max_days: int) -> list[tuple[date, date]]:
    """按接口跨度上限切分日期区间，max_days 为含首尾的最大天数。"""
    if start_date > end_date:
        return []
    windows: list[tuple[date, date]] = []
    cursor = start_date
    while cursor <= end_date:
        window_end = min(end_date, cursor + timedelta(days=max_days - 1))
        windows.append((cursor, window_end))
        cursor = window_end + timedelta(days=1)
    return windows


def _range_cache_get(cache: dict, key: tuple) -> dict | None:
    with _RANGE_CACHE_LOCK:
        item = cache.get(key)
        if not item:
            return None
        if item["expiresAt"] <= time.time():
            cache.pop(key, None)
            return None
        return item["value"]


def _range_cache_set(
    cache: dict, key: tuple, value: dict, error: bool = False, ttl: int | None = None
) -> None:
    if ttl is None:
        ttl = RANGE_ERROR_TTL_SECONDS if error else RANGE_CACHE_TTL_SECONDS
    with _RANGE_CACHE_LOCK:
        if len(cache) > 512:
            now = time.time()
            for stale_key in [k for k, v in cache.items() if v["expiresAt"] <= now]:
                cache.pop(stale_key, None)
        cache[key] = {"value": value, "expiresAt": time.time() + ttl}

