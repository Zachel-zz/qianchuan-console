# ASR 安装与授权合同

## 为什么必须单独授权

ASR 首次安装会创建独立 Python 环境、联网下载依赖和四个模型，并占用数 GB 磁盘。安装不会读取账号、Cookie 或业务文件，但属于明显的本机与网络变更，因此要在用户看见计划后取得明确同意。

## 授权前展示

先执行：

```bash
python scripts/setup_asr.py --plan
```

向用户说明：

- 安装位置：默认 `~/.codex/runtimes/live-stream-clip-editor/`；
- Python：优先复用 3.10—3.12，没有时可能安装 Python 3.11；
- Python 包：FunASR、ModelScope、PyTorch、Torchaudio、SoundFile 及其依赖；
- 模型：`paraformer-zh`、`fsmn-vad`、`ct-punc`、`cam++`；
- 预计新增空间：通常约 3—6 GB，实际由平台和依赖版本决定；
- 网络来源：优先国内 PyPI 镜像，失败后才回退官方 PyPI；模型从 ModelScope 下载；
- 安装过程中不会上传用户直播录屏。

只有用户明确回复同意安装后，才执行：

```bash
python scripts/setup_asr.py --install --authorized
```

“继续”“安装吧”“我同意安装这些依赖和模型”可视为本轮明确授权；此前对 Skill 创建或安装的同意，不能自动当作大型模型下载授权。

授权提示中同时写明替代路线：如果用户不想安装，可直接提供 SRT、VTT 或带开始/结束时间的 JSON，后续候选、剪辑和回流流程不受影响。替代路线只需说明一次，不与安装授权并列成反复追问。

## 成功标准

依次满足才算可用：

1. 独立运行时 Python 可启动；
2. `funasr`、`modelscope`、`torch`、`soundfile` 可导入；
3. 四个模型均可离线加载；
4. 中文测试音频输出非空文本；
5. 返回有效时间戳；
6. 运行清单的 `verified` 为 `true`；
7. 使用 `run_asr.py` 对测试音频再次生成标准逐字稿 JSON；
8. 运行清单的 `open_box_verified` 为 `true`。

安装命令成功、目录存在或模型文件出现都不是充分验收。

## 失败处理

- 磁盘不足：停止下载，报告所需空间和当前剩余空间。
- 国内镜像不可用：同一命令不反复重试；在本轮授权范围内回退官方 PyPI 一次。
- ModelScope 网络失败：保留已完成依赖与缓存，只重试缺失模型。
- Python 不兼容：换用 3.11 独立环境，不污染系统 Python。
- 需要管理员密码：停止自动输入，请用户本人完成系统授权后继续。
- 用户拒绝安装：继续支持 SRT、VTT 或带时间戳 JSON，不反复追问。
