"""本机排查「直播间画面刷新 code=40000」：打印真实请求与平台返回。

用法（在运行机 backend 目录，需已配置 backend/.env 的 token 或完成 OAuth 授权）：

    python -m scripts.probe_screen_refresh 1721805372122123

脚本只读，不发写接口，按以下顺序输出：
1. config/get 声明的画面主题可用 metrics / dimensions（判断字段是否被平台支持）；
2. 盯盘页实际使用的整段 10 字段请求（data_topic=OVERALL_ROI_LIVE_MATERIAL_LIVE）；
3. 失败时按核心 6 字段再请求一次（与线上兜底逻辑一致）；
4. 最后打印 request_id，便于向千川技术支持定位「下游依赖服务相关错误」。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

from app.core.config import settings
from app.datasource.auth import resolve_access_token
from app.db.session import SessionLocal
from app.services import material_board_service


def _token(db) -> str:
    token = resolve_access_token(db) if db is not None else ""
    return token or settings.qc_access_token or ""


def _call(token: str, params: dict) -> dict:
    body, error = material_board_service._get(
        material_board_service.DATA_PATH, params, token, retries=1, ttl=0
    )
    if body is None:
        return {"code": None, "message": error or "请求失败", "data": {}}
    return body


def main() -> int:
    advertiser_id = sys.argv[1] if len(sys.argv) > 1 else ""
    if not advertiser_id:
        known = [item.strip() for item in settings.qc_known_advertiser_ids.split(",") if item.strip()]
        advertiser_id = known[0] if known else ""
    if not advertiser_id:
        print("缺少 advertiser_id：请传参数，或在 .env 配置 QC_KNOWN_ADVERTISER_IDS")
        return 2

    db = SessionLocal()
    try:
        token = _token(db)
    finally:
        db.close()
    if not token:
        print("缺少千川 access_token：请在 backend/.env 配置 QC_ACCESS_TOKEN，或先完成 OAuth 授权")
        return 2

    source = next(
        item for item in material_board_service.DAY_ROW_SOURCES if item["key"] == "live_screen"
    )
    now = datetime.now()
    start_time = now.replace(hour=0, minute=0, second=0, microsecond=0).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    end_time = now.strftime("%Y-%m-%d %H:%M:%S")
    full_metrics = list(
        dict.fromkeys(
            (source.get("metrics") or material_board_service.source_metric_fields("live_screen")).values()
        )
    )
    core_metrics = list(dict.fromkeys(material_board_service._SCREEN_CORE_METRIC_FIELDS.values()))

    print(f"advertiser_id={advertiser_id}")
    print(f"API={settings.qc_api_base}{material_board_service.DATA_PATH}")
    print(f"窗口={start_time} ~ {end_time}")

    print("\n[1] config/get 声明的画面主题字段")
    # config/get 与 data/get 是两个路径，必须显式指定，否则会打到报表接口
    config_body, config_error = material_board_service._get(
        "/open_api/v1.0/qianchuan/report/uni_promotion/config/get/",
        {
            "advertiser_id": advertiser_id,
            "data_topics": json.dumps([material_board_service.SCREEN_TOPIC], ensure_ascii=False),
        },
        token,
        retries=1,
        ttl=0,
    )
    if config_body is None:
        print(f"config/get 失败：{config_error}")
        declared_metrics: list[str] = []
    else:
        blocks = (config_body.get("data") or {}).get("custom_config_datas") or []
        block = next(
            (item for item in blocks if item.get("data_topic") == material_board_service.SCREEN_TOPIC),
            {},
        )
        declared_metrics = [
            str(item.get("field") if isinstance(item, dict) else item)
            for item in block.get("metrics") or []
        ]
        print(f"code={config_body.get('code')} 声明指标数={len(declared_metrics)}")
        print(f"声明指标={declared_metrics}")
        missing = [item for item in full_metrics if item not in declared_metrics]
        print(f"线上请求但平台未声明的字段={missing or '无'}")

    def request(metrics: list[str], label: str) -> dict:
        params = {
            "advertiser_id": advertiser_id,
            "data_topic": source["topic"],
            "data_period": settings.report_data_period,
            "dimensions": json.dumps(source["dimensions"]),
            "metrics": json.dumps(metrics),
            "filters": json.dumps([]),
            "order_by": json.dumps(
                [{"type": 2, "field": material_board_service.SORT_FIELDS["cost"]}]
            ),
            "start_time": start_time,
            "end_time": end_time,
            "page": 1,
            "page_size": material_board_service.SESSION_PAGE_SIZE,
        }
        body = _call(token, params)
        rows = (body.get("data") or {}).get("rows") or []
        print(f"\n[{label}] metrics={len(metrics)} 个")
        print(f"请求参数={json.dumps(params, ensure_ascii=False)}")
        print(f"平台返回 code={body.get('code')} message={body.get('message')}")
        print(f"request_id={body.get('request_id')} 行数={len(rows)}")
        return body

    full = request(full_metrics, "2 线上整段字段")
    if full.get("code") in (0, None) and (full.get("data") or {}).get("rows"):
        print("\n结论：整段字段可用，线上仍报 40000 属平台偶发下游错误，重试/降级即可。")
        return 0
    core = request(core_metrics, "3 核心字段兜底")
    if core.get("code") in (0, None) and (core.get("data") or {}).get("rows"):
        print("\n结论：核心字段可用，问题字段在展示/点击/退款等可选指标里，线上会自动降级。")
        return 0
    print(
        "\n结论：核心字段也失败，属平台侧画面主题取数异常（或账户在该主题无数据权限）；"
        "请把上面两次 request_id 与参数提供给千川技术支持，并保留页面「—/无数据」降级。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
