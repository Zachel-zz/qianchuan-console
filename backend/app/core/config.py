"""应用配置：所有敏感配置只允许来自环境变量 / backend/.env，不下发前端。"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "千川多账户盯盘与批量操作后台"
    api_prefix: str = "/api/v1"
    database_url: str = "sqlite:///./data/qianchuan_ops.db"

    jwt_secret: str = "dev-only-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720

    data_source: str = "mock"  # mock | qianchuan
    executor: str = "mock"  # mock | qianchuan
    # 调控任务真实执行开关：默认关闭，开启后会调用千川 control_task/create 写接口
    boost_real_execute: bool = False

    # 直播大屏单次取数硬超时：超过后立即回退上一次成功快照，避免前端 30 秒超时后显示空 0
    live_board_build_timeout_seconds: float = 25.0

    # 录屏导入根目录（Windows 运行机建议指向插件/人工落盘的共享目录）。
    # 留空 = backend/data/live_recordings；只读路径与元数据，不做转码/删除。
    recording_import_dir: str = ""

    # 自动追投：每 5 分钟一轮的检测与判断。默认开启（只做判断，不建任务）。
    auto_boost_enabled: bool = True
    # 自动追投真实执行开关：默认关闭；必须和 boost_real_execute 同时为 true 才会建任务
    auto_boost_real_execute: bool = False
    # 注意：ROI 系数 / 追投方式 / 预算 / 时长 / 停投比例 / 每轮上限等业务参数
    # 一律存 live_auto_boost_settings（前端可读可改），不再放配置常量

    max_batch_size: int = 50
    account_hourly_call_limit: int = 60
    plan_cooldown_seconds: int = 60
    mock_fail_rate: float = 0.0  # 仅用于演练失败与回滚

    roi_threshold: float = 1.5
    overspend_ratio: float = 1.2
    budget_alert_ratio: float = 0.85
    # 「消耗偏慢」：与账户自身近 N 天同一时段日均消耗比较，低于该比例才报警
    underpace_ratio: float = 0.7
    underpace_history_days: int = 7
    underpace_min_samples: int = 3
    underpace_history_ttl_seconds: int = 1800
    underpace_refresh_seconds: int = 300

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    auto_seed: bool = True

    # 千川开放平台凭证，仅后端可见
    qc_app_id: str = ""
    qc_app_secret: str = ""
    qc_redirect_uri: str = ""
    qc_api_base: str = "https://ad.oceanengine.com"
    # 素材实时榜直连千川用（不影响 DATA_SOURCE=mock 的主链路）
    qc_access_token: str = ""
    qc_token_file: str = ""

    # 报表分区（report/uni_promotion/data/get 的 data_period 是可选参数，SDK 未标必填；
    # 且 Javadoc 注明仅当 adlab_scene=OVERALL_PROJECT 时支持传入）：
    # OVER_ALL_DATA=乘方期间（升级后当前口径）；UNI_DATA=全域期间（升级前历史）；
    # ALL_DATA=两阶段合并（默认值，不传即取它），合并后 ROI 无业务意义，
    # 因此不作为本仓库默认值，只能在明确需要时显式选择。
    # 注意：report/uni_promotion/dimension_data/room/get 的 SDK 参数表未声明该参数，B 不传。
    report_data_period: str = "OVER_ALL_DATA"

    # 新建商品计划走哪个千川写接口：
    #   overall_video=乘方主线（契约 v1.1 §2.3，overall_video/create）；
    #   uni_aweme=旧全域创编入口，仅作本地/灰度回滚验证用，不设为默认。
    product_plan_create_api: str = "overall_video"

    # 素材原片直链代理（用户自有中转服务，可选）：
    # 支持 {advertiserId} / {materialId} / {videoId} 三个占位符，
    # 返回 JSON 里任意层级出现 http 视频地址即可被解析；留空则只走千川官方接口。
    material_video_proxy_url: str = ""
    # 代理需要的额外请求头，格式 "Key: Value"，多条用 | 分隔
    material_video_proxy_headers: str = ""
    material_video_proxy_timeout: float = 15.0

    # ---------- 原片拉片 LLM（OpenAI 兼容协议，智谱 GLM / 豆包 / Kimi 等均可接入） ----------
    # 总开关：不配置 api_key 时拉片功能整体不可用，诊断面板显示「未配置」而非报错
    material_llm_enabled: bool = True
    # OpenAI 兼容 base_url：智谱 https://open.bigmodel.cn/api/paas/v4；火山方舟 https://ark.cn-beijing.volces.com/api/v3
    material_llm_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    material_llm_api_key: str = ""
    # 默认拉片模型：日常批量周报用 GLM 5.3 Flash（低成本）；重点素材精拉建议 GLM 5.4 / Qwen 4 Max
    material_llm_model: str = "glm-5.3-flash"
    # 精拉模型（面板单条「深度拉片」按钮使用），留空则回落到 material_llm_model
    material_llm_pro_model: str = ""
    # 抽帧：每 N 秒一帧，最多取 max_frames 帧（控制 token 成本）
    material_llm_frame_interval_sec: int = 3
    material_llm_max_frames: int = 12
    material_llm_timeout: float = 180.0

    # ---------- 火山方舟（Doubao-Seed-2.1-lite）：拉片默认 provider ----------
    # 配了 ark_api_key 就整体切到方舟（帧模式 + 视频模式都走方舟）；
    # 留空时回退上面的智谱配置，回退只改 env、不改代码。key 只从环境变量读，不打日志不下发前端。
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    ark_api_key: str = ""
    # 模型 ID：方舟控制台「开通管理」里的模型名称，形如 doubao-seed-2-1-lite-260915
    ark_model: str = "doubao-seed-2-1-lite-260915"
    # 视频模式（第二档，默认开）：整段原片作为视频输入，服务端抽帧 + 听内嵌音频，
    # 可替代本地 ASR；任何失败都降级到帧模式（第一档）。
    material_llm_video_enabled: bool = True
    # 视频抽帧率：2 fps 足够看清服装款式与字幕，再高 token 线性涨
    material_llm_video_fps: int = 2
    # 视频理解是长请求（11 秒片实测 2 分钟级），超时至少 600 秒
    material_llm_video_timeout: float = 600.0
    # 单视频输入 token 上限（方舟公示 80K）：上传前按 fps × 时长粗筛，超限直接降级帧模式
    material_llm_video_token_limit: int = 80000

    # ---------- 拉片前本地语音转写（faster-whisper，CPU） ----------
    # 总开关：关闭后拉片只用画面，不跑 ASR（批量赶时间 / CPU 紧张时一键关）
    material_asr_enabled: bool = True
    # 独立环境解释器，留空用 <项目根>/.asr-venv/Scripts/python.exe（不污染 backend/.venv）
    material_asr_python: str = ""
    # 转写脚本，留空用 <backend>/data/asr_transcribe.py
    material_asr_script: str = ""
    # 输出/缓存目录，留空用 <backend>/data/asr_out；已有 <stem>.asr.json 直接复用
    material_asr_out_dir: str = ""
    material_asr_model: str = "small"
    # 转写线程数：ASR 是 CPU 密集，默认只吃 4 线程，避免和抽帧/批量拉片抢满 CPU
    material_asr_threads: int = 4
    material_asr_timeout: float = 900.0

    # 飞书群机器人（只读 MVP）：长连接事件订阅，跟随后端进程启动
    feishu_bot_enabled: bool = True
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    # 允许响应的群 chat_id，逗号分隔；留空表示不限制（仅建议测试期使用）
    feishu_allowed_chat_ids: str = ""
    # 卡片操作白名单：open_id|姓名，逗号分隔；留空表示任何人都不能执行按钮操作
    feishu_operator_whitelist: str = ""
    # 单实例锁文件；留空用 backend/data/feishu_bot.lock
    feishu_lock_file: str = ""
    # 每日 08:00 渠道预算提醒卡片发往的群
    feishu_daily_report_chat_id: str = "oc_76cee5dfdde19f8951a638c0b96958a4"

    # 直播盯盘调度：状态探测 60 秒（开播/下播精确到分钟）、素材快照 300 秒
    live_monitor_enabled: bool = True
    live_status_probe_seconds: int = 60
    live_snapshot_seconds: int = 300
    # 5 分钟快照单 topic 最大翻页数：200 行/页，6 页覆盖当日消耗最高的 1200 条素材
    live_snapshot_max_pages: int = 6

    # 商品维度 / 计划-商品-素材归属 / 素材日消耗拆分
    product_catalog_enabled: bool = True
    # 首次启动回溯天数（含当天），单日一次请求，最多不超过 180 天
    product_catalog_backfill_days: int = 3
    # 定时检查间隔：素材日报按日补，商品库/计划关系每天刷新一次
    product_catalog_interval_seconds: int = 1800
    # 3~11 天历史补采的滚动刷新间隔：每 2 小时轮到一个日期，避免每轮重拉 11 天
    # 把全局 20 QPS 打满（今天/昨天仍然每轮必刷）。
    product_catalog_rolling_seconds: int = 7200
    # 任务级并行：账户之间并行，单账户串行（同账户同接口不跨日期/跨计划并发）。
    # 4 个 worker 对应 5 个账户，留 1 个请求槽给手动刷新/余额/状态探测。
    product_catalog_parallel_workers: int = 4

    # 千川出站请求全局限流（所有回源请求共享；只约束上游接口，
    # 读本地库的商品库/素材库查询不经过这里，不受影响）。
    # 2026-12-07 官方规则：40100=接口总频控（全体开发者共享、无罚则，可重试）；
    # 40110=开发者秒级/QPM 频控，只有它才处罚。开发者 QPM 违规线 = QPS 配额 × 100
    # （uni_promotion/list 100 QPS → 10,000 次/分钟），20 QPS=1,200 次/分钟，仍有 8 倍余量。
    # 2026-12-08 回落：40 QPS/32 并发在 5×5 补采中没有带来可测量提速（瓶颈是任务串行），
    # 反而放大 40100 风险，因此回到 20 QPS / 8 并发；接口 ratio 配置保持不变。
    qc_request_max_concurrency: int = 8
    qc_request_qps: float = 20.0
    # 前后台分通道：后台补采/快照/对账最多用 60% 全局 QPS（12 QPS）与 4 个并发，
    # 前台（大屏轮询、批量面板、写操作）始终保留剩余配额与并发。
    qc_background_qps_ratio: float = 0.6
    qc_background_max_concurrency: int = 4
    # 同一接口跨账户最小发车间隔：只是下限，实际间隔 = max(0.02, 1/接口目标QPS)。
    # 20 QPS 全局间隔 0.05 秒，因此 0.02 秒不会被触发成瓶颈，也不会放开突发。
    qc_interface_min_interval_seconds: float = 0.02
    # 按平台配额的比例给每个接口设上限：已知 100 QPS → 20 QPS；
    # 50 QPS → 10 QPS；配额未知的接口（如 ad/product/get）保守按 5 QPS，
    # 确保绝不触碰「QPS 配额 × 100」的分钟级 40110 罚则。
    # 注：report/data 的 ratio=0.4 目标 40 QPS，会被全局 20 QPS 压到实际 20 QPS。
    qc_interface_quota_ratio: float = 0.2
    qc_unknown_interface_qps: float = 5.0
    # 40100 只冷却本接口：固定 1.5 秒 ± 0.5 秒抖动（旧版 1/2/4/8 秒递增已移除）。
    qc_rate_limit_cooldown_seconds: float = 1.5
    qc_rate_limit_cooldown_jitter_seconds: float = 0.5
    # 单接口连续撞线达到 N 次后，只暂停该接口 30~60 秒（默认 45 秒），
    # 其它接口与全局 QPS 不受影响；旧版全局 streak/全局熔断已移除。
    qc_rate_limit_interface_streak_limit: int = 3
    qc_rate_limit_interface_pause_seconds: float = 45.0
    # 同一接口连续 N 秒不再撞线后，连续计数归零（成功响应也会立即归零）
    qc_rate_limit_recover_seconds: int = 60
    # 已登记账户可受全局并发/QPS 约束并行；未登记账户彼此串行
    qc_known_advertiser_ids: str = (
        "1721805372122123,1750433182156815,1772821825448963,"
        "1800998531129353,1866351496458307"
    )
    # 同键回源结果短期复用（秒）；0 表示只合并并发中的相同请求
    qc_request_dedupe_ttl_seconds: float = 0.0
    # 计划素材共享缓存：素材池、自动加素材、大屏兜底共用同一份逐计划清单。
    # 300 秒与素材池采集节拍一致，保证同一轮自动化里加素材直接复用素材池结果。
    qc_plan_material_cache_ttl_seconds: float = 300.0
    # 实测 5 个账户单计划最大 35 页（3,452 条/100 条一页）；40 页留出余量并防止异常翻页打爆配额。
    qc_plan_material_max_pages: int = 40
    # 读接口新鲜度契约：本地数据最后写入时间在 fresh 内标「新鲜」，超过 stale 标「过期」。
    qc_read_fresh_seconds: int = 900
    qc_read_stale_seconds: int = 3600
    # 调控任务后台对账：与前台任务缓存 5 分钟对齐，对账差异写本地快照与审计
    qc_control_task_reconcile_enabled: bool = True
    qc_control_task_reconcile_seconds: int = 300

    # 服务自重启：服务名 + 非本机调用时的一次性确认 token。
    # 本机 127.0.0.1 调用只需登录且具备 user:manage 权限；跨机调用必须带 token。
    qc_service_name: str = "QianchuanConsole"
    restart_confirm_token: str = ""

    # 后台导出基准差额监控：11~50 天每日比对；第 50 天每日确认，连续 N 次一致后冻结。
    # 只读本地库，不发起千川接口请求。
    baseline_monitor_enabled: bool = True
    baseline_monitor_interval_seconds: int = 1800
    # 观察 14 天无异常后可关闭比对，直接读导出（总开关）
    baseline_monitor_compare_enabled: bool = True
    baseline_monitor_daily_compare_hour: int = 4
    baseline_monitor_daily_compare_minute: int = 30
    baseline_monitor_freeze_hour: int = 5
    baseline_monitor_freeze_minute: int = 0
    baseline_monitor_freeze_verify_days: int = 3
    # 冻结满 N 天后视为稳定，直接读导出、不再比对
    baseline_monitor_auto_skip_days: int = 14

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def feishu_chat_whitelist(self) -> list[str]:
        return [item.strip() for item in self.feishu_allowed_chat_ids.split(",") if item.strip()]

    @property
    def feishu_operators(self) -> dict[str, str]:
        """open_id -> 姓名；未写姓名时用 open_id 后 8 位兜底。"""
        result: dict[str, str] = {}
        for item in self.feishu_operator_whitelist.split(","):
            entry = item.strip()
            if not entry:
                continue
            open_id, _, name = entry.partition("|")
            open_id = open_id.strip()
            if open_id:
                result[open_id] = name.strip() or open_id[-8:]
        return result

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def llm_uses_ark(self) -> bool:
        """拉片是否走火山方舟：配了 ARK_API_KEY 就走方舟，否则回退智谱。"""
        return bool((self.ark_api_key or "").strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
