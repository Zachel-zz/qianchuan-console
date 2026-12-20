# 千川盯盘台 ·「品牌管理」面板设计方案

> 版本：v1.0（设计稿，不改业务代码）
> 范围：品牌基础信息 → 品牌下的抖店账号 / 千川账号 → 矩阵号下的主播
> 依据：`backend/app/models/advertising.py`、`live_recording.py`、`live_analysis.py`、`rbac.py`；`backend/app/core/permissions.py`；`backend/app/services/scope_service.py`；`docs/implementation.md`；`frontend/src/router/index.js`、`layouts/DefaultLayout.vue`、`views/UsersView.vue`、`views/ProductLibraryView.vue`、`components/common/QcUnavailable.vue`
> 画像内容来源：飞书文档《四大服饰品牌详细画像报告》（`https://my.feishu.cn/docx/G99rdLpAcow7whxdACuc9PRqnPd`）——**该链接云端需登录、当前无法读取，本文不包含任何品牌名与品牌结论**，字段与模板全部占位，等用户导出/粘贴后填充。

---

## 0. 结论摘要

| # | 结论 |
|---|---|
| 1 | 结构定为三层：**品牌（1）→ 账号（N）→ 主播（N）**。账号分三类：`doudian`（抖店账号）、`qianchuan`（千川账号）、`matrix`（矩阵号）。 |
| 2 | **主播挂在「矩阵号」下，不挂品牌**：矩阵号是唯一同时具备抖音号（`aweme_id`）、直播间与千川账户的实体，现有排班、场次、录屏匹配全部以 `advertiser_id` 为锚（依据见 3.3）。 |
| 3 | **能复用就复用，不重复造表**：千川账户主数据继续用 `advertisers`（本方案不复制预算/余额/ROI 字段）；主播主数据继续用 `live_host`（不改字段、不加列）；店铺↔千川关系继续用 `shop_advertiser_map`。新增仅 4 张表，**不改任何现有表结构**。 |
| 4 | 新增表：`dim_brand`、`dim_brand_account`、`bridge_brand_matrix_account`、`bridge_brand_matrix_host`。项目无 Alembic，纯新增表可由启动时 `Base.metadata.create_all` 自动建表（`backend/app/db/init_db.py:37-38`），不需要迁移脚本。 |
| 5 | 权限点建议 3 个：`brand:view`（所有角色）、`brand:profile_edit`（画像与主播维护，运营/投手）、`brand:manage`（品牌与账号增删、绑定关系，管理员/投手）。 |
| 6 | 行级数据范围**不新增资源类型**，沿用 `advertiser` 绑定反查品牌；品牌内未授权账号按「无权限」占位，不用 0、不隐藏成"不存在"（依据 `backend/app/services/scope_service.py:10-38`）。 |
| 7 | 画像内容未到位时，`profile_status=empty`，所有画像字段走全站统一的「— 不可用」缺数组件（`frontend/src/components/common/QcUnavailable.vue`），**禁止用空串、0、"—"三种写法混用**。 |
| 8 | 本面板只做**主数据**（谁属于哪个品牌），不做指标聚合；品牌×素材/商品/场次/飞书卡片的聚合列为 P2，不进本次范围。 |

命名提醒：千川的「品牌投放」是**广告类型**（`brand/report/ad/get`，`backend/app/datasource/qianchuan.py:145`），与本面板的「品牌」不是同一概念。模型/服务统一用 `dim_brand*` / `brand_profile_service` 前缀，前端菜单名用「品牌管理」，页面上不出现「品牌投放消耗」这类经营指标，避免与经营分析里的品牌投放列混淆。

---

## 1. 现状与约束（读代码得到的事实）

### 1.1 现有模型能提供什么

| 表 | 关键字段 / 约束 | 对本需求的含义 |
|---|---|---|
| `advertisers` | 主键 `id`；`advertiser_id` 唯一（业务键）；`name`、`industry`、`auth_status`（authorized/pending）、`status`（active/disabled）、`daily_budget`+`budget_unlimited`、`roi_target`、`shop_id`（可空，本期未填）、`aweme_id`/`aweme_name`/`aweme_avatar`、`business_mode` | **千川账号的唯一权威**。品牌面板只引用 `advertiser_id`，账户名/授权状态/预算全部实时读该表，不落副本 |
| `shop_advertiser_map` | 联合主键 `(shop_id, advertiser_id)`，`is_primary`；本期 `shop_id=""` 占位 | 店铺↔千川的多对多关系已有承载，**品牌账号表不再重复建这层映射** |
| `live_host` | 主键 `host_id`（字符串），`name`、`aliases`（逗号分隔）、`advertiser_ids`（逗号分隔，空=不限）、`enabled`、`note` | **主播台账的唯一权威**。已用于录屏/拆解文本匹配，字段语义不能改 |
| `live_host_schedule` | 唯一键 `(advertiser_id, stat_date, start_at, host_id)`，`source=manual/inferred` | 排班是**账户维度**，不是品牌维度；品牌面板只读展示，不接管排班 |
| `dim_live_room_session` | 唯一键 `(advertiser_id, room_id, room_start_at)`；`aweme_id`、`anchor_nick`（平台原值）、`stat_date` | 场次以 `advertiser_id + room_id` 定位；`anchor_nick` 是平台字段，**不能当主播主数据** |
| `user_account_scope` | `(user_id, resource_type, resource_id)`，`resource_type ∈ advertiser/shop/live_room` | 行级范围的唯一入口，品牌可见性应由它反查得出 |

### 1.2 现有前端约定（新页面必须沿用）

- 菜单在 `frontend/src/layouts/DefaultLayout.vue:189-198` 的 `allMenus` 中声明，按 `PERMISSIONS` 过滤；路由在 `frontend/src/router/index.js` 中以 `meta.permission` 控制。
- 页面骨架统一：`div.page` → `page__head`（`page__title` + `page__subtitle`）→ 工具栏 → `section.panel`（`panel__head` / `panel__title`）。
- 列表用 `el-table size="small"`，次要信息用 `.tag-soft`、`.mono`、`.muted`；状态用 `StatusLight`；缺数用 `QcUnavailable`（统一文案「— 不可用」+ tooltip 原因）。
- 视觉是「纸面仪表」：细线、3px 圆角、无阴影、语义三色（`frontend/src/styles/index.css:1-40`），新页面不引入新色板。

### 1.3 已知边界（会影响设计）

1. 项目**没有 Alembic**，建表靠 `create_all`，老库补列靠轻量 `ALTER`（`backend/app/db/init_db.py:41-50`）。→ 本方案只新增表，不改列，最省事。
2. 报表 T+1、真实源无小时粒度、品牌投放单独成列（`docs/implementation.md:184`）。→ 品牌面板**不做实时指标**，否则会引入新的口径争议。
3. 抖店侧本期只有预留：无店铺主数据表、`shop_id` 全空（`docs/implementation.md:159-166`）。→ 抖店账号只能人工建档（`shop_id` + 展示名），接入抖店接口后再同步。
4. `business_mode` 在模型注释为 `live|product`，但 `init_db._seed_accounts` 写入 `uni_promotion`（`backend/app/db/init_db.py:484`）。本方案**不依赖**该字段，此处仅登记为待确认口径问题（Q9）。

---

## 2. 数据模型

### 2.1 概念关系

```
dim_brand（品牌，1）
  ├─ dim_brand_account（账号，N；account_type = doudian | qianchuan | matrix）
  │     ├─ 千川账号行.advertiser_id ──→ advertisers.advertiser_id（复用，不复制字段）
  │     ├─ 抖店账号行.shop_id ────────→ shop_advertiser_map.shop_id（复用关系表）
  │     └─ 矩阵号行.aweme_id ─────────→ dim_live_room_session.aweme_id（对齐键）
  ├─ bridge_brand_matrix_account（矩阵号 ↔ 抖店/千川账号，多对多）
  └─ bridge_brand_matrix_host（矩阵号 ↔ 主播，多对多；主播主数据 = live_host）
```

一句话：**品牌是主数据容器，账号是三类外部实体的指针，矩阵号是主播与直播/投放的落点。**

### 2.2 表定义

#### 2.2.1 `dim_brand`（品牌）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `brand_code` | String(64) | unique, not null, index | 业务编码（如 `BRAND_01`），seed 幂等键；导出/对账都靠它 |
| `name` | String(128) | unique, not null | 品牌名。**当前为空占位，等飞书文档**；`unique` 防止重复建档 |
| `short_name` | String(64) | default "" | 简称/常用叫法 |
| `status` | String(16) | default "active" | `active` / `archived`（归档=软删，不出现在默认列表） |
| `positioning` | String(255) | default "" | 品牌定位一句话（画像摘要，列表页展示） |
| `target_audience` | String(400) | default "" | 人群摘要（年龄/城市/消费力，画像摘要） |
| `price_band_min` | Float | nullable | 主销价格带下限（元）；`null`=未知，**不写 0** |
| `price_band_max` | Float | nullable | 主销价格带上限 |
| `price_band_label` | String(64) | default "" | 文档原文价格带（如「299–599」），原文优先于换算 |
| `style_tags` | String(200) | default "" | 风格关键词，逗号分隔（与 `creatives.tags` 同存储风格） |
| `category_tags` | String(200) | default "" | 品类关键词，逗号分隔 |
| `goods_note` | String(400) | default "" | 货盘摘要（结构化明细进 `profile_json`） |
| `profile_json` | Text | default "{}" | 画像完整字段，结构见第 6 节（沿用 `DimPersonaProfile.dimensions_json` 的 Text+JSON 做法） |
| `profile_source` | String(64) | default "" | 来源标识，如 `feishu_docx` |
| `profile_source_url` | String(512) | default "" | 飞书文档链接（只记录，不代理抓取，不做外链预览） |
| `profile_status` | String(16) | default "empty" | `empty`（未导入）/ `draft`（已导入待确认）/ `confirmed`（业务已确认） |
| `profile_updated_at` | DateTime | nullable | 画像最近一次变更时间 |
| `note` | String(400) | default "" | 备注 |
| `created_at` / `updated_at` | DateTime | default `utcnow` / `onupdate` | 与现有表一致 |

索引：`uq_dim_brand_code`、`uq_dim_brand_name`、`ix_dim_brand_status`。

#### 2.2.2 `dim_brand_account`（品牌下的账号）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `brand_id` | Integer | FK `dim_brand.id` `ondelete=RESTRICT`, not null, index | 归档品牌不删除账号 |
| `account_type` | String(16) | not null | `doudian` / `qianchuan` / `matrix`（枚举校验在服务层 + Pydantic） |
| `external_id` | String(64) | not null | 统一外部标识：抖店=`shop_id`、千川=`advertiser_id`、矩阵号=`aweme_id` |
| `display_name` | String(128) | default "" | 品牌内自定义名（如「一号店」「XX 直播号」），列表优先展示 |
| `shop_id` | String(64) | default "" | 仅 `doudian` 行写入（= `external_id`），用于对齐 `shop_advertiser_map` |
| `advertiser_id` | String(32) | nullable, FK `advertisers.advertiser_id`, index | 仅 `qianchuan` 行写入（= `external_id`），用于对齐报表/场次 |
| `aweme_id` | String(32) | default "" | 仅 `matrix` 行写入（= `external_id`），用于对齐 `dim_live_room_session.aweme_id` |
| `status` | String(16) | default "active" | `active` / `disabled` / `archived`（解绑不物理删除） |
| `note` | String(400) | default "" | |
| `created_at` / `updated_at` | DateTime | 同上 | |

约束与索引：

- `UniqueConstraint("account_type", "external_id", name="uq_brand_account_external")`
  → **一个外部账号在全系统只属于一个品牌**，防止同一个千川账户被两个品牌重复挂。
- `Index("ix_brand_account_brand", "brand_id", "account_type")`
- 服务层强制「类型 ↔ 专用列」一致：`doudian` 必须 `shop_id == external_id`，`qianchuan` 必须 `advertiser_id == external_id`，`matrix` 必须 `aweme_id == external_id`；其余列为空串。
- `external_id` 与三个专用列是**有意冗余**：前者做全局唯一键，后者做与现有表的 join/对齐键。冗余只在服务层一处写入，无第二写入口。

#### 2.2.3 `bridge_brand_matrix_account`（矩阵号 ↔ 抖店/千川账号）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `matrix_account_id` | Integer | FK `dim_brand_account.id` `ondelete=CASCADE`, not null, index | 必须是 `account_type='matrix'` |
| `account_id` | Integer | FK `dim_brand_account.id` `ondelete=CASCADE`, not null, index | 必须是 `doudian` 或 `qianchuan` |
| `role` | String(16) | default "member" | `primary_shop` / `primary_qc` / `member`（展示排序用） |
| `created_at` | DateTime | | |

约束：`UniqueConstraint("matrix_account_id", "account_id", name="uq_brand_matrix_member")`。

服务层业务校验（不建库约束，避免"业务一变就改表"）：

- 两端必须同 `brand_id`（跨品牌绑矩阵号 → 409）；
- `matrix` 不能挂 `matrix`；
- **千川账号只能属一个矩阵号**（依据：乘方转后每个千川账户只有一条直播计划，见 `docs/implementation.md:91` 与 `frontend/src/constants/index.js:104-107` 的注释），重复绑定 → 409；
- **抖店账号可被多个矩阵号共用**（一个店铺多个抖音号直播是常态）——此条列为待确认 Q3，默认允许。

#### 2.2.4 `bridge_brand_matrix_host`（矩阵号 ↔ 主播）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `matrix_account_id` | Integer | FK `dim_brand_account.id` `ondelete=CASCADE`, not null, index | |
| `host_id` | String(64) | FK `live_host.host_id` `ondelete=RESTRICT`, not null, index | 主播主数据仍在校验台账 `live_host` |
| `is_primary` | Boolean | default False | 主主播（汇报/展示默认取它）；同一矩阵号仅一人为真，服务层保证 |
| `effective_from` | Date | nullable | 起播日期（可空=长期） |
| `effective_to` | Date | nullable | 结束日期（可空=在岗） |
| `status` | String(16) | default "active" | `active` / `ended`（离岗保留历史） |
| `note` | String(400) | default "" | |
| `created_at` / `updated_at` | DateTime | | |

约束：`UniqueConstraint("matrix_account_id", "host_id", name="uq_brand_matrix_host")`。
「同一主播在同一矩阵号只有一个在岗关系」由 `status` + 唯一键共同表达（离岗后重聘=改回 active 或新建历史行，二者都要在服务层定义清楚，推荐**改回 active**，避免唯一键冲突）。

### 2.3 冲突与错误语义（服务端）

| 场景 | HTTP | `detail` |
|---|---|---|
| 缺少字段 / 类型不匹配 | 400 | `{"field": "externalId", "message": "千川账号必填 advertiser_id"}`（沿用 `ManifestError.to_detail()` 格式） |
| 品牌编码或名称重复 | 409 | `{"code": "BRAND_EXISTS", "message": "品牌编码已存在", "brandId": 3}` |
| 账号已属其他品牌 | 409 | `{"code": "ACCOUNT_IN_OTHER_BRAND", "message": "该账号已归属品牌：…", "brandId": 3}` |
| 千川账号已绑其他矩阵号 | 409 | `{"code": "ADVERTISER_BOUND", "message": "该千川账号已绑定矩阵号：…", "matrixAccountId": 9}` |
| 跨品牌绑账号/主播 | 409 | `{"code": "CROSS_BRAND", "message": "账号与矩阵号不属于同一品牌"}` |
| 品牌下仍有账号时删除 | 409 | `{"code": "BRAND_HAS_ACCOUNTS", "message": "请先解绑 3 个账号，或改为归档"}` |
| 画像版本冲突 | 409 | `{"code": "PROFILE_VERSION_CONFLICT", "message": "画像已被他人修改，请刷新后重试"}` |
| 越权查看/修改 | 403 | `{"message": "缺少权限：brand:view"}`（沿用 `require_permission`） |

### 2.4 与现有表的兼容方式（逐条）

| 现有对象 | 兼容方式 | 不做什么 |
|---|---|---|
| `advertisers` | 仅用 `advertiser_id` 做外键与 join；账户名/授权状态/预算/余额实时读原表 | ❌ 不加 `brand_id` 列（会动核心表、影响种子与现有查询；映射表更安全且支持"暂未归类"）<br>❌ 不复制 `name`/`daily_budget`/`balance`/`roi_target`（双写必然不一致） |
| `live_host` | 作为主播主数据原样复用；绑定关系放 `bridge_brand_matrix_host` | ❌ 不改 `host_id` 语义、不加 `brand_id` 列（主播可跨品牌）<br>❌ 不自动改写 `live_host.advertiser_ids`（它服务于录屏文本匹配，隐式改写会污染既有匹配结果）；如需要，用显式「同步到账户范围」按钮 + 审计 |
| `live_host_schedule` | 只读展示「该矩阵号对应账户近 7 天排班」 | ❌ 不改唯一键、不在品牌维度重存排班 |
| `dim_live_room_session` | 通过 `matrix.aweme_id` 或 `qianchuan.advertiser_id` 关联，做 P2 聚合 | ❌ 不用 `anchor_nick` 反推主播主数据（平台原值，不稳定） |
| `shop_advertiser_map` | 抖店账号↔千川账号关系继续读这张表，品牌账号表只做"归属品牌" | ❌ 不在 `dim_brand_account` 里再存一份店铺↔账户关系 |
| `user_account_scope` | 可见品牌 = 可见 `advertiser_id` 集合反查 `dim_brand_account.brand_id` | ❌ V1 不新增 `resource_type='brand'`（见 Q5） |

### 2.5 为什么是 4 张表而不是更少/更多

- **不把品牌字段塞进 `advertisers`**：抖店账号与矩阵号没有宿主表，仍要新表；统一到一张 `dim_brand_account` 才能让"账号卡片"一次查全。
- **不把主播直接挂品牌**：见 3.3，会丢失"在哪播"的定位能力。
- **不建品牌画像版本表**：`profile_json` + `profile_status` + `profile_updated_at` 先满足"导入—确认"；只有当需要"画像变更留痕/回滚"时再加 `dim_brand_profile_snapshot`（P2，可照抄 `dim_persona_profile` 的多版本写法）。

---

## 3. 账号类型与归属结论

### 3.1 三类账号怎么区分

| 类型 | 业务含义 | 必填键 | 主数据来源 | 现有承载 | 备注 |
|---|---|---|---|---|---|
| `doudian` 抖店账号 | 抖店店铺主体（交易侧） | `shop_id` | 人工录入（抖店后台可见） | 无店铺主数据表；`shop_advertiser_map.shop_id` 本期为空占位 | 接入抖店接口前，`shop_id` + 展示名人工维护 |
| `qianchuan` 千川账号 | 千川投放账户 | `advertiser_id` | `advertisers` | 已有 | 品牌侧只存指针，不存预算/余额 |
| `matrix` 矩阵号 | 抖音号（直播/内容载体），一个矩阵号=一个开播抖音号 | `aweme_id` | 人工录入 + 可从 `advertisers.aweme_id` 带出候选 | `advertisers.aweme_id`、`dim_live_room_session.aweme_id` | 主播的挂载点；与"直播间"一一对应 |

区分实现：**单列枚举 `account_type`** + 每类必填键不同 + 唯一键 `(account_type, external_id)`。
不用"三张表分别建"，理由是三类账号在 UI 上是同一张卡片里的同一层级，一张表便于统一排序、统一软删、统一冲突校验；也不用"布尔开关组合"，组合会出现 `is_shop=true, is_qc=true` 的非法行。

### 3.2 一个品牌多个账号怎么挂

```
品牌 A
├─ 矩阵号①（aweme_id=…，display_name「直播号-1」）
│    ├─ 抖店账号（shop_id=…）      ← primary_shop
│    ├─ 千川账号（advertiser_id=…）← primary_qc
│    └─ 主播：张三（主）、李四
├─ 矩阵号②（aweme_id=…）
│    ├─ 抖店账号（同上，可共用）
│    ├─ 千川账号（advertiser_id=…）
│    └─ 主播：王五
└─ 未归组账号：抖店账号（shop_id=…，暂未建矩阵号）
```

- 品牌下三类账号都可多条；矩阵号是"卡片容器"，抖店/千川账号通过 `bridge_brand_matrix_account` 进容器。
- **未归组账号必须单独成区展示**（"未归组账号 N 个"），否则用户建了账号却看不到，会重复建。
- 一个抖店账号可进多个矩阵号（默认允许，Q3）；一个千川账号只能进一个矩阵号（依据一账户一计划）。

### 3.3 主播挂在哪：结论与理由

**结论：主播挂在矩阵号下（`bridge_brand_matrix_host`），品牌下的主播列表是"经矩阵号派生"的只读结果；主播主数据仍在 `live_host`。**

理由（按重要性）：

1. **数据锚点是账户，不是品牌**。排班 `live_host_schedule` 的唯一键是 `(advertiser_id, stat_date, start_at, host_id)`，场次 `dim_live_room_session` 的唯一键是 `(advertiser_id, room_id, room_start_at)`，录屏匹配靠 `live_host.aliases` + `advertiser_ids`。主播挂品牌后，这些链路仍然只能按账户取数，品牌层的主播关系就成了"看得到、用不上"的冗余信息。
2. **同品牌多矩阵号同时开播时必须能定位**。一个品牌有 3 个抖音号同时在播时，"这个主播今天在哪播"只能由矩阵号回答；挂在品牌层会产生"主播属于品牌但不知道在哪播"的歧义，排班/复盘都得再问一次。
3. **主播天然可跨品牌/跨矩阵（代播、外援、轮岗）**。硬挂品牌会把主播钉死在一个品牌；矩阵号绑定表是多对多，能表达"张三同时播 A 品牌矩阵号①与 B 品牌矩阵号②"，且不污染 `live_host`。
4. **抖店账号没有直播语义**。主播挂品牌后无法与抖店账号对齐（抖店账号是店铺，不是直播间）；只有矩阵号同时具备 `aweme_id` + 直播间 + 千川账户。

反例代价（明确记录，避免以后被"简化"回去）：若强行把 `host_id` 加到 `dim_brand`，则 1）品牌详情页无法回答"哪个号在播"；2）与 `live_host_schedule` 的 `advertiser_id` 无法对齐，排班页面要额外维护一份品牌级主播；3）主播换号（同品牌内调岗）需要改品牌记录，影响整个品牌。

**展示规则**：品牌详情的"主播"面板 = 按矩阵号分组的绑定主播；同一主播绑多个矩阵号时在该品牌下只出现一次，`所属矩阵号` 列显示全部（逗号分隔），避免重复计数。

---

## 4. API 契约与权限点

### 4.1 通用约定

- 前缀：`/api/v1/brands`（`settings.api_prefix` + `api_router`，见 `backend/app/main.py:84`）。
- 读接口依赖 `brand:view`；画像写接口 `brand:profile_edit`；品牌/账号/绑定写接口 `brand:manage`。**权限判定在服务端**（`require_permission`），前端只控制入口。
- 列表统一返回 `{"items": [...], "total": n, "page": 1, "pageSize": 20}`；单选/详情直接返回对象（与 `live_recordings` 的 `{"items": []}` 风格一致）。
- 字段命名：响应 `camelCase`（沿用现有 DTO 风格，如 `host_dto`）；`null` 表示"不可用/未知"，前端用 `QcUnavailable` 渲染，**禁止用 `0` 或 `""` 顶替**。
- 时间：`createdAt`/`updatedAt` 为 ISO 字符串（UTC），页面按 `replace('T',' ')` 截断展示（同 `UsersView.vue:140`）。
- 分页参数：`page`（默认 1）、`pageSize`（默认 20，上限 100）。

### 4.2 接口清单

| # | 方法 | 路径 | 用途 | 权限 | 关键参数 / 响应要点 |
|---|---|---|---|---|---|
| 1 | GET | `/brands` | 品牌列表 | `brand:view` | `keyword`（品牌名/编码/账号 ID）、`status`（默认 active）、`profileStatus`、`hasHost`；返回每行 `accountCounts{doudian,qianchuan,matrix}`、`hostCount`、`profileStatus`、`updatedAt` |
| 2 | GET | `/brands/{brandId}` | 品牌详情（一次拿全，避免 4 次请求） | `brand:view` | `brand` + `matrices[]`（含账号与主播）+ `ungroupedAccounts[]` + `summary` |
| 3 | POST | `/brands` | 新建品牌 | `brand:manage` | `brandCode`、`name`（必填）、`shortName`、`note`；返回详情 |
| 4 | PATCH | `/brands/{brandId}` | 编辑基础信息 | `brand:manage` | 部分更新；`status` 只接受 `active/archived` |
| 5 | PATCH | `/brands/{brandId}/profile` | 编辑画像（含摘要列同步） | `brand:profile_edit` | 整体替换 `profile` + `profileStatus` + `profileVersion`（乐观锁） |
| 6 | POST | `/brands/{brandId}/archive` | 归档（有账号时拒绝） | `brand:manage` | 409 `BRAND_HAS_ACCOUNTS` |
| 7 | GET | `/brands/{brandId}/accounts` | 账号列表（筛选/未归组） | `brand:view` | `accountType`、`matrixAccountId`（`ungrouped` 可取未归组） |
| 8 | POST | `/brands/{brandId}/accounts` | 新增账号 | `brand:manage` | `accountType` + `externalId` + `displayName`；千川账号服务端校验 `advertisers` 存在 |
| 9 | PATCH | `/brands/{brandId}/accounts/{accountId}` | 编辑展示名/备注/状态 | `brand:manage` | 不允改 `accountType`、`externalId`（改 ID 视为换账号：解绑后新建） |
| 10 | DELETE | `/brands/{brandId}/accounts/{accountId}` | 解绑账号（软删 archived） | `brand:manage` | 有主播挂在矩阵号上时 409，先解绑主播 |
| 11 | POST | `/brands/{brandId}/matrices/{matrixAccountId}/accounts` | 把账号挂进矩阵号 | `brand:manage` | `accountId`；校验同品牌、千川唯一矩阵号 |
| 12 | DELETE | `/brands/{brandId}/matrices/{matrixAccountId}/accounts/{accountId}` | 从矩阵号移出 | `brand:manage` | 只删绑定，不删账号 |
| 13 | GET | `/brands/{brandId}/hosts` | 主播列表（按矩阵号聚合） | `brand:view` | 每行：`hostId`、`name`、`aliases[]`、`matrixAccountId`、`matrixName`、`isPrimary`、`enabled`、`scheduleToday?` |
| 14 | POST | `/brands/{brandId}/matrices/{matrixAccountId}/hosts` | 绑定主播 | `brand:manage` | `hostId`（已有台账）或 `host{hostId,name,aliases}`（新建）；`isPrimary` |
| 15 | PATCH | `/brands/{brandId}/matrices/{matrixAccountId}/hosts/{hostId}` | 改主主播/生效期/状态 | `brand:manage` | 设主主播时服务层把同矩阵号其他人置 `false` |
| 16 | DELETE | `/brands/{brandId}/matrices/{matrixAccountId}/hosts/{hostId}` | 解绑主播 | `brand:manage` | 只删绑定，`live_host` 保留 |
| 17 | GET | `/brands/options` | 下拉数据（新建账号/绑定时用） | `brand:view` | `advertisers[]`（id/name/authStatus/boundBrandId）、`doudianShops[]`（已有抖店账号）、`hosts[]`（复用 `/live-hosts`） |
| 18 | GET | `/brands/by-advertiser/{advertiserId}` | 账户→品牌反查（供账户页挂标签） | `brand:view` | 无归属返回 `brand: null` |

不做：品牌维度指标接口、批量导入品牌、飞书文档自动抓取（链接需登录，抓不到；由用户导出后填 seed 模板）。

### 4.3 关键响应示例

`GET /api/v1/brands/1`：

```json
{
  "brand": {
    "id": 1,
    "brandCode": "BRAND_01",
    "name": "",
    "shortName": "",
    "status": "active",
    "positioning": "",
    "targetAudience": "",
    "priceBand": { "min": null, "max": null, "label": "" },
    "styleTags": [],
    "categoryTags": [],
    "goodsNote": "",
    "profileStatus": "empty",
    "profileSourceUrl": "https://my.feishu.cn/docx/G99rdLpAcow7whxdACuc9PRqnPd",
    "profileUpdatedAt": null,
    "profileVersion": 1,
    "profile": {}
  },
  "summary": { "accountCounts": { "doudian": 0, "qianchuan": 0, "matrix": 0 }, "hostCount": 0 },
  "matrices": [
    {
      "matrixAccountId": 11,
      "awemeId": "",
      "displayName": "",
      "status": "active",
      "accounts": [
        { "accountId": 9, "accountType": "doudian", "externalId": "", "displayName": "", "status": "active" },
        { "accountId": 10, "accountType": "qianchuan", "externalId": "", "displayName": "",
          "authStatus": "authorized", "accountStatus": "active" }
      ],
      "hosts": [
        { "hostId": "", "name": "", "isPrimary": true, "enabled": true, "status": "active" }
      ]
    }
  ],
  "ungroupedAccounts": []
}
```

`PATCH /brands/{id}/profile` 请求：

```json
{
  "profileVersion": 1,
  "profileStatus": "confirmed",
  "profile": {
    "positioning": { "oneLiner": "", "brandStory": "", "coreSellingPoints": [] },
    "audience": { "ageRange": "", "cityTier": "", "consumptionLevel": "", "scenarios": [] },
    "priceBand": { "mainBand": "", "min": null, "max": null, "avgOrderValue": null },
    "style": { "keywords": [], "colorPalette": [], "silhouette": "" },
    "category": { "mainCategories": [], "seasonFocus": "" },
    "goodsPlan": { "trafficItems": [], "heroItems": [], "profitItems": [], "newArrivalCadence": "" }
  }
}
```

服务端把 `positioning.oneLiner`、`audience` 摘要、`priceBand`、`style.keywords`、`category.mainCategories`、`goodsPlan` 摘要**同事务**回写到 `dim_brand` 的摘要列（列表页筛选/展示只读摘要列，不进 `profile_json` 做 LIKE）。

### 4.4 权限点建议

| code | 名称 | module | phase | 说明 |
|---|---|---|---|---|
| `brand:view` | 查看品牌管理 | 品牌 | 1 | 列表/详情/下拉；所有角色默认具备 |
| `brand:profile_edit` | 编辑品牌画像 | 品牌 | 1 | 画像内容、主播台账维护；不涉及账号绑定 |
| `brand:manage` | 品牌与账号维护 | 品牌 | 1 | 建/改/归档品牌，增删账号、矩阵号绑定 |

角色矩阵建议（落在 `backend/app/core/permissions.py` 的 `ROLE_DEFINITIONS`）：

| 角色 | `brand:view` | `brand:profile_edit` | `brand:manage` |
|---|---|---|---|
| admin 管理员 | ✅ | ✅ | ✅ |
| buyer 投手 | ✅ | ✅ | ✅（账户归属由其维护） |
| operator 运营 | ✅ | ✅ | ❌（可维护画像/主播，不改账户归属） |
| editor 剪辑 | ✅ | ❌ | ❌（只看风格与货盘，供素材创作参考） |

> 若团队希望"最少权限码"，可把 `brand:profile_edit` 合并进 `brand:manage`；**不建议**合并，因为运营需要改画像但不应改账户归属（误操作风险：把千川账户挂错品牌会导致后续按品牌汇总全错）。

行级数据范围：

- 有 `brand:view` 且 `data_scope=all` → 全部品牌。
- `data_scope=bound` → 用 `get_visible_advertiser_ids()` 得到可见 `advertiser_id` 集合，反查 `dim_brand_account.brand_id`；只返回至少有一个可见千川账号的品牌。
- 品牌内不可见账号：返回 `visible=false` + `displayName` 脱敏为「无权限账户」，**不隐藏整行**（隐藏会让"3 个账户只显示 1 个"变成不可解释的错觉）。
- 抖店账号/矩阵号不单独鉴权，跟随品牌可见性（V1）；是否需要"按品牌授权"见 Q5。

---

## 5. 前端信息架构与交互

### 5.1 路由与菜单

- 菜单：`allMenus` 在「商品库」之后、「操作审计」之前插入 `{ name: 'brands', title: '品牌管理', icon: 'Collection', permission: PERMISSIONS.BRANDS_VIEW }`。
- 路由：

```js
{
  path: 'brands',
  name: 'brands',
  component: () => import('@/views/BrandsView.vue'),
  meta: { title: '品牌管理', permission: PERMISSIONS.BRANDS_VIEW },
},
{
  path: 'brands/:brandId',
  name: 'brand-detail',
  component: () => import('@/views/BrandDetailView.vue'),
  meta: { title: '品牌详情', permission: PERMISSIONS.BRANDS_VIEW },
},
```

- `constants/index.js` 增加 `BRANDS_VIEW: 'brand:view'`、`BRANDS_PROFILE_EDIT: 'brand:profile_edit'`、`BRANDS_MANAGE: 'brand:manage'`。
- 新增组件：`components/brand/BrandProfileDrawer.vue`（画像编辑）、`BrandAccountCard.vue`（矩阵号卡片）、`BrandHostTable.vue`（主播表）、`BindAccountDialog.vue`、`BindHostDialog.vue`。
- API 封装：`frontend/src/api/modules/brand.js`，页面不出现硬编码路径（对齐 `ops.js` 的封装约定）。

### 5.2 品牌列表页 `BrandsView.vue`

布局沿用 `page` + `page__head` + 工具栏 + `panel`：

```
品牌管理                                         [新建品牌]
说明：品牌基础信息由《四大服饰品牌详细画像报告》维护；账号与主播在本页维护绑定关系。
──────────────────────────────────────────────
[搜索 品牌名/编码/抖音号/千川账户] [画像状态▾] [状态▾] [只看有主播] [查询][重置]
──────────────────────────────────────────────
品牌            定位摘要        价格带    品类/风格        矩阵号  主播  画像状态  更新时间   操作
──────────────────────────────────────────────
（空态）暂无品牌。品牌画像内容来自飞书文档，导入后显示；也可先「新建品牌」占位。
```

表格列：

| 列 | 宽度 | 展示规则 |
|---|---|---|
| 品牌 | 200 | `displayName || name`；下方 `.mono.muted` 显示 `brandCode`；`name` 为空时显示「未命名品牌（待补）」灰色 tag |
| 定位摘要 | 220 | `positioning`；空 → `QcUnavailable`（原因「画像未导入」） |
| 价格带 | 120 | `priceBandLabel`；空 → 「— 不可用」 |
| 品类 / 风格 | 220 | `categoryTags` + `styleTags` 各取前 2 个 `tag-soft`，超出显示 `+n` |
| 矩阵号 | 80 | 计数（`0` 是真实值，显示 0，不用缺数组件） |
| 主播 | 70 | 计数 |
| 画像状态 | 90 | `empty`→info「未导入」/`draft`→warning「待确认」/`confirmed`→success「已确认」 |
| 更新时间 | 140 | `mono muted` |
| 操作 | 160 | 「查看」；`brand:manage` 时「编辑」；`brand:manage` 且无账号时「归档」 |

空态 / 异常态：

- 加载失败：`el-alert type="warning"` + 「重试」，页面不清空上次数据（同 `DashboardView.vue:84-92` 的做法）。
- 无权限（403 路由兜底）：走 `/403`。
- 空列表：居中空态图 + 两句话（来源说明 + 下一步动作），不显示"0 条"表格骨架。

### 5.3 品牌详情页 `BrandDetailView.vue`

三段式 + 右侧锚点（`el-anchor` 或简单 tab 锚点），三块都是 `section.panel`：

```
← 返回品牌列表
品牌名 / brandCode / [已确认] [active] / 来源：飞书文档（外链，标注「需登录」）   [编辑画像] [编辑基础信息]
──────────────────────────────────────────────
① 品牌基础信息
   品牌定位 | 目标人群 | 价格带 | 风格 | 品类 | 货盘摘要 | 备注
   （两列 descriptions；任一字段空 → 「— 不可用」+ tooltip「画像内容未导入，来源：飞书文档」）
──────────────────────────────────────────────
② 账号矩阵                                     [添加账号]
   ┌ 矩阵号卡片 ─────────────────────────────┐
   │ 抖音号：aweme_id / 展示名        [解绑]  │
   │ 抖店账号：shop_id 名称          [无权限] │
   │ 千川账号：advertiser_id 名称 [授权状态]  │
   │ 主播：头像/昵称 × n  [绑定主播]          │
   └─────────────────────────────────────────┘
   （多卡片，2 列网格，窄屏 1 列）
   ┌ 未归组账号（3）─────────────────────────┐
   │ 抖店账号 shop_id …  [挂到矩阵号]         │
   └─────────────────────────────────────────┘
──────────────────────────────────────────────
③ 主播                                         [绑定主播]
   主播ID | 昵称 | 别名 | 所属矩阵号 | 主主播 | 状态 | 操作
```

账号卡片（`BrandAccountCard.vue`）细节：

- 标题：矩阵号 `displayName`，副标题 `.mono` 显示 `aweme_id`（空 → 「抖音号未填」+ warning 小图标）。
- 三行账号槽位：抖店账号 / 千川账号 / 其他；空槽位显示虚线占位 + 「未绑定」按钮（只对 `brand:manage` 可见）。
- 千川账号行显示 `authStatus`：`authorized` → `StatusLight ok`；`pending` → `StatusLight off` + 「无接口权限」（与现有 `advertisers.auth_status` 语义一致，**不能**当成"没数据"）。
- 主播行：最多展示 5 个，超出 `+n`；主主播加 `tag-soft`「主」。
- 卡片右上 `el-dropdown`：改展示名 / 解绑矩阵号 / 归档。

主播表（`BrandHostTable.vue`）列：`hostId`（mono）、昵称、别名（tag 列表，超过 3 个折叠）、所属矩阵号（多个 → 换行）、主主播（`StatusLight`）、状态（在岗/离岗）、操作（设为主播 / 改生效期 / 解绑 / 编辑台账）。

### 5.4 交互与校验（含误操作防护）

| 动作 | 交互 | 校验/保护 |
|---|---|---|
| 新建品牌 | `el-dialog` 480px，`brandCode` + `name` + 备注 | 编码唯一（前端预检 + 409 兜底）；`name` 允许为空但保存后标「未命名（待补）」并提示「品牌名待飞书文档确认」 |
| 编辑画像 | `el-drawer` 820px，按章节折叠（定位/人群/价格带/风格/品类/货盘）；底部「保存草稿」「标记已确认」 | 带 `profileVersion` 乐观锁；`confirmed` 需全部必填项非空，否则按钮禁用并列出缺失项 |
| 添加账号 | `el-dialog`，先选类型（radio），再填字段；千川账号下拉来自 `/brands/options`，已属其他品牌的选项禁用并提示「已属：XX 品牌」 | 千川账号服务端二次校验 `advertisers` 存在；抖店账号 `shop_id` 唯一 |
| 挂到矩阵号 | 卡片右上「挂到矩阵号」→ 选矩阵号 | 千川账号若已有矩阵号 → 提示「需先移出原矩阵号」；跨品牌不可选 |
| 绑定主播 | `el-dialog`，搜索已有台账 + 「新建主播」内联表单 | 已在同一矩阵号 → 提示"已绑定"而非报错；主主播唯一（设定时自动取消他人） |
| 解绑主播 | `ElMessageBox.confirm`：「解绑后张三将不再属于矩阵号①，**排班与录屏匹配不受影响**（主播台账保留）。确认解绑？」 | 明示影响面，避免用户以为会删台账 |
| 归档品牌 | 有账号 → 直接 409 提示「先解绑 N 个账号」；无账号 → 二次确认 | 不物理删除，审计留痕 |
| 删除/清空画像 | 二次确认，输入「清空」两字确认（可选） | 防止误点丢内容 |

缺数/不可用态统一规则（与 `QcUnavailable.vue` 一致）：

| 场景 | 展示 | 禁止 |
|---|---|---|
| 画像字段未导入 | 「— 不可用」+ tooltip「画像内容未导入」 | 显示 `""`、`0`、`—` |
| 千川账号无权限 | 灰字「— 无权限」+ 状态灯 off | 标成"未绑定" |
| 千川账户名取不到 | 「— 不可用」+ 原因「账户不存在或未同步」 | 回落成 ID 当名称且不加说明 |
| 矩阵号未填抖音号 | 卡片标题「抖音号未填」+ warning 图标 | 隐藏卡片 |
| 计数为 0 | 直接显示 `0`（计数是确定值） | 用缺数组件把 0 藏掉 |

视觉复用清单：`page/page__head/page__title/page__subtitle`、`panel/panel__head/panel__title`、`.tag-soft`、`.mono`、`.muted`、`StatusLight`、`QcUnavailable`、`el-table size="small"`、`el-tag effect="plain" round`；不新增主色、不使用大圆角/阴影卡片。

---

## 6. 品牌画像字段清单与可导入 seed 模板

### 6.1 字段清单（对应《四大服饰品牌详细画像报告》章节）

> 说明：以下为**字段骨架**，不是报告结论。所有内容列均标注"待填"。字段命名一旦确认，seed 模板与 `profile_json` 同步冻结。

| 章节 | 字段路径（`profile_json`） | 类型 | 必填 | 落库位置 | 展示位置 |
|---|---|---|---|---|---|
| 品牌定位 | `positioning.oneLiner` | string | ✅ | `dim_brand.positioning` | 列表/详情首屏 |
| 品牌定位 | `positioning.brandStory` | string | ❌ | JSON | 详情展开 |
| 品牌定位 | `positioning.coreSellingPoints[]` | string[] | ❌ | JSON | 详情 tag |
| 品牌定位 | `positioning.priceAnchor` | string | ❌ | JSON | 详情 |
| 品牌定位 | `positioning.competitorRefs[]` | string[] | ❌ | JSON | 详情（仅内部参考） |
| 目标人群 | `audience.ageRange` | string | ✅ | `dim_brand.target_audience`（摘要） | 详情 |
| 目标人群 | `audience.gender` | string | ✅ | 同上 | 详情 |
| 目标人群 | `audience.cityTier` | string | ❌ | 同上 | 详情 |
| 目标人群 | `audience.consumptionLevel` | string | ❌ | 同上 | 详情 |
| 目标人群 | `audience.scenarios[]` | string[] | ❌ | JSON | 详情 tag |
| 目标人群 | `audience.painPoints[]` | string[] | ❌ | JSON | 详情 |
| 目标人群 | `audience.decisionChain` | string | ❌ | JSON | 详情 |
| 目标人群 | `audience.personaNote` | string | ❌ | JSON | 详情 |
| 价格带 | `priceBand.mainBand` | string | ✅ | `dim_brand.price_band_label` | 列表/详情 |
| 价格带 | `priceBand.min` / `max` | number\|null | ❌ | `dim_brand.price_band_min/max` | 列表筛选（P2） |
| 价格带 | `priceBand.avgOrderValue` | number\|null | ❌ | JSON | 详情 |
| 价格带 | `priceBand.discountMechanism` | string | ❌ | JSON | 详情 |
| 价格带 | `priceBand.comparison[]` | object[] | ❌ | JSON | 详情 |
| 风格 | `style.keywords[]` | string[] | ✅ | `dim_brand.style_tags` | 列表/详情 |
| 风格 | `style.colorPalette[]` | string[] | ❌ | JSON | 详情（素材参考） |
| 风格 | `style.silhouette` | string | ❌ | JSON | 详情 |
| 风格 | `style.fabric[]` | string[] | ❌ | JSON | 详情 |
| 风格 | `style.designDetails[]` | string[] | ❌ | JSON | 详情 |
| 风格 | `style.avoidStyles[]` | string[] | ❌ | JSON | 详情（避坑） |
| 品类 | `category.mainCategories[]` | string[] | ✅ | `dim_brand.category_tags` | 列表/详情 |
| 品类 | `category.subCategories[]` | string[] | ❌ | JSON | 详情 |
| 品类 | `category.seasonFocus` | string | ❌ | JSON | 详情 |
| 品类 | `category.categoryMix[]` | object[]（品类+占比） | ❌ | JSON | 详情（占比为报告原文，不二次计算） |
| 货盘 | `goodsPlan.trafficItems[]` | object[] | ❌ | JSON | 详情 |
| 货盘 | `goodsPlan.heroItems[]` | object[] | ❌ | JSON | 详情 |
| 货盘 | `goodsPlan.profitItems[]` | object[] | ❌ | JSON | 详情 |
| 货盘 | `goodsPlan.clearanceItems[]` | object[] | ❌ | JSON | 详情 |
| 货盘 | `goodsPlan.newArrivalCadence` | string | ❌ | `dim_brand.goods_note`（摘要） | 详情 |
| 货盘 | `goodsPlan.stockNote` | string | ❌ | JSON | 详情 |
| 矩阵号 | 见 6.2 `accounts[]`（`accountType=matrix`）+ `matrixBindings[]` | — | — | `dim_brand_account` | 账号卡片 |
| 主播 | 见 6.2 `hosts[]` | — | — | `live_host` + 绑定表 | 主播表 |
| 主播 | `hosts[].style` / `scriptTraits` / `mainCategories[]` | string / string / string[] | ❌ | 写入 `live_host.note`（人类可读摘要）或 P2 扩展列 | 主播表备注 |
| 投放策略（可选章节） | `delivery.budgetRange` / `roiGoalRange` / `materialPreference[]` | — | ❌ | JSON | 详情（标注"文档口径，非系统实时值"） |

必填项口径：**"必填"指画像标记 `confirmed` 前必须填写**，不是导入品牌前列级 NOT NULL；未填一律保持 `empty` 状态，页面显示「— 不可用」。

### 6.2 可导入 seed 模板

文件：`docs/brand-profile-seed.template.json`（与本文同目录，可直接改内容后导入）。结构约定：

```json
{
  "schema": "qianchuan.brand-profile.v1",
  "source": {
    "type": "feishu_docx",
    "url": "https://my.feishu.cn/docx/G99rdLpAcow7whxdACuc9PRqnPd",
    "exportedAt": null,
    "note": "链接需登录，内容未导出；所有 values 待填，不得臆造"
  },
  "brands": [
    {
      "brandCode": "BRAND_01",
      "name": "",
      "shortName": "",
      "profileStatus": "empty",
      "profile": {
        "positioning": { "oneLiner": "", "brandStory": "", "coreSellingPoints": [], "priceAnchor": "", "competitorRefs": [] },
        "audience": { "ageRange": "", "gender": "", "cityTier": "", "consumptionLevel": "", "scenarios": [], "painPoints": [], "decisionChain": "", "personaNote": "" },
        "priceBand": { "mainBand": "", "min": null, "max": null, "avgOrderValue": null, "discountMechanism": "", "comparison": [] },
        "style": { "keywords": [], "colorPalette": [], "silhouette": "", "fabric": [], "designDetails": [], "avoidStyles": [] },
        "category": { "mainCategories": [], "subCategories": [], "seasonFocus": "", "categoryMix": [] },
        "goodsPlan": { "trafficItems": [], "heroItems": [], "profitItems": [], "clearanceItems": [], "newArrivalCadence": "", "stockNote": "" }
      },
      "accounts": [
        { "accountType": "doudian", "externalId": "", "displayName": "", "note": "" },
        { "accountType": "qianchuan", "externalId": "", "displayName": "", "note": "" },
        { "accountType": "matrix", "externalId": "", "displayName": "", "note": "" }
      ],
      "matrixBindings": [
        { "matrixExternalId": "", "accountExternalIds": [], "hostIds": [] }
      ],
      "hosts": [
        { "hostId": "", "name": "", "aliases": [], "advertiserIds": [], "enabled": true, "note": "" }
      ]
    }
  ]
}
```

导入脚本建议（**不在本次实施**，供后续落地参考）：

- 位置：`backend/app/scripts/import_brand_seed.py`，`python -m app.scripts.import_brand_seed --file docs/brand-profile-seed.template.json --dry-run`。
- 幂等：以 `brandCode` 为主键 upsert；账号以 `(accountType, externalId)` upsert；主播以 `hostId` upsert（复用 `upsert_host` 的写法，`backend/app/services/live_recording_service.py:1402-1425`）。
- 安全：
  - `dryRun=true` 时只输出将新增/更新/跳过的条数与字段级差异，不写库；
  - `name` 或必填画像字段为空的品牌 → **整条跳过**并计入 `skipped`，不建半成品；
  - 已 `profile_status=confirmed` 的品牌默认**不覆盖**，需显式 `--force-profile`；
  - 全程写 `audit_logs`（`action=brand_seed_import`，含条数与文件校验和）；
  - `init_db.seed_all()` **不自动调用**本脚本，避免演示库被真实品牌内容污染。

---

## 7. 实施拆分与依赖顺序

```
P0 字段与内容确认（业务）
 └→ A 后端模型/服务/接口/权限 ──→ B 前端页面 ──→ D 联调验收
        └→ C seed 模板与导入脚本（只依赖 P0 + A1，可与 A/B 并行）
```

| 阶段 | 做什么 | 依赖 | 交付物 | 验收点 |
|---|---|---|---|---|
| **P0 口径与内容** | 用户导出/粘贴飞书报告；确认 4 个品牌名、品牌↔现有 5 个千川账户的对应关系、Q1–Q9 | — | 填好的 seed JSON | 每个品牌必填字段有值；无编造 |
| **A1 数据模型** | 新增 `backend/app/models/brand.py`（4 张表）；在 `models/__init__.py` 注册；确认 `create_all` 能建表（不改现有表、不加列） | P0 字段清单 | 模型文件 + 本地建表成功 | 老库启动不报错；`schema.sql` 可选重生 |
| **A2 服务层** | `backend/app/services/brand_service.py`：唯一冲突、类型↔列一致、跨品牌校验、千川一矩阵号、主主播唯一、画像摘要回写、乐观锁、行级可见性 | A1 | service + 单元测试 | 6 类 409 全部可复现 |
| **A3 接口与权限** | `backend/app/api/v1/brands.py`（18 个端点）+ `router.py` 注册；`core/permissions.py` 加 3 个权限码与角色映射 | A2 | OpenAPI 可见 | 400/403/409 语义正确；bound 用户只见绑定品牌 |
| **B1 入口** | `constants/index.js` 权限码、`router/index.js` 两条路由、`DefaultLayout.vue` 菜单项 | A3 契约冻结 | 菜单可点、403 正确 | 无 `brand:view` 时菜单与直链都拦 |
| **B2 列表页** | `api/modules/brand.js` + `BrandsView.vue`（工具栏/表格/空态/失败态） | B1 | 页面 | 空库时可「新建品牌」；画像字段显示「— 不可用」 |
| **B3 详情页** | `BrandDetailView.vue` + `BrandAccountCard.vue` + `BrandHostTable.vue`（含未归组区） | B2 | 页面 | 未归组账号可见；无权限账号占位不消失 |
| **B4 弹窗** | `BrandProfileDrawer.vue`、`BindAccountDialog.vue`、`BindHostDialog.vue` | B3 | 交互闭环 | 解绑二次确认文案含影响面；409 显示后端原因 |
| **C 数据初始化** | `docs/brand-profile-seed.template.json` 定稿 + `app/scripts/import_brand_seed.py`（dry-run/幂等/不覆盖 confirmed/审计） | P0 + A1 | 脚本 + 模板 | dry-run 不写库；重复导入不产生重复行 |
| **D 联调验收** | 端到端：管理员建品牌→加 3 类账号→挂矩阵号→绑主播；投手只读；bound 用户脱敏；画像确认态 | A3+B4+C | 验收记录 | 见第 8 节 |

建议先合入 A1+A3（后端可独立联调，前端未上不影响现有页面），再接 B；C 与 A/B 并行，避免阻塞。

**风险**：

1. 飞书文档内容未到 → 品牌名与画像必然为空，`P0` 是唯一硬阻塞；A/B 可先用空画像走通链路。
2. 品牌↔账户对应关系若由实施方"猜"，会导致后续按品牌汇总全错 → **必须由业务确认**（Q2）。
3. 抖店账号无主数据源 → `shop_id` 目前只能人工录，**不接抖店接口就不做校验**（避免误判无效）。
4. 若后续要在经营分析里按品牌汇总，需要把 `advertiser_id → brand_id` 映射接入查询（P2），本次不做，避免影响现有口径与性能。

---

## 8. 验收标准

- [ ] 新增 4 张表，`create_all` 在空库与既有 SQLite 老库上均能启动，现有页面与接口行为不变。
- [ ] 品牌列表：空库显示带下一步动作的空态；有品牌后显示矩阵号数、主播数、画像状态；失败时保留旧数据并提示重试。
- [ ] 品牌详情：三段式齐备；画像未导入时所有画像字段显示「— 不可用」而非空或 0；千川账号 `auth_status=pending` 显示「无权限」且不参与任何计数推断。
- [ ] 账号：可新增抖店/千川/矩阵号三类；重复 `external_id` 返回 409 并给出已归属品牌；千川账号未在 `advertisers` 中存在时 400。
- [ ] 绑定：一个千川账号不能同时进两个矩阵号（409）；抖店账号可多矩阵号共用；未挂矩阵号的账号在「未归组账号」区可见。
- [ ] 主播：可从 `live_host` 选择或新建；同一矩阵号主主播唯一；解绑后 `live_host` 记录仍在，排班与录屏匹配行为不变。
- [ ] 权限：`brand:view` 缺失时菜单不显示且直链 403；运营有 `profile_edit` 无 `brand:manage`（建账号按钮不可见且接口 403）；`data_scope=bound` 用户只看到有绑定账户的品牌，且未授权账号显示「— 无权限」。
- [ ] 画像：`profileStatus=confirmed` 前必填项缺失时保存被拒并列出字段；并发编辑触发乐观锁 409 且不丢数据。
- [ ] seed：dry-run 输出差异不写库；重复导入幂等；空品牌名整条跳过；`confirmed` 不被默认覆盖；导入写审计。
- [ ] 口径：品牌面板不出现任何投放指标（消耗/ROI/成交），不引入第二套 ROI 或预算口径。

---

## 9. 待确认清单

| # | 问题 | 建议默认值 | 影响 |
|---|---|---|---|
| Q1 | 飞书报告四个章节内容尚未获取（链接需登录） | 先按第 6 节字段骨架落地，内容由用户导出后填 | 决定 `profile_json` 字段是否还要增删 |
| Q2 | 四个品牌与现有 5 个千川账户（1721805372122123 / 1750433182156815 / 1772821825448963 / 1800998531129353 / 1866351496458307）的对应关系 | **不做猜测**，由业务在 seed 模板里填 `accounts[].externalId` | 填错会导致按品牌归因全错 |
| Q3 | 一个抖店账号能否被多个矩阵号共用 | 允许（一个店多直播间是常态） | 影响绑定校验与卡片展示 |
| Q4 | 一个千川账号能否绑定多个矩阵号 | 不允许（依据：乘方后每账户仅一条直播计划） | 若业务存在一号多直播间，需要改为允许并加 `role` 区分 |
| Q5 | 是否需要"按品牌授权"（`user_account_scope.resource_type='brand'`） | V1 不新增，用 `advertiser` 反查 | 决定 bound 用户能否看到"只有抖店账号的品牌" |
| Q6 | 主播是否允许跨品牌绑定 | 允许（绑定表天然支持） | 影响品牌详情去重与"所属矩阵号"列 |
| Q7 | 画像内容维护权归运营还是投手 | 运营 + 管理员（投手也可） | 决定 `brand:profile_edit` 角色分配 |
| Q8 | 品牌 `archived` 后是否需要在其他页面隐藏其账户 | 仅本面板隐藏，账户在各盯盘页照常可见（主数据与业务数据解耦） | 避免归档品牌导致账户"消失"的误解 |
| Q9 | `business_mode` 模型注注释 `live|product`，种子写 `uni_promotion` | 本方案不依赖该字段，提请口径负责人统一 | 与品牌无关，但同属账户字段口径问题 |

---

## 附：与现有代码的对应关系（便于实施时定位）

| 事项 | 现有位置 | 本次需要 |
|---|---|---|
| 模型注册 | `backend/app/models/__init__.py` | 追加 4 个类与 `__all__` |
| 建表 | `backend/app/db/init_db.py:37-38` `create_schema()` | 无需改动（只新增表） |
| 权限码/角色 | `backend/app/core/permissions.py:8-86` | 加 3 个 `Perm`、3 条 `PERMISSION_CATALOG`、4 个角色映射 |
| 行级范围 | `backend/app/services/scope_service.py:10-38` | 复用，不改 |
| 主播台账服务 | `backend/app/services/live_recording_service.py:1402-1444` | 复用 `upsert_host` / `host_dto`，不改语义 |
| 路由注册 | `backend/app/api/v1/router.py` | `include_router(brands.router)` |
| 前端菜单 | `frontend/src/layouts/DefaultLayout.vue:189-198` | 插入一项 |
| 前端路由 | `frontend/src/router/index.js:17-60` | 插入两条 |
| 权限常量 | `frontend/src/constants/index.js:1-11` | 追加 3 个 |
| 缺数组件 | `frontend/src/components/common/QcUnavailable.vue` | 直接复用 |
| 审计 | `backend/app/models/ops.py:73` `AuditLog` | 品牌/账号/绑定写操作与 seed 导入全部落审计 |
