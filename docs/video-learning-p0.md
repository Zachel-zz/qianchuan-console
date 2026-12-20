# 批量视频拆解 + 学习层 + 单场下钻（P0 方案）

> 版本：v0.1（2026-12-20）｜角色：业务产品设计师｜状态：待评审
> 本文只做设计，不改业务代码；所有涉及口径的表述都注明依据或标「待确认」。

## 0. 依据、前提与 clean-room 声明

### 0.1 已核对的仓库依据

| 依据 | 位置 | 本方案的使用方式 |
|---|---|---|
| 录屏底座表与字段、幂等规则、目录约定 | [live-recording-foundation.md](file:///workspace/qianchuan-console-7nrfhouv/docs/live-recording-foundation.md) | 全部复用，不重建表、不改导入链路 |
| 录屏/资产/片段/主播/画像 ORM | [live_recording.py](file:///workspace/qianchuan-console-7nrfhouv/backend/app/models/live_recording.py) | 新增表只做「拆解任务 / 学习条目 / 证据帧」；片段表只加 1 个可空列 |
| 拆解片段写入与版本幂等 | [live_recording_service.py](file:///workspace/qianchuan-console-7nrfhouv/backend/app/services/live_recording_service.py#L1294-L1361) | 复用 `replace_segments` 的「同版本整体替换」语义 |
| 场次/商品/人群的可得性三态 | [implementation.md](file:///workspace/qianchuan-console-7nrfhouv/docs/implementation.md#L116-L166) | 沿用 `ok/empty/unavailable/error` 与「不用 0 补」 |
| 场次画像（人群结论） | [live_audience_service.py](file:///workspace/qianchuan-console-7nrfhouv/backend/app/services/live_audience_service.py) | 学习条目只挂 `dim_persona_profile` 引用，不复制画像数据 |
| 已有抽帧 / ASR / 拉片能力 | [llm_video_insight_service.py](file:///workspace/qianchuan-console-7nrfhouv/backend/app/services/llm_video_insight_service.py)、[config.py](file:///workspace/qianchuan-console-7nrfhouv/backend/app/core/config.py) 中 `material_asr_*` / `material_llm_*` | P0 直接复用 ffprobe/ffmpeg 抽帧与本地 faster-whisper 转写，不另造一套 |
| 场次下钻 UI 现状 | [LiveSessionDrawer.vue](file:///workspace/qianchuan-console-7nrfhouv/frontend/src/components/dashboard/LiveSessionDrawer.vue#L539-L610) | 「录屏与内容」tab 内追加只读子块，不改既有四态结构 |
| 权限与数据范围 | [permissions.py](file:///workspace/qianchuan-console-7nrfhouv/backend/app/core/permissions.py) | 读沿用 `dashboard:view` / `live:view`，新增写权限码 1 个 |

**缺失文档说明**：任务提到的 `docs/直播分析页_场次同步与素材下钻_方案.md` 在 `docs/`、全仓 grep 与 `git log --all --name-only` 中均无匹配，**该文件不存在于当前工作区与 master 分支**。本方案因此以 `docs/live-recording-foundation.md` + 实际代码 + `docs/implementation.md` 的口径为准。若该文档在其它机器/分支，请回传后我再对齐，避免两份方案冲突。

### 0.2 ClipDirector：只借鉴公开信息架构，不取代码

- 附件《使用说明.txt》是**面向用户的公开产品说明**，不是源码。可借鉴的只有三件事的产品意图：①「批量投喂 → 自动排队拆解」；②「结果进学习库，可按日/周/月与类目看」；③「拆解只留结构化结果与关键帧，不留原片原声」。
- **不复制**其代码、配置文件结构（`replica_templates.json`、`learning_library.json` 等）、JSON 字段命名、11 类目 25 套风格 / 转场 / 滤镜 / BGM 库、模板渲染逻辑。
- **不复刻**其 UI（四步向导、分镜脚本面板、成片导出的交互形态）。
- 本文所有 schema、状态机、字段命名均按千川盯盘台既有约定重新设计；与其产物结构如有相似，属业务共性，不构成代码复用。
- 明确前提：**源码授权未确认**，因此本方案不含任何「调用 ClipDirector 接口/复用其模型运行时」的设计；其 `runtime\llama`、`models\Qwen3.5-4B` 目录结构也不作为我们的接口契约。

### 0.3 运行前提（待用户确认，见第 6 章）

- 本地模型：运行机上已有 Qwen3.5-4B（Q6_K 主模型 + mmproj-BF16 视觉模块），我们**通过可配置的本地 sidecar 调用**，路径全部走环境变量，模型与运行时**不进 Git**。
- sidecar 由谁提供、用什么运行时（llama.cpp server / 其它 OpenAI 兼容服务）、端口与设备策略，需要确认；本文只定义 console 侧的调用契约与降级规则。

---

## 1. 范围与非目标

### 1.1 范围内（P0）

1. **批量拆解**：在录屏列表里多选已导入的 `live_recording`，或上传单个视频文件（落在录屏底座 `_uploads/`），发起批量拆解任务。
2. **学习层**：把拆解结果结构化落库（时间段 / 主播 / 商品 / 场景标签 / 口播转写 / 画面质量与证据帧 / 置信度 / 模型版本 / 失败原因），支持按账户、日期、场次、主播、商品、场景标签、质量档筛选。
3. **两处只读展示**：
   - 直播分析 → 场次详情 →「录屏与内容」内的「视频学习」子块（单场下钻）；
   - 独立的「视频学习」分析工具页（跨场次、跨账户的学习条目列表与单条详情）。
4. **可运行/不可运行的显式状态**：sidecar 未配置、未加载、显存不足、ASR 不可用，都要有明确文案，且**不产生假数据**。

### 1.2 非目标（P0 明确不做）

| 不做 | 原因 |
|---|---|
| 整站剪辑 / 成片导出 / 分镜重排 / BGM 匹配 | 与投放业务无关，属 ClipDirector 的产品域 |
| 复刻 ClipDirector 的 UI、模板库、风格预设、导出档位 | clean-room 边界（§0.2） |
| 把 4GB 级模型权重、mmproj、运行时打进仓库或镜像 | 体积与授权问题；只允许运行机本地目录 + 环境变量指向 |
| 实时逐帧 / 直播中在线拆解 | 成本与稳定性不可控；P0 只处理**已落盘录屏**，T+1 级 |
| 声纹识别主播、人脸库、顾客身份识别 | 合规与准确率风险；主播只做「台账别名匹配 + 模型推断」并标推断 |
| 对秒级成交/观众反应的归因 | 平台无秒级成交；录屏与场次时间未逐帧校准（见 foundation §4.1） |
| 自动生成投放动作 / 回写计划 | 与 `docs/ai-analyst-design.md` 红线一致：模型无执行通路 |
| 视频转码、剪辑、删除原片 | 底座明确「只登记、不转码、不删除」（foundation §9） |
| 多机/多 GPU 调度 | P0 单机单 sidecar；多实例需 Redis 队列，留到后续 |

### 1.3 与既有能力的边界

- 本模块**只读** `live_recording` / `live_recording_asset` 的文件路径，不搬移、不转码、不删源文件；临时抽帧目录用完即清。
- 不接管「素材库原片拉片」（`llm_video_insight_service` 服务的是千川投放素材，走云端 LLM）；本模块服务的是**直播录屏**，走**本地 sidecar**，两条链路互不影响，但共用 ffmpeg 抽帧与本地 ASR 配置。

---

## 2. 拆解输出 schema

### 2.1 单条录屏的拆解产物（run 级）

```json
{
  "schemaVersion": "vl.segment.v1",
  "analysisVersion": "vl-p0.qwen3.5-4b-q6k.pipeline-1",
  "recordingId": 128,
  "advertiserId": "1721805372122123",
  "roomId": "7720982503498435362",
  "statDate": "2026-12-20",
  "engine": {
    "device": "cuda",
    "textModel": "qwen3.5-4b-q6k",
    "visionModel": "qwen3.5-4b-mmproj-bf16",
    "asrModel": "faster-whisper-small",
    "sidecarVersion": "（由 sidecar /health 返回，可能为空）"
  },
  "video": {
    "durationSec": 14820.0,
    "width": 720, "height": 1280, "fps": 30.0,
    "sampledFrames": 7410,
    "frameIntervalSec": 2.0,
    "timeBasis": "recording_wallclock"
  },
  "segments": [
    {
      "startSec": 0.0,
      "endSec": 312.5,
      "segmentType": "host",
      "hostId": "h_lin",
      "hostSource": "alias_match",
      "productId": "",
      "transcript": "欢迎来到直播间，今天这款羽绒服……",
      "sceneTags": ["开场", "全景", "口播讲解"],
      "visualQuality": {
        "sharpness": 0.71,
        "brightness": 0.52,
        "blackFrameRatio": 0.0,
        "frozenRatio": 0.0,
        "occlusion": "none",
        "score": 0.68
      },
      "evidenceFrames": [
        {"sec": 1.0, "framePath": "vl/128/vl-p0.../f_0001.jpg", "thumbPath": "vl/128/vl-p0.../t_0001.jpg"},
        {"sec": 156.0, "framePath": "vl/128/vl-p0.../f_0156.jpg", "thumbPath": "vl/128/vl-p0.../t_0156.jpg"}
      ],
      "confidence": 0.86,
      "inferred": ["sceneTags", "hostId", "productId"],
      "computed": ["visualQuality.sharpness", "evidenceFrames.sec"],
      "modelVersion": "vl-p0.qwen3.5-4b-q6k.pipeline-1"
    }
  ]
}
```

字段与既有 `live_recording_segment` 的映射（**不新建时间轴表**）：

| 输出字段 | 落库位置 | 说明 |
|---|---|---|
| `startSec` / `endSec` / `segmentType` / `hostId` / `productId` / `transcript` / `confidence` / `analysisVersion` | `live_recording_segment` 同名列 | 完全复用，字段名与既有 DTO 一致 |
| `sceneTags` | `live_recording_segment.tags_json` | 只放**短标签字符串**，不加前缀、不塞 JSON |
| `hostSource` / `inferred` / `computed` / `visualQuality` / `modelVersion` | `live_recording_segment.detail_json`（新增可空列，经 `init_db._EXTRA_COLUMNS` 补列） | 避免改动既有列语义；老数据该列为空即「无明细」 |
| `evidenceFrames[]` | `video_learning_frame`（新表） | 按 `learning_item_id + segment_index + frame_sec` 唯一，不 FK 到 segment 行（片段会被整版本替换） |
| run 级 `engine` / `video` / 失败原因 | `video_analysis_run`（新表） | 一次「录屏 × 版本」一行，重试累加 `attempts` |

### 2.2 可算 / 只能模型推断 / 不可得（P0 必须按此标注）

**A. 可算（确定性，代码硬规则，不经过模型）**

| 项 | 方法 | 依据 |
|---|---|---|
| 视频时长、分辨率、帧率、码率 | ffprobe | 仓库已有 `_probe_duration` 同类实现 |
| 镜头切换点 | ffmpeg `scdet` / 场景检测阈值 | 现有拉片已用同类方法 |
| 黑帧、静帧、卡顿占比 | 帧差 + 亮度直方图 | 纯计算 |
| 画面锐度（拉普拉斯方差）、亮度 | 抽帧后计算 | 纯计算 |
| 静音段、音量包络 | ffmpeg `silencedetect` / 音量 | 纯计算 |
| 口播文本与逐句时间戳 | 本地 faster-whisper（`material_asr_*` 同款） | ASR 属「工具事实层」，仍需人工可校正 |
| 商品 ID 是否出现在本场商品清单 | 与 `fact_live_session_product` / `live_product_catalog_item` 交叉 | 只有商品目录快照有的才能核 |
| 录屏与场次的对齐误差 | `recorded_start` vs `dim_live_room_session.room_start_at` | 只能给出「墙钟差」，**不是帧级校准** |

**B. 只能模型推断（必须带置信度与 `inferred` 标记）**

| 项 | 为什么是推断 | P0 收敛方式 |
|---|---|---|
| 场景/画面标签（讲解、试穿、上身、特写、对比、贴片大字报、空镜） | 语义判断，无平台真值 | 固定**封闭标签集**（8 个），模型只允许选集合内标签，超出丢弃 |
| 主播归属（多人/画外音时） | 依赖台账别名 + 画面判断 | 先按 `live_host.aliases` 文本命中，未命中才用视觉；两者冲突时记 `hostSource=conflict` 并降置信度 |
| 商品与时间段的对应 | 画面里的商品需要识别，且可能不出现在镜头里 | 只做「口播提到 + 商品目录命中」双条件；单条件时 `productId` 留空，不猜 |
| 口播语义标签（卖点/价格/CTA/信任背书） | 语言理解 | 规则关键词优先，模型只补漏；结论落 `tags_json`，不参与任何指标计算 |
| 画面质量主观项（遮挡、主体是否清晰、信息是否可读） | 主观 | 给 0~1 分 + 一句证据描述；分数不与其他条目跨账户横比 |
| 置信度本身 | 模型自评 | 仅作排序/筛选用，不当作准确率 |

**P0 封闭场景标签集（8 个，超出即丢弃，不做同义扩展）**

| 标签 | 判定线索（示例） | 备注 |
|---|---|---|
| `开场` | 前 60 秒、无商品讲解 | 与「黄金三秒」类结论配合使用 |
| `口播讲解` | 主播正脸 + 连续语音 | 最基础标签 |
| `商品特写` | 商品占画面主体、无人物面部 | 需要视觉模型 |
| `上身/试用` | 人物穿着/使用商品 | 服装类核心标签 |
| `对比展示` | 同屏 ≥2 个商品 | 依赖画面判断 |
| `贴片大字报` | 画面存在大面积文字贴片 | 与 OCR 结合，OCR 结果只做证据不做结论 |
| `场景空镜` | 无人物、无商品主体 | |
| `其他` | 无法归入以上 | 兜底，不参与统计排名 |

> 标签集版本写入 `analysis_version`；新增/改标签必须升版本，旧结果不重算。

**C. 不可得（P0 一律返回 `null` + 原因，禁止 0 或编造）**

| 项 | 原因 |
|---|---|
| 秒级成交 / GMV / ROI | 平台无秒级归因（`report/uni_promotion/data/get` 无 room 维度、场次接口无秒级） |
| 观众逐秒反应、在线人数曲线对齐到秒 | 插件 `room_metrics.jsonl` 是轮询快照，且与视频未逐帧校准（foundation §4.1） |
| 未拍进画面的内容（后台操作、私下沟通） | 物理不可得 |
| 被平台裁切/遮挡的画面、下架商品 | 数据不存在 |
| 精确主播身份（无台账时） | 不做声纹/人脸库；只能「未知主播」 |
| 商品价格/库存/规格（目录快照缺失时） | 快照本身 `product_id=null`、无规格库存（foundation §4.2） |
| 原声 BGM 版权信息 | 容器无该元数据 |

### 2.3 失败原因枚举（run 级 `errorCode`）

`video_missing`（无视频资产）、`video_unreadable`（ffprobe 失败/编码不支持）、`video_too_long`（超配置上限）、`sidecar_unconfigured`、`sidecar_unreachable`、`sidecar_oom`（显存不足）、`asr_unavailable`、`asr_timeout`、`vision_timeout`、`frame_extract_failed`、`merge_failed`、`persist_failed`、`canceled`。

每个失败都写 `errorMessage`（人话，含阶段名）与 `failedStage`，**不写任何 segment 行**。

---

## 3. 数据模型

### 3.1 总原则

- 复用：`live_recording`（录屏主记录）、`live_recording_asset`（视频资产路径）、`live_recording_segment`（时间轴）、`live_host` / `live_host_schedule`（主播）、`dim_persona_profile`（人群结论）、`dim_live_room_session`（场次）、`fact_live_session_product` / `live_product_catalog_*`（商品口径）。
- 新增仅 3 张表 + 1 个可空列；**不重建时间轴表**，避免与 `replace_segments` 双写。
- 时间列沿用仓库约定：库内 UTC，`stat_date` 为北京开播日。
- 建表方式沿用 `db/init_db.py` 的 `create_all` + `_EXTRA_COLUMNS`（SQLite 直接补列；Postgres 需补 `backend/sql/` 脚本）。

### 3.2 新增表 1：`video_analysis_run`（拆解运行记录）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `recording_id` | int，索引 | 指向 `live_recording.id`，**不建 FK**（与底座风格一致，避免导入链路耦合） |
| `advertiser_id` / `room_id` / `stat_date` | String(32)/String(32)/Date | 冗余快照，便于按账户过滤；`room_id` 为空表示 unmatched 录屏 |
| `analysis_version` | String(64) | 与 `live_recording_segment.analysis_version` 严格同值（列宽 64，版本串必须 ≤64） |
| `params_hash` | String(32) | `frame_interval + max_frames + asr + 标签集版本 + 模型名` 的哈希；参数变即新 run |
| `status` | String(16) | `queued` / `running` / `succeeded` / `failed` / `timeout` / `canceled` |
| `stage` | String(16) | `probe` / `asr` / `frames` / `vision` / `merge` / `persist` |
| `progress` | int | 0~100，按阶段权重（probe 5 / asr 35 / frames 10 / vision 40 / merge+persist 10） |
| `attempts` / `max_attempts` | int | 默认 1 / 3（含首次） |
| `engine_device` | String(8) | `cuda` / `cpu`（取 sidecar `/health` 实际值，不取配置值） |
| `text_model` / `vision_model` / `asr_model` / `sidecar_version` | String(64/64/64/64) | 结果可回溯 |
| `frame_interval_sec` / `sampled_frames` | Float / int | 抽帧参数与实抽帧数 |
| `error_code` / `error_message` / `failed_stage` | String(32)/String(400)/String(16) | 失败原因，成功时为空 |
| `batch_no` | String(32) | 批量任务号（同一次多选共用），用于进度聚合，不另建批次表 |
| `requested_by` | String(64) | 操作人（用户名或 user_id），写审计 |
| `queued_at` / `started_at` / `finished_at` / `created_at` / `updated_at` | DateTime | |

- 唯一键：`(recording_id, analysis_version)`。
- 幂等：同录屏同版本重复发起 → 返回既有 run（`status in (queued, running, succeeded)` 时直接复用；`failed/timeout` 时允许 `force=true` 重跑，复用同一行并把 `attempts+1`、清空 error）。
- 版本策略：`analysis_version` 由「流水线版本 + 主模型 + 视觉模块 + 标签集版本」拼成，**模型或标签集任一变即新版本**，旧版本结果保留不覆盖（与 foundation §5 一致）。版本串示例：`vl-p0.qw35-4b-q6k.pipe1`（≤32 字符，留余量）。

### 3.3 新增表 2：`video_learning_item`（学习层条目，一条录屏一条）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `run_id` | int，索引 | 指向 `video_analysis_run.id` |
| `recording_id` | int，索引 | |
| `analysis_version` | String(64) | |
| `advertiser_id` / `room_id` / `stat_date` | 同上 | 冗余，支持列表筛选与行级数据范围 |
| `link_status` | String(16) | `linked` / `unlinked`（`room_id` 为空或未匹配场次时为 `unlinked`，只出现在独立工具页，不进场次下钻） |
| `duration_sec` | Float | |
| `segment_count` | int | 时间段条数 |
| `host_ids` | String(400) | 逗号分隔，去重（来源 `live_host`） |
| `product_ids` | String(400) | 逗号分隔，去重 |
| `scene_tags` | Text(JSON) | 全片标签及出现次数：`[{"tag":"讲解","count":12,"share":0.31}]` |
| `speech_chars` / `speech_wpm` | int / Float | 口播字数与语速（字/分钟），可算 |
| `quality_score` | Float，可空 | 全片加权质量分；无视觉结果时为 `null` |
| `quality_flags` | Text(JSON) | 可算问题：`["黑帧 3 段","静帧 2 段","静音 18%"]` |
| `summary_json` | Text(JSON) | 供列表卡片用的摘要（首段口播 200 字、高频标签、Top 商品） |
| `status` | String(16) | `ok` / `degraded`（ASR 成功但视觉缺失）/ `failed` |
| `degrade_note` | String(200) | 降级原因（如「显存不足，仅出 ASR 结果」） |
| `source_missing` | Boolean | 原录屏文件已被外部删除时为 true（只读展示标「原片已不可回溯」） |
| `deleted_at` | DateTime，可空 | 软删时间；非空即列表默认过滤 |
| `created_at` / `updated_at` | DateTime | |

- 唯一键：`(recording_id, analysis_version)`；`run` 成功或降级后写一条。
- **删除学习条目 ≠ 删除录屏**：只置 `deleted_at`（不改 `status`，保留原结果状态便于审计），列表默认过滤；证据帧文件随后清理。

### 3.4 新增表 3：`video_learning_frame`（证据帧）

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `learning_item_id` | int，索引 | |
| `segment_index` | int | 对应时间轴第几段（`replace_segments` 后的顺序号） |
| `frame_sec` | Float | 帧在录屏内的秒数 |
| `frame_path` / `thumb_path` | String(500) | 相对 `VIDEO_LEARNING_DATA_DIR` 的路径，**DTO 不直出绝对路径** |
| `width` / `height` | int | |
| `kind` | String(16) | `key`（每段首/中/尾）/ `evidence`（模型引用）/ `problem`（黑帧等） |
| `caption` | String(200) | 该帧的一句话说明（模型给的证据描述） |
| `created_at` | DateTime | |

- 唯一键：`(learning_item_id, segment_index, frame_sec, kind)`。
- 每段最多 3 张 `key` + 2 张 `evidence`（配置上限），P0 单场默认上限 1200 张，超出按等距降采样并记 `sampled=true`（放 `caption` 前缀或独立列，二选一，实施时定）。

### 3.5 既有表唯一改动：`live_recording_segment.detail_json`

- 新增可空 `Text` 列，经 `init_db._EXTRA_COLUMNS` 补列，默认 `""`/`{}`。
- 内容：`visualQuality`、`inferred`、`computed`、`hostSource`、`modelVersion`。
- 不改既有列类型、不加唯一键（现有唯一键 `recording_id + analysis_version + start_sec + end_sec + segment_type` 已够用）。

### 3.6 关联关系

```
dim_live_room_session (advertiser_id, room_id, stat_date)
        ▲ 逻辑关联（不建 FK）
live_recording (advertiser_id, room_id, checksum)  ← 录屏底座，本模块只读
        │ 1
        ├── N live_recording_asset (video 路径)
        ├── N live_recording_segment (时间轴，按 analysis_version 版本化)
        └── N video_analysis_run (recording_id + analysis_version)
                    │ 1
                    └── 0..1 video_learning_item ── N video_learning_frame
live_host (host_id) ← live_recording_segment.host_id 逻辑引用
dim_persona_profile (scope=room, scope_id=room_id) ← 只读引用，不复制
```

- `advertiser_id` / `room_id` 从 `live_recording` 快照过来，**不做二次匹配**；`unmatched` 录屏可以拆，但 `link_status=unlinked`。
- 场次下钻只查 `link_status=linked`、`deleted_at IS NULL` 的最新成功版本条目。
- 商品关联走 `productId` 字符串，与 `fact_live_session_product.product_id` / `live_product_catalog_item.product_id` 对齐；对不上就是「未关联商品」，不做模糊匹配。

### 3.7 文件与卸载/删除策略

**文件落盘（不在 `RECORDING_IMPORT_DIR` 内，避免污染底座扫描）**

```
<VIDEO_LEARNING_DATA_DIR>/                 # 环境变量，默认 backend/data/video_learning
├── tmp/<run_id>/                          # 临时抽帧与音频，任务结束（成功/失败）即清
├── vl/<recording_id>/<analysis_version>/
│   ├── f_000001.jpg  t_000001.jpg         # 原帧 + 缩略图（长边 ≤ 544 / 256）
│   └── run.json                           # 该 run 的产物快照（可选，便于离线核对）
└── _trash/                                # 软删条目的帧，7 天后由运维脚本清理（P0 不自动删）
```

- **临时文件**：`tmp/<run_id>/` 不论成功失败都在 `finally` 清理；音频轨只在 ASR 阶段存在。
- **删除学习条目**：只把 `video_learning_item.deleted_at` 置为当前时间（软删）+ 帧文件移入 `_trash/`；不动 `live_recording`、不动原视频、不动 `live_recording_segment`（片段是底座资产，归底座版本管理）。
- **删除录屏**：本模块**不提供**删除入口。录屏本体由底座/运维处理；若录屏被外部删除，学习条目保留并标 `source_missing=true`（列表显示「原片已不可回溯」，与 `docs/素材复盘诊断线接入方案.md` §6.7 同口径）。
- **卸载 sidecar / 删除模型目录**：已落库结果照常可读（只读展示不依赖模型）；再次发起拆解时返回 `sidecar_unconfigured` 并给出配置指引；不做自动重试风暴。
- **不写 Git**：模型文件、`vl/` 产物、`tmp/`、`_trash/` 全部进 `.gitignore`；仓库只提交代码与本文档。

---

## 4. 批量队列

### 4.1 状态机（job 级）

```
                 ┌──────────── cancel ────────────┐
                 ▼                                │
 queued ──claim──► running ──stage=probe/asr/frames/vision/merge/persist──► succeeded
   │                 │
   │                 ├── 可重试错误 & attempts < max ──► queued（attempts+1，退避 30s/120s）
   │                 ├── 可重试错误 & attempts 用尽 ──► failed
   │                 ├── 不可重试错误 ─────────────────► failed
   │                 ├── 阶段超时 ─────────────────────► timeout
   │                 └── 用户取消（只在 queued 生效）──► canceled
   └── 用户取消 ────────────────────────────────────► canceled
```

- `running` 中途不响应取消（避免半成品），只置 `cancel_requested` 标记，在阶段边界退出为 `canceled`，且**不写 segment**。
- 学习条目只在 `merge` 之后、`persist` 阶段一次性写入（事务内：`replace_segments` + `video_learning_item` + `video_learning_frame`），保证「要么全有、要么全无」。

### 4.2 并发

- 默认 `VIDEO_LEARNING_MAX_CONCURRENCY=1`（GPU 单卡、sidecar 单实例串行）；CPU 模式可配 2，但 ASR 与抽帧都吃 CPU，需同时下调 `material_asr_threads`。
- 队列实现沿用仓库现状（`BackgroundTasks` + 独立 DB 会话 + 乐观抢占）：
  `UPDATE video_analysis_run SET status='running', started_at=now WHERE id=? AND status='queued'`，影响行数 0 即被别人抢走。
- 批量内**按录屏时长升序**排队（先出结果、快速验证链路），单账户内串行，避免同账户多任务同时抢 GPU。
- 与其它后台任务的关系：拆解任务不占用千川接口配额（不打平台），但**与商品/人群快照同时跑会抢 CPU**，故放在夜间/低峰或由调度串行。

### 4.3 重试

| 错误 | 重试 | 说明 |
|---|---|---|
| `sidecar_unreachable` / `sidecar_oom` / 5xx / 连接超时 | 是，最多 2 次，退避 30s / 120s | OOM 时第二次自动降一档（抽帧间隔 ×2，或切 CPU） |
| `vision_timeout` / `asr_timeout` | 是，最多 1 次 | 第二次缩短抽帧区间或跳过视觉（需 `allow_degrade=true`） |
| `video_missing` / `video_unreadable` / `video_too_long` | 否 | 确定性失败，重试无意义 |
| `sidecar_unconfigured` / `asr_unavailable` | 否 | 配置问题，提示人工处理 |
| `persist_failed` | 是，最多 1 次 | 事务失败可重入 |

- 所有重试都写在同一 `video_analysis_run` 行（`attempts++`），保留最后一次 `error_*`；历史错误放 `error_history_json`（可选列，P0 可暂不做）。

### 4.4 超时（全部可配，默认值见附录 A）

| 阶段 | 默认超时 | 说明 |
|---|---|---|
| probe | 60s | ffprobe 读元信息 |
| asr | `min(900, duration × 1.2 + 60)` 秒 | 1 小时音频 CPU 转写通常需数分钟级，按实测校准 |
| frames | `120 + 0.05 × 帧数` 秒 | 720p 抽帧 |
| vision | 每条 segment 45s，单场总上限 3600s | 4B 模型逐段看图；超总上限则截断并标 `degraded` |
| merge + persist | 120s | |
| job 总超时 | 默认 7200s，可配 | 超时置 `timeout`，清临时文件 |

### 4.5 GPU / CPU 切换

- console **不感知**显卡型号，只读 sidecar `/health` 的 `device` 与 `vram_free_mb`（若 sidecar 提供）。
- 策略 `VIDEO_LEARNING_DEVICE=auto|cuda|cpu`：
  - `auto`：sidecar 报 `cuda` 就用 `cuda`；报 OOM 连续 2 次 → 本次任务降 `cpu` 并写 `engine_device=cpu` + `degrade_note`。
  - 强制 `cpu`：抽帧间隔不变，但视觉分段上限减半（避免单场跑数小时）。
- **降级必须显式**：`video_learning_item.status=degraded` + `degrade_note`；前端标「CPU 降级，质量结论仅供参考」，不允许显示成正常结果。

### 4.6 模型加载 / 停止

| 动作 | 触发 | 契约（console → sidecar） |
|---|---|---|
| 健康检查 | 每次任务开始前 + 页面打开时（缓存 30s） | `GET /health` → `{ok, device, models:{text, vision}, version, vram_free_mb?}` |
| 加载 | 有任务且未加载；或用户点「加载模型」 | `POST /model/load`（幂等），等待 ready ≤180s |
| 停止 | 用户点「停止模型」；或空闲 `IDLE_UNLOAD_MIN=30` 分钟由 sidecar 自行卸载 | `POST /model/unload`（幂等） |
| 兜底 | sidecar 不可达 | console 不自动拉起 sidecar（不管理其生命周期），只提示启动命令 |

- 模型只加载一次复用（与 ClipDirector 说明里的「用到才加载」一致，属通用工程实践，非代码复用）。
- 单场任务开始前必须确认 `/health.models.vision` 已就绪；否则直接 `sidecar_unconfigured`，**不进入抽帧**。

### 4.7 「失败不写假数据」的具体约束

1. 任何阶段失败：不写 `live_recording_segment`、不写 `video_learning_item`、不写 `video_learning_frame`。
2. 视觉缺失但 ASR 成功：仅当任务显式允许降级（`allow_degrade=true`，默认 **false**）才写 `status=degraded` 条目；此时 `sceneTags=[]`、`quality_score=null`、`confidence=null`，**不得**用空字符串以外的默认值填充。
3. 主播/商品无法确定：`host_id=""` / `product_id=""`，并记 `hostSource=unknown`，不写「未知主播」假值到台账。
4. 置信度缺失：`null` 而非 `0`；前端显示「—」。
5. 时间轴为空（全片无有效口播且无画面变化）：写 1 条 `segment_type=other` 的整段记录并标 `note`，不伪造分段。
6. 旧版本结果不被新失败覆盖：新 run 失败时，`live_recording.analysis_version` 仍指向最后一次**成功**版本。

---

## 5. 页面入口与交互

### 5.1 信息架构（不改现有导航层级）

| 入口 | 位置 | 类型 |
|---|---|---|
| ① 录屏批量选择 → 发起拆解 | 直播分析 → 场次详情 →「录屏与内容」内的录屏表格（加多选列与「批量拆解」按钮）；独立工具页的「录屏」列表同样支持 | 写操作 |
| ② 任务进度 | 发起后右下角浮层 + 独立工具页「拆解任务」tab；支持按 `batch_no` 查看排队/处理中/完成/失败计数 | 只读 |
| ③ 学习层列表 | 独立分析工具页「视频学习」tab：筛选 + 表格 + 行内展开 | 只读 |
| ④ 单场下钻 | 场次详情「录屏与内容」新增子块「视频学习」：时间轴 + 证据帧 + 商品出现时间线 + 质量提示 | 只读 |

> 说明：P0 **不新增一级导航**，避免与「直播盯盘 / 直播分析」的现有二段式冲突；独立分析工具页建议挂在 `/live?tab=analysis&tool=video-learning` 的子视图，等 P1 再评估是否升为一级菜单。

### 5.2 录屏列表批量选择

- 录屏表格增加首列多选（仅 `matchStatus` 任意、`videoCount>0` 的行可勾选；无视频资产的行置灰并提示「该录屏没有视频资产，无法拆解」）。
- 顶部工具条：`已选 N 条` · 「批量拆解」·「清除选择」。
- 点击「批量拆解」弹出确认弹窗（**只读分析也需成本确认**）：
  - 列：录屏文件名、时长、预计抽帧数、预计耗时档位（按 sidecar 当前 device 给「快/中/慢」三档，不承诺分钟数）；
  - 说明三条：① 只读分析，不改投放；② 不保存原视频与原声，只留结构化结果与关键帧；③ 失败不会产生结果，可重试；
  - 选项：`抽帧间隔`（默认 2s，可 5s/10s）、`允许降级（仅出 ASR）`（默认关）、`强制 CPU`（默认关，仅管理员可见）；
  - 按钮：取消 / 开始拆解（需 `video:analyze`）。
- 已选里含 `unmatched` 录屏时，弹窗顶部黄条：「N 条录屏未绑定场次，结果只进学习库，不会出现在场次下钻」。

### 5.3 任务进度

- 浮层（右下）：`排队 3 · 处理中 1（第 2/5 条，视觉分析 40%）· 完成 6 · 失败 1`，可展开为任务列表、跳转工具页。
- 工具页「拆解任务」tab 列：任务号、录屏、账户、状态、阶段、进度、尝试次数、设备、耗时、错误原因、操作（重试/取消/查看结果）。
- 失败行给「原因 + 下一步」：如「显存不足 → 换 CPU 重试」「sidecar 未启动 → 查看配置指引」。
- 进度轮询 5s；页面关闭不中断任务（后端后台执行）。

### 5.4 学习层列表（独立工具页）

- 筛选：账户（复用 `scoped_ids`）、日期区间（默认近 7 天）、场次、主播（`live_host` 下拉）、商品 ID、场景标签（多选，封闭集）、质量档（高/中/低/未评估）、状态（正常/降级/失败/原片缺失）、绑定状态（已绑场次/未绑定）。
- 表格列：封面（首帧缩略图）、录屏/场次、开播时间、时长、主播、时间段数、涉及商品数、Top 场景标签、口播字数、质量分、状态、模型版本。
- 行操作：查看详情（抽屉：时间轴 + 证据帧 + 全片标签分布 + 失败/降级原因）、跳转场次、删除结果（软删，需二次确认「只删学习结果，不删录屏」）。
- 空态文案按原因区分：
  - 从未拆解：「还没有拆解结果，可在录屏列表选择后批量拆解」
  - sidecar 未配置：「本地模型未配置，拆解功能不可用」+ 配置指引（不显示成「0 条结果」）
  - 全部失败：「N 条任务失败，查看失败原因」

### 5.5 单场下钻（场次详情内，只读）

在「录屏与内容」tab 的录屏表格下方新增子块「视频学习」（默认折叠，有结果才展开）：

1. **头部**：`拆解版本 · 完成时间 · 模型/设备 · 覆盖率（已拆解 N/M 段/整场）`；无结果时显示「本场还没有拆解结果」+ 发起入口（有 `video:analyze` 才显示按钮）。
2. **时间轴**：横向条带，按时段着色（`host`/`product`/`interaction`/`other`），点击段定位；下方列表：起止时间、主播、商品、场景标签、口播摘要（首 60 字）、置信度。
3. **证据帧**：选中段显示最多 5 张缩略图，hover 显示秒数与 `caption`；点击可放大（走鉴权接口，不直出文件路径）。
4. **商品出现时间线**：按 `productId` 聚合「首次出现 / 累计时长 / 出现段数」；商品 ID 能与 `fact_live_session_product` 对齐的加「已对齐场次商品」标记，对不上的标「未在本场商品清单中」。
5. **质量提示**：`quality_flags` 列出可算问题（黑帧段、长静音段、画面冻结），每条可跳转到对应时间点。
6. **口径脚注**（固定文案，不可省）：`时间段与标签由本地模型推断，置信度仅供参考；秒级成交/观众反应不可得；录屏时间与场次时间为墙钟对齐，未逐帧校准。`

### 5.6 权限与不可用态

| 操作 | 权限 | 说明 |
|---|---|---|
| 查看学习层 / 场次下钻 / 证据帧 | `dashboard:view` 或 `live:view` | 沿用 `READ_PERMS`，并按 `scoped_ids` 过滤账户；未绑定账户的条目仅管理员可见 |
| 发起/重试/取消拆解 | 新增 `video:analyze`（建议加入 `admin`、`buyer`） | 消耗本机算力，需单独授权；`operator`/`editor` 只读 |
| 删除学习结果 | `video:analyze` + 二次确认 | 软删，审计留痕 |
| 加载/停止模型、切换 CPU | `video:analyze` 且仅管理员 | 影响全站任务 |
| 查看失败原因原文 | 同读权限 | 不暴露绝对路径，只给原因码 + 人话 |

不可用态（全部要有独立文案，不合并成「暂无数据」）：

- `sidecar 未配置` → 「本地模型未配置，请在运行机设置 VIDEO_LEARNING_SIDECAR_URL」（灰按钮）；
- `sidecar 不可达` → 「本地模型服务未启动，拆解暂不可用」+ 重试；
- `显存不足` → 「显存不足，可改用 CPU 或降低抽帧频率」；
- `无视频资产` → 「该录屏只有数据文件，没有视频，无法拆解」；
- `未绑定场次` → 「未绑定场次，结果只进学习库」；
- `模型版本过旧` → 「当前结果由旧版本生成，可重新拆解」（不自动重跑）。

---

## 6. P0 验收标准、明确不做项与风险

### 6.1 P0 验收标准（可逐条验收）

**A. 数据与口径**

1. 同一录屏同版本重复发起，只产生 1 条 `video_analysis_run`、1 条 `video_learning_item`，时间段不重复累积（与 `replace_segments` 的版本替换一致）。
2. 模型/标签集升级后，新版本结果与旧版本共存，场次下钻默认展示最新成功版本，可切换查看旧版本（P0 至少能显示版本号）。
3. 任一条结果中的「秒级成交 / 观众反应 / 主播声纹」字段为空并带原因，**全表无 0 值冒充**（可在库内 SQL 抽查）。
4. `unmatched` 录屏可拆解，结果 `link_status=unlinked`，不出现在场次下钻。

**B. 批量与稳定性**

5. 一次选 10 条录屏（含 1 条无视频、1 条超长）→ 无视频条目直接 `failed(video_missing)` 且不重试；其余正常入队；任务进度与实际一致。
6. 拆解中停掉 sidecar → 任务在超时后置 `failed(sidecar_unreachable)`，**不产生任何 segment / item / frame 行**；重启 sidecar 后点重试可成功。
7. 显存不足场景：按配置降 CPU 重跑成功，条目 `status=degraded` 且 `engine_device=cpu` 可查。
8. 任务取消只在排队态生效；运行中取消在阶段边界生效，且不落半成品。

**C. 页面**

9. 录屏列表可多选、可看到「已选 N 条」，无视频行不可选且有原因。
10. 场次详情「录屏与内容」在有结果时出现「视频学习」子块，时间轴可点击定位、证据帧可看；无结果时给发起入口或「本场还没有拆解结果」。
11. 学习层列表的 8 个筛选条件均生效，空态按原因区分（未拆解 / sidecar 未配置 / 全失败）。
12. 权限：无 `video:analyze` 的账号看不到「批量拆解」「重试」「加载模型」按钮，直接调接口返回 403；跨账户数据被 `scoped_ids` 过滤。

**D. 工程边界**

13. 仓库 `git status` 无模型文件、无 `vl/` 产物、无 `tmp/`；所有路径来自环境变量，代码中无硬编码盘符。
14. 临时目录在任务结束（含失败）后为空；原视频文件 mtime/大小未变（不转码、不搬移）。
15. 现有 `live-recording` 全部接口与前端四态（加载/无权限/错误/空）回归通过，无字段破坏。

### 6.2 明确不做项（P0 边界，评审时逐条确认）

- 不做剪辑、成片、模板套用、BGM、转场/滤镜库。
- 不做实时拆解、不做直播中拆解。
- 不做秒级归因、不做观众情绪逐秒分析。
- 不做声纹/人脸、不做顾客识别。
- 不做自动重跑/自动补历史全量（只做手动批量 + 可选夜间小批）。
- 不做跨账户结论对比（质量分不可横比）。
- 不做学习条目的自动标签体系升级（P0 标签集写死 8 个，升级需新版本）。

### 6.3 技术风险

| 风险 | 具体表现 | 缓解 |
|---|---|---|
| **显存** | 4B Q6_K + BF16 mmproj 同时驻留，长任务与抽帧并发易 OOM；具体占用需实测（**待确认**，不凭经验写死） | 单并发、空闲卸载、OOM 自动降档、显式 `degraded` |
| **时长** | 2~4 小时场次：抽帧数（2s → 3600~7200 帧）、逐段视觉调用次数达数百次，单场可能跑很久 | 分段抽帧 + 只对「有变化的段」跑视觉 + 单场上限 3600s + 夜间排队 |
| **抽帧成本** | 720p 抽帧 + 缩略图落盘，单场数百 MB；IO 与 CPU 抢占 | 帧长边 544、缩略图 256、每段上限 5 张、单场上限 1200 张、成功后才保留 |
| **ASR 依赖** | 现有 ASR 是独立 venv + 外部脚本（`material_asr_python` / `material_asr_script`），Windows 路径与模型文件易缺失；离线环境首次加载慢 | 复用现有配置与缓存（`<stem>.asr.json` 命中直接复用）；ASR 不可用时明确失败而非静默空转写 |
| **sidecar 契约不稳定** | 自建服务的 `/health`、`/model/load` 形状可能与假设不同 | 契约先行（附录 B），sidecar 侧按契约实现；console 对缺失字段容错为 `null` |
| **长任务与单机重启** | 服务重启后 `running` 任务悬挂 | 启动时把 `running` 且无心跳的置 `failed(interrupted)`，可重试；不自动续跑 |
| **存储增长** | 证据帧长期累积 | 软删 + `_trash/` + 运维清理脚本；单场上限 |
| **口径误用** | 有人把置信度当准确率、把质量分跨账户比较 | 页面脚注 + 列表列头 tooltip 固定文案；不提供跨账户排序 |
| **隐私/合规** | 录屏含主播与顾客画面、口播内容 | 全程本地处理，不上传云端；证据帧仅鉴权接口返回；不做人脸库 |

### 6.4 需要用户确认的前提（阻塞项）

1. **硬件**：运行机 GPU 型号与显存、是否有 N 卡；CPU 核数与是否允许拆解任务与盯盘采集同时跑（影响并发与时段）。→ 决定 `MAX_CONCURRENCY`、是否默认 `allow_degrade`、单场上限。
2. **sidecar 归属**：由谁提供、用什么运行时、是否已有 `/health` 与加载/卸载接口；端口固定还是动态。→ 决定附录 B 契约能否直接落地。
3. **模型路径与授权**：Qwen3.5-4B 的许可证是否允许商用/内部使用；模型文件所在盘符与备份方式（不进 Git 已确认）。→ 决定是否需要替换模型。
4. **ClipDirector 授权**：是否仍在沟通中；若后续授权可用，也只作为「方法论参考」而非代码依赖（本方案已按不可用设计）。
5. **ASR 模型**：是否沿用现有 `faster-whisper small`，还是换 `medium/large`（影响时长与准确率）。→ 决定 ASR 超时与线程数。
6. **历史回补范围**：P0 是否需要把存量录屏（`data/live_recordings` 下已有）批量跑一遍，跑多少条、什么时段跑。→ 决定是否需要夜间调度。
7. **`docs/直播分析页_场次同步与素材下钻_方案.md`**：确认该文档是否存在于其它环境；若存在请回传，我会把场次同步/素材下钻的既有约定并入本文，避免两套口径。

---

## 附录 A：配置项清单（全部 env / `backend/.env`，代码不写死）

```ini
# 本地模型 sidecar（不填 = 功能不可用，页面显示未配置）
VIDEO_LEARNING_SIDECAR_URL=http://127.0.0.1:8300
VIDEO_LEARNING_SIDECAR_TOKEN=
VIDEO_LEARNING_SIDECAR_TIMEOUT=60
# 模型名由 sidecar 决定，console 只做记录与展示
VIDEO_LEARNING_TEXT_MODEL=qwen3.5-4b-q6k
VIDEO_LEARNING_VISION_MODEL=qwen3.5-4b-mmproj-bf16
# 设备策略：auto | cuda | cpu
VIDEO_LEARNING_DEVICE=auto

# 产物目录（与 RECORDING_IMPORT_DIR 分离，避免污染底座扫描）
VIDEO_LEARNING_DATA_DIR=
# 抽帧与上限
VIDEO_LEARNING_FRAME_INTERVAL_SEC=2
VIDEO_LEARNING_FRAME_MAX=1200
VIDEO_LEARNING_FRAME_LONG_EDGE=544
VIDEO_LEARNING_THUMB_LONG_EDGE=256
# 队列
VIDEO_LEARNING_MAX_CONCURRENCY=1
VIDEO_LEARNING_MAX_ATTEMPTS=3
VIDEO_LEARNING_JOB_TIMEOUT_SEC=7200
VIDEO_LEARNING_VISION_SEGMENT_TIMEOUT_SEC=45
VIDEO_LEARNING_ALLOW_DEGRADE_DEFAULT=false
# 视频上限（超过直接失败，不截断）
VIDEO_LEARNING_MAX_VIDEO_SEC=21600

# 复用现有 ASR 配置（material_asr_python / material_asr_script / material_asr_model /
# material_asr_threads / material_asr_timeout），本模块不新增 ASR 配置。
```

> 模型权重目录（如 `D:\qianchuan\models\Qwen3.5-4B`）属于 **sidecar 的配置**，console 不读取、不校验、不落库；禁止写进 `.env` 之外的代码或文档示例路径被当成默认值。

## 附录 B：sidecar 调用契约（console 侧假设，待 sidecar 实现确认）

| 方法 | 路径 | 请求 | 响应（最小集） |
|---|---|---|---|
| GET | `/health` | — | `{ok, device:"cuda|cpu", version, models:{text,vision}, vram_free_mb?}` |
| POST | `/model/load` | `{models:["text","vision"]}` | `{ok, loaded:[...], device}`（幂等；未就绪时 `ok=false, reason`） |
| POST | `/model/unload` | `{}` | `{ok}` |
| POST | `/asr` | `{audioPath, language:"zh"}` | `{segments:[{start,end,text}], model}` |
| POST | `/vision/tag` | `{frames:[{sec,path}], labelSet:[...], promptVersion}` | `{segments:[{startSec,endSec,sceneTags,productId?,hostGuess?,quality,confidence}], model}` |

- 所有调用都带 `X-Request-Id`，console 记日志便于对账；sidecar 返回非 2xx 时 console 按 §4.3 归类重试。
- `frames` 只传**路径**还是传 **base64**，取决于 sidecar 是否同机；P0 默认同机传路径（避免大 payload），跨机再议（**待确认**）。

## 附录 C：与仓库既有实现的映射（实施时按此落地）

| 层 | 新增/改动 | 说明 |
|---|---|---|
| 模型 | `models/video_learning.py`（3 表）+ `models/live_recording.py` 加 `detail_json` 列 | `init_db.py` import + `create_all`；`_EXTRA_COLUMNS` 补列 |
| 服务 | `services/video_learning_service.py`（编排、幂等、状态机）；`services/video_learning_engine.py`（sidecar/ASR/抽帧适配） | 引擎层与业务层分离，便于 mock |
| 接口 | `api/v1/video_learning.py`：`POST /video-learnings/jobs`、`GET /jobs`、`GET /jobs/{id}`、`POST /jobs/{id}/retry|cancel`、`GET /items`、`GET /items/{id}`、`GET /frames/{id}`（鉴权出图）、`POST /model/load|unload`、`GET /sidecar/status` | 注册进 `api/v1/router.py` |
| 场次详情 | `live_analysis_service` 的 session 详情增加 `videoLearning:{status,itemId,analysisVersion,segmentCount}` 轻量字段（只查库） | 不读视频、不返路径 |
| 权限 | `permissions.py` 新增 `VIDEO_ANALYZE="video:analyze"`，加入 catalog 与 admin/buyer | 只读沿用 `dashboard:view`/`live:view` |
| 前端 | `api/modules/ops.js` 加方法；`LiveSessionDrawer.vue` 录屏表格加多选 + 「视频学习」子块；新增 `components/dashboard/VideoLearningPanel.vue` / `VideoLearningTimeline.vue`；`LiveAnalysisPanel` 工具页挂「视频学习」「拆解任务」 | 不改现有四态与 tab 结构 |
| 测试 | `tests/test_video_learning.py`：幂等、失败不写、版本共存、权限、unlinked、超时 | 用 mock sidecar，不依赖真实模型 |
| 运维 | `docs/` 增补运行机配置（sidecar 启动、模型目录、磁盘清理） | 与 `docs/live-recording-foundation.md` §8 并列 |

---

## 一句话结论

**在现有录屏底座上加「3 张表 + 1 个可空列 + 1 个本地 sidecar 契约」，就能把「批量拆解 → 学习层 → 单场下钻」做成只读闭环；难点不在模型，而在三件事：显存与时长必须靠抽帧上限和显式降级控住、失败绝不落半成品、以及把「可算/推断/不可得」写进每个字段和每条脚注，避免投手把推断当结论。**
