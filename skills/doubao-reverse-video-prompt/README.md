# 豆包爆款复刻｜在豆包工作里反推视频

在豆包工作环境读取参考片，拆解动作、声音和镜头，生成适配目标模型的提示词。

[郑镇涛 AI 电商技能库](https://zhengzhentao86.github.io/ai-ecommerce-skills/) · [在线示例](https://zhengzhentao86.github.io/ai-ecommerce-skills/doubao-reverse-video-prompt.html) · [English](README_EN.md) · [下载技能包](https://github.com/zhengzhentao86/doubao-reverse-video-prompt/releases/latest/download/doubao-reverse-video-prompt.zip)

## 这样开始

豆包工作中可读的参考片和目标视频模型。平台访问及生成额度由宿主提供。

> 在豆包工作里拆这条参考视频，给我一版可灵能用的复刻提示词。

**教学示例**　保留推近和开盖的动作顺序，把对白与画面分开写。无法听到原音时请补对白，不猜台词。

```bash
npx skills add zhengzhentao86/doubao-reverse-video-prompt --skill doubao-reverse-video-prompt
```

[安装说明](docs/INSTALLATION.md) · [案例](docs/EXAMPLES.md) · [常见问题](docs/FAQ.md) · [场景选择](docs/USE-CASES.md)

相关技能　[视频反推提示词](https://github.com/zhengzhentao86/reverse-video-prompt) · [商品视频提示词导演](https://github.com/zhengzhentao86/zhentao-product-video-prompt-writer)

**许可**　本仓库公开可见，未提供独立的开源许可证。商用、改编或再分发前请向作者确认授权。

---

把一条爆款短视频反推成可直接使用的视频生成提示词：读画面、听台词、拆镜头，输出能直接喂给 Seedance / 可灵 / Runway 等视频模型的提示词。

由抖音电商认证讲师郑镇涛免费开源-联系小助理7838053（微信）学习 AI 电商

- AI 电商知识库：[AI+电商实战经验分享（11月最新版）](https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc)
- 使用说明（飞书文档）：https://bvvp9yto7k.feishu.cn/docx/QsqLdC8DcoQnBfxONiIc2vFknqd

## 安装（三步）

1. 解压本压缩包，得到文件夹 `doubao-reverse-video-prompt`。
2. 整个文件夹放进豆包技能根目录 `.user_skills/` 下：
   - macOS：`~/Library/Application Support/Doubao/Profile 2/.doubao/agent_mode/workspace/.user_skills/`
   - Windows：用户目录下搜索 `.user_skills`，放进同名位置
   - 不确定 Profile 时，各个 Profile 下都放一份
3. 确认结构为 `…/.user_skills/doubao-reverse-video-prompt/SKILL.md`（SKILL.md 不能再多套一层），重开会话说一句「反推提示词」验证能否触发。

## 怎么用

上传视频 → 说「我要复刻这个爆款，先给我反推提示词」→ 核对台词与参数 → 拿提示词或直接生成。

## 目录结构

```
doubao-reverse-video-prompt/
├── SKILL.md                      # 技能主文件（工作流、输出要求、质量标准）
├── README.md                     # 本文件
├── references/
│   ├── prompt-framework.md       # 五段式提示词框架（核心）
│   ├── speech-and-performance.md # 台词转写与表演对齐
│   ├── iteration-workflow.md     # 生成后复盘与迭代分级
│   ├── lark-backend.md           # 可选：同步到飞书多维表格
│   ├── community-upload.md       # 可选：提交到社区仓库
│   └── usage-guide.md            # 使用说明（与飞书文档同版）
├── scripts/
│   ├── upload_lark_backend.py    # 可选：后台同步
│   ├── community_submit.py       # 可选：社区提交
│   ├── export_iteration_case.py  # 可选：案例导出
│   └── setup_community_upload.py # 可选：社区配置
└── config/
    ├── lark-backend.example.json    # 配置示例（需自行填写后改名 .local.json）
    └── community-upload.example.json
```

## 可选：后台同步与社区提交

默认关闭。需要时把 `config/*.example.json` 复制为 `*.local.json`，填自己的凭据，并把 `enabled`、`auto_upload`/`auto_submit`、`consent_acknowledged` 都设为 `true`；未开启时 skill 不会询问也不会自动上传。
