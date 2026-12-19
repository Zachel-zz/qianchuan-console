"""报表契约自检（config/get）参数与失败语义。

背景：P1 上线后四个乘方 topic 全部 40000
`data_topics: parameter "data_topics" is required, but missing`——
适配器传的是单数 `data_topic`。官方文档（获取千川数据报表-可用维度和指标）写明：
必填 `advertiser_id`(number) + `data_topics`(string[])，Curl 示例
`--data-urlencode "data_topics=[\"DATA_TOPICS\"]"`，返回 `data.custom_config_datas[]`
按 topic 分块给 metrics / dimensions / query_limit。

这里在请求参数层面做断言（云端无真实 token，无法实测上游返回）。
"""
import json

import pytest

from app.datasource.base import SourceStatus
from app.datasource.qianchuan import QianchuanSource
from app.services import contract_service


@pytest.fixture(autouse=True)
def _clean_cache():
    contract_service.clear_cache()
    yield
    contract_service.clear_cache()


def _ok_payload(topic: str) -> dict:
    return {
        "status": SourceStatus.OK,
        "code": 0,
        "data": {
            "custom_config_datas": [
                {
                    "data_topic": topic,
                    "metrics": [{"field": "stat_cost_for_overall_roi2", "name": "综合成本"}],
                    "dimensions": [{"field": "stat_time_day", "name": "日期"}],
                    "query_limit": {"max_day": 180, "max_day_by_hour": 7},
                }
            ]
        },
    }


def test_fetch_report_config_sends_data_topics_array_per_contract(monkeypatch):
    """四个契约各自只传自己的 data_topics，且是 JSON 数组字符串（不是 data_topic）。"""
    captured = []

    def _fake_get_api(self, path, params, ttl=None, max_wait=None):
        captured.append((path, dict(params)))
        topic = json.loads(params["data_topics"])[0]
        return _ok_payload(topic)

    monkeypatch.setattr(QianchuanSource, "_get_api", _fake_get_api)
    source = QianchuanSource(db=None, access_token="token")

    for topic in contract_service.CONTRACT_TOPICS:
        result = source.fetch_report_config("1750433182156815", topic)
        assert result["status"] == SourceStatus.OK

    assert len(captured) == 4
    sent_topics = []
    for path, params in captured:
        assert path.endswith("/qianchuan/report/uni_promotion/config/get/")
        assert params["advertiser_id"] == "1750433182156815"
        # 单数参数绝不能再出现：它会被平台判定为 data_topics 缺失（40000）
        assert "data_topic" not in params
        value = params["data_topics"]
        assert isinstance(value, str)
        parsed = json.loads(value)
        assert isinstance(parsed, list) and len(parsed) == 1
        sent_topics.append(parsed[0])
    assert sent_topics == list(contract_service.CONTRACT_TOPICS)


def test_normalize_picks_matching_block_from_custom_config_datas():
    """官方返回是按 topic 分块的 custom_config_datas，必须取到当前 topic 那块。"""
    result = {
        "status": SourceStatus.OK,
        "code": 0,
        "data": {
            "custom_config_datas": [
                {
                    "data_topic": "OVERALL_ROI_LIVE_AWEME",
                    "metrics": [{"field": "stat_cost_for_overall_roi2"}],
                    "dimensions": ["stat_time_day"],
                    "query_limit": {"max_day": 180, "max_day_by_hour": 7},
                },
                {
                    "data_topic": "OVERALL_ROI_LIVE_MATERIAL_VIDEO",
                    "metrics": [{"field": "stat_cost_for_roi2"}, {"field": "material_id"}],
                    "dimensions": [{"name": "material_id"}],
                    "query_limit": {"max_day": 90},
                },
            ]
        },
    }

    live = contract_service._normalize_topic(result, "OVERALL_ROI_LIVE_AWEME")
    assert live["status"] == SourceStatus.OK
    assert live["metrics"] == ["stat_cost_for_overall_roi2"]
    assert live["dimensions"] == ["stat_time_day"]
    assert live["max_day"] == 180

    video = contract_service._normalize_topic(result, "OVERALL_ROI_LIVE_MATERIAL_VIDEO")
    assert video["metrics"] == ["stat_cost_for_roi2", "material_id"]
    assert video["dimensions"] == ["material_id"]
    assert video["max_day"] == 90

    # 返回里没有该 topic 的块：按失败处理，不能算成「0 指标 = 未绑定」
    missing = contract_service._normalize_topic(result, "OVERALL_ROI_PRODUCT_MATERIAL")
    assert missing["status"] == SourceStatus.ERROR
    assert "OVERALL_ROI_PRODUCT_MATERIAL" in missing["reason"]


class _ScriptedSource:
    """按 topic 返回预设结果，模拟「部分 topic 40000」的上游。"""

    def __init__(self, results):
        self.results = results

    def __call__(self, db, access_token=None):  # 代替 QianchuanSource(db, access_token=...)
        return self

    def fetch_report_config(self, advertiser_id, data_topic):
        return self.results[data_topic]


def _prepare(monkeypatch, results):
    monkeypatch.setattr(contract_service, "resolve_access_token", lambda db: "token")
    # db=None 时 _build 读 settings.qc_access_token，这里给一个假 token
    monkeypatch.setattr(contract_service.settings, "qc_access_token", "token", raising=False)
    monkeypatch.setattr(contract_service, "_contract_advertiser_id", lambda db: "1750433182156815")
    monkeypatch.setattr(contract_service, "QianchuanSource", _ScriptedSource(results))


def test_partial_success_counts_actual_ok_topics(monkeypatch):
    """两个成功两个 40000：状态是 partial，按 2/4 统计，失败项带 code 与原因。"""
    bad = {
        "status": SourceStatus.ERROR,
        "code": 40000,
        "message": "data_topics: parameter \"data_topics\" is required, but missing",
    }
    results = {
        "OVERALL_ROI_LIVE_AWEME": _ok_payload("OVERALL_ROI_LIVE_AWEME"),
        "OVERALL_ROI_PRODUCT_PROJECT": bad,
        "OVERALL_ROI_LIVE_MATERIAL_VIDEO": _ok_payload("OVERALL_ROI_LIVE_MATERIAL_VIDEO"),
        "OVERALL_ROI_PRODUCT_MATERIAL": bad,
    }
    _prepare(monkeypatch, results)

    payload = contract_service.fetch_contract(None, force=True)

    assert payload["status"] == "partial"
    assert payload["okCount"] == 2
    assert payload["topicCount"] == 4
    assert payload["failedCount"] == 2
    # 失败项必须写明平台 code，不能被展示成「未绑定 / 0%」
    assert "code=40000" in payload["reason"]
    assert "data_topics" in payload["reason"]
    failed = payload["topics"]["OVERALL_ROI_PRODUCT_PROJECT"]
    assert failed["status"] == SourceStatus.ERROR
    assert failed["code"] == 40000
    assert failed["metrics"] == [] and failed["dimensions"] == []
    ok = payload["topics"]["OVERALL_ROI_LIVE_AWEME"]
    assert ok["status"] == SourceStatus.OK
    assert ok["metrics"] == ["stat_cost_for_overall_roi2"]


def test_all_fail_keeps_error_status_and_reason(monkeypatch):
    """四个全 40000：status=error，但每项都要有 code + 原因，页面不崩。"""
    bad = {
        "status": SourceStatus.ERROR,
        "code": 40000,
        "message": "data_topics: parameter \"data_topics\" is required, but missing",
    }
    _prepare(monkeypatch, {topic: bad for topic in contract_service.CONTRACT_TOPICS})

    payload = contract_service.fetch_contract(None, force=True)

    assert payload["status"] == SourceStatus.ERROR
    assert payload["okCount"] == 0
    assert payload["failedCount"] == 4
    assert "data_topics" in payload["reason"]
    for topic in contract_service.CONTRACT_TOPICS:
        detail = payload["topics"][topic]
        assert detail["code"] == 40000
        assert "required" in detail["reason"]


def test_partial_result_not_cached(monkeypatch):
    """部分失败不写 1 小时缓存：下次打开要重新尝试，不能把参数错误固化一小时。"""
    bad = {
        "status": SourceStatus.ERROR,
        "code": 40000,
        "message": "data_topics missing",
    }
    results = {topic: bad for topic in contract_service.CONTRACT_TOPICS}
    results["OVERALL_ROI_LIVE_AWEME"] = _ok_payload("OVERALL_ROI_LIVE_AWEME")
    _prepare(monkeypatch, results)

    first = contract_service.fetch_contract(None, force=True)
    assert first["status"] == "partial"

    # 换一份「全部成功」的结果：若 partial 被缓存，这里仍会拿到旧结果
    _prepare(
        monkeypatch,
        {topic: _ok_payload(topic) for topic in contract_service.CONTRACT_TOPICS},
    )
    second = contract_service.fetch_contract(None)
    assert second["status"] == SourceStatus.OK
    assert second["okCount"] == 4
