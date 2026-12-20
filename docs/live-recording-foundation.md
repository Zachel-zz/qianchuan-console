# 录屏 / 内容 / 画像底座

> 本轮只做**底座**：登记文件路径与元数据、接收外部 AI 拆解结果、维护主播台账与画像版本。
> 不下载视频、不转码、不做 ASR/视觉模型调用、不删除任何文件；插件（BrandBAI）适配器等确认实际产物后再接。

## 1. 数据表

| 表 | 作用 | 关键唯一键 |
|---|---|---|
| `live_recording` | 一份录屏主记录（一场可多份：插件/人工/OBS） | `advertiser_id + room_id + checksum` |
| `live_recording_asset` | 附属产物：`video` / `comments` / `online_count` / `product_zip` | `recording_id + file_path` |
| `live_recording_segment` | 外部 AI 拆解片段 | `recording_id + analysis_version + start_sec + end_sec + segment_type` |
| `live_host` | 主播台账（`host_id` 为主键字符串） | `host_id` |
| `live_host_schedule` | 主播排班 | `advertiser_id + stat_date + start_at + host_id` |
| `dim_persona_profile` | 人群画像版本（同 scope 多版本，读最新） | 无唯一键，按 `created_at` 取最新 |

- `source`：`plugin_brandbai` / `plugin_brandbai_live`（直播采集助手资料包）/ `manual` / `obs`
- `status`：`imported` / `analyzing` / `analyzed` / `failed`
- `match_status`：`matched` / `unmatched`（拿不到 `room_id` 时进 unmatched，等人工绑定）
- 老库升级：启动时 `create_all` 自动补新表；`dim_live_room_session` 等已有表的新列走 `init_db._EXTRA_COLUMNS` 的 `ALTER TABLE ADD COLUMN`。

## 2. 目录结构（运行机）

```
<RECORDING_IMPORT_DIR>/
├── 2026-12-20_room_7720982503498435362/     # 子目录名任意，靠 manifest.json 识别
│   ├── manifest.json
│   ├── live.mp4
│   ├── comments.json
│   ├── online_count.csv
│   └── product_3600000000001.zip
├── 2026-12-20_1920_obs/
│   ├── manifest.json
│   └── obs_20261220_1920.flv
└── BrandBAI_抖音商品资料_冬季羽绒服_3600000000001_20261220.zip   # 插件散落 ZIP（可识别）
```

- 扫描只看**一级子目录**里的 `manifest.json`，以及根目录下的 `*.zip`；
- 不递归、不移动、不删除文件；
- 上传接口的文件落在 `<RECORDING_IMPORT_DIR>/_uploads/`，同名自动加时间戳后缀。

## 3. `manifest.json` 约定

```json
{
  "advertiser_id": "1721805372122123",
  "room_id": "7720982503498435362",
  "source": "manual",
  "recorded_start": "2026-12-20 19:00:00",
  "recorded_end": "2026-12-20 23:10:00",
  "duration": 14820,
  "assets": [
    {"type": "video", "file": "live.mp4"},
    {"type": "comments", "file": "comments.json"},
    {"type": "online_count", "file": "online_count.csv"},
    {"type": "product_zip", "file": "product_3600000000001.zip"}
  ]
}
```

校验规则（任一不满足返回 400，`detail = {"field": ..., "message": ...}`）：

| 字段 | 规则 |
|---|---|
| `advertiser_id` | 必填，`[0-9A-Za-z_-]{1,32}` |
| `room_id` | 可空；给了必须同规则。**空 = unmatched**，不猜场次 |
| `source` | 必须是 `plugin_brandbai` / `manual` / `obs`（缺省 `plugin_brandbai`） |
| `recorded_start/end` | `YYYY-MM-DD HH:MM:SS`（北京时间）或 ISO；end 不能早于 start；入库转 UTC |
| `duration` | 秒，数字，非负 |
| `assets[].type` | `video` / `comments` / `online_count` / `product_zip` |
| `assets[].file` | **只允许 base_dir 内的相对路径**；绝对路径或 `..` 越界直接拒绝 |

幂等：`checksum` 取 `video` 资产文件的 SHA-256（没有视频时用 manifest 内容哈希）。
同 `advertiser_id + room_id + checksum` 重复导入返回 `exists`，不新增行。

绑定场次：`room_id` 必须在 `dim_live_room_session` 里存在（按 `advertiser_id + room_id`），
同 room 有多场时用 `recorded_start` 选最近一场；绑定成功后 `stat_date` 取该场次开播日。

## 4. 插件产物兼容（依据源码，不是猜）

`BrandBAI_Ecommerce_Collector_v0.11.164` 的打包命名在 `background.js` / `lib/download-naming.js`：

| 场景 | 实际文件名 | 解析结果 |
|---|---|---|
| 商品资料包 | `BrandBAI_<包名>_<标题>_<商品ID>_<YYYYMMDD>.zip` | `subjectKind=product` |
| 抖音商品 | `BrandBAI_抖音商品资料_<标题>_<awemeId>_<YYYYMMDD>.zip` | `subjectKind=aweme` |
| 抖音单作品 | `BrandBAI_抖音单作品_<作者>_<awemeId>.zip` | `subjectKind=aweme` |
| 抖音批量下载 | `BrandBAI_抖音批量下载_达人_<名称>_<YYYYMMDDHHMMSS>.zip` | `subjectKind=aweme` |

对应实现：`live_recording_service.PLUGIN_ZIP_PATTERN` / `parse_plugin_filename`。

**关键限制**：插件文件名里**没有 room_id**，只有 aweme_id / 商品 ID。因此：

- `POST /live-recordings/import-path` 单文件导入时**必须**同时给 `advertiserId`，否则返回
  `{"status": "skipped", "reason": "文件名不含 advertiser_id，需人工指定账户后导入"}`；
- 即使给了账户，也因为没有 room_id 而进 `match_status=unmatched`，需人工 `POST /{id}/match`；
- 录屏本体（BrandBAI 直播采集助手）的产物结构尚未核实，**只支持 manifest**，不猜。

## 4.1 插件适配：BrandBAI 直播采集助手 v0.22.17（`source=plugin_brandbai_live`）

> 依据：用户上传的 `直播采集助手.zip` 内 `BrandBAI直播采集助手Skill_0.22.17.zip` 的
> `references/recording-bundle-contract.md`、`scripts/recording_bundle.py`、
> `recorder_core.py`、`export_naming.py`、`interaction_export.py`、`browser_delivery.py`。
> **只读源码，未改插件**；压缩包内**没有真实产物样例目录**，下列结构按源码固化，标注「未实测」。

### 实际产物：一个录制任务一个 ZIP

浏览器下载名（`recording_bundle.recording_filename`）：

```
抖音_<直播间名称>_直播记录_YYYY-MM-DD_HH-mm-ss.zip
```

内部结构（`recording_bundle.py` 常量 + `write_bundle_guide` + `interaction_export.py`）：

```
00_直播记录说明.md                 阅读入口
02_录屏说明与完整性.md             录制完整性说明
03_直播录屏/                       视频与源文件
    <package_name>_片段_001.ts      FFmpeg 分片
    <package_name>_片段_002.ts
    <package_name>_片段.mp4         合并后的可播副本
04_商品资料.md                     页面原始观察（兼容视图）
05_直播互动/
    直播互动记录.csv / .md          评论与采集状态
    完整性.json                     含 task_started_at、全类型计数
06_弹窗商品/
    弹窗商品记录.json               本场弹窗商品结构化记录
    本场弹窗商品概览.md / 弹窗时间记录.md|.csv / 缩略图保存说明.md
07_直播指标/
    页面指标记录.csv                页面瞬时人数、点赞、榜单
data/
    export_<session_id>.json        export_id / package_name / shop_name / source_room_url / observed_at
    events.jsonl                    recording_started / recording_stopped 等事件
    room_metrics.jsonl              无浏览器轮询的在线人数快照
    sessions.jsonl / tasks.jsonl / segments.jsonl / gaps.jsonl
```

`package_name`（`export_naming.export_info('recording')`）：

```
抖音_<店铺名>_R<web_rid>_直播录制_<YYYYMMDD-HHMMSS>_B<batch12>
```

### 关键事实：包里没有 room_id / advertiser_id

- 只有抖音 `web_rid`（`export_*.json` 的 `source_room_url` 路径数字，或文件名里的 `_R<rid>_`）；
- 没有任何千川 `room_id`、`advertiser_id` 字段（全仓 grep 仅 `live_web_rid` / `room_url`）；
- 时间是**任务墙钟**（`events.jsonl` 的 `recording_started`，合同明确「包含准备时间，未与视频逐帧校准」）。

### 适配器行为

| 场景 | 结果 |
|---|---|
| `POST /live-recordings/import-path` 传资料包目录 / ZIP，且带 `advertiserId` + `roomId` | `matchStatus=matched`，`statDate` 取该场次开播日 |
| 只给目录/ZIP，没给 `roomId` | `matchStatus=unmatched`，响应带 `matchCandidates`（同一天按开播时间最近的 ≤5 场，含 `minutesDiff`），**不自动绑定** |
| 扫描目录时遇到资料包（无 `manifest.json`） | 按资料包导入，`advertiser_id` 允许为空 → unmatched，等人工 `/match` |
| 同目录同时有 `manifest.json` | **manifest 优先**，仍走原底座（兜底不变） |
| ZIP 包 | 不解压：资产 `file_path` 指向 ZIP，`meta_json` 里带 `zipMember` 与 `packedInZip=true`；库内唯一键用 `<zipPath>#zip=<member>` 规避冲突，DTO 不回这个内部后缀 |

资产映射：`03_直播录屏` 优先取合并后的 `.mp4`（没有则第一个 `.ts`）→ `video`；
`05_直播互动/直播互动记录.csv`（或 `.md`）→ `comments`；
`07_直播指标/页面指标记录.csv`（或 `data/room_metrics.jsonl`）→ `online_count`；
`06_弹窗商品/弹窗商品记录.json` → `product_zip`。

**指纹/幂等**：资料包不用对 GB 级视频做全量 SHA-256，改用整包指纹——
目录 = 所有文件「相对路径 + 大小」，ZIP = 所有成员「名 + CRC + 大小」，加包名做种子。
同一份包重复扫描/导入返回 `exists`，不重复建行。

### 真实样例核对结果（2026-12-20，用户跑机导出）

样例：1 分钟录制、未勾选拆分视频，用户只回传了数据文件（视频被移除）。
fixture 已固化到 `backend/tests/fixtures/live_bundle_real/`（CSV 裁到前几行，保留 BOM/表头）。

| 项 | 真实结果 | 适配处理 |
|---|---|---|
| `05_直播互动/完整性.json` | 字段名确认为 `task_started_at`，值 `2026-12-20T18:04:57+08:00`（带 +08:00）；另有 `task_id`、`schema`、分类计数 | 只取 `task_started_at` 兜底，统一转 UTC 入库 |
| 开播时间来源 | `data/events.jsonl` 的 `recording_started` = 18:05:02（晚于任务开始 5 秒） | 优先 events，其次 `task_started_at`，最后 `export.observed_at` |
| 结束时间 | 本场**没有** `recording_stopped` / `recording_finished` | `recorded_end` 留空，不用 metrics 停止时间猜 |
| 时长 | `data/recording_progress.json` 的 `media_seconds` = 56.3 | 无视频也落 `duration`，不靠视频探测 |
| 评论表 | `直播互动记录.csv`，utf-8-sig，表头 `观察时间,任务开始后秒数（未校准）,任务窗口,类型,脱敏昵称,内容,说明,事件编号,采集会话`；`类型` 取值含 `采集状态`/`可见评论` | 按 `类型=可见评论` 计数，写入资产 `meta_json` 与响应 `stats.commentVisible` |
| 页面指标 | `07_直播指标/页面指标记录.csv`，同一套表头；在线人数在 `内容` 列中文句子 `在线人数：45；点赞展示：248本场点赞；…` | 正则提取 `onlineViewers`/`likes` |
| 在线人数数值 | `data/room_metrics.jsonl` 的 `payload.online_viewers`（42/45/41/45）、`likes_count`、`cart_total`，`event_type=room_snapshot` | 数值优先取最后一个 `room_snapshot`，CSV 中文句子只做兜底 |
| 弹窗商品 | `06_弹窗商品/弹窗商品记录.json`：`schema=brandbai.live-popup-observations.v1`、`groups`、`timeline`、`observation_group_count`（本场 0）；另有 `本场弹窗商品概览.csv`（观察组,商品标题,商品ID,店铺,观察到的展示价,首次观察秒数,最后可见秒数,可见快照数,公开商品链接）、`弹窗时间记录.csv`、`弹窗观察空档.csv`、`缩略图下载清单.json` | `弹窗商品记录.json` 为 `product_zip` 主资产，缩略图清单单独登记；`stats.popupGroups` |
| `web_rid` | `data/tasks.jsonl` 的 `room_id` = `106743691017`，即抖音直播间号（**不是**千川 room_id）；`canonical_room_url` 同值 | 只作主体线索 `R<rid>`，不参与匹配 |
| 店铺/主播 | `export_*.json.shop_name` 与 `tasks.jsonl.streamer_name` 均为「开间KEIGAN旗舰店」；`data/recording_bundle.json.display_filename` 给标准包名 | 依次取 shop_name → display_filename → streamer_name |
| 交付状态 | `交付状态.json`：`material_status=failed_service_worker`（服务端中转失败，但本地数据文件齐全） | 仅记录到响应 `deliveryStatus`，**不影响导入** |
| 无视频 | 无 `03_直播录屏/` | 仍成功导入：`videoMissing=true`、`videoCount=0`，评论/指标/商品照常入库 |

**视频与体积规则**：`.mp4` 与 `.ts` 同时存在时只登记 `.mp4`（同一份内容，不重复计体积）；
`tasks.jsonl.split_enabled=true` 且存在多个视频文件时，按文件名顺序全部登记为多个 `video` 资产
（`meta.videoIndex` / `videoPrimary`）。

**后补视频**：身份指纹取 `task_id + session_id + display_filename`，与视频是否到位无关。
先导数据、后补 `03_直播录屏/` 再导入 → 返回 `exists` 且 `supplemented>=1`，仅补资产、不重建行。

### 仍未实测 / 还缺的样例

按源码能确定结构，但没有真实产物可验证，以下需要用户跑一次插件并导出后回传：

1. `03_直播录屏/` 的真实分片与合并 MP4 命名与体积/时长（本轮样例视频被移除，**未实测**）；
2. `05_直播互动/直播互动记录.csv` 的表头与编码（源码用 `utf-8-sig`）；
3. `07_直播指标/页面指标记录.csv` 与 `data/room_metrics.jsonl` 的字段名；
4. `06_弹窗商品/弹窗商品记录.json` 的 `groups` / 时间线结构；
5. `完整性.json` 的完整字段（当前只用 `task_started_at`）；
6. 插件另外两条独立下载流（商品资料 / 目录 / 评价 ZIP）尚未适配，仍按旧 `BrandBAI_*` 文件名规则处理。

拿到任一样例后只需补解析函数并加用例，不需要改表结构。

## 5. AI 拆解结果 schema（`POST /live-recordings/{id}/segments`）

```json
{
  "analysisVersion": "asr-v1.0+seg-20261220",
  "segments": [
    {
      "start": 0,
      "end": 312.5,
      "host": "h_lin",
      "type": "host",
      "product_id": "",
      "transcript": "欢迎来到直播间，今天这款羽绒服……",
      "tags": ["开场", "寒暄"],
      "confidence": 0.86
    },
    {
      "start": 312.5,
      "end": 640,
      "host": "h_lin",
      "type": "product",
      "product_id": "3600000000001",
      "transcript": "这款充绒量 90 白鸭绒……",
      "tags": ["卖点", "价格"],
      "confidence": 0.91
    }
  ]
}
```

字段别名：`start`/`start_sec`、`end`/`end_sec`、`host`/`host_id`、`type`/`segment_type`、
`productId`/`product_id` 都接受，统一落库为下划线列。

校验：`analysisVersion` 必填；`end > start`；`type ∈ host/product/interaction/other`；
`confidence ∈ [0,1]`；`tags` 必须是数组；单批 ≤ 5000 条；`transcript` 截断 20000 字符。

幂等语义：**同 `analysisVersion` 整体删除再写入**（重复推送同版本结果不会重复累积），
不同版本共存，`live_recording.analysis_version` 与 `status=analyzed` 指向最后写入的版本。

## 6. 画像 schema（`POST /personas`）

```json
{
  "scope": "room",
  "scopeId": "7720982503498435362",
  "source": "official",
  "dimensions": {
    "age": [{"label": "24-30", "share": 0.38}],
    "gender": [{"label": "FEMALE", "share": 0.71}],
    "city": [{"label": "上海", "share": 0.22}],
    "consumption": [{"label": "L3", "share": 0.4}]
  },
  "confidence": 0.62,
  "inputs": {"source": "today_live/room/user/get", "roomId": "7720982503498435362"},
  "modelVersion": "persona-v0"
}
```

- `scope ∈ account/product/material/room`；同 `scope + scopeId` 允许多版本，`GET /personas` 默认返回最新；
- 底座不生成画像，只接收官方/插件/AI 的结论并保管版本；`dimensions` 结构不锁死（对象或数组均可）。

## 7. 接口清单

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/live-recordings?roomId=&advertiserId=&page=` | `dashboard:view` 或 `live:view` | 列表（unmatched 也可见） |
| GET | `/api/v1/live-recordings/{id}` | 同上 | 详情 + assets + segments |
| POST | `/api/v1/live-recordings/{id}/match` | `live:task:edit` 或 `live:view` | 人工绑 `advertiserId + roomId` |
| POST | `/api/v1/live-recordings/{id}/segments` | 同上 | AI 拆解幂等替换 |
| POST | `/api/v1/live-recordings/import` | 同上 | multipart 上传（file + manifest 表单） |
| POST | `/api/v1/live-recordings/import-path` | 同上 | JSON + 本地路径（目录/插件 ZIP），`dryRun` 只探测 |
| GET/POST | `/api/v1/live-hosts` | 读/写 | 主播台账（`hostId` 存在即更新） |
| GET/POST | `/api/v1/live-host-schedules` | 读/写 | 排班，`start/end` 传北京时间 |
| GET/POST | `/api/v1/personas` | 读/写 | `scope + scopeId` 取最新 / 写新版本 |

场次详情 `GET /api/v1/live-analysis/sessions/{room_id}` 增加轻量字段
`recordingsCount` / `latestRecordingAt` / `analysisStatus`（只查库，不读视频、不返路径）。

## 8. Windows 运行机配置

1. `.env`（`backend/.env`）加：
   ```
   RECORDING_IMPORT_DIR=D:\qianchuan\recordings
   ```
2. 手动跑一次：
   ```powershell
   cd D:\qianchuan\console\backend
   python scripts\import_live_recordings.py --dir D:\qianchuan\recordings --json
   ```
3. 计划任务（每 10 分钟）：
   ```powershell
   schtasks /Create /TN "QianchuanRecordingImport" /SC MINUTE /MO 10 /RU SYSTEM ^
     /TR "cmd /c cd /d D:\qianchuan\console\backend && python scripts\import_live_recordings.py --json >> D:\qianchuan\logs\recording-import.log 2>&1"
   ```
4. 脚本返回码：`0` 全部成功（含 exists/unmatched），`1` 有校验错误（看日志里的 `!` 行），`2` 目录不可用。

## 9. 安全与边界

- **只登记路径**，不存二进制；`live_recording.file_path` 只在服务内部使用，DTO 不回绝对路径，只回文件名；
- 视频/评论文件**不对外直出**，后续要播放另做受控下载接口；
- 不自动删除、不移动、不覆盖源文件；上传同名文件自动加时间戳后缀；
- 接口沿用现有 JWT + RBAC，并按账户数据范围过滤（`scoped_ids`）；
- 未接插件实时上传、未接 ASR/视觉模型、未做视频转码 —— 等插件产物确认后加适配器。
