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

- `source`：`plugin_brandbai` / `manual` / `obs`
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
