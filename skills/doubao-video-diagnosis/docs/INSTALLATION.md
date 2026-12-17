# 短视频诊断 S5安装指南

复制给支持技能的 AI 助手：

> 请从 https://github.com/zhengzhentao86/doubao-video-diagnosis 安装 doubao-video-diagnosis，先检查已有版本，保留本地改动。确认 SKILL.md 和 assets/report-template.html 可读，再检查分析依赖，告诉我还缺什么。

也可以在有 Node.js 的终端执行：

```bash
npx skills add zhengzhentao86/doubao-video-diagnosis
```

按提示选择宿主。手动安装请解压[发行包](https://github.com/zhengzhentao86/doubao-video-diagnosis/releases/latest/download/doubao-video-diagnosis.zip)，将包含 SKILL.md 的 doubao-video-diagnosis 文件夹放入宿主技能目录，刷新后新建会话。

一条有权分析的本地视频或可访问的抖音链接。完整报告需要能同时读画面与声音的视频理解工具，抽帧需 FFmpeg。 安装只提供操作方法和随包资源，不附带平台账号、视频模型或付费额度。

附上材料后试问“拆解这条带货视频，点出前三秒最值得改的一处，给我一版能直接补拍的镜头。”。若只能看到文件名，先处理媒体读取权限。不要把登录凭据粘贴到聊天里。
