# 抖音罗盘爆款榜采集安装指南

请将下面这句话交给支持 Agent Skills 的助手。

> 从 https://github.com/zhengzhentao86/douyin-compass-rank-collector 的 main 分支安装 douyin-compass-rank-collector。入口为 SKILL.md，保留整个技能文件夹的相对结构。如有旧版，先核对用户改动。完成后检查入口和配套资源，并说明当前宿主的调用方法。

## 从终端安装

```bash
npx skills add zhengzhentao86/douyin-compass-rank-collector --skill douyin-compass-rank-collector
```

按提示选择宿主和安装范围。也可以[下载完整 ZIP](https://github.com/zhengzhentao86/douyin-compass-rank-collector/releases/latest/download/douyin-compass-rank-collector.zip)，解压后把直接包含 SKILL.md 的 douyin-compass-rank-collector 目录放进当前工具的技能目录，刷新后新开会话。

## 使用检查

已授权的抖店罗盘账号、类目、时间、榜单与数量。飞书交付需要 lark-cli 及写入权限。 安装技能不提供账号、平台权限、模型或付费额度。禁止在聊天中粘贴登录凭据。

整理近七天杯壶类目行业视频榜前十，标明日期和排名指标。

本仓库公开可见，未提供独立的开源许可证。商用、改编或再分发前请向作者确认授权。
