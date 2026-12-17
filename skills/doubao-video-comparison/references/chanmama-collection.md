# 蝉妈妈采集与拆解参考（模式二 / 三）

配套 `SKILL.md` 的模式二、模式三使用。字段名均为接口真实返回字段（2026-11-05 实测），不要凭记忆改。

> 模式一（自备素材复盘）不依赖本文件，走 `scripts/local_frames.py` 逐秒抽帧，见 `SKILL.md` 路径 1。

---

## 一、接口清单与用途

| 用途 | API | 必备参数 | 返回关键字段 |
|---|---|---|---|
| 按产品/品类找带货视频 | `video_commerce_video_library_custom_search_top_selling_video` | `create_start_time`、`create_end_time` | 见 §二 |
| 按标题/主题找热门视频 | `video_library_custom_search_video` | 同上 | 互动数据 |
| 千川跑量素材 | `video_library_custom_search` | `start_date`、`end_date` | 跑量分、播放量 |
| 带货视频榜 | `video_top_selling_commerce_video_rank_period` | `day_type`、`day` | 榜单 |
| 开头首句台词榜 | `video_golden_three_second_rank` | `category_id`、`date_type` | 台词、关联视频数 |
| 视频详情 | `video_detail_info` | `aweme_id` | 画像、评论热词、小蓝词 |
| 品类分析 | `category_analysis_by_custom_product_keyword` | `keyword`、`start_time`、`end_time` | 规模、价格带、人群、属性 |
| 口播文案 | `extract_video_copywriting` | `video_url` | 纯文本 |
| 分镜 | `video_storyboard` | `video_url` 或 `video_id` | `st`/`ed`/`voice`/`clip_video_url` |
| 画面理解 | `video_understanding` | `video_urls`（数组） | Markdown（异步任务） |

调用统一走 `POST https://ai-api.chanmama.com/v1/cmm/api/execute`，body 为 `{"api": ..., "query": {...}}`，Header 带 `Authorization: Bearer $CMM_API_KEY`。返回是 `data.data` 双层嵌套，取值要解两层。

---

## 二、带货视频库返回结构（实测）

```json
{
  "带货商品信息": {"商品ID": "...", "商品标题": "..."},
  "视频信息": {
    "视频ID": "oTUda-USPiEWvU01_vP_a06HgryT8UGt",
    "抖音播放地址": "https://www.iesdouyin.com/share/video/7701646018287109224/...",
    "视频标题": "...", "视频文案": "", "视频时长": 52, "视频分类": "穿搭",
    "点赞数": 9766, "评论数": 90, "收藏数": 4825, "转发数": 0,
    "预估曝光": 7900000,
    "视频销售额": "25w~50w", "视频销售额指数": "75494.58",
    "视频销量": "1w~2.5w", "视频销量指数": "4937.07",
    "看后搜小蓝词": [...], "ai视频": 0, "视频发布时间": "..."
  },
  "达人信息": {"达人ID": "...", "达人名称": "...", "粉丝数": 58094}
}
```

要点：
- **`预估曝光` 是唯一的分母**，有了它才能算互动率。部分行 `预估曝光 = 0`（平台不披露），这类行互动率为空。
- **`视频销售额指数` / `视频销量指数` 是数值**，这是唯一可用于排序/分组的成交类数值。`视频销售额` 是区间字符串，只能定性描述。
- **`视频ID` 是蝉妈妈 ID**，不是抖音 aweme id。`video_detail_info` 要用这个 ID；用抖音数字 ID 会返回 `code=40400 资源不存在`。
- 分页：每页 50 条。返回不足 50 视为最后一页。

千川素材库（`video_library_custom_search`）返回字段完全不同：

```json
{"素材ID": "...", "素材标题": "...", "素材类型": "直播引流广告",
 "蝉妈妈跑量分": 100, "总播放量": 56450795, "近3日播放量": -1,
 "点赞数": 335646, "收藏数": 85427, "评价数": 6348,
 "商品id": "", "商品标题": "", "达人名称": "...", "达人粉丝数": 333816}
```

**没有视频播放地址，也没有销售额**——所以千川组只能做投放视角的指标对比 + 标题级内容分析，不能拆分镜。报告里必须写明这一点。

---

## 三、三种 lens 的实现

| lens | 排序键 | 代码实现 | 适用/不适用 |
|---|---|---|---|
| `gmv` | `视频销售额指数` 降序 | `to_num(视频销售额指数)` | 带货视频库；看不到投放效率 |
| `run` | `蝉妈妈跑量分` 降序 | 千川库有则用；带货库无该字段，自动退化为 `gmv` 并在 meta 里标注"已退化" | 千川素材；拆解受限 |
| `engage` | `(赞+评+藏+转) / 预估曝光` 降序 | 曝光为 0 → None → 排末尾；曝光 < `--min-exposure`（默认 2000）的行不参与分档 | 识别假爆款；曝光缺失多时不可用 |
| `composite` | `z(销售额指数) + z(互动率)` | 各自 z-score 后相加，同样受 `--min-exposure` 约束 | 默认推荐；权重需在报告披露 |

**为什么要 `--min-exposure`**：曝光 720、点赞 3 条的互动率是 0.41%，会把偶发小样本顶到好组第一，得出"这条是标杆"的错误结论。默认 2000 曝光以下不计入分档，剔除条数写进 `collect_meta.json`，报告脚注要披露。

分组：按排序键降序，前 `ratio`（默认 30%）为好组，后 30% 为差组，中间为中间组（不参与对比）。

**为什么不用区间值排序**：`"25w~50w"` 与 `"1w~2.5w"` 之间取中位数比较会引入误差，且 `100W+` 这类截断值无法比较大小。指数是平台给的连续值，只能用它。

---

## 四、拆解三件套的字段映射

| 蝉妈妈产出 | 结构 | 映射到的对比标签 |
|---|---|---|
| `extract_video_copywriting` | `data.data.data` 是纯文本（含 `remaining_ai_score`） | 钩子类型（看前 1-2 句）、首句台词原文、核心利益点出现位置、卖点数量、心理驱动词、品牌口播位置 |
| `video_storyboard` | `data.data.duration` + `result[]`，每项 `st`/`ed`/`voice`/`clip_video_url` | 镜头总数、镜头平均时长（(ed-st) 均值）、节奏（镜头密度 = 镜头数/时长）、产品首次出现（找首个提到产品的镜头 `st`）、CTA 出现时间 |
| `video_understanding` | `data.data.result` 为 Markdown（异步，需轮询 `video_understanding_task_info`） | 首帧画面类型、画风、信任素材类型与位置、品牌/落版位置、真实素材占比、画面冲突动作 |

标签定义见 `references/comparison-framework.md`，两处必须一致。

**「产品出现时间」怎么定**：优先看分镜 `voice` 里首次出现产品名的镜头起止时间；`voice` 为空时看画面理解里该时段的画面描述。两处都没有 → 记为"未出现"。

**「节奏类型」怎么定**：镜头平均时长 <1.5s → 快切卡点；1.5-3s → 中速叙事；>3s → 慢节奏铺垫。

---

## 五、踩坑清单

1. **`data.data` 双层嵌套**：只解一层会得到 `{"data": {...}, "remaining_ai_score": ...}`，直接取值会全部拿空。
2. **`video_detail_info` 要蝉妈妈视频 ID**：传抖音数字 ID → `40400 资源不存在`。
3. **千川 `material_id` 不能喂给拆解工具**：`extract_video_copywriting` 明确不支持，只能传 `video_url` 或蝉妈妈 `video_id`。
4. **口播可能比视频短很多**：纯音乐/无声视频只回一两句。此时以分镜 `voice` 为准，并在标签里注明"口播稀疏"。
5. **`预估曝光` 常为 0**：不要拿 0 当分母，也不要把它当"没流量"的证据，只能记为缺失。
6. **时间窗受 `period` 限制**：超出权限会静默截断，报告要写明实际生效的时间窗，不要让用户以为查了 90 天。
7. **AI 额度**：拆解每条消耗 `remaining_ai_score`。批量前先估量（8+8 条约 16 次 × 2-3 个工具）。脚本有缓存，同一视频换工具组合只补跑缺失项。
8. **权限 version 与本地版本不一致**：以 `permission/list` 返回的 `version` 为准，若比 skill 本地版本新，任务结束后提醒用户更新（`npx -y skills add https://cdn-cmm-ai-open.chanmama.com --skill cmm-api -y`）。

---

## 六、品类洞察取数字段（用于报告 §6）

`category_analysis_by_custom_product_keyword` 返回的可用维度（按报告需要取，不要全量堆砌）：
市场规模与销售数据、关联达人数/直播数/视频数（内容供给热度）、搜索指数、商品集中度、品牌集中度、小店集中度、销售渠道分布、价格带分布、观众画像、成交画像、商品评价、营销关键词、热销属性、飙升属性。

**只提炼四条写进报告**：市场值不值得做、价格带报什么价、人群是谁、词库用什么。其余留作附录或脚注。
