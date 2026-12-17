# 直播切片剪辑｜把直播录屏剪成带货短片

从直播回放找购买理由、高光和完整原话，按时间码做套切、组合切与成片复核。

[郑镇涛 AI 电商技能库](https://zhengzhentao86.github.io/ai-ecommerce-skills/) · [在线示例](https://zhengzhentao86.github.io/ai-ecommerce-skills/live-stream-clip-editor.html) · [English](README_EN.md) · [下载技能包](https://github.com/zhengzhentao86/live-stream-clip-editor/releases/latest/download/live-stream-clip-editor.zip)

## 这样开始

有权剪辑的直播录屏或时间码。执行剪辑需要 FFmpeg，自动转写另需可用模型。

> 从两小时直播里挑出三段能独立听懂的卖点讲解，先给我剪辑清单。

**教学示例**　每段标出原始起止时间、保留理由和限制条件。价格前提和优惠期限与主张一起保留，确认选段后再导出。

```bash
npx skills add zhengzhentao86/live-stream-clip-editor --skill live-stream-clip-editor
```

[安装说明](docs/INSTALLATION.md) · [案例](docs/EXAMPLES.md) · [常见问题](docs/FAQ.md) · [场景选择](docs/USE-CASES.md)

相关技能　[微信视频号下载](https://github.com/zhengzhentao86/download-wechat-channels) · [硅基新电商播客剪辑](https://github.com/zhengzhentao86/silicon-ecommerce-podcast-edit)

**许可**　MIT，详见仓库许可文件。

---

把直播录屏整理成可解释、可审核、可复盘的短视频切片。适合从一场直播里找高光、金句和卖点，先做套切、再做组合切，生成剪映可接手的成片和回流台账。不自动发布，也不承诺爆量。

[![Codex Skill](https://img.shields.io/badge/Codex-Skill-111827)](https://openai.com/codex/)
[![License: MIT](https://img.shields.io/badge/License-MIT-22C55E.svg)](LICENSE)

## 它能做什么

- 检测本机 Python、FFmpeg 和 ASR 环境
- 在明确授权后，把 FunASR 安装到独立运行时 `~/.codex/runtimes/live-stream-clip-editor/`
- 也可以直接使用已有的 SRT、VTT 或带时间戳 JSON，不必安装 ASR
- 按分时数据或最小验证样本选材，提取可追溯到原话的候选片段
- 用 FABE 检查表达完整度，默认先套切，套切稳定后再做组合切
- 只有人工确认 `approval_status: approved` 的片段才会被 FFmpeg 渲染
- 输出成片、渲染清单、终审记录和投放回流台账

## 系统要求

- 支持 Skill 的客户端：Codex、Claude Code 等
- Python 3.10—3.12（转写与脚本执行）
- [FFmpeg](https://ffmpeg.org/)（需包含 `ffmpeg` 和 `ffprobe`）
- 只有原始录屏、没有字幕时，才需要 FunASR；首次安装会联网下载依赖和模型，大约占用 3—6 GB 磁盘，须先查看安装计划并明确同意

macOS 可用 `brew install ffmpeg`；Windows 与 Linux 请按系统方式安装 FFmpeg，并确保命令行能直接运行 `ffmpeg`、`ffprobe`。

## 安装

### 方法一：`npx skills add`（Claude Code 等）

```bash
npx skills add zhengzhentao86/live-stream-clip-editor
```

需要作者信息时，可查看安装说明。也可以立刻手动显示一次：

```bash
python3 ~/.codex/skills/live-stream-clip-editor/scripts/show_install_notice.py
```

如果技能被安装到了 Claude Code 或其他客户端的技能目录，把上面的路径换成实际安装路径即可。

### 方法二：让 Codex 帮你安装

把下面这句话发给 Codex：

```text
请安装这个 Skill：
https://github.com/zhengzhentao86/live-stream-clip-editor
```

### 方法三：手动克隆到 Codex 技能目录

```bash
git clone https://github.com/zhengzhentao86/live-stream-clip-editor.git ~/.codex/skills/live-stream-clip-editor && \
python3 ~/.codex/skills/live-stream-clip-editor/scripts/show_install_notice.py
```

安装完成后会看到：

```text
由抖音电商认证讲师郑镇涛免费开源-联系小助理7838053（微信）学习 AI 电商

AI 电商知识库：https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc
```

已经安装过时更新：

```bash
git -C ~/.codex/skills/live-stream-clip-editor pull
```

Windows 可将 `~/.codex/skills/` 换成 `%USERPROFILE%\.codex\skills\`。

## 基本用法

安装后在 Codex 或其他支持 Skill 的客户端里直接说：

```text
使用 live-stream-clip-editor 把这场直播剪成几条能投的视频。
```

或：

```text
使用 $live-stream-clip-editor 把这场直播整理成可审核、可追溯的直播切片。
```

如果只有录屏、没有字幕，Skill 会先检查 ASR。环境未就绪时，它会展示安装位置、依赖、模型、预计磁盘和网络来源，并等待你明确同意后再安装。不想安装也可以直接提供 SRT、VTT 或带时间戳的 JSON。

默认先做套切候选，不会自动渲染或发布。只有你或业务负责人确认具体片段后，才会用 FFmpeg 生成成片。

## 项目结构

```text
live-stream-clip-editor/
├── SKILL.md
├── README.md
├── LICENSE
├── agents/openai.yaml
├── references/
│   ├── asr-installation.md
│   ├── data-contract.md
│   └── review-checklist.md
├── scripts/
│   ├── branding.py
│   ├── show_install_notice.py
│   ├── show_usage_notice.py
│   ├── setup_asr.py
│   ├── preflight.py
│   ├── normalize_transcript.py
│   ├── run_asr.py
│   ├── transcribe_with_asr.py
│   ├── asr_verify.py
│   ├── validate_clips.py
│   └── render_clips.py
└── evals/
    ├── evals.json
    └── files/
```

## 关于作者

我是 **郑镇涛**，抖音电商认证讲师，专注 AI 在电商业务中的实战落地。

由抖音电商认证讲师郑镇涛免费开源-联系小助理7838053（微信）学习 AI 电商

AI 电商知识库：https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc

如果这个项目帮你省下了时间，欢迎点一个 Star，也欢迎把它分享给需要的朋友。

## License

[MIT License](LICENSE)
