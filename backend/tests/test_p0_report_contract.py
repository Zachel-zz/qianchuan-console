"""P0 守门测试：data_period 显式化、adlab_scene、SITE_PROMOTION 零引用、config/get 自检。

全部离线：urllib 层被替换成记录 URL 的假响应，不发起任何真实请求。
"""
import json
import urllib.parse
from datetime import date
from pathlib import Path

import pytest

from app.core.config import settings
from app.datasource import qianchuan as qc
from app.datasource.base import SourceStatus
from app.services import contract_service

APP_DIR = Path(__file__).resolve().parents[1] / "app"
DATA_GET_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/data/get/"
LIST_PATH = "/open_api/v1.0/qianchuan/uni_promotion/list/"


class _FakeResponse:
    def __init__(self, body: dict):
        self._body = body

    def read(self) -> bytes:
        return json.dumps(self._body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


@pytest.fixture
def captured_urls(monkeypatch):
    """收集所有出站 URL，并统一返回 code=0 的空 rows，避免任何真实网络。"""
    urls: list[str] = []

    def fake_open(request, **kwargs):
        urls.append(request.full_url)
        return _FakeResponse({"code": 0, "data": {"rows": [], "ad_list": []}})

    monkeypatch.setattr(qc.limiter, "open_url", fake_open)
    return urls


def _query(url: str) -> dict:
    return dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))


def test_every_data_get_builder_sends_data_period(captured_urls):
    """三个 data/get 组装点（小时粒度 / 区间汇总 / 日汇总）都必须带非空 data_period。"""
    source = qc.QianchuanSource(db=None, access_token="token")
    stat_date = date(2026, 12, 18)

    source._request_hourly_page("1", stat_date, stat_date, qc.SCOPES["live"], 1)
    source._request_range_scope(
        "1", stat_date, stat_date, "product", qc.SCOPES["product"]
    )
    source._request_scope_uncached("1", stat_date, "live", qc.SCOPES["live"])

    assert len(captured_urls) == 3
    for url in captured_urls:
        assert DATA_GET_PATH in url
        params = _query(url)
        assert params["data_period"] == settings.report_data_period
        assert params["data_period"]
        assert params["data_topic"]


def test_all_data_get_param_dicts_declare_data_period():
    """源码级守门：每个请求参数字典都显式声明 data_period（漏一个就失败）。

    判定方式：出现 "data_topic" 且同一字典里有 "advertiser_id" 视为 data/get 请求参数，
    因此 SCOPES 这类口径映射不会被误判。
    """
    missing: list[str] = []
    checked = 0
    for path in sorted(APP_DIR.rglob("*.py")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if '"data_topic"' not in line:
                continue
            window = lines[max(0, index - 5) : index + 13]
            if not any('"advertiser_id"' in item for item in window):
                continue
            # config/get（字段声明自检）只收 advertiser_id + data_topic，没有 data_period
            if any("CONFIG_PATH" in item or "config/get" in item for item in window):
                continue
            # 今日直播大屏 report/today_live/room/data/get 是另一族接口：
            # 官方参数只有 advertiser_id / room_id / data_topic，不声明 data_period
            if any(
                "today_live/room/data" in item or "REPORT_DATA_PATH" in item
                for item in window
            ):
                continue
            checked += 1
            if not any('"data_period"' in item for item in window):
                missing.append(f"{path.relative_to(APP_DIR)}:{index + 1}")

    assert missing == []
    # 防止正则/扫描失效后「空集合也算通过」
    assert checked >= 10


def test_no_site_promotion_reference():
    """标准推广（SITE_PROMOTION_*）已全部迁走，后端不得再出现该口径。"""
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in sorted(APP_DIR.rglob("*.py"))
        if "SITE_PROMOTION" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_uni_promotion_list_sends_adlab_scene(captured_urls):
    """uni_promotion/list 必须显式 adlab_scene=OVERALL_PROJECT，否则查不到乘方计划。"""
    source = qc.QianchuanSource(db=None, access_token="token")
    result = source.fetch_delivery_status("1")

    assert result["status"] == SourceStatus.EMPTY
    assert len(captured_urls) == 1
    url = captured_urls[0]
    assert LIST_PATH in url
    params = _query(url)
    assert params["adlab_scene"] == "OVERALL_PROJECT"
    assert params["advertiser_id"] == "1"


def test_contract_reports_error_without_token(monkeypatch):
    """没有 token 时返回 status=error + reason，覆盖全部 4 个 topic，且不抛异常。"""
    contract_service.clear_cache()
    monkeypatch.setattr(settings, "qc_access_token", "")

    payload = contract_service.fetch_contract(None)

    assert payload["status"] == SourceStatus.ERROR
    assert payload["reason"]
    assert payload["dataPeriod"] == settings.report_data_period
    assert set(payload["topics"]) == set(contract_service.CONTRACT_TOPICS)
    for topic in payload["topics"].values():
        assert topic["status"] == SourceStatus.ERROR
        assert topic["metrics"] == [] and topic["dimensions"] == []
        assert topic["max_day"] is None and topic["max_day_by_hour"] is None


def test_contract_normalize_topic_reads_real_config_payload():
    """config/get 真实返回的归一化：字段名、query_limit.max_day / max_day_by_hour 原样透传。"""
    detail = contract_service._normalize_topic(
        {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {
                "metrics": [{"field": "stat_cost_for_overall_roi2", "name": "综合成本"}],
                "dimensions": ["stat_time_day", {"name": "material_id"}],
                "query_limit": {"max_day": 180, "max_day_by_hour": 7},
            },
        }
    )

    assert detail["status"] == SourceStatus.OK
    assert detail["metrics"] == ["stat_cost_for_overall_roi2"]
    assert detail["dimensions"] == ["stat_time_day", "material_id"]
    assert detail["max_day"] == 180
    assert detail["max_day_by_hour"] == 7
