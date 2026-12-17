# 直播切片剪辑安装指南

请将下面这句话交给支持 Agent Skills 的助手。

> 从 https://github.com/zhengzhentao86/live-stream-clip-editor 的 main 分支安装 live-stream-clip-editor。入口为 SKILL.md，保留整个技能文件夹的相对结构。如有旧版，先核对用户改动。完成后检查入口和配套资源，并说明当前宿主的调用方法。

## 从终端安装

```bash
npx skills add zhengzhentao86/live-stream-clip-editor --skill live-stream-clip-editor
```

按提示选择宿主和安装范围。也可以[下载完整 ZIP](https://github.com/zhengzhentao86/live-stream-clip-editor/releases/latest/download/live-stream-clip-editor.zip)，解压后把直接包含 SKILL.md 的 live-stream-clip-editor 目录放进当前工具的技能目录，刷新后新开会话。

## 使用检查

有权剪辑的直播录屏或时间码。执行剪辑需要 FFmpeg，自动转写另需可用模型。 安装技能不提供账号、平台权限、模型或付费额度。禁止在聊天中粘贴登录凭据。

从两小时直播里挑出三段能独立听懂的卖点讲解，先给我剪辑清单。

MIT，详见仓库许可文件。
