# ClipDirector 源码评估与千川盯盘台聚合可行性

> 版本：v1.0（2026-12-20）｜角色：后端工程师｜状态：评估结论，供 P0 方案修订
> 本文只做分析，不改任何业务代码；`docs/clipdirector-source-assessment.md` 为唯一新增文件。

## 0. 元信息与方法

| 项 | 值 |
|---|---|
| 仓库 | qianchuan-console |
| 当前分支 | `trae/agent-bceeefb275e555f9`（**不是 master**，本机工作区未切到 master） |
| HEAD | `2cd0da0485db4f20064f9e114b6e7cc99ca56292` — `merge: 素材库入池时间未知明细按账户口径（隐藏平台创建时间列 + advertiserId）` |
| 源码包 | `ClipDirector.zip`（47 个文件，解压后 3.0 MB，无 `models/`、无 `runtime/`、无 `README`、无 `LICENSE`） |
| 解压位置 | `/tmp/cd`（**临时目录，未复制进仓库**，符合约束） |
| P0 对照文档 | `/trae/shared/agv2_70cdc99bf77a3759d27f9709e8264997b3a03bac/video-learning-p0/video-learning-p0.md`（下称「P0」） |
| 结论标注 | 「**读代码确认**」= 有源码行号支撑；「**推断**」= 由参数量/显存/带宽/官方文档推算，无实测 |

**行号引用约定**：ClipDirector 文件不在本仓库内，故用反引号写「相对包内路径:行号」（如 `app/engine/vlm.py:20-23`）；本仓库文件用 `file:///` 链接。

**一个必须先纠正的前提**：P0 第 23-29 行写「附件是面向用户的公开产品说明，不是源码」「本方案不含任何调用 ClipDirector 接口/复用其模型运行时的设计」。**这个前提现在不成立** —— 本次拿到的是完整源码（`app/engine/*.py` 共 15 个模块、`app/server.py` 2068 行、`app/web` 前端 6 个文件、`config/*.json` 5 个）。P0 的 clean-room 边界需要按第 6 章重新表述。

---

## 0. 结论摘要（先看这 6 条）

1. **它不是 FastAPI/Flask，是 Python 标准库 `http.server` 手写路由**；前端也不是 Vue/React，是 3 个原生 JS 文件（`app.js` 3148 行 + `effects.js` 1499 行 + `renderer.js` 1262 行）+ 手写 if/else 视图分发（`app/web/app.js:84-92`、`1671-1676`）。**没有任何鉴权**（`app/server.py` 全文无 token/session 判断，只 bind 127.0.0.1），接进多用户后台必须自己补权限层。
2. **`vlm.py` 是「subprocess 拉起 llama-server + HTTP 调 `/v1/chat/completions`」的混合体**，不是 `llama-mtmd-cli` 一次性推理（`app/engine/vlm.py:169-184` 启动进程，`236-245` 走 OpenAI 兼容 HTTP）。所以 P0 附录 B 假设的 `/health`、`/model/load`、`/asr`、`/vision/tag` **四个接口在源码里一个都不存在**，需要另写。
3. **模型目录、运行时目录、ASR 模型路径、学习库目录全部写死**（`vlm.py:20-23`、`asr.py:22`、`learning.py:19-23`）；只有 `port/threads/ctx/gpu_layers/prefer_cpu` 已经能从 `config/settings.json` 注入（`server.py:94-121` + `config/settings.json:11-17`）。要「全部环境变量化」需改 2 个常量和 4 个函数，改动很小。
4. **拆解链路里真正有价值、且能直接复用的只有两段**：① `replica.py` 的「解码→6fps 采样→HSV 直方图差分+光流一致性→切点/运动判定」纯算法（`448-775`）；② `ocr.py` 的 RapidOCR 单帧文字识别（57 行，极干净）。**其余（planner/bgm/exporter/renderer/effects/presets/review 的大半）是「截图口播成片」域，对直播录屏没有复用价值**。
5. **它当前自身就跑在 CPU 上**：`config/settings.json:13` 是 `"prefer_cpu": true`，`runtime_exe(prefer_cpu=True)` 会优先选 `runtime/llama/cpu/llama-server.exe`（`vlm.py:62-68`）。也就是说「自带本地视觉模型」在用户机器上默认是 CPU 推理，这与第 4 章的算力估算相互印证。
6. **授权上不能直接商用**：包内无 LICENSE、无版权头、无 README，默认「保留所有权利」；用户口头的「应该是可以改造的」不构成书面授权。**技术上可行 ≠ 授权上可用**，两者在第 5 章分开写。

---

## 1. 架构与调用方式

### 1.1 服务端：标准库 HTTP 服务 + 手写路由（读代码确认）

| 事实 | 位置 |
|---|---|
| 框架：无。`from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer` | `app/server.py:19` |
| 请求处理器：`class Handler(BaseHTTPRequestHandler)`，GET/POST 各一个大 `if/elif path ==` 链 | `app/server.py:917`、`1036-1039`、`1265-1270` |
| 服务类：`class Server(ThreadingHTTPServer)`，`daemon_threads=True` | `app/server.py:2002-2010` |
| 端口：默认 `SERVER_PORT = 8200`；`pick_port(8200)` 从 8200 起向后找 80 个空位；`--port` 可覆盖；实际端口写 `config/port.txt` | `app/server.py:35`、`2013-2028`、`2031-2052`（`config/port.txt` 内容为 `8200`） |
| 后台任务：进程内 `threading.Thread` + `threading.Event`，无队列中间件 | `app/engine/learning.py:548-583`、`app/server.py:37-40` |
| 鉴权/会话/CSRF：**无**。所有 `/api/*` 直接可调 | `app/server.py:1039-1264`（读代码确认，未见任何 token 校验） |
| 配置写入：`config/settings.json`，每次请求现读现写，无锁 | `app/server.py:128-160`、`app/engine/util.py:25-40` |

**对本项目的影响**：console 是 FastAPI + JWT + RBAC + 行级 `scoped_ids`。ClipDirector 作为 sidecar 时不能用它自己的 Web 层对外，只能作为「本机内网服务」，由 console 后端带 token 转发；否则任何拿到端口的人都能触发模型加载与全量学习库读取。

### 1.2 前端组织（读代码确认）

| 层 | 文件 | 组织方式 |
|---|---|---|
| 入口 | `app/web/index.html`（63 行） | 静态页，无构建、无框架；`<script>` 顺序加载 `effects.js` → `renderer.js` → `app.js`（`index.html:60-62`） |
| 主逻辑 | `app/web/app.js`（3148 行） | 单文件 SPA。导航是常量数组 `NAV`（`84-92`：首页/项目/视频复刻/成片/云端 AI/AI 引擎/引导）；视图分发是 `render()` 里的 `if (S.view === ...)` 链（`1671-1676` 起）；HTTP 用 `fetch` 手写 `api()`（`200-212`） |
| 动效 | `app/web/effects.js`（1499 行） | Canvas 2D 转场/滤镜/特效实现，供成片渲染用 |
| 渲染 | `app/web/renderer.js`（1262 行）+ `render.html`（84 行） | 无头 Chrome 按时间点画帧，配合 `exporter.py` 逐帧截图 |
| 样式 | `app/web/app.css`（1104 行） | 手写 CSS 变量主题 |
| 字体 | `app/web/fonts/AlibabaPuHuiTi-2-115-Black.otf`（3.0 MB） | 通过 `@font-face` 加载（`index.html:10-17`） |

**结论**：前端 100% 不可复用（技术栈不同、目标不同）。唯一可借鉴的是「批量投喂 → 队列进度条 → 学习库卡片列表」这条交互路径（`app.js` 的 `viewReplica` 部分），而 P0 已经用 Element Plus 重新设计了，不需要抄。

### 1.3 vlm.py 到底怎么调模型（读代码确认）

调用链是**两段式**，不是一次性 CLI：

```
LocalVLM.start(settings)                    ← vlm.py:150
  ├─ find_model_files()                     ← vlm.py:43-59   glob models/Qwen3.5-4B/*Q6_K*.gguf + *mmproj*.gguf
  ├─ runtime_exe(prefer_cpu)                ← vlm.py:62-73   优先 runtime/llama/cuda|cpu/llama-server.exe
  ├─ _free_port(settings.port or 8090)      ← vlm.py:96-105
  └─ subprocess.Popen([exe, -m model, --mmproj mmproj,
                       -ngl N, -c ctx, -t threads,
                       --host 127.0.0.1 --port P])   ← vlm.py:169-184
     ↓ 轮询 /health 直到 {"status":"ok"}，上限 150s  ← vlm.py:193-202

LocalVLM._chat(messages)                    ← vlm.py:226-245
  └─ POST http://127.0.0.1:<P>/v1/chat/completions   （OpenAI 兼容，model 固定 "local-vlm"）
```

- **不是** `llama-mtmd-cli --image`，也**不是**每帧起一次进程。是常驻 `llama-server`（llama.cpp 自带的多模态 server），HTTP 复用。
- 图片编码：本地读盘 → PIL 缩到长边 1024 → JPEG q82 → base64 data URL（`vlm.py:247-265`）。**不做跨机传输，全部同进程读本地路径**。
- 多图上限：`images[:4]`（`vlm.py:277`、`334`）。

### 1.4 参数注入现状：哪些能改、哪些写死

| 参数 | 现状 | 位置 | 可注入性 |
|---|---|---|---|
| 模型目录 | `ROOT/"models"/"Qwen3.5-4B"` 模块级常量 | `vlm.py:20-21` | ❌ 写死，无任何 settings 覆盖点 |
| 运行时目录 | `ROOT/"runtime"/"llama"` | `vlm.py:22` | ❌ 写死 |
| 运行时文件名 | 固定 `llama-server.exe`（Windows only） | `vlm.py:66`、`70` | ❌ 写死，且 `.exe` 后缀使 Linux 不可用 |
| 模型文件名匹配 | `*Q6_K*.gguf` / `*mmproj*BF16*.gguf` | `vlm.py:25-26` | ⚠️ 换量化档必须改代码或改文件名 |
| 端口 | `settings.get("port") or 8090`，自动找空位 | `vlm.py:166`、`96-105` | ✅ 可通过 `config/settings.json` `local_vlm.port` |
| device 策略 | `prefer_cpu` 决定 cpu/cuda 运行时二选一 | `vlm.py:62-68`、`160-165` | ✅ `local_vlm.prefer_cpu` |
| `-ngl` GPU 层数 | `settings.get("gpu_layers", 99)`；CPU 强制 0 | `vlm.py:171` | ✅ `local_vlm.gpu_layers` |
| `-c` 上下文 | `settings.get("ctx") or 4096` | `vlm.py:172` | ✅ `local_vlm.ctx`（`server.py:110` 限 2048-16384） |
| `-t` 线程 | `settings.get("threads") or 4` | `vlm.py:173` | ✅ `local_vlm.threads`（1-32） |
| `--host` | 硬编码 `127.0.0.1` | `vlm.py:174` | ❌ 写死（安全上反而是好事） |
| 启动等待 | 硬编码 150s | `vlm.py:193` | ❌ 写死 |
| 图像长边/质量 | 硬编码 1024 / q82 | `vlm.py:247`、`264` | ❌ 写死 |
| 单次最大图数 | 硬编码 4 | `vlm.py:277`、`334` | ❌ 写死 |
| ASR 模型路径 | `MODELS/"whisper-large-v3-turbo"` | `asr.py:22` | ❌ 写死 |
| ASR 线程 | `max(4, min(12, cpu_count-4))` | `asr.py:25` | ❌ 自动算，不可覆盖 |
| ASR 设备/精度 | `device="cpu"`、`compute_type="int8"` | `asr.py:26` | ❌ 写死（`cuda` 不可选） |
| OCR 模型 | RapidOCR 自带默认模型，无路径参数 | `ocr.py:17-18` | ❌ 不可配 |
| 学习库/媒体/工作目录 | `config/learning_library.json`、`learning_library/`、`temp/learning_work/` | `learning.py:19-23` | ❌ 写死 |
| 模板路径 | `config/replica_templates.json` | `replica.py:20-22` | ❌ 写死 |
| 抽帧采样率/上限 | `SAMPLE_FPS=6.0`、`max_frames=1800` | `replica.py:384`、`448` | ❌ 函数默认值 |

**改造清单（若走 sidecar/移植）**：把 `vlm.py:20-23` 的两个路径常量改成函数入参或 `os.environ.get`；`find_model_files()`（43-59）与 `runtime_exe()`（62-73）加参数；`asr.py:22` 的模型路径与 `25-26` 的设备/精度参数化；`replica.SAMPLE_FPS` 与 `max_frames` 提为参数。**共 2 组常量 + 6 个函数，改动量约 60-80 行**，这是整个包里最容易改造的部分。

另外发现一个**逻辑瑕疵**：`vlm.py:164` 的判断是 `settings.get("prefer_cpu") is False`，当配置里缺 `prefer_cpu`（值为 `None`）时不会走「无 N 卡自动降 CPU」的兜底，会直接拿到 cuda 运行时然后启动失败。`server.py:103` 的 `_merge_local_vlm` 会把缺省值补成 `False`，所以只在直接调用 `engine.vlm` 绕过 settings 时才触发 —— 移植时要注意。

---

## 2. 拆解链路逐段拆开

先给一张总表，再逐段展开。

| 段 | 实现 | 关键位置 | 复用判定 |
|---|---|---|---|
| 视频探测 | PyAV 读容器 | `replica.py:361-379` | ✅ 直接复用（需参数化超时） |
| 抽帧（关键帧） | PyAV 全解码到目标秒 | `replica.py:830-851` | ⚠️ 需改造（每次 `av.open` 全解码，多帧即 O(n²)） |
| 抽帧（连续序列） | PyAV + 采样表 | `media.py:225-338` | ❌ 不适合（默认 10fps×12s，为「开头 12 秒」设计） |
| 画面运动采样 | 6fps、缩到宽 192、HSV 直方图+亮度+锐度+光流 | `replica.py:448-490` | ✅ 复用（最核心资产） |
| 镜头切分 | 直方图差分 + 局部峰 + 时间间隔 | `replica.py:615-644` | ⚠️ 需改造（阈值针对短视频剪辑，直播无剪辑点） |
| 运镜识别 | Farneback 光流 → 相似变换 lstsq → 规则分类 | `replica.py:394-445`、`493-534` | ⚠️ 需改造（直播多为固定机位，只保留「稳定性/抖动」） |
| 转场识别 | 规则分类：闪白/缩放/甩/滑动/叠化/模糊/故障 | `replica.py:537-612` | ❌ 不适合（直播没有剪辑转场） |
| OCR | RapidOCR (onnxruntime) | `ocr.py:22-57` | ✅ 直接复用 |
| 大字报/字幕判定 | OCR 框的相对位置与字号阈值 | `replica.py:688-756` | ⚠️ 需改造（改判「贴片/商品卡/字幕条」，不是版式结论） |
| ASR | faster-whisper large-v3-turbo，CPU int8 | `asr.py:14-27`、`94-131` | ⚠️ 需改造（模型档位、去掉分镜式断句） |
| 口播断句 | 合并成 2.6-5.6 秒一句 | `asr.py:30-91` | ❌ 不适合（为「一句一镜」服务） |
| 视觉总结 | 4 张关键帧 → 1 次 JSON 总结 | `learning.py:454-479` + `vlm.py:314-343` | ⚠️ 需改造（prompt 是「短视频拆解编辑」，11 类目 + BGM） |
| 复刻模板 | 模板字段 + 落 `replica_templates.json` | `replica.py:783-825` | ❌ 不适合（成片模板域） |
| 学习库 | JSON 文件 + 内存线程队列 | `learning.py:68-135`、`548-583` | ⚠️ 只借字段形状，不借存储 |
| 分镜规划 | 口播句 × 截图 OCR → 镜头脚本 | `planner.py:455-750` | ❌ 不适合（纯成片域） |
| BGM | 曲库/情绪/闪避混音 | `bgm.py:447-681` | ❌ 不适合 |
| 导出 | 无头 Chrome 逐帧截图 + H.264 | `exporter.py`（361 行）、`renderer.js` | ❌ 不适合 |
| 画面体检 | 16 条规则 + 4B 判定 | `review.py:151-491` | ⚠️ 只复用 3 张词表 + VLM 单帧问答形状 |
| 云端 AI | 10 个任务（写作/归类/诊断/校对） | `cloud_ai.py:14-25` | ⚠️ 概念可借，接口与本仓已有云端 LLM 重复 |

### 2.1 抽帧：不用 ffmpeg，用 PyAV（读代码确认）

**这一点和 P0「复用仓库已有 ffmpeg 抽帧」的假设直接冲突。**

- 全包 grep `ffmpeg|ffprobe|scdet|silencedetect` 命中 **0 次**。视频解码全部走 `import av`（PyAV，`media.py:5`、`replica.py:13`）。
- 仓库自己反而是用 ffmpeg 的：`llm_video_insight_service.py:277-294` 的 `_extract_frames` 是 `ffmpeg -vf fps=1/{interval},scale=-2:544 -frames:v 12`（`FRAME_SCALE=544` 见 `:55`）。两套解码栈完全不同。
- ClipDirector 的「抽帧」其实是两件事：
  1. **运动采样**（`_sample_frames`，`replica.py:448-490`）：`SAMPLE_FPS = 6.0`（`:384`），每帧缩到**宽 192**（`:454-455`），只算 `luma / Laplacian 方差 / 12×4 HSV 直方图 / 光流`，**不落盘**，`max_frames=1800`（`:448`）→ 6fps × 1800 = **最多 300 秒**。
  2. **关键帧落盘**（`extract_frame`，`replica.py:830-851`）：`av.open` 从 0 解到目标秒，取第一帧存 PNG。`learning.py:431-452` 抽 6 张关键帧 = **6 次从头全解码**。1 小时录屏这么干要解 6 遍全片。
- 没有任何「按固定间隔抽 N 帧」的实现 —— 那是仓库 `llm_video_insight_service` 的能力，不是 ClipDirector 的。

**判定**：抽帧策略**不要照抄**。仓库已有的 ffmpeg 方案（`fps=1/N` + `scale=-2:544`）更适合直播长视频；ClipDirector 值得抄的是「一边解码一边算轻量特征」的流式做法，以及 `192px` 这个极省算力的采样宽度。

### 2.2 镜头切分算法（读代码确认）

```
for 每帧（6fps 采样后）:
    hist = HSV 12×4 归一化直方图            # replica.py:387-391
    diff = Σ|hist[i+1]-hist[i]|/2
           + |luma 差|*0.8 + jitter*0.3      # :621-625
thr = max(median(diff)*2.2, q75(diff)*1.5, 0.075)   # :626-628
切点 = 局部极大 && diff≥thr && 距上个切点≥0.55s && t≥0.4s   # :633-644
```

- 纯算法、无模型、无训练权重，**这是全部源码里最适合移植的一段**（约 120 行 + 光流 50 行）。
- 但阈值（`0.075`、`2.2×`、`0.55s`）是**对短视频（20-60 秒、密剪辑）调出来的**。直播录屏 1 小时只有 OBS 切场景/切机位/切贴片这几种「画面突变」，数量级完全不同，阈值必须重标定（**推断**：直播切点通常 < 20 次/小时，短视频 20 秒有 7-12 个切点，见 `config/replica_templates.json:15-113` 的真实样例）。
- 还有一个隐含假设：`_classify_cut` 用 `dt = 1.0/SAMPLE_FPS`（`replica.py:539`）算渐变宽度，6fps 下「渐变」判定精度只有 167ms，对直播无意义。

### 2.3 运镜与转场识别（读代码确认）

- **运镜**：Farneback 稠密光流（`cv2.calcOpticalFlowFarneback`，`replica.py:395`）→ 对「相似变换」模型 `u = a·r - b·r + t` 做 `np.linalg.lstsq`（`:419-434`）拆出 `dx / dy / zoom / jitter / coherence`，再用**硬编码阈值**分类成 16 种（`_classify_motion`，`:493-534`；预设表 `presets.py:37-55`）。
- **转场**：规则树（`_classify_cut`，`:537-612`）—— 亮度峰值 >0.13 判 `flash`；缩放速度 >0.22 且一致性 >0.25 判 `zoom`；平移速度 >0.22 判 `whip`；否则按持续宽度判 `dissolve / blur / glitch`。
- **模型参与度：0**。全部是 OpenCV + 阈值。这既是优点（可离线、可解释、不烧显存），也是缺点（阈值不可迁移）。
- 对直播：`push_in/pull_out/pan_lr/handheld` 这套语汇描述的是**剪辑运镜**。直播间画面要么固定机位、要么 OBS 加的特效转场，识别出来的 `handheld/drift` 更接近「画面在动」而不是「导演意图」。**建议只保留 `jitter`（抖动）与 `zoom`（画面突然放大，常见于主播切近景）两个数值，丢掉 16 类标签。**

### 2.4 OCR（读代码确认）

- 引擎：`rapidocr_onnxruntime.RapidOCR()`（`ocr.py:17-18`），懒加载、线程锁单例。
- 输入先缩到长边 ≤2200（`ocr.py:28-32`），返回 `{text, box[x0,y0,x1,y1], score}`，坐标已换算回原图（`42-57`）。
- 用途只有一处：判「有没有大字报/底部字幕」（`replica.py:688-756`）。判定条件写在 729-740 行：文字块高度 ≥ 画面高 3.8%、宽度 ≥16%、中心 y ≤0.78 → 大字报；y ≥0.78 且高 ≤8.5% → 底部字幕。阈值来自 `channel_style.json` 的频道画像（`app/skills/video-review/channel_style.json:24-34`）。
- **`ocr.py` 本身 57 行、无业务耦合、无路径依赖，是第二适合直接复用的文件**。对直播的用法要换：识别「商品卡价格/标题」「贴片活动文案」「主播手举牌」，作为**证据**而非结论。

### 2.5 ASR（读代码确认）

- 实现：`faster_whisper.WhisperModel`，**进程内**加载（`asr.py:21`），不是子进程。
- 模型：`models/whisper-large-v3-turbo`，路径写死（`asr.py:22-24`，找不到直接抛错）。
- 设备/精度：`device="cpu"` + `compute_type="int8"`（`asr.py:26`），**没有 cuda 分支**。
- 线程：`max(4, min(12, cpu_count-4))`（`asr.py:25`）—— i7-4790K（8 线程）→ `8-4=4` → 取 4 线程。
- 转写参数：`language="zh"`、`beam_size=5`、`vad_filter=True`、`word_timestamps=True`（`asr.py:98-105`）。
- **额外一层「为分镜服务」的后处理**：`_split_long_segment`（30-52）+ `_merge_segments`（55-91）把 whisper 片段重整成 **2.6-5.6 秒、≤34 字**的句子 —— 目的是「一句一镜」。直播不需要这个，反而会破坏「主播一口气讲 40 秒卖点」的信息。

**与仓库的关系**：仓库已有 faster-whisper，但走**独立 venv + 子进程脚本**（`llm_video_insight_service.py:383-411`，默认 `.asr-venv/Scripts/python.exe` + `backend/data/asr_transcribe.py`），模型默认 `small`（`core/config.py:133`），注释明确「不要往 backend/.venv 装 faster-whisper」（`llm_video_insight_service.py:65`）。**这个约束是对的，应继续遵守**——ClipDirector 在进程内 `import faster_whisper` 的做法会把 ctranslate2 拖进 backend venv，与仓库现有部署方式冲突。

### 2.6 复刻模板字段（真实结构，读代码确认）

产出函数 `analyze_video`（`replica.py:783-825`），落 `config/replica_templates.json`。真实样例（`config/replica_templates.json:3-120`）：

```json
{
  "id": "rep_20261219_191520_5a6d",
  "name": "20261016-看得见的高级感  进口头层牛皮夹克#牛皮夹",
  "created_at": "2026-12-19 19:15",
  "source_type": "file", "source_ref": "20261016-...mp4",
  "aspect": "9:16", "width": 1080, "height": 1920, "fps": 30.0,
  "duration": 20.27, "has_audio": true,
  "shots": [
    {"index": 1, "start": 0.0, "end": 1.5, "motion": "pull_out",
     "motion_label": "拉远看全貌", "confidence": 0.4,
     "flow": {"dx": -0.002, "dy": 0.002, "zoom": -0.009, "jitter": 0.019}}
  ],
  "transitions": [{"at": 1.5, "type": "slide_left", "dur": 0.67}],
  "motion_seq": ["pull_out", "..."], "transition_seq": ["slide_left", "..."],
  "transition_durs": [0.67, "..."],
  "avg_shot": 2.53, "cut_count": 6,
  "stats": {"motions": [["handheld", 3]], "transitions": [["slide_left", 2]]},
  "big_title": true, "big_text_samples": ["看得见的高级感"], "has_bottom_subtitle": true
}
```

**语义解读**：这是一份「怎么剪出同款」的配方 —— `shots[].motion` 是给渲染器用的机位运动指令，`transition_seq` 是转场序列，`avg_shot/cut_count` 是节奏指标。**它的使用方是 `planner.py` + `renderer.js`（套模板生成新片）**，不是分析方。对我们来说这是一份「成片模板」，与「场次内容学习层」是两回事。

### 2.7 学习库字段（真实结构，读代码确认）

写入逻辑 `_new_item`（`learning.py:178-193`）→ `_process` 的 patch（`502-521`），落 `config/learning_library.json`。真实样例（`config/learning_library.json:2-70`）：

```json
{
  "id": "ll_20261219_192643_4eef0", "batch_id": "20261219",
  "source_type": "file", "source_ref": "99848d0f_20261209-...mp4", "source_path": "",
  "name": "展示秋冬大衣搭配，分享穿搭灵感", "status": "done", "progress": 1.0,
  "created_at": "...", "completed_at": "<4 分钟后>",
  "duration": 6.0, "aspect": "9:16", "width": 720, "height": 1280, "fps": 30.0,
  "shot_count": 1, "avg_shot": 6.03, "cut_count": 0,
  "stats": {"motions": [["handheld", 1]], "transitions": []},
  "motion_seq": ["handheld"], "transition_seq": [],
  "big_title": false, "big_text_samples": [], "has_bottom_subtitle": false,
  "category": "美妆穿搭", "style_key": "tool_review",
  "bgm_mood": "warm", "bgm_label": "温暖", "bgm_reason": "营造舒适、温馨的秋冬氛围。",
  "summary": "博主手持两件不同颜色的大衣...", "hook": "...", "structure": "...",
  "tags": ["秋冬穿搭", "..."], "vlm_title": "展示秋冬大衣搭配，分享穿搭灵感",
  "vlm_used": true,
  "cover": "learning_library/ll_.../cover.jpg",
  "frames": [{"t": 0.6, "file": "learning_library/ll_.../frame_00.jpg"}],
  "shots": [{"index": 1, "start": 0.0, ...}],
  "heat": 76
}
```

**关键观察**：
- 一条视频 **只调 1 次视觉模型**（4 张关键帧，整片一个总结，`learning.py:468-472`），不是逐段调用。这是它能在 CPU 上跑完的原因。
- 存储是**单个 JSON 文件**（`config/learning_library.json`），全量读写（`_load`/`_save`，`learning.py:72-91`），只有一把 `threading.RLock`（`:60`）。多进程/多用户会互相覆盖。
- 没有 `advertiser_id / room_id / stat_date`，**与原片、场次、账户完全无关联**（`source_ref` 只是一段文件名或 URL）。这正是「学习层」与「内容学习层」的最大鸿沟。
- `heat` 是「像不像口播爆款」的加权分（`_heat`，`learning.py:326-344`）：大字报 +8、有底部字幕 +6、镜头 2-6 秒 +10、3-12 个镜头 +6。**直播场景下这套权重是错的**（1 小时直播 1 个镜头、无大字报会被判低分）。

### 2.8 逐段复用判定（结论）

**可直接复用（改造成本极低）**
1. `ocr.py` 全文（57 行，RapidOCR 单帧识别，返回像素框）。
2. `replica.probe_video`（`361-379`）：宽高/帧率/时长/有无音轨，PyAV 版本，可与仓库 ffprobe 互为备选。
3. `replica._flow_metrics`（`394-445`）：光流 → 平移/缩放/抖动/一致性，纯数学，可原样搬。
4. `replica._sample_frames` 的「流式轻量采样」思路（`:448-490`）：一边解码一边算 192px 特征，不落盘。
5. `vlm.py` 的 `parse_json_text`（`357-382`）：从模型输出里抠 JSON，兼容代码块与前后废话 —— 任何本地小模型都需要。
6. `review.py` 的三张词表：`PRIVACY_RE`（`:30`）、`HYPE_RE`（`:31`）、`LEAD_RE`（`:32`）—— 直接可用于直播口播的合规扫描。

**需改造成直播录屏场景**
1. 镜头切分 → 「画面段边界」：阈值重标定、去掉 0.55s 最短间隔对长镜头的假设、结果语义从「剪辑镜头」改为「画面结构段」。
2. 运镜识别 → 「画面稳定性」：只保留 `jitter / zoom / dx,dy`，丢掉 16 类标签。
3. 大字报判定 → 「贴片/商品卡/字幕条」存在性证据：判定阈值可保留，输出语义要换。
4. ASR：换模型档位（建议 `small` 对齐仓库）、**去掉** `_merge_segments` 的分镜式断句、加长音频分段与超时。
5. 视觉总结：prompt 必须重写 —— `vlm.analyze_visual`（`314-343`）问的是「标题/类目/hook/结构/BGM 情绪/风格 key」，直播要问「这段在干什么/有没有上新/有没有贴身展示/有没有二维码遮挡」。
6. 队列：`learning.py:548-574` 的「单线程 + JSON 文件」只能当参考，不能当实现（要落库、要并发安全、要幂等）。

**不适合（明确不复用）**
1. `planner.py`（859 行）：口播句 × 截图 OCR → 镜头脚本，纯成片规划。
2. `bgm.py`（681 行）：曲库、情绪匹配、口播闪避混音。
3. `exporter.py`（361 行）+ `renderer.js` + `effects.js`：无头 Chrome 画帧导出。
4. `presets.py`（612 行）：版式/滤镜/特效/转场预设（且见 §5.3 的 AGPL 归属提示）。
5. `cloud_ai.py` 的写作类任务（`copy_gen / copy_rewrite / storyboard / title_pack / topic_ideas / memory_digest`）：与仓库 `llm_video_insight`、`diagnosis_service` 重复，且都是「做内容」不是「看场次」。
6. `review.py` 的 16 条规则本体（`151-491`）：它审的是「本项目生成的分镜脚本」，输入是 `project.plan.scenes`，直播没有这个概念。`channel_style.json` 的具体阈值更是对某频道 66 条横屏样片拟合出来的私有数据资产。

---

## 3. 与现有站点的接入方案

### 3.1 现有站点的相关底座（读代码确认）

| 能力 | 位置 | 现状 |
|---|---|---|
| 录屏底座表 | [live_recording.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/models/live_recording.py#L39-L129) | `live_recording` / `_asset` / `_segment` 三表；`segment` 已有 `start_sec/end_sec/host_id/product_id/transcript/tags_json/confidence/analysis_version` |
| 片段幂等写入 | [live_recording_service.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/services/live_recording_service.py#L1294-L1361) | `replace_segments`：按 `(recording_id, analysis_version)` 先删后插，整体替换 |
| 录屏导入 | [live_recording_service.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/services/live_recording_service.py#L323-L435) | `import_recording`：checksum 幂等，`(room_id, advertiser_id, checksum)` 唯一 |
| 素材拉片（云端） | [llm_video_insight_service.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/services/llm_video_insight_service.py#L277-L294) | ffmpeg `fps=1/3, scale=-2:544, 最多 12 帧` + 方舟 doubao-seed-2-1-lite 两档（帧/视频） |
| 本地 ASR（仓库版） | [llm_video_insight_service.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/services/llm_video_insight_service.py#L362-L436) | 独立 `.asr-venv` + 子进程 + 文件缓存 `<stem>.asr.json`；模型 `small`；4 线程；900s 超时 |
| 场次详情 | [live_analysis_service.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/services/live_analysis_service.py#L1928-L1930) | 只返回录屏条数/最近导入/拆解状态，**明确「不读视频、不返路径」** |
| 前端场次抽屉 | [LiveSessionDrawer.vue](file:///workspace/qianchuan-console-v6mg0a30/frontend/src/components/dashboard/LiveSessionDrawer.vue#L539-L683) | 「录屏与内容」tab 已在，含四态与「绑定到本场」 |
| 直播页 tab | [LiveRoomView.vue](file:///workspace/qianchuan-console-v6mg0a30/frontend/src/views/LiveRoomView.vue#L20-L36) | 两个 tab：`live-tab-board`（大屏）/ `live-tab-analysis`（分析） |
| 权限码 | [permissions.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/core/permissions.py#L9-L26) | 已有 `live:view`、`live:review`、`live:task_edit`、`script:diagnose`；**没有** `video:analyze` |
| 本地视觉模型 | 全仓 grep `llama|gguf|Qwen3` → **0 命中** | 仓库目前**完全没有**本地视觉模型接入；拉片全走云端 |

**两个直接结论**：
1. 仓库的「已落库、可幂等、可按版本」的片段表已经够用，ClipDirector 的学习库字段**不需要新表就能映射进去**（见 §3.4）。
2. 仓库**没有**任何本地视觉推理代码，也不打算有（`requirements.txt` 只有 9 个包，无 av/opencv/onnx/ctranslate2）。所以「本地视觉」这件事本身是新增能力，与 ClipDirector 是否授权无关 —— 只影响「算法从哪来」。

### 3.2 三个方案对比

#### 方案 A：原样当独立 sidecar（HTTP 包一层）

把 ClipDirector 整个目录放到运行机，`python app/server.py` 起在 8200，console 后端调它的 `/api/learning/enqueue` 与 `/api/learning`。

| 维度 | 评估 |
|---|---|
| 工作量 | **最小**：新增 1 个 `video_learning_engine.py`（约 200-300 行 HTTP 客户端 + 结果转换）+ 1 组 env。不改 ClipDirector 一行。 |
| 授权风险 | **最高**。等于把整个未授权仓库部署到生产环境并作为服务依赖；一旦对外提供服务，AGPL 相关讨论（`presets.py:58` 自述参考 AGPL 项目）会被放大。 |
| 维护成本 | **高**。上游是单人维护的本地工具，`/api/learning` 返回的是 `snapshot()` 全量 JSON（`learning.py:127-135`）；它没有鉴权、没有分页、没有账户维度；升级上游会破坏契约。 |
| 4GB 显存适配 | **不可控**。它的 pipeline 硬编码 `max_seconds` 语义与 `max_frames=1800`（`replica.py:448`），1 小时录屏只能分析前 5 分钟；要改就得 fork，fork 后方案 A 的前提（不改源码）就不成立了。 |
| 致命问题 | 产物是「成片模板 + 无账户维度的 JSON 学习库」，**没有一个字段能对上 `live_recording.id` / `room_id` / `stat_date`**。要接入必须在 console 侧做一次「猜关联」，等于把不确定性搬进主库。 |

#### 方案 B：抽取模块移植进 backend

把 §2.8 里列出的「可复用 + 需改造」部分重写成 console 的服务（`services/video_learning_engine.py` + `services/video_learning_service.py`），按 P0 的三表落库。

| 维度 | 评估 |
|---|---|
| 工作量 | **中等**：核心算法约 400-600 行（解码采样、光流、切点、OCR 适配、VLM 客户端），编排与落库约 600-900 行（可由 P0 的 `video_learning_service` 承担）。合计新增/改造 1000-1500 行。 |
| 授权风险 | **中**，且可控 —— 只要把「抄代码」限制在 §5.4 的「可移植清单」，并保留来源声明。若授权拿不到，同一份设计可以降级为 §3.3 的 C。 |
| 维护成本 | **低**。代码进本仓，跟着本仓测试与 CI 走；算法是纯函数，可用固定视频做回归。 |
| 4GB 显存适配 | **最好**。可以在移植时直接把「单场视觉调用次数」做成配置（例如 ≤60 次/场），把 4GB 卡的约束写进调度，而不是事后打补丁。 |
| 依赖代价 | 需往 backend 加 `av`（PyAV，含 FFmpeg 库，wheel 约 30-40 MB）与 `opencv-python-headless`（约 40-60 MB）。ASR 仍走外部 venv，`faster-whisper` 不进 backend venv。⚠️ 这与仓库「requirements 只有 9 个包」的极简风格相冲突，需要评审。 |

#### 方案 C：clean-room 重写

只按公开论文/文档里的通用做法（直方图差分、Farneback 光流、相似变换拟合、拉普拉斯方差、RapidOCR API）自己实现，不读它的代码。

| 维度 | 评估 |
|---|---|
| 工作量 | **最大**：算法部分 500-700 行（要自己调阈值、自己处理异常），其余同 B。合计 1200-1800 行。 |
| 授权风险 | **最低**（第三方库许可仍需遵守）。 |
| 维护成本 | 与 B 相同（都在本仓）。 |
| 4GB 显存适配 | 与 B 相同。 |
| 隐性成本 | 阈值经验（`0.075 / 2.2× / 0.55s / 0.019 jitter`）是反复调出来的，重写等于重新踩一遍。**推断**：直播场景反而阈值必须重标定，所以这部分「经验折旧」比想象中小。 |

### 3.3 推荐：方案 B（抽取模块移植），并设置授权闸门

**推荐 B，理由按重要性排序：**

1. **只有 B 能同时满足「1 小时录屏」和「4GB 显存」两个硬约束。** A 的 `max_frames=1800`（≈300 秒）和「每片 1 次视觉调用」是为短视频设计的；改这些就是 fork，fork 之后 A 的「不改上游」优势归零。B/C 可以在移植时就把「按段抽证据帧 + 单场调用次数上限」写进架构。
2. **产物形态决定必须自己写落库层。** 它的学习库是 1 个 JSON 文件、无账户/场次维度、无并发控制（`learning.py:72-91`）；我们要的是三表 + 版本幂等 + 行级数据范围。这一层无论 A/B/C 都要自己写，A 省不掉。
3. **B 的算法部分是真资产。** `_sample_frames` + `_flow_metrics` + `_classify_cut`（约 250 行）已经把「解码 → 轻量特征 → 切点」这条链跑通且可解释，重写不划算；而它的 `planner/bgm/exporter/renderer` 一行都不用 —— 移植面被自然切得很干净。
4. **C 作为 B 的降级路径成本很低。** 因为 B 交付的接口是「engine 层函数 + 落库 service」，实现可以换。授权未定时，先按 B 的接口写 C 的实现；授权到达后，把 `_sample_frames/_flow_metrics` 两个函数替换成移植版即可。

**授权闸门（必须写进实施计划）**：
- 闸门 1（现在 → 授权书面确认前）：**只允许**参考其「算法思想与参数含义」，代码自己写（等价方案 C）。禁止把 `replica.py / ocr.py / vlm.py / learning.py` 的任何代码行贴进仓库。
- 闸门 2（拿到书面授权后）：可移植 §5.4 的「可移植清单」，并在文件头保留来源与许可声明。
- 闸门 3（无论哪种）：`config/*.json`（模板库、频道风格画像、11 类目/25 风格）**不移植** —— 那是它的数据资产，不是通用算法。

### 3.4 「成片模板」→「场次内容学习层」：概念替换表

这是本次评估最关键的一张表。**它的每个字段都在回答「怎么做出同款视频」，我们要的回答是「这一场发生了什么」。**

| ClipDirector 概念 | 它的含义 | 直播场景应替换为 | 处置 |
|---|---|---|---|
| `shot`（镜头） | 剪辑意义上的一个镜头 | **画面段**（OBS 切场景 / 切机位 / 切贴片 / 切成商品卡） | 改名 `visual_segment`；语义重定义 |
| `motion`（16 种运镜） | 渲染器用的机位运动指令 | 丢弃标签，只留 `jitter`（稳定性）、`zoom`（是否切了近景） | 降维为 2 个数值 |
| `transition`（30+ 种） | 剪辑转场效果 | 直播没有剪辑转场；只判「画面是否突变」 | 丢弃分类，只留 `is_hard_cut` |
| `motion_seq` / `transition_seq` | 模板配方 | 无对应物 | 丢弃 |
| `style_key` / `bgm_mood` / `bgm_label` | 成片风格与配乐 | 无对应物（直播间 BGM 是主播自己放的，不是我们的产出） | 丢弃 |
| `layout` / `filter` / `effect` | 版式/滤镜/特效 | 无对应物 | 丢弃 |
| `big_title` / `big_text_samples` | 成片的大字报版式判定 | **贴片/活动文案/商品卡文字**的存在性与内容（OCR 证据） | 语义替换，保留能力 |
| `has_bottom_subtitle` | 成片是否烧了字幕 | 直播画面是否带平台字幕/贴片字幕条 | 语义替换 |
| `avg_shot` / `cut_count` | 剪辑节奏 | **画面切换频次**（切机位/切商品卡频率） | 保留数值，重命名 |
| `category`（11 类目） | 短视频内容分类 | 直播**场景标签**（P0 的 8 个封闭集） | 换标签体系 |
| `hook` / `summary` / `structure` | 爆款拆解话术 | 场次内容摘要（这段在讲什么、有没有上新、有没有逼单） | 换 prompt 与口径 |
| `heat` | 「像不像口播爆款」加权分 | 无意义（1 小时 1 个镜头会被判低分） | 丢弃 |
| `reusable_moves`（cloud_ai） | 可复用套路 | 可作为 P1 的「优秀场次片段库」种子 | 暂不做 |

**一句话**：它的 schema 里**时间轴（start/end）与画面证据（frames）是可以留下的骨架**，其余字段 80% 属于「成片生产」，必须换成「场次事实 + 内容标签」。

### 3.5 落到现有表（不需要新表也能起步）

| 学习层字段 | 落库位置 | 说明 |
|---|---|---|
| 画面段 `start/end` | `live_recording_segment.start_sec/end_sec` | 已有 |
| `segment_type` | `live_recording_segment.segment_type` | 已有 `host/product/interaction/other`（[live_recording.py](file:///workspace/qianchuan-console-v6mg0a30/backend/app/models/live_recording.py#L34)）；直播画面段建议再增 `scene`，需评审 |
| 主播 / 商品 | `host_id` / `product_id` | 已有，字符串引用不建 FK |
| 口播 | `transcript` | 已有 |
| 场景标签 | `tags_json` | 已有，只放短标签 |
| 置信度 | `confidence` | 已有（0-1，可空） |
| 画面质量 / 切点 / OCR 证据 | **`detail_json`（P0 新增可空列）** | 原样沿用 P0 方案 |
| 版本 | `analysis_version` | 已有，`replace_segments` 幂等替换 |

也就是说：**「3 表 + 1 可空列」的 P0 数据模型在读完源码后依然成立**，唯一要改的是「画面段」的语义与 `segment_type` 是否需要新增枚举值。

---

## 4. 配置适配：4GB 显存能不能跑

> 本章全部为**推断**，依据写在每条后面；没有任何一台机器上的实测数字。

### 4.1 先把数摆出来

| 项 | 数值 | 来源 |
|---|---|---|
| 主模型 | Qwen3.5-4B Q6_K ≈ **3.46 GB** | 用户提供 + P0 附录 A |
| 视觉模块 | mmproj BF16 ≈ **676 MB** | 用户提供 |
| 合计权重 | **≈ 4.14 GB** | 相加 |
| GPU | GTX 970，标称 4 GB，**实际 3.5 GB 高速 + 0.5 GB 低速**（GM204 的著名分段） | 公开硬件规格（推断） |
| Windows 桌面/浏览器占用 | 300-600 MB | 推断（1080p 桌面 + 浏览器） |
| 真实可用显存 | **≈ 2.9-3.2 GB** | 3.5 - (0.3~0.6) |
| 显存带宽 | 224 GB/s 标称，3.5 GB 区实测 ≈ 196 GB/s | 公开规格（推断） |

### 4.2 结论一：Q6_K + BF16 mmproj **跑不了全量 GPU**

- 权重 4.14 GB > 真实可用 2.9-3.2 GB，**差 1 GB 以上**。`-ngl 99`（`vlm.py:171` 默认）必然 OOM，或触发驱动把溢出部分放到共享内存（Windows WDDM），速度会掉到 CPU 以下。
- 即使只放文本层、mmproj 走 CPU，llama.cpp 的 mmproj 与主模型耦合较紧，跨 device 拆分的收益很差。
- **另一个隐性门槛**：GTX 970 是 Maxwell（compute 5.2），**不支持 BF16**，llama.cpp 会退化为 FP16/FP32 计算。mmproj 体积不变，但视觉编码的算力开销上升（推断：视觉塔前向约慢 1.5-2 倍）。
- **结论**：`config/settings.json:13` 里 `prefer_cpu: true` 不是保守配置，而是**唯一能稳定跑起来的配置**。

### 4.3 结论二：Q4_K_M 可行，但很勉强

| 组合 | 权重 | 余量（可用 2.9-3.2GB） |
|---|---|---|
| Q4_K_M（≈2.5GB）+ mmproj **BF16**（0.676GB）= 3.18GB | 3.18 GB | 0 ～ +0.02 GB → **不够**（还要 KV cache + compute buffer 300-600MB） |
| Q4_K_M（2.5GB）+ mmproj **F16/Q8**（≈0.35GB）= 2.85GB | 2.85 GB | -0.05 ～ +0.35 GB → **仍紧张** |
| Q3_K_M（≈1.9GB）+ mmproj Q8（0.35GB）= 2.25GB | 2.25 GB | +0.65 ～ +0.95 GB → **可跑** |

- **推断依据**：4B 参数量 × 4.85 bit/权重（Q4_K_M 实际约 4.8-4.9 bpw）≈ 2.4-2.5 GB；KV cache 在 `ctx=4096`、GQA 结构下约 100-200 MB；compute buffer 约 200-400 MB。
- **建议**：若必须在 970 上跑视觉，用 **Q4_K_M + mmproj F16 + `-ngl 20~28`（只 offload 部分层）+ `ctx 2048`**。但部分 offload 时每 token 都要过 CPU 层，**速度会退化到接近纯 CPU**，性价比极低。
- **更务实的选择**：**不要在 970 上跑 4B 视觉**。用「CPU 跑 ASR + 视觉只对少量关键片段调用」，或直接用仓库已有的云端多模态（`ark_model: doubao-seed-2-1-lite`，`core/config.py:113`）做画面理解，本地只保留确定性计算。

### 4.4 结论三：纯 CPU（i7-4790K / 4C8T / DDR3-1600）速度量级

解码速度取决于**内存带宽**（`token/s ≈ 有效带宽 ÷ 模型体积 × 效率`）。

| 模型 | 体积 | 理论 decode 上限 | 现实 decode（效率 50-65%） |
|---|---|---|---|
| Q6_K | 3.46 GB | 20 / 3.46 ≈ 5.8 tok/s | **3-4 tok/s** |
| Q4_K_M | 2.5 GB | 20 / 2.5 ≈ 8 tok/s | **4-6 tok/s** |
| Q3_K_M | 1.9 GB | 20 / 1.9 ≈ 10.5 tok/s | **5-7 tok/s** |

- 有效带宽取 20 GB/s（DDR3-1600 双通道理论 25.6 GB/s，实测通常 17-20 GB/s）。**推断依据**：i7-4790K 的内存控制器与 DDR3 平台公开评测区间。
- **prefill（看图）比 decode 慢得多**：4 核 AVX2、有效算力约 50-80 GFLOPS，图像 token 只能打 20-40 tok/s。
- **单次「看一张图 + 输出 JSON」的耗时估算**（推断）：
  - 1024px 图 ≈ 1000-1500 image token（patch 14-16px + 2×2 merge，具体取决于 mmproj 配置）
  - prefill 1200 token ÷ 30 tok/s ≈ **40 秒**
  - decode 250 token ÷ 3.5 tok/s ≈ **70 秒**
  - 合计 **≈ 2 分钟/张**
- **致命细节**：`ctx=4096`（`config/settings.json:15`）+ 4 张图（`vlm.py:277`）≈ 4000-6000 token，**大概率超上下文被截断或直接报错**。`learning.py:468` 正好传 4 张。这是源码里的一个真实隐患（推断的依据是 token 数超 ctx 上限，无法在本机实测）。

### 4.5 结论四：1 小时直播录屏的现实耗时

以「1080p30、1 小时、纯 CPU」为例（全部推断）：

| 阶段 | 参数 | 估算耗时 | 依据 |
|---|---|---|---|
| 解码一遍（仅算特征） | 10.8 万帧，PyAV 软解 120-200 fps | **9-15 分钟** | 4 核软解 H.264 1080p 常见区间 |
| 6fps 采样 + Farneback 光流 | 21,600 次，192px | **30-60 秒** | 192×108 光流 1-2ms/帧 |
| ASR（large-v3-turbo int8，4 线程） | 1 小时音频 | **20-40 分钟** | RTF ≈ 0.3-0.6（turbo 809M 参数、4 核） |
| ASR（small int8，4 线程，仓库现用） | 1 小时音频 | **6-15 分钟** | small 约为 turbo 的 1/3 耗时 |
| 视觉：逐段（每 30 秒 1 次 = 120 次） | 2 分钟/次 | **≈ 4 小时** | §4.4 |
| 视觉：稀疏（每 5 分钟 1 次 = 12 次） | 2 分钟/次 | **≈ 25 分钟** | §4.4 |

**结论**：
- **整段 1 小时「逐段视觉」在 CPU 上不现实**（4 小时以上），在 4GB 卡上也不现实（放不下）。
- **可行组合**：CPU 解码 + `small` ASR + 稀疏视觉（单场上限 **40-60 次调用**，约 1.5-2 小时/场）。这正好对应 P0 的「夜间排队 + 单并发」。
- **必须写进方案的硬约束**：视觉调用次数要按「次数」限，不是按「时长」限（P0 §4.4 的「每条 segment 45s、单场 3600s」在 2 分钟/次的现实下会全线超时）。

---

## 5. 授权与依赖风险

**必须分两栏读**：§5.1「技术上可行」与 §5.2「授权上可用」是两个独立结论。

### 5.1 技术上可行（结论：可行，但有前置条件）

- 代码是纯 Python 3.12（`__pycache__` 为 `cpython-312`），无编译产物，无加密/混淆，可读可改。
- 依赖都是常见开源件，无私有 SDK。
- 唯一的平台锁定是 Windows：`llama-server.exe`（`vlm.py:66`）、`CREATE_NO_WINDOW`（`vlm.py:85`）、`.asr-venv/Scripts/python.exe` 路径风格。**用户的运行机就是 Windows x64，不构成障碍。**
- 前置条件：4GB 显存跑不动 Q6_K（§4.2），必须降量化或改 CPU + 稀疏调用。

### 5.2 授权上可用（结论：**当前不可用**）

| 检查项 | 结果 |
|---|---|
| `LICENSE` / `LICENSE.txt` / `COPYING` | **不存在**（47 个文件里没有） |
| 文件头版权声明 | **无**（`app/engine/*.py` 全部以 `"""docstring"""` 或 `import` 开头，无 `Copyright`） |
| `README` / `使用说明.txt` | **包内不存在**（P0 说的《使用说明.txt》不在这个 zip 里） |
| 任何 "license/copyright/商用" 字样 | grep 仅命中代码里无关的 `limit/submit` 等词，**无许可声明** |
| 用户口头表述 | 「应该是可以改造的」 —— **不确定语气，且不是权利人书面授权** |

**法律事实**：无许可声明 = 默认「保留所有权利」（中国《著作权法》第 3 条 + 伯尔尼公约自动保护）。「能读到源码」不等于「能使用、修改、部署」。因此：

- **对外提供服务**（部署到生产、给投手用）→ 属于「使用 + 向公众提供」，需要授权。
- **内部研究、思路借鉴**（读完自己重写）→ 风险显著更低，但仍应留痕（本文即留痕）。

### 5.3 第三方依赖许可（逐项）

| 依赖 | 用途 | 许可 | 能否商用 | 依据 |
|---|---|---|---|---|
| PyAV (`av`) | 全部视频/音频解码 | BSD-3-Clause | ✅ | 公开许可 |
| FFmpeg（PyAV 链接的库） | 解码后端 | LGPL-2.1+（默认构建）／GPL（含 x264 等） | ⚠️ 取决于构建 | **需确认 wheel 的构建选项**；LGPL 构建可商用，GPL 构建会传染 |
| OpenCV (`cv2`) | 光流、直方图、缩放 | Apache-2.0 | ✅ | 公开许可 |
| NumPy | 数值 | BSD-3-Clause | ✅ | 公开许可 |
| Pillow | 图像 | HPND（MIT 类） | ✅ | 公开许可 |
| faster-whisper | ASR 运行时 | MIT | ✅ | 公开许可 |
| CTranslate2 | ASR 推理 | MIT | ✅ | 公开许可 |
| Whisper large-v3-turbo 权重 | ASR 模型 | MIT（OpenAI 发布） | ✅ | 公开许可 |
| RapidOCR / onnxruntime | OCR | Apache-2.0 / MIT | ✅ | 公开许可 |
| jieba（`planner.py:6`） | 分词 | MIT | ✅ | 公开许可 |
| llama.cpp | 本地推理运行时 | MIT | ✅ | 公开许可 |
| Qwen 系列模型权重 | 视觉模型 | **需核对模型卡**（Qwen 系通常 Apache-2.0） | ⚠️ 待核 | **推断**：命名「Qwen3.5-4B」非公开型号，须以运行机上 `models/Qwen3.5-4B/` 目录里的 LICENSE/README 为准 |
| 阿里巴巴普惠体 2.0 | 字幕字体（`app/web/fonts/`） | 官方声明免费商用（需遵守其条款） | ⚠️ 需核对官方条款 | 我们不做成片导出，**用不到** |
| **`presets.py` 转场清单** | 转场预设 | **源码自述参考 Concat（AGPL-3.0）** | ❌ 高风险 | `app/engine/presets.py:58` 原文：「参考开源项目 Concat（AGPL-3.0）的转场清单，按 ClipDirector 画布引擎重新实现的中文预设。」 |

**AGPL 这一条要单独强调**：作者自己承认转场清单参考了 AGPL-3.0 项目。AGPL 的第 13 条（网络服务条款）要求「通过网络提供服务」时也必须提供源码。虽然「转场名称列表」本身是否构成受版权保护的表达存在争议，但**把 `presets.py` 搬进 console 是最不该做的一步** —— 而我们本来也不需要它（§2.8 已列为「不适合」）。

### 5.4 三档处置清单

**A. 可直接商用/直接引入（许可干净，且我们确实需要）**
- `rapidocr_onnxruntime`（Apache-2.0）、`onnxruntime`（MIT）、`numpy`（BSD-3）、`Pillow`（HPND）
- `faster-whisper` + `CTranslate2` + Whisper 权重（MIT）
- `llama.cpp`（MIT）
- `opencv-python-headless`（Apache-2.0）
- PyAV（BSD-3）—— 但需确认其 wheel 内 FFmpeg 的构建许可（LGPL vs GPL）

**B. 只能参考思路，代码自己写（授权未定期间）**
- `replica.py` 的 `_sample_frames / _flow_metrics / _classify_cut / _classify_motion`（算法与阈值含义可参考，代码不搬）
- `ocr.py` 的调用方式（本身就是对公开库的薄封装，自己写 30 行等价）
- `vlm.py` 的「拉起 llama-server + 打 `/v1/chat/completions`」模式（这是 llama.cpp 官方用法，属通用工程实践）
- `learning.py` 的队列/进度/字段形状（业务共性，P0 已独立设计）
- `review.py` 的三张正则词表（`PRIVACY_RE / HYPE_RE / LEAD_RE`，`review.py:30-32`）—— 词表内容属通用表达，可自行编写

**C. 一律不碰（授权到手也不建议）**
- `presets.py`（AGPL 归属 + 成片域）
- `renderer.js` / `effects.js` / `exporter.py` / `render.html`（成片渲染）
- `planner.py` / `bgm.py` / `cloud_ai.py` 的写作任务（成片域 + 与本仓重复）
- `config/replica_templates.json` / `channel_style.json` / `learning_library.json`（**它的数据资产**，不是算法）
- `app/web/*` 整个前端（技术栈不同）

### 5.5 建议的授权动作（给决策人）

1. 向作者要一份**书面许可**，明确四点：① 允许修改；② 允许内部商用（公司内部系统）；③ 允许不再分发源码；④ 允许在不署名的情况下使用算法实现。
2. 若拿不到，**按方案 C 执行**（自写实现），并在本文件 §5.4-B 保留「参考来源」记录。
3. 无论哪种，**模型权重单独授权**：`models/Qwen3.5-4B/` 的 LICENSE 要单独核对（与代码授权是两件事）。

---

## 6. P0 设计需要修订的点（清单）

按「必须改 / 建议改 / 可保留」分级。每条给 P0 原文位置 + 依据。

### 6.1 必须改（不改会做错）

| # | P0 原文 | 问题 | 应改为 | 依据 |
|---|---|---|---|---|
| 1 | §0.2（L23-29）：附件只是产品说明、不含源码、不含调用 ClipDirector 的设计 | **前提被推翻**，本次拿到完整源码 | 改为：「源码已评估，见 `docs/clipdirector-source-assessment.md`；数据模型与接口仍按 clean-room 独立设计，但算法部分允许在授权确认后移植（§5.4）」 | 本次评估 |
| 2 | 附录 B（L581-592）：sidecar 契约含 `/health`、`/model/load`、`/model/unload`、`/asr`、`/vision/tag` | 这 5 个接口**源码里一个都没有**。ClipDirector 只有 `/api/vlm/start|stop|status`（`server.py:1301-1313`）+ llama-server 原生 `/health` 与 `/v1/chat/completions` | 二选一：①sidecar 由**我们自己写薄壳**（<150 行 FastAPI，内部 import engine），接口照附录 B；②sidecar 就是**裸 llama-server**，console 自己拼 prompt 调 `/v1/chat/completions`（则 `/vision/tag` 的语义全部上移到 console） | `app/engine/vlm.py:150-245`、`app/server.py:1115`、`1301-1313` |
| 3 | §4.4（L371）：vision 每条 segment 45s、单场总上限 3600s | 单次视觉调用现实耗时 **1.5-2.5 分钟**（§4.4），45s 必然超时 | 单次 180-300s；**单场上限改为「调用次数」**（建议 40-60 次/场），不是时长 | §4.4 推断 |
| 4 | §3.2（L220）：`engine_device` 取 sidecar `/health` 的 `device` 与 `vram_free_mb` | ClipDirector `status()` 只有 `gpu` 布尔与 `kind`，**没有显存字段** | sidecar 需自己实现：复用 `vlm.py:79-93` 已有的 `nvidia-smi --query-gpu=name,memory.total` 查询，补 `vram_total_mb/vram_free_mb` | `app/engine/vlm.py:118-137`、`79-93` |
| 5 | §2.1（L89-95）+ §4.4（L374）：抽帧 2s 一帧、单场 1200 帧、720p | 源码是 **6fps × 最多 1800 帧 = 300 秒**，且运动采样只到 192px 宽、不落盘 | 拆成两档：**运动采样**（192px、2-6fps、全片、不落盘）+ **视觉证据帧**（544-720 长边、按段取、单场 120-200 张） | `app/engine/replica.py:384`、`448-490` |
| 6 | §2.2 A 表（L143-144）：「镜头切换点 → ffmpeg scdet / 场景检测阈值（现有拉片已用同类方法）」 | ① ClipDirector **不用 ffmpeg**；② 仓库也没有用 `scdet`（`llm_video_insight_service` 只按固定 fps 抽帧）；③ 直播没有剪辑切点 | 改为：「**画面段边界**（OBS 切场景/切机位/切商品卡）由直方图差分 + 光流一致性判定，阈值需按直播重标定；不与短视频剪辑切点混用」 | 全包 grep `ffmpeg|scdet` = 0；`llm_video_insight_service.py:277-294` |
| 7 | §2.2 A 表（L148）：「口播文本与逐句时间戳 → 本地 faster-whisper（`material_asr_*` 同款）」 | 仓库版是 **子进程 + 独立 venv + small 模型**（`llm_video_insight_service.py:383-411`、`core/config.py:133`）；ClipDirector 是**进程内 + large-v3-turbo**，且带分镜式断句（`asr.py:55-91`） | 明确写「**沿用仓库外部 venv + 子进程**，模型用 `small`，**不做** 2.6-5.6 秒分镜式合并，保留原始句 + 段落聚合」 | 同上 |
| 8 | §5.2（L427）：批量拆解弹窗「预计抽帧数」 | 现有参数算不出有意义的数（真实瓶颈是**视觉调用次数**不是帧数） | 改为展示「预计视觉调用次数」+「预计耗时档位」 | §4.5 |

### 6.2 建议改（影响口径与体验）

| # | P0 原文 | 建议 | 依据 |
|---|---|---|---|
| 9 | §2.1（L105-107）：`segmentType` 用 `host/product/interaction/other` | 直播画面段需要第四类 `scene`（开场空镜/切贴片/切商品卡）。**需评审**是否新增枚举（影响既有 DTO） | `live_recording.py:34` `SEGMENT_TYPES` |
| 10 | §4.6（L385-393）：模型加载/卸载契约 | 源码是「懒加载 + 用完不卸载」（`vlm.py:150-202`，`atexit` 才 stop）。llama-server 常驻吃 3-4GB 内存，与抽帧/ASR 抢资源 | 改为「按任务加载，空闲 10 分钟卸载；或常驻但并发固定 1」 | `app/engine/vlm.py:193`、`385` |
| 11 | §4.2（L346）：CPU 模式可配并发 2 | 解码 + 光流 + ASR 三件事都吃 CPU，i7-4790K 只有 4 核 | 改为「CPU 模式固定并发 1；ASR 线程对齐 `material_asr_threads=4`」 | `core/config.py:135`、`asr.py:25` |
| 12 | §6.3（L524）：「4B Q6_K + BF16 mmproj 同时驻留…具体占用需实测」 | 现在可以给出结论：**4.14GB > 4GB 卡可用量，跑不了全量 GPU**（§4.2） | 把「待确认」升级为「已知不可行」，并把量化档位/Q4 方案写进配置说明 | §4.2 |
| 13 | §2.2 B 表（L156）：8 个封闭场景标签 | 源码里**没有场景标签体系**（只有 11 类目 + 10 风格 + 16 运镜 + 30 转场）。8 标签是我们自建 | 保留 8 标签，但标注「自建口径，无上游可对齐；版本号独立升级」 | `vlm.py:36-37`、`presets.py:37-55`、`59-79` |
| 14 | 附录 A（L554-555）：`VIDEO_LEARNING_TEXT_MODEL / VISION_MODEL` 由 console 记录 | 实际模型名是从文件名 glob 出来的（`*Q6_K*.gguf`），**换量化档必须改文件名或改代码** | 增加「sidecar 从 `/health` 返回**实际加载的模型文件名**，console 只透传不猜」 | `vlm.py:25-26`、`43-59` |
| 15 | §3.7（L305-320）：产物目录约定 | 与源码的 `learning_library/` + `temp/learning_work/` 分离思路一致，可对齐 | 保留，补一条「临时目录必须在 `finally` 清理」（源码 `learning.py:531-544` 做对了，可参照） | `learning.py:19-23`、`531-544` |

### 6.3 可保留（读源码后确认成立）

| # | P0 结论 | 为何成立 |
|---|---|---|
| 16 | 「3 张新表 + 1 个可空列」的数据模型 | 源码的学习库字段能 80% 映射进 `live_recording_segment`（§3.5）；不需要新建时间轴表 |
| 17 | `replace_segments` 的版本幂等语义 | 与 `replica_templates.json` 的「同 id 覆盖」思路一致；仓库实现更严格（`live_recording_service.py:1341-1355`） |
| 18 | 「失败不写假数据」六条约束 | 源码的反例正好印证必要性：`learning.py:524-530` 失败时清目录，但 `status=error` 仍留在 JSON 里；`_guess_meta` 会在没有 VLM 时**用规则编造** `hook/summary/structure`（`learning.py:302-308`）—— 这正是我们要避免的「假数据」 |
| 19 | 不绑定场次也能拆（`unlinked`） | 源码完全不看场次，`source_ref` 只是文件名；说明「先拆后绑」是可行的 |
| 20 | 不做实时拆解、不做声纹/人脸 | 源码也没有；`review.py` 的隐私检测只做 OCR 词表，不做人脸 |
| 21 | 页面不加一级导航 | 源码是 7 个一级导航（`app.js:84-92`），对一个工具合适；对投手后台不合适，P0 的判断正确 |

### 6.4 新增的工程注意事项（P0 没写但必须加）

1. **禁止 per-frame `av.open`**：源码 `extract_frame`（`replica.py:830-851`）每次抽帧都从头解码，`learning.py:431-452` 抽 6 张 = 解 6 遍。1 小时录屏必须**单次解码 pass 抽多帧**。
2. **`ctx` 与图数的硬约束**：`ctx=4096` + 4 张 1024px 图 ≈ 4000-6000 token（§4.4 推断），会截断。必须把「单次图数」与「ctx」做成联动的配置校验。
3. **模型文件名的量化档位耦合**：`MODEL_PATTERNS` 写死 `Q6_K`（`vlm.py:25`），换 Q4 必须改代码。移植时要改成「glob `*.gguf` + 排除 mmproj」。
4. **并发安全**：源码的学习库是「单 JSON 文件 + 一把锁 + 单线程 worker」（`learning.py:60`、`548-583`）。console 是多 worker + 多用户，必须走数据库事务（P0 已正确）。
5. **不要把它当「已验证可用」的组件**：`config/learning_library.json` 里只有 1 条真实记录，且是 6 秒视频（`:19`），`shot_count=1` —— 长视频链路**从未被验证过**。

---

## 7. 一句话结论

**技术上完全可改造，但值钱的只有约 250 行「解码→192px 采样→光流→切点」的算法和 57 行 OCR 封装；它其余 5000+ 行是「截图口播成片」的生产线，与「场次内容学习层」是两件事。** 建议按方案 B（模块移植）设计架构、在授权确认前用方案 C（自写实现）落地代码；同时必须接受一个硬现实：**Q6_K + BF16 mmproj 合计 4.14GB，在 GTX 970 的 4GB（实际 3.5GB）上跑不了全量 GPU，纯 CPU 单次看图约 2 分钟，所以 1 小时录屏的视觉分析只能稀疏调用（单场 40-60 次），不可能逐段跑。**
