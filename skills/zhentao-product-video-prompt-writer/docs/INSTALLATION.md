# 商品视频提示词导演安装指南

请将下面这句话交给支持 Agent Skills 的助手。

> 从 https://github.com/zhengzhentao86/zhentao-product-video-prompt-writer 的 main 分支安装 zhentao-product-video-prompt-writer。入口为 SKILL.md，保留整个技能文件夹的相对结构。如有旧版，先核对用户改动。完成后检查入口和配套资源，并说明当前宿主的调用方法。

## 从终端安装

```bash
npx skills add zhengzhentao86/zhentao-product-video-prompt-writer --skill zhentao-product-video-prompt-writer
```

按提示选择宿主和安装范围。也可以[下载完整 ZIP](https://github.com/zhengzhentao86/zhentao-product-video-prompt-writer/releases/latest/download/zhentao-product-video-prompt-writer.zip)，解压后把直接包含 SKILL.md 的 zhentao-product-video-prompt-writer 目录放进当前工具的技能目录，刷新后新开会话。

## 使用检查

商品名称和可验证卖点。可附产品参考图、平台、时长与不能改变的细节。 安装技能不提供账号、平台权限、模型或付费额度。禁止在聊天中粘贴登录凭据。

给单手开盖的随行杯写一条 8 秒商品视频提示词，保留商标。

MIT，详见仓库许可文件。
