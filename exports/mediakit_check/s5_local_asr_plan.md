# S5（doubao-video-diagnosis）ASR 本地回退改造方案

适用对象：`skills/doubao-video-diagnosis` 第 2 步「取文本事实层」
方案性质：**只出方案，不改代码**（未改动 skill、未改动后端、未改配置）
依据：见同目录 [report.md](file:///E:/qianchuan-console/exports/mediakit_check/report.md)

---

## 一、一句话方案

S5 第 2 步的 ASR 改成 **「先探测云端是否真的可用 → 可用走 `mediakit-cli video asr-subtitles`，不可用直接回落 `.asr-venv` 的 faster-whisper」**，回退命令与后端 `_transcribe()` 完全一致，产物沿用 `.asr.json` 格式，人声/超时/环境缺失一律按「无转写」降级，不阻断后续第 3 步多模态理解。

因为 mediakit-cli **没有本地模式**（0.2.2 纯 Cloud 构建，`--local` 被直接拒绝），所以回退目标不是"mediakit-cli 的本地模式"，而是**后端已在生产使用的本地 ASR 脚本**。

---

## 二、改造位置与形态

| 项 | 现状 | 改法 |
|---|---|---|
| 调用点 | [SKILL.md L75-78](file:///E:/qianchuan-console/skills/doubao-video-diagnosis/SKILL.md#L75-L78) 两行命令描述 | **改文档**。把第 2 步展开成"2.0 能力探测 → 2.1 云分支 → 2.2 本地分支 → 2.3 产物 → 2.4 降级" |
| 可执行代码 | 无（skill 目录只有 `scripts/usage_counter.py`，与转写无关） | 无需新增脚本也能跑通（命令直接写进 SKILL.md 让执行 Agent 敲）；若想更稳，见第六节「可选加固」 |
| 后端 | `llm_video_insight_service._transcribe()` 已实现同一套逻辑 | **不改**。S5 只是复用它的命令行与产物格式 |

> 结论先说清楚：这次改造的主体是**流程描述**，不是代码。唯一"代码化"的可选项在第六节，属加分项，不是必需。

---

## 三、改造后的第 2 步（建议直接替换 SKILL.md 原文）

```markdown
### 第 2 步：取文本事实层

**2.0 先探测云端能力（必做，不要跳过）**

    mediakit-cli doctor

- `cloud_ready: true` **不等于**能调通（doctor 只检查三个环境变量是否存在）。
  因此 cloud_ready 为 true 时仍要在 2.1 真正调用一次，以返回体为准。
- `cloud_ready: false`，或 2.1 返回 `error_type: client` / `运行时标识缺失` / `未配置云端鉴权`
  → 直接走 2.2 本地回退，不要重试、不要让用户去补凭证。

**2.1 云分支（默认优先，凭证可用时走这里）**

    mediakit-cli video asr-subtitles --video-url <视频> --language cmn-Hans-CN
    mediakit-cli shared query-task --task-id <task_id> --poll-complete

**2.2 本地回退分支（云不可用时）**

    E:\qianchuan-console\.asr-venv\Scripts\python.exe `
      E:\qianchuan-console\backend\data\asr_transcribe.py `
      <视频绝对路径> -o <输出目录> --model small --threads 4

- 全本地，零云端凭证，不需要 mediakit-cli，不需要联网。
- 先在 `<输出目录>\<stem>.asr.json` 查缓存，命中直接复用，不重复转写。

**2.3 产物**

- 本地分支产出 `<stem>.asr.json`（`segments[{start,end,text}]` 是唯一下游要用的字段）与 `<stem>.asr.txt`（每行 `mm:ss 文本`）。
- 喂给第 3 步 / 第 5 步核对时统一转成 `[mm:ss-mm:ss] 原话` 逐行文本，与后端 `_transcript_text()` 口径一致。

**2.4 降级（任一失败都不许中断拉片）**

| 情况 | 处置 | 报告里的写法 |
|---|---|---|
| 云不可用 + 本地成功 | 用本地转写 | 正常引用时间戳原话 |
| 云不可用 + `has_speech: false` | 视为无人声素材 | 「本片无人声口播（本地 ASR 判定）」 |
| `python.exe` 或 `asr_transcribe.py` 缺失 | 跳过转写 | 「转写环境缺失，未做语音层核对」 |
| 转写超时 / 退出码非 0 | 跳过转写 | 「转写失败，语音层待补」 |
| 云与本地都不可用 | 只用画面 | 「无语音转写，voice/口播结论仅按画面推断，需复核」 |

**2.5 OCR 同步降级**

`video-ocr` 同样是 Cloud-only，没有本地等价物。云不可用时**不得伪造画面文字**：
改用第 4 步抽帧 + 视觉模型读帧，报告里标注「画面文字为帧图识别，非 OCR 事实层」。
```

---

## 四、命令与参数对照

### 4.1 参数映射

| 云 `asr-subtitles` | 本地 `asr_transcribe.py` | 说明 |
|---|---|---|
| `--video-url <路径>` | 位置参数 `<video>` | 云的本地路径会先上传成 `mediakit://file_id`；本地直接吃绝对路径 |
| `--audio-url` | 不接受独立音频入参，需先 `ffmpeg` 抽音轨成 wav/mp3 | 视频含音轨时直接传视频即可（脚本内部已 `-vn -ac 1 -ar 16000` 抽轨） |
| `--language cmn-Hans-CN` | `--language zh` | 默认就是 `zh`，一般不用显式传 |
| `--content-type speech\|singing` | 无对应项，靠 `initial_prompt` 词表引导 | 女装带货词表已内置（风衣/版型/垂感/面料/显瘦/小个子/下单…） |
| `--enable-confidence` | 无。`keep_segment()` 用 `no_speech_prob` + `avg_logprob` 内部过滤低置信片段，不外露 | 报告里不能写置信度 |
| `--enable-speaker-info` | 无说话人分离 | 单人带货足够 |
| `--level` 等 | 无 | — |
| （无） | `--model small\|base` | `small` 中文明显更准；`base` 约快 2 倍、错字更多 |
| （无） | `--threads 4` | 后端生产取值，避免抢满 CPU |
| （无） | `--device cpu` / `--compute-type int8` | 本机 GTX 970（算力 5.2）不被新版 ctranslate2 支持，**不要试 cuda** |
| （无） | `--no-vad` / `--beam-size 5` / `--prompt` | 默认值即可 |

### 4.2 两条可直接复制的命令

云分支（凭证可用时）：

```powershell
mediakit-cli video asr-subtitles --video-url "E:\qianchuan-console\backend\data\video_cache\1800998531129353\7674516745474179082.mp4" --language cmn-Hans-CN
# 拿到 task_id 后
mediakit-cli shared query-task --task-id <task_id> --poll-complete
```

本地分支（零凭证，**本次已实测跑通**）：

```powershell
& "E:\qianchuan-console\.asr-venv\Scripts\python.exe" `
  "E:\qianchuan-console\backend\data\asr_transcribe.py" `
  "E:\qianchuan-console\backend\data\video_cache\1800998531129353\7674516745474179082.mp4" `
  -o "E:\qianchuan-console\exports\s5_asr" `
  --model small --threads 4

# 实测输出：
# [OK] 7674516745474179082.mp4 音频 5.0s / 总耗时 12.9s（抽音轨 0.4s + 载模型 5.8s + 转写 6.7s） / RTF 1.341 / 片段 1
# [TEXT] 读书青餐来了,我手里这两件和身后这根一件不留全部都清。
```

注意首次调用有固定 ~5.8s 模型加载开销（5 秒素材的整体 RTF 1.341 主要来自它）；素材越长、摊薄越明显，历史 `asr_out` 里 7.83 秒素材的 `rtf` 只有 0.055。

---

## 五、产物落点与缓存策略

| 场景 | 输出目录 | 理由 |
|---|---|---|
| 后端拉片（现状，不改） | `backend\data\asr_out` | `MATERIAL_ASR_OUT_DIR` 留空时的默认值 |
| S5 交互式诊断（建议默认） | `backend\data\asr_out` | **与后端共用缓存**：同一条素材后端跑过就直接命中，S5 不再算一遍 |
| S5 只读/不想污染后端数据 | `<本次工作目录>\asr` | 例如 `E:\qianchuan-console\exports\s5_asr\`，本次试跑用的就是这一类路径 |

缓存判定一律是 `<输出目录>\<视频 stem>.asr.json` 是否存在且 `segments` 是数组（后端 `_read_asr_json()` 的口径）。**不要**用文件时间或大小当缓存 key。

---

## 六、可选加固（想让它"一条命令"而不是"让 Agent 记得敲两段"）

如果希望回退不依赖执行 Agent 的手感，可以加一个极薄的分发脚本（**新增文件，不动现有代码**），建议放 `skills/doubao-video-diagnosis/scripts/asr_fallback.py`：

```
asr_fallback.py <video>
  ├─ 1. subprocess 跑 mediakit-cli doctor，解析 cloud_ready
  ├─ 2. cloud_ready 为 true → 调 asr-subtitles，失败/error_type=client 则继续
  ├─ 3. 否则（或云失败）→ 调 .asr-venv + asr_transcribe.py
  ├─ 4. 统一输出 {status, source: cloud|local|none, segments[], text}
  └─ 5. 任何异常 → {status: "none", error: "..."} 且 exit 0（绝不阻断拉片）
```

要点：
- `source` 字段必须落进产物，报告里要能看出这条转写是云来的还是本地来的；
- 退出码恒为 0，状态走 JSON（后端的 `_transcribe()` 就是这个风格，值得照抄）；
- 不要在脚本里 hardcode 凭证，也不要在云分支失败后重试超过 1 次。

**是否要做这个脚本，建议先只改 SKILL.md 文案跑一段时间再说。** 第 3 步的多模态理解本来就要读转写结果，人工能立刻发现转写有没有，成本很低。

---

## 七、改造后的判定流程图（文字版）

```
第 2 步开始
  │
  ├─ mediakit-cli doctor → cloud_ready?
  │     ├─ false ─────────────────────────────┐
  │     └─ true → asr-subtitles 调用           │
  │                ├─ 返回 task_id → 轮询结果 ──┤→ 得到 segments → 转 [mm:ss-mm:ss] 文本
  │                └─ error_type=client ────────┘
  │
  ├─ 本地缓存 <stem>.asr.json 存在？ → 是 → 直接复用（cached=true）
  │                                └ 否 ↓
  ├─ .asr-venv\python.exe 与 asr_transcribe.py 都在？
  │     ├─ 否 → status=unavailable → 降级，报告标「转写环境缺失」
  │     └─ 是 → 跑 asr_transcribe.py（--model small --threads 4，超时 900s）
  │              ├─ 退出码 0 且 segments 非空 → status=ok
  │              ├─ 退出码 0 但 segments 空    → status=no_speech（无人声素材）
  │              ├─ 超时                      → status=timeout
  │              └─ 退出码非 0                → status=failed（取 stderr 末行）
  │
  └─ 无论哪个 status，都继续第 3 步；把 status 写进报告的事实层说明
```

---

## 八、验收清单

改完 SKILL.md 后，按下面逐条过（都在本机可复现）：

1. `mediakit-cli doctor` 输出 `cloud_ready: false` 时，第 2 步**不报错、不中断**，能自动走到本地分支；
2. 本地分支能产出 `E:\qianchuan-console\exports\s5_asr\<stem>.asr.json`，`segments` 至少 1 段（用 `7674516745474179082.mp4` 验，预期文本「读书青餐来了…」）；
3. 重复跑同一条，第二次明显更快（模型加载仍在，但不再有云端往返）——缓存命中时直接秒出；
4. 拿一条纯 BGM 素材（如 `asr_out\7718584777927147558.asr.json` 对应原片）验 `has_speech: false` 分支，报告写「无人声」而不是报错；
5. 临时把 `asr_transcribe.py` 改名，验 `unavailable` 分支：流程继续、报告标注环境缺失；
6. 报告里能明确看出本次转写来源（云 / 本地 / 无），第 5 步「模型 vs 事实」核对仍按 `[mm:ss-mm:ss]` 逐条比。

---

## 九、风险与约束

| 风险 | 说明 | 应对 |
|---|---|---|
| CPU 抢占 | faster-whisper CPU int8 是纯 CPU 密集，S5 交互跑时若同机在批量拉片会互相拖慢 | 沿用 `--threads 4`；不要并发跑多条（后端用 `_ASR_LOCK` 串行，S5 也应一条一条来） |
| 术语错字 | `small` 对女装黑话仍会错（历史口径：不带词表时「风衣→封衣」「版型→板型」「垂感→锤杆」） | 脚本已内置 `ZH_PROMPT` 词表；新品类（如童装/家居）需扩词表 |
| 无人声误判 | 纯 BGM 时若提示词回声未过滤干净会产生假字幕 | `keep_segment()` 已过滤；仍出现时按 `no_speech_prob` 复查，不要直接采信 |
| GPU 不可用 | GTX 970（Maxwell 5.2）不被新版 ctranslate2 支持，`--device cuda` 会报 `cublas64_12.dll not found` | 固定 `cpu/int8`，不要尝试 cuda |
| doctor 假阳性 | doctor 只做变量存在性检查，填任意字符串都能 `cloud_ready: true` | 判定以真实调用返回体为准（`error_type: client` 即失败） |
| 凭证环境差异 | 本次排查的 PowerShell 会话里 `DOUBAO_OFFICE_*` 三个变量都不存在；若某个 Agent 宿主会注入，则云分支在那边可用 | 第 2.0 步的 doctor 探测必须在**真正执行的那个 shell 里**跑，不能照抄别处的结论 |
| OCR 缺口 | 本地无 OCR 替代 | 方案里已明确：云不可用时 OCR 降级为「帧图识别」，报告需标注 |

---

## 十、最小可行改法（如果只想动 5 行）

不想改整段流程时，在 SKILL.md 第 2 步那两行下面补一句即可先止损：

```markdown
> 若 `mediakit-cli doctor` 的 `cloud_ready` 为 false，或 `asr-subtitles` 返回
> `运行时标识缺失` / `未配置云端鉴权`：改用本地转写
> `E:\qianchuan-console\.asr-venv\Scripts\python.exe E:\qianchuan-console\backend\data\asr_transcribe.py <视频> -o <输出目录> --model small --threads 4`，
> 产物 `<stem>.asr.json` 的 `segments[{start,end,text}]` 即带时间戳事实层；
> 失败/无人声一律按「无转写」继续，不得中断拉片，也不得编造口播内容。
```
