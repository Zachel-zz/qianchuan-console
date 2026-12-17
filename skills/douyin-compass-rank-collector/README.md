# 抖音罗盘爆款榜采集｜整理行业爆款榜单

从有权限的抖店罗盘整理竞品视频榜单，保留指标口径，交付素材清单与共性分析。

[郑镇涛 AI 电商技能库](https://zhengzhentao86.github.io/ai-ecommerce-skills/) · [在线示例](https://zhengzhentao86.github.io/ai-ecommerce-skills/douyin-compass-rank-collector.html) · [English](README_EN.md) · [下载技能包](https://github.com/zhengzhentao86/douyin-compass-rank-collector/releases/latest/download/douyin-compass-rank-collector.zip)

## 这样开始

已授权的抖店罗盘账号、类目、时间、榜单与数量。飞书交付需要 lark-cli 及写入权限。

> 整理近七天杯壶类目行业视频榜前十，标明日期和排名指标。

**教学示例**　先记录类目、时间窗口和排序字段。把观看排行和支付排行分开，支付区间原样保留，不推算精确成交额。

```bash
npx skills add zhengzhentao86/douyin-compass-rank-collector --skill douyin-compass-rank-collector
```

[安装说明](docs/INSTALLATION.md) · [案例](docs/EXAMPLES.md) · [常见问题](docs/FAQ.md) · [场景选择](docs/USE-CASES.md)

相关技能　[品牌视频经营分析](https://github.com/zhengzhentao86/brand-video-analysis) · [直播切片剪辑](https://github.com/zhengzhentao86/live-stream-clip-editor)

**许可**　本仓库公开可见，未提供独立的开源许可证。商用、改编或再分发前请向作者确认授权。

---

> 由抖音电商认证讲师郑镇涛免费开源-联系小助理7838053（微信）学习 AI 电商
>
> AI 电商知识库：[AI+电商实战经验分享（11月最新版）](https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc)

## 这个工具是干嘛的？

自动从**抖店后台 → 抖音电商罗盘 → 行业竞对视频榜单**采集爆款视频，不用你一条条手动翻、手动录数据。

跑完一次给你两份交付物：

1. **飞书云文档**：每条爆款视频附原视频文件 + 账号、抖音号、发布时间、观看/支付/点赞/评论/转发数据。
2. **HTML 共性分析报告**：浏览器直接打开，告诉你这批爆款为什么爆——热门题材、高频标签、发布时段、标题套路、多账号上榜情况、TOP20 爆款卡片。

支持视频销量榜、引流直播榜、热门视频榜等榜单，时间范围可选近 1 天 / 7 天 / 30 天。

## 安装（三步，5 分钟）

1. 下载本仓库并解压，得到 `douyin-compass-rank-collector` 文件夹（里面有 `SKILL.md` 的那个）。
2. 把整个文件夹放进豆包的技能目录 `.user_skills/`（Windows 在用户目录下搜索 `.user_skills`）。
3. 重开豆包，说一句「帮我采集罗盘爆款榜单」验证能触发，即可。

## 怎么用？

1. 确保电脑上已登录你的抖店后台（首次使用豆包会引导登录，截图见仓库内 `shop-login.png`、`compass-permission.png`）。
2. 对豆包说：「采集抖店爆款视频」，并告诉它榜单类型、时间范围、行业类目、要下载多少条。
3. 它会自动打开罗盘、逐条采集并下载原视频，最后给出飞书文档和 HTML 报告。

## 目录说明

- `SKILL.md`：技能主文件（采集流程与登录引导）
- `scripts/`：计数、飞书文档生成、HTML 报告生成脚本
- `shop-login.png` / `compass-permission.png`：登录与权限设置截图
