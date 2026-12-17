# mediakit-cli 本地模式核实 + S5 ASR 现状排查报告

排查时间：2026-12-15
排查范围：只读（命令帮助、doctor、schema、一次失败的云调用、一次本地 ASR 试跑），未修改生产代码、未重启服务、未写数据库。
机器：E:\qianchuan-console（Windows）

---

## 一、结论摘要

| 问题 | 结论 |
|---|---|
| mediakit-cli 0.2.2 有没有本地模式 | **没有。** 这是纯 Cloud 构建：74 个子命令全部声明「支持模式: Cloud」，传 `--local` 直接报「当前构建不支持 Local 模式」 |
| 本机命令行能否跑通本地模式 | **不能，连入口都没有。** 不是缺依赖、不是缺 ffmpeg，是二进制里没编进 Local 执行器 |
| 缺的三个环境变量是什么性质 | 客户端**存在性**校验。补齐三件套后 `doctor` 立刻 `cloud_ready: true`（填 dummy 值也通过），说明 doctor 不校验凭证有效性，只看环境变量在不在 |
| S5 第 2 步转写在哪 | `skills/doubao-video-diagnosis/SKILL.md` 第 75-78 行，**纯文档描述，没有可执行代码**；skill 目录下只有 `scripts/usage_counter.py`，与转写无关 |
| 本地 faster-whisper 能不能替代 ASR | **能，且已实测跑通。** 用 `.asr-venv` 的 python 跑 `backend/data/asr_transcribe.py`，对 `video_cache` 里的现成 mp4 出结果，全程零云端凭证 |

一句话：**云 ASR 这条路目前只能等凭证；真正现成可用的转写能力是后端已经在用的 `.asr-venv` + faster-whisper，S5 应该直接复用它。**

---

## 二、任务一：mediakit-cli 本地模式核实

### 2.1 环境与版本

```
$ mediakit-cli --version
mediakit-cli version 0.2.2

可执行文件：C:\Users\600D\AppData\Roaming\npm\mediakit-cli.exe（7,691,264 字节，单文件二进制，无伴随 .cmd/.ps1 包装）
```

`--help` 首行自述就已经定性：

```
MediaKit CLI provides Cloud media-processing commands and domain navigation.

Available Commands:
  audio   editing  image  shared  video  doctor  init  version  completion  help
```

注意：**没有 `config` 子命令**，也没有 `--domains` 以外的模式开关。

### 2.2 证据 1：doctor 显示云端未就绪

```
$ mediakit-cli doctor
{
  "auth_error": "运行时标识缺失：请设置 DOUBAO_OFFICE_PLATFORM_APP_ID 和 DOUBAO_OFFICE_AGENT_NAME",
  "cache_directory": "C:\\Users\\600D\\.mediakit-doubao",
  "cloud_ready": false,
  "config_file": "C:\\Users\\600D\\.mediakit-doubao\\config.json",
  "endpoint": "https://mediakit.cn-beijing.volces.com"
}
```

### 2.3 证据 2：`--local` 被二进制直接拒绝（关键证据）

```
$ mediakit-cli --local video probe-video-metadata --schema
当前构建不支持 Local 模式；请移除 --local 后使用 Cloud 模式重试
exit code 1
```

反向验证 `--cloud`：

```
$ mediakit-cli --cloud video probe-video-metadata --help
当前构建仅支持 Cloud，无需 --cloud 参数；请移除 --cloud 后重试
```

两条错误文案互为一对，说明该构建是**单一 Cloud 模式编译产物**，`--local` / `--cloud` 这类运行时模式切换开关在 0.2.2 里不存在。

### 2.4 证据 3：74/74 子命令全部 Cloud-only

逐个跑 `mediakit-cli <domain> <tool> --help`，抓「支持模式 / 当前模式」两行，并检索帮助里是否出现 `--local`：

| 域 | 工具数 | 支持模式 | 当前模式 | 含 `--local` 帮助 |
|---|---|---|---|---|
| audio | 4 | Cloud | Cloud | 无 |
| editing | 20 | Cloud | Cloud | 无 |
| image | 21 | Cloud | Cloud | 无 |
| video | 29 | Cloud | Cloud | 无 |
| **合计** | **74** | **全部 Cloud** | **全部 Cloud** | **0 个** |

S5 会用到的四个 video 工具，声明完全一致：

```
video asr-subtitles            支持模式: Cloud   当前模式: Cloud
video video-ocr                支持模式: Cloud   当前模式: Cloud
video probe-video-metadata     支持模式: Cloud   当前模式: Cloud
video video-understand-router  支持模式: Cloud   当前模式: Cloud
```

四个工具的全部 flags 只有 `-h/--help` 与 `--schema`，没有任何 `--mode cloud|local`、`--local`、`--device`、`--offline` 之类开关。业务参数里也找不到本地执行痕迹（`video_url` 只声明"支持本地文件路径"，那是**把本地文件上传成 `mediakit://file_id`** 的云端预处理，不是本地推理）。

### 2.5 证据 4：SKILL.md 的"双模式"说明与实机不符

`C:\Users\600D\.trae-cn\skills\byted-mediakit-shared\SKILL.md` 的描述里写着"some capabilities covering both cloud and local modes"，正文还给出了 `--local` / `--cloud`、`mediakit-cli config set mode local-first`、`--local ... --schema` 等用法。

但这些在 0.2.2 上**全部不存在**：

- `mediakit-cli config show` → `unknown command "config" for "mediakit-cli"`（连子命令都没有）
- `mediakit-cli --local ...` → 当前构建不支持 Local 模式
- 该 SKILL.md 描述的 `~/.mediakit/config.json` 也不存在（实际配置目录是 `~/.mediakit-doubao`，且该目录下无 `config.json`）

判断：**SKILL.md 对应的是比 0.2.2 更新的（或另一个发行渠道的）版本**，本机这份 CLI 落后于文档。就算后续升级到支持 local 的版本，也要先确认 local 执行器覆盖了 `asr-subtitles` —— 业界这类 CLI 的 local 模式通常只覆盖 ffmpeg 能做的剪辑/探测类能力，ASR 这类需要模型的几乎不会落在本地。当前版本无需纠结，因为开关根本不存在。

### 2.6 证据 5：实际云调用卡在客户端鉴权，未产生任何任务

用一个本地现成 mp4 直接调云探测（`backend\data\video_cache\1800998531129353\7674516745474179082.mp4`，716,854 字节，2026-12-15 01:30 落盘）：

```
$ mediakit-cli video probe-video-metadata --video-url <该 mp4>
{
  "error": {
    "code": "InvalidParameter",
    "message": "运行时标识缺失：请设置 DOUBAO_OFFICE_PLATFORM_APP_ID 和 DOUBAO_OFFICE_AGENT_NAME"
  },
  "error_type": "client",
  "success": false
}
exit code 2

$ ffprobe 该 mp4
aac,audio,4.969002
h264,video,4.966667
```

`error_type: client` + 没有返回 `task_id`：请求在**本地就被拦下**，没有提交到 `mediakit.cn-beijing.volces.com`，因此这次排查既没有计费，也没有在云端留下任务。

### 2.7 证据 6：凭证三件套是客户端存在性检查（可复现）

在子进程里临时塞环境变量（不落盘、不影响后续会话）：

| 已设置的环境变量 | doctor 输出 |
|---|---|
| 无 | `auth_error: 运行时标识缺失：请设置 DOUBAO_OFFICE_PLATFORM_APP_ID 和 DOUBAO_OFFICE_AGENT_NAME`，`cloud_ready: false` |
| `DOUBAO_OFFICE_PLATFORM_APP_ID=dummy_app_id`<br>`DOUBAO_OFFICE_AGENT_NAME=dummy_agent` | `auth_error: 未配置云端鉴权：请设置 DOUBAO_OFFICE_USER_ACCESS_TOKEN`，`cloud_ready: false` |
| 以上 + `DOUBAO_OFFICE_USER_ACCESS_TOKEN=dummy_token` | `auth_kind: api_key`，**`cloud_ready: true`** |

含义：
1. 三个变量是**递进校验**，缺哪个报哪个，补的顺序就是 APP_ID/AGENT_NAME → USER_ACCESS_TOKEN；
2. `cloud_ready: true` 用 dummy 值也能拿到，说明 doctor 只做**存在性检查**，真正的有效性要到第一次云调用才知道（填假 token 会在服务端 401/403）；
3. 因此"cloud_ready: true"不能当作"云 ASR 可用"的证据，S5 的降级判定要**以实际调用结果为准**，不能只看 doctor。

### 2.8 任务一明确结论

- **本地模式：没有。** 0.2.2 是纯 Cloud 构建，`--local` 被直接拒绝，74/74 工具声明 Cloud-only，帮助里没有任何本地开关。
- **能否在本机命令行跑通：不能。** 不是环境问题（ffmpeg 在 `D:\Program Files\ffmpeg\ffmpeg-9.0.2-essentials_build\bin\ffmpeg.exe`，可用），是构建里没有本地执行器。
- **前提条件（若将来要走云）：** 必须同时具备 `DOUBAO_OFFICE_PLATFORM_APP_ID` + `DOUBAO_OFFICE_AGENT_NAME` + `DOUBAO_OFFICE_USER_ACCESS_TOKEN`，且三者的值真实有效（doctor 通过≠能调通）。
- **因此 S5 想在没有凭证的情况下拿到 ASR，唯一现实路径不是 mediakit-cli，而是后端已在用的本地 faster-whisper。**

---

## 三、任务二：S5 第 2 步与后端本地 ASR 现状

### 3.1 S5 第 2 步是可执行代码还是文档

`skills/doubao-video-diagnosis/` 目录清单（共 16 个文件）：

```
SKILL.md  README.md  README_EN.md  llms.txt  LICENSE  .gitignore
agents/openai.yaml
assets/report-template.html
docs/{EXAMPLES,FAQ,INSTALLATION,USE-CASES}.md
references/{diagnosis-framework,report-style-guide,video-understand-prompt}.md
scripts/usage_counter.py      ← 与转写无关（用量计数）
```

**结论：纯文档技能，没有转写代码。** 第 2 步原文在 [SKILL.md](file:///E:/qianchuan-console/skills/doubao-video-diagnosis/SKILL.md#L75-L78)：

```markdown
### 第 2 步：取文本事实层
- `mediakit-cli video asr-subtitles`：语音转字幕，带时间戳（"说了什么"）
- `mediakit-cli video video-ocr --mode Detailed`：画面文字识别，带时间戳（"画面上写了什么"）
- 这两个是**事实层**，供核对模型理解，不承担分析。
```

也就是说：**S5 的"云 ASR"是让执行 Agent 现场敲 shell 命令**，不是某个函数调用。所以"改造"是改流程描述（SKILL.md 文案 + 降级指令），**不存在可以 patch 的转写代码**。

附带核实：`video-ocr --mode Detailed` 这个参数在 0.2.2 里是真实存在的（`--mode` 取值 `Subtitle` / `Detailed`，默认 `Subtitle`），这条描述没错，但它同样是 Cloud-only，云不可用时一并失效（详见 3.4）。

### 3.2 后端是怎么调本地 ASR 的（可复用样板）

位置：[llm_video_insight_service.py](file:///E:/qianchuan-console/backend/app/services/llm_video_insight_service.py#L230-L304)，默认常量在 L51-56：

```python
DEFAULT_ASR_PYTHON = BACKEND_DIR.parent / ".asr-venv" / "Scripts" / "python.exe"
DEFAULT_ASR_SCRIPT = BACKEND_DIR / "data" / "asr_transcribe.py"
DEFAULT_ASR_OUT_DIR = BACKEND_DIR / "data" / "asr_out"
```

实际拼出来的命令行（L258-268）：

```powershell
& "E:\qianchuan-console\.asr-venv\Scripts\python.exe" `
  "E:\qianchuan-console\backend\data\asr_transcribe.py" `
  "<视频绝对路径>" `
  -o "<输出目录>" `
  --model small `
  --threads 4
```

调用前的三个前置判断（这是最值得 S5 照抄的部分）：

1. `MATERIAL_ASR_ENABLED=false` → 直接返回 `status=disabled`，不转写；
2. 先查缓存 `<输出目录>\<stem>.asr.json`，命中就复用（`cached=true`），不重跑；
3. `.asr-venv\Scripts\python.exe` 或 `asr_transcribe.py` 不存在 → 返回 `status=unavailable`，**不抛异常**。

调用后的容错（L279-297）：超时 → `timeout`；`returncode != 0` → `failed`（取 stderr 最后一行 200 字）；产物读不出或没有 `segments` → `failed`。**任何一条都只是把状态写进结果的 `_asr` 字段，拉片流程继续**。

### 3.3 产物格式（`.asr.json` / `.asr.txt`）

`asr_transcribe.py` 的 docstring 与 `main()` 输出（L125-144）一致，字段如下：

| 字段 | 类型 | 说明 |
|---|---|---|
| `video` | str | 输入绝对路径 |
| `model` | str | 模型目录绝对路径（如 `...\asr_models\faster-whisper-small`） |
| `device` | str | `cpu/int8`（本机 GPU GTX 970 算力 5.2，新版 ctranslate2 不支持，脚本注释里已说明固定 CPU） |
| `language` | str | 默认 `zh` |
| `duration_sec` | float | 音轨时长 |
| `ffmpeg_sec` / `load_sec` / `infer_sec` / `elapsed_sec` | float | 抽音轨 / 载模型 / 推理 / 总耗时 |
| `rtf` | float\|null | `infer_sec / duration_sec`，无时长时为 null |
| `has_speech` | bool | 是否有人声（`segments` 非空即 true） |
| `text` | str | 全部分段文本直接拼接 |
| `segments` | list | `[{start: float, end: float, text: str}]`，**唯一被下游消费的字段** |

`<stem>.asr.txt` 是给人看的：每行 `mm:ss 文本`。

实测样例（本次试跑产出，`exports\mediakit_check\asr_probe\7674516745474179082.asr.json`）：

```json
{
  "video": "E:\\qianchuan-console\\backend\\data\\video_cache\\1800998531129353\\7674516745474179082.mp4",
  "model": "E:\\qianchuan-console\\backend\\data\\asr_models\\faster-whisper-small",
  "device": "cpu/int8",
  "language": "zh",
  "duration_sec": 4.97,
  "ffmpeg_sec": 0.43, "load_sec": 5.82, "infer_sec": 6.66, "elapsed_sec": 12.91,
  "rtf": 1.341,
  "has_speech": true,
  "text": "读书青餐来了,我手里这两件和身后这根一件不留全部都清。",
  "segments": [{ "start": 0.0, "end": 5.0, "text": "读书青餐来了,我手里这两件和身后这根一件不留全部都清。" }]
}
```

后端把它规整成 `{status, hasSpeech, text, segments, chars, elapsedSec, cached, error}`（L202-227），再拼成提示词里的 `[mm:ss-mm:ss] 原话` 逐行文本（L307-315）。

### 3.4 本地 ASR 实测：不需要任何云端凭证

```
$ $py = "E:\qianchuan-console\.asr-venv\Scripts\python.exe"
$ $py -c "import sys,faster_whisper;print(sys.version.split()[0], faster_whisper.__version__)"
3.12.13 1.2.1

$ $py "E:\qianchuan-console\backend\data\asr_transcribe.py" `
    "E:\qianchuan-console\backend\data\video_cache\1800998531129353\7674516745474179082.mp4" `
    -o "E:\qianchuan-console\exports\mediakit_check\asr_probe" --model small --threads 4

[OK] 7674516745474179082.mp4 音频 5.0s / 总耗时 12.9s（抽音轨 0.4s + 载模型 5.8s + 转写 6.7s） / RTF 1.341 / 片段 1
[OUT] ...\asr_probe\7674516745474179082.asr.json
[OUT] ...\asr_probe\7674516745474179082.asr.txt
[TEXT] 读书青餐来了,我手里这两件和身后这根一件不留全部都清。
exit=0
```

前置条件都已满足：`.asr-venv\Scripts\python.exe` 存在（Python 3.12.13）、`faster-whisper 1.2.1` 已装、模型目录 `backend\data\asr_models\faster-whisper-small`（另有 `-base`）在、`ffmpeg` 在 PATH。

对比参照：`backend\data\asr_out` 里已有 5+ 份历史 `.asr.json`（含 `has_speech: false` 的纯 BGM 素材，如 `7718584777927147558.asr.json`），说明这条链路在生产里已经常态化跑过，不是未验证能力。

### 3.5 一个必须点明的边界

本地 faster-whisper 只能替代第 2 步的 **ASR（说什么）**，**替代不了 `video-ocr`（画面写了什么）**——OCR 没有本地等价物。云不可用时，画面文字只能靠第 3 步视觉大模型读帧，或者第 4 步抽帧后人工/模型看图。方案里必须显式降级，不能假装 OCR 还在。

---

## 四、证据索引

| 项 | 值 |
|---|---|
| mediakit-cli 路径/版本 | `C:\Users\600D\AppData\Roaming\npm\mediakit-cli.exe` / 0.2.2 |
| doctor 关键词 | `cloud_ready: false`，`运行时标识缺失` |
| `--local` 报错原文 | `当前构建不支持 Local 模式；请移除 --local 后使用 Cloud 模式重试` |
| `--cloud` 报错原文 | `当前构建仅支持 Cloud，无需 --cloud 参数；请移除 --cloud 后重试` |
| 云调用失败原文 | `{"error":{"code":"InvalidParameter","message":"运行时标识缺失：请设置 DOUBAO_OFFICE_PLATFORM_APP_ID 和 DOUBAO_OFFICE_AGENT_NAME"},"error_type":"client","success":false}` |
| S5 第 2 步 | `skills\doubao-video-diagnosis\SKILL.md` L75-78（纯文档） |
| 后端 ASR 实现 | `backend\app\services\llm_video_insight_service.py` L51-56、L170-304 |
| 转写脚本 | `backend\data\asr_transcribe.py`（L14-17 输出说明、L67-81 参数、L125-144 落盘） |
| 本地 ASR 环境 | `.asr-venv`（Python 3.12.13 + faster-whisper 1.2.1），模型 `backend\data\asr_models\faster-whisper-small` |
| 本次试跑产物 | `exports\mediakit_check\asr_probe\7674516745474179082.asr.{json,txt}` |
| 未做的事 | 未改任何代码/配置、未重启服务、未建云端任务、未写数据库 |

改造方案见 [s5_local_asr_plan.md](file:///E:/qianchuan-console/exports/mediakit_check/s5_local_asr_plan.md)。
