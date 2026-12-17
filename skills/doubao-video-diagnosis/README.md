# 短视频诊断 S5｜抖音爆款视频拆解、AI 拉片与带货视频分析

Short video diagnosis and shot-by-shot analysis for Douyin creators · [English](README_EN.md) · [郑镇涛 AI 电商技能库](https://zhengzhentao86.github.io/ai-ecommerce-skills/)

> 拆解这条带货视频，点出前三秒最值得改的一处，给我一版能直接补拍的镜头。

**输出示例（教学演示）**　00:00–00:03，画面只有人脸，口播说“今天分享一个好东西”。00:04 才看到单手开盖。建议把 00:04 的动作前移到第一帧，保留拎包的另一只手，让观众看见为什么需要单手开盖。下一版只换开头，同口径比较 3 秒留存。

**准备材料**　一条有权分析的本地视频或可访问的抖音链接。完整报告需要能同时读画面与声音的视频理解工具，抽帧需 FFmpeg。

[下载完整安装包](https://github.com/zhengzhentao86/doubao-video-diagnosis/releases/latest/download/doubao-video-diagnosis.zip) · [安装指南](docs/INSTALLATION.md) · [使用案例](docs/EXAMPLES.md) · [常见问题](docs/FAQ.md) · [场景选择](docs/USE-CASES.md)

```bash
npx skills add zhengzhentao86/doubao-video-diagnosis
```

[问问镇涛](https://github.com/zhengzhentao86/wenwen-zhentao) · [多视频对比复盘 S6](https://github.com/zhengzhentao86/doubao-video-comparison)

## 仓库里有什么 / What's inside

| 文件 / File | 作用 / Purpose |
|---|---|
| `SKILL.md` | 技能主文件：触发条件、六步拉片流程、报告规则 |
| `references/diagnosis-framework.md` | 单视频拆解学习框架（四问归因的具体判据） |
| `references/video-understand-prompt.md` | 视频理解大模型的分析指令模板 |
| `references/report-style-guide.md` | 报告填充规则与交付自检 |
| `assets/report-template.html` | 跨平台统一的 HTML 报告模板（只填数据不改样式） |
| `scripts/usage_counter.py` | 使用计数与开源播报（只记次数，不上传任何内容） |

---

> 由抖音电商认证讲师郑镇涛免费开源-联系小助理7838053（微信）学习 AI 电商
>
> AI 电商知识库：[AI+电商实战经验分享（11月最新版）](https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc)

> 给你一个工具：丢一条抖音视频链接给它，它自动帮你拆出这条视频为什么火、你下一条怎么照着做。

---

## 这个工具能帮你做什么？

你有没有过这种情况：

- 刷到一条卖货视频，拍得真好，想知道它到底好在哪？
- 想模仿一条爆款，但不知道从哪学起？
- 自己拍的视频数据不好，但不知道问题出在哪？

这个工具就是帮你干这个的。

**你只需要做一件事：把抖音视频链接发给它。**

然后它会自动帮你：
1. 下载这条视频
2. 拆解每一秒的镜头和文案
3. 分析它为什么能让人停下来、看下去、相信、下单
4. 给你一份「拆解学习报告」，告诉你这条视频最值得学的是什么

---

## 怎么用？（三步搞定）

### 第一步：把 Skill 安装到豆包里

把 `doubao-video-diagnosis` 这个文件夹，放到你的豆包 skills 目录里就行。

> 具体路径：你电脑上豆包的 skills 文件夹，把整个文件夹复制进去就好。
> 不会找的话，问一下课程助教～

---

### 第二步：打开豆包，直接说人话就行

安装好之后，你在豆包对话框里，直接发这句话：

```
帮我拆解这条视频：
https://www.douyin.com/video/xxxxxxxxx
```

就这么简单。你不用懂任何技术，不用写代码，就像平时跟朋友说话一样。

---

### 第三步：等它出报告，然后打开看

大概等 3-5 分钟（视频越长等越久），它会给你一个 HTML 文件。

你用浏览器打开这个文件，就能看到完整的拆解报告了。

---

## 报告里有什么？

你打开报告之后，会看到这几个部分：

### 🎬 原片回放
视频直接嵌在报告里，边看边对照分析。

### 一、为什么停下来？
它会告诉你：这条视频前 3 秒用了什么钩子，为什么能让你不划走。
然后告诉你：**下一条视频你可以怎么学这个钩子。**

### 二、为什么看下去？
它会拆解：这条视频的节奏是怎么设计的，卖点是怎么排布的。
然后告诉你：**这个节奏你下一条怎么套用。**

### 三、为什么相信？
它会分析：这条视频用了什么方法让观众相信它说的是真的。
然后告诉你：**这种"让人相信"的结构你怎么复制。**

### 四、为什么行动？
它会拆解：结尾是怎么引导观众下单/进直播间的。
然后告诉你：**你的结尾可以怎么设计。**

### 📝 可复制脚本骨架
最后它会把整条视频的结构，提炼成一个你可以直接套的脚本模板。
你把产品换成你自己的，照着这个框架写就行。

---

## 常见问题

### Q：我可以用本地视频文件吗？
A：可以。你直接把视频文件拖进对话框发给它就行。

### Q：它能拆多少秒的视频？
A：一般 1 分钟以内的短视频效果最好。长一点的也能拆，就是等的时间久一点。

### Q：它拆的是好视频还是差视频？
A：都能拆。好视频帮你学结构，差视频帮你找问题。

### Q：拆完之后我能直接照着拍吗？
A：可以。报告里有「可复制脚本骨架」，你把产品换成你自己的，照着结构拍就行。

---

## 注意事项

- 拆视频需要联网，因为要调用视频理解的 AI 能力
- 第一次用可能要等久一点，后面就快了
- 如果是抖音短链接（v.douyin.com 开头的），有时候会抓不到视频，这时候你把视频下载下来，直接发文件给它就行

---

有问题随时问助教～

---

## 报告模板（跨平台统一版式）

- 所有 HTML 报告都由 `assets/report-template.html` 固定生成：**只填数据，不改样式**（配色、字体、圆角、间距、class 全部锁定），不引用任何外部资源，断网即可打开。
- 无论使用豆包、Codex、Claude 还是 WorkBuddy，同一份 Skill 产出的报告版式完全一致；填充规则与交付自检见 `references/report-style-guide.md`。


---

## 同系列 Skill / Related skills

| 代号 | 作用 | 仓库 |
|---|---|---|
| S5 单视频诊断 | 拆一条，学结构（本仓库） | https://github.com/zhengzhentao86/doubao-video-diagnosis |
| S6 多视频对比复盘 | 拆一堆好差视频，沉淀爆款模板 | https://github.com/zhengzhentao86/doubao-video-comparison |
| 爆款复刻 | 把爆款反推成视频生成提示词 | https://github.com/zhengzhentao86/doubao-reverse-video-prompt |
| S1–S4 内容策略 | 卖点转买点 → 挖人群 → 挖场景 → 策略组合 | https://github.com/zhengzhentao86/douyin-content-strategy-skill |

---

## FAQ

**Q：能拆别人的视频吗？**
A：能。公开视频给链接就行；私密/下载受限的视频，直接发本地文件。

**Q：只能拆抖音吗？**
A：抖音、TikTok、视频号、小红书等短视频，只要能拿到文件或可访问链接都能拆。

**Q：会告诉我具体怎么改吗？**
A：会。每条归因后面都跟可执行改法，最后还有一份可复制的脚本骨架。

**Q：需要 API Key 吗？**
A：完整诊断需要音画理解能力与 FFmpeg，服务授权和费用随宿主而定。

**Q (EN)：What does this skill do?**
A: It tears down a single short video frame by frame and produces an HTML report explaining hook, pacing, trust building, and call-to-action, with a reusable script skeleton.

**Q (EN)：Does it work outside Chinese platforms?**
A: Use a supported, accessible file. Link access depends on the host.

---

## 许可 / License

MIT License — 可自由使用、修改、商用，**保留版权与署名声明**即可（见 [LICENSE](LICENSE)）。

## 作者 / Author

郑镇涛 · 抖音电商认证讲师
小助理微信：7838053
AI 电商知识库：[AI+电商实战经验分享](https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc)

如果这个工具帮你省了时间，欢迎 Star ⭐、Fork、提 Issue 说你想加什么功能。
