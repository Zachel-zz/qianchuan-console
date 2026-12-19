#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""千川盯盘台 P1 发布检查单 · 六项发布门禁（可独立运行，也可由 release-check.ps1 调用）。

检查项与前端顶栏同名同义：
  DATA_SOURCE             -> /api/v1/meta/system.dataSource      -> 顶栏「模拟数据源」
  EXECUTOR                -> /api/v1/meta/system.executor         -> 顶栏「模拟执行器」
  BOOST_REAL_EXECUTE      -> /api/v1/meta/system.boostRealExecute -> 顶栏「调控真实执行已开启」
  REPORT_DATA_PERIOD      -> /api/v1/meta/system.reportDataPeriod -> 顶栏「乘方数据 / 全域数据（历史）/ 合并口径」
  AUTO_BOOST_REAL_EXECUTE -> 批量页场景日志「自动追投真实执行」（P0 暂未在 /meta/system 下发）
  PRODUCT_PLAN_CREATE_API -> 新建商品计划分支（P0 暂未在 /meta/system 下发）

规则：
  - 六项任意一项在 backend/.env（或进程环境变量）里缺项/为空 -> 直接失败（退出码 1）；
  - 取值不在白名单 -> 直接失败；
  - release 档：REPORT_DATA_PERIOD 必须 OVER_ALL_DATA、PRODUCT_PLAN_CREATE_API 必须 overall_video；
  - rollback 档：PRODUCT_PLAN_CREATE_API 必须 uni_aweme，用于回滚演练前核对；
  - 服务可达时按同名同义字段回读 /meta/system，与 env 不一致 -> 失败（说明服务没重启或 env 没生效）；
  - 只打印这六个开关，不读取、不输出任何密钥。

用法：
  backend\\.venv\\Scripts\\python.exe scripts\\release_check.py
  backend\\.venv\\Scripts\\python.exe scripts\\release_check.py --profile rollback
  backend\\.venv\\Scripts\\python.exe scripts\\release_check.py --skip-api
  backend\\.venv\\Scripts\\python.exe scripts\\release_check.py --json-out logs\\release-check.json

退出码：0 通过；1 有失败项；2 参数/环境错误。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ENV_FILE = os.path.join(PROJECT_ROOT, "backend", ".env")
DEFAULT_API_BASE = "http://127.0.0.1:8000"

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}


class Item:
    def __init__(
        self,
        key: str,
        title: str,
        api_field: str,
        ui_location: str,
        allowed: list[str] | None = None,
        is_bool: bool = False,
        release_expected: str | None = None,
        rollback_expected: str | None = None,
        risk_when: str | None = None,
        risk_text: str = "",
    ) -> None:
        self.key = key
        self.title = title
        self.api_field = api_field
        self.ui_location = ui_location
        self.allowed = allowed or []
        self.is_bool = is_bool
        self.release_expected = release_expected
        self.rollback_expected = rollback_expected
        self.risk_when = risk_when
        self.risk_text = risk_text
        self.value = ""
        self.source = ""
        self.status = "fail"
        self.message = ""
        self.api_value = None
        self.api_present = False


def build_items() -> list[Item]:
    """六项发布检查项：顺序固定，便于发布单逐条勾选。"""
    return [
        Item(
            "DATA_SOURCE",
            "数据源",
            "dataSource",
            "顶栏「模拟数据源」标签（仅 mock 时出现）",
            allowed=["mock", "qianchuan"],
            risk_when="mock",
            risk_text="数据源为 mock，看板是模拟数据；生产发布前确认是否切到 qianchuan",
        ),
        Item(
            "EXECUTOR",
            "执行器",
            "executor",
            "顶栏「模拟执行器」标签（仅 mock 时出现）",
            allowed=["mock", "qianchuan"],
            risk_when="mock",
            risk_text="执行器为 mock，批量操作只写本地库，不会真正下发千川",
        ),
        Item(
            "BOOST_REAL_EXECUTE",
            "调控真实执行",
            "boostRealExecute",
            "顶栏「调控真实执行已开启」标签（true 时出现）",
            is_bool=True,
            risk_when="true",
            risk_text="调控真实执行已开启：确认后会真实创建调控任务并产生消耗",
        ),
        Item(
            "REPORT_DATA_PERIOD",
            "报表分区",
            "reportDataPeriod",
            "顶栏「乘方数据 / 全域数据（历史）/ 合并口径（乘方+全域）」",
            allowed=["OVER_ALL_DATA", "UNI_DATA", "ALL_DATA"],
            release_expected="OVER_ALL_DATA",
            rollback_expected="OVER_ALL_DATA",
            risk_when="ALL_DATA",
            risk_text="ALL_DATA 会把乘方与全域合并，ROI 无业务意义，只在明确需要时使用",
        ),
        Item(
            "AUTO_BOOST_REAL_EXECUTE",
            "自动追投真实执行",
            "autoBoostRealExecute",
            "顶栏不展示；批量页场景日志标签「自动追投真实执行」（需与 BOOST_REAL_EXECUTE 同时为 true 才建任务）",
            is_bool=True,
            risk_when="true",
            risk_text="自动追投真实执行已开启：每 5 分钟一轮可能真实建任务，必须确认 BOOST_REAL_EXECUTE 也符合预期",
        ),
        Item(
            "PRODUCT_PLAN_CREATE_API",
            "新建商品计划接口",
            "productPlanCreateApi",
            "顶栏不展示；看新建计划返回文案「已创建乘方商品推广计划 / 已创建商品推广计划」",
            allowed=["overall_video", "uni_aweme"],
            release_expected="overall_video",
            rollback_expected="uni_aweme",
        ),
    ]


def read_env_file(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path or not os.path.isfile(path):
        return values
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            name = name.strip()
            if name.lower().startswith("export "):
                name = name[7:].strip()
            if not name:
                continue
            values[name.upper()] = value.strip().strip('"').strip("'")
    return values


def process_env_map() -> dict[str, str]:
    """Windows 环境变量名不区分大小写，统一转大写后取用。"""
    return {str(k).upper(): str(v) for k, v in os.environ.items()}


def resolve_value(key: str, file_values: dict[str, str], env_values: dict[str, str]) -> tuple[str, str]:
    # pydantic-settings 的优先级：进程环境变量 > backend/.env
    if key in env_values:
        return env_values[key].strip(), "进程环境变量"
    if key in file_values:
        return file_values[key].strip(), "backend/.env"
    return "", ""


def normalize_bool(value: str) -> str:
    low = value.strip().lower()
    if low in TRUE_VALUES:
        return "true"
    if low in FALSE_VALUES:
        return "false"
    return value


def fetch_meta(api_base: str, timeout: float) -> tuple[dict | None, str]:
    url = api_base.rstrip("/") + "/api/v1/meta/system"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            return None, "返回不是 JSON 对象"
        return payload, ""
    except urllib.error.HTTPError as exc:
        return None, "HTTP {0}".format(exc.code)
    except urllib.error.URLError as exc:
        return None, "连接失败：{0}".format(exc.reason)
    except Exception as exc:  # noqa: BLE001 - 自检脚本任何异常都只作为不可达
        return None, "请求异常：{0}".format(exc)


def apply_api(item: Item, meta: dict) -> None:
    if item.api_field in meta:
        item.api_present = True
        item.api_value = meta.get(item.api_field)
        return
    item.api_present = False
    item.api_value = None


def mark(item: Item, status: str, message: str) -> None:
    rank = {"pass": 0, "warn": 1, "fail": 2}
    if rank[status] >= rank[item.status]:
        item.status = status
        item.message = message


def check_item(item: Item, profile: str, meta: dict | None, api_status: str) -> None:
    if not item.value:
        item.status = "fail"
        item.message = "缺项：env 文件与进程环境变量都没有配置 {0}".format(item.key)
        return

    value = normalize_bool(item.value) if item.is_bool else item.value
    item.value = value

    if item.is_bool:
        if value not in ("true", "false"):
            item.status = "fail"
            item.message = "取值非法：{0}（只接受 true/false）".format(item.value)
            return
    elif item.allowed and value not in item.allowed:
        item.status = "fail"
        item.message = "取值非法：{0}（可选 {1}）".format(item.value, " / ".join(item.allowed))
        return

    expected = item.release_expected if profile == "release" else item.rollback_expected
    if expected and value != expected:
        item.status = "fail"
        item.message = "{0} 档要求 {1}={2}，当前为 {3}".format(profile, item.key, expected, value)
        return

    item.status = "pass"
    item.message = "已配置"

    if item.risk_when and value == item.risk_when and item.risk_text:
        mark(item, "warn", item.risk_text)

    if not meta:
        mark(item, "warn", "已按 --skip-api 只校验 env，未回读 /meta/system；发布前必须再跑一次在线检查")
        return

    if not item.api_present:
        if item.api_field in ("autoBoostRealExecute", "productPlanCreateApi"):
            mark(item, "warn", "/meta/system 未下发 {0}；P0 阶段以 env 为准，建议后端补齐同名字段".format(item.api_field))
        else:
            mark(item, "fail", "顶栏字段缺失：/meta/system 没有 {0}（前端顶栏无法显示该状态）".format(item.api_field))
        return

    api_value = item.api_value
    api_norm = normalize_bool(str(api_value)) if item.is_bool else str(api_value)
    if api_norm != value:
        mark(
            item,
            "fail",
            "env={0} 与 /meta/system.{1}={2} 不一致：服务未重启或 env 未生效".format(
                value, item.api_field, api_value
            ),
        )
    else:
        mark(item, "pass", "env 与 /meta/system.{0} 一致".format(item.api_field))

    # 顶栏实际读的是派生字段：mockDataSource / mockExecutor，必须与源字段同义。
    derived = {
        "DATA_SOURCE": ("mockDataSource", value == "mock"),
        "EXECUTOR": ("mockExecutor", value == "mock"),
    }.get(item.key)
    if derived and derived[0] in meta:
        field, expected_flag = derived
        if bool(meta.get(field)) != expected_flag:
            mark(
                item,
                "fail",
                "顶栏字段不一致：{0}={1}，但 {2}={3}".format(
                    item.api_field, value, field, meta.get(field)
                ),
            )


def print_report(items: list[Item], profile: str, env_file: str, api_base: str, api_status: str) -> None:
    print("==========================================================")
    print(" 千川 P1 发布检查单 · 六项（{0} 档）".format(profile))
    print("==========================================================")
    print(" env 文件：{0}".format(env_file if os.path.isfile(env_file) else env_file + "（不存在）"))
    print(" 服务地址：{0}（{1}）".format(api_base, "可达" if api_status == "" else "不可达：" + api_status))
    print("")
    for idx, item in enumerate(items, start=1):
        flag = {"pass": "[✓]", "warn": "[!]", "fail": "[X]"}[item.status]
        print("{0} {1}. {2}（{3}）".format(flag, idx, item.title, item.key))
        print("     值：{0}".format(item.value if item.value else "（缺失）"))
        print("     来源：{0}".format(item.source or "—"))
        print("     前端：{0}".format(item.ui_location))
        if item.api_present:
            print("     回读：/meta/system.{0} = {1}".format(item.api_field, item.api_value))
        print("     结论：{0}".format(item.message))
    fails = [i for i in items if i.status == "fail"]
    warns = [i for i in items if i.status == "warn"]
    ready = len(items) - len(fails)
    print("")
    print("----------------------------------------------------------")
    print(" 结果：六项齐全 {0}/6（完全一致 {1} 项，提醒 {2} 项，失败 {3} 项）".format(
        ready, len(items) - len(fails) - len(warns), len(warns), len(fails)))
    if fails:
        print(" 发布门禁：未通过，禁止发布。先补齐/修正上面 [X] 项并重启后端。")
    else:
        print(" 发布门禁：通过。把本页结果附到发布单。")
    print("==========================================================")


def main() -> int:
    parser = argparse.ArgumentParser(description="千川 P1 发布检查单（六项门禁）")
    parser.add_argument("--env-file", default=DEFAULT_ENV_FILE, help="默认 backend/.env")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE, help="默认 http://127.0.0.1:8000")
    parser.add_argument("--profile", choices=["release", "rollback"], default="release",
                        help="release=正式发布；rollback=回滚演练前核对")
    parser.add_argument("--skip-api", action="store_true",
                        help="只校验 backend/.env，不要求服务在线（服务尚未启动时用）")
    parser.add_argument("--timeout", type=float, default=5.0, help="接口超时秒数，默认 5")
    parser.add_argument("--json-out", default="", help="可选：把检查结果写成 JSON 文件")
    args = parser.parse_args()

    env_file = os.path.abspath(args.env_file)
    env_values = process_env_map()
    file_values = read_env_file(env_file)
    items = build_items()

    for item in items:
        item.value, item.source = resolve_value(item.key, file_values, env_values)

    meta, api_status = fetch_meta(args.api_base, args.timeout)
    if meta is None and not args.skip_api:
        for item in items:
            item.status = "fail"
            item.message = "服务不可达：{0}（重启后端后再跑；仅查 env 可加 --skip-api）".format(api_status)
    else:
        if meta:
            for item in items:
                apply_api(item, meta)
        for item in items:
            check_item(item, args.profile, meta, api_status)

    print_report(items, args.profile, env_file, args.api_base, api_status)

    failed = any(item.status == "fail" for item in items)
    result = {
        "checkedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "profile": args.profile,
        "envFile": env_file,
        "apiBase": args.api_base,
        "apiReachable": meta is not None,
        "apiStatus": api_status,
        "result": "fail" if failed else "pass",
        "items": [
            {
                "key": item.key,
                "title": item.title,
                "value": item.value,
                "source": item.source,
                "status": item.status,
                "message": item.message,
                "apiField": item.api_field,
                "apiPresent": item.api_present,
                "apiValue": item.api_value,
            }
            for item in items
        ],
    }
    if args.json_out:
        out = os.path.abspath(args.json_out)
        folder = os.path.dirname(out)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print(" 已写入：{0}".format(out))

    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(2)
