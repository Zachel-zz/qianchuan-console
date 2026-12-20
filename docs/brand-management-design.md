# 千川盯盘台 ·「品牌管理」面板设计方案

> 版本：v1.1（设计稿，不改业务代码）
> 结构：品牌基础信息 → 品牌下的抖店账号 / 千川账号 / 矩阵号 → 矩阵号下的主播
> 内容来源：《四大服饰品牌详细画像报告》（飞书文档，链接需登录）——正文已由用户粘贴，本文与 `docs/brands-seed.json` **只做结构化，不改写任何结论**。
> 依据：`backend/app/models/advertising.py`、`live_recording.py`、`live_analysis.py`、`rbac.py`；`backend/app/core/permissions.py`；`backend/app/services/scope_service.py`；`backend/app/services/live_recording_service.py`；`docs/implementation.md`；`frontend/src/router/index.js`、`layouts/DefaultLayout.vue`、`views/UsersView.vue`、`components/common/QcUnavailable.vue`。

---

## 0. 结论摘要

| # | 结论 |
|---|---|
| 1 | **品牌是共用基础信息的主实体**：四个品牌各一条品牌记录，画像（四段正文）挂在品牌上，品牌下所有账号共享同一份品牌基础信息与画像，不重复存。 |
| 2 | 账号是品牌下的从属实体，三类：`doudian`（抖店账号）、`qianchuan`（千川账号）、`matrix`（矩阵号/抖音号）。**主播挂在矩阵号（账号）下，不挂品牌**。 |
| 3 | 同一主播跨多个账号时用**多对多绑定表**表达：主播主数据只有一条（`live_host`），在多个矩阵号下各有一条绑定关系，可分别设主/副；品牌详情按主播去重展示，避免重复计数。 |
| 4 | 能复用就复用：千川账户继续用 `advertisers`（只存指针，不复制预算/余额/ROI）；主播继续用 `live_host`（不改字段）；店铺↔千川关系继续用 `shop_advertiser_map`。新增仅 4 张表，**不改任何现有表结构**。 |
| 5 | 项目无 Alembic，纯新增表可由启动时 `Base.metadata.create_all` 自动建表（`backend/app/db/init_db.py:37-38`），不需要迁移脚本。 |
| 6 | 画像统一四段：`audience`（基础人群画像）、`positioning`（品牌定位）、`tone`（品牌调性）、`target_customer`（目标客户）；每段 `{title, content}`，`content` 为纯文本、`\n` 分段，原文要点不删减。 |
| 7 | 权限点 3 个：`brand:view`（所有角色）、`brand:profile_edit`（画像与主播维护）、`brand:manage`（品牌与账号、绑定关系维护）。行级范围沿用 `advertiser` 绑定反查品牌。 |
| 8 | 账号与主播当前**留空**（seed 里 `accounts: []`、`hosts: []`），不编造千川 ID、抖店 ID、主播姓名；绑定入口由 `account_template` + 接口 `POST /brands/{id}/accounts`、`POST /brands/{id}/matrices/{matrixId}/hosts` 提供。 |
| 9 | 本面板只做**主数据**，不做指标；品牌×素材/商品/场次/飞书卡片的聚合列为 P2。 |

命名提醒：千川的「品牌投放」是**广告类型**（`brand/report/ad/get`，`backend/app/datasource/qianchuan.py:145`），与本面板的「品牌」不是同一概念。代码统一用 `dim_brand*` / `brand_service` 前缀，页面名「品牌管理」，页面上不出现「品牌投放消耗」等经营指标。

---

## 1. 现状与约束（读代码得到的事实）

### 1.1 现有模型能提供什么

| 表 | 关键字段 / 约束 | 对本需求的含义 |
|---|---|---|
| `advertisers` | 业务键 `advertiser_id` 唯一；`name`、`industry`（女装/男装/其他服装配饰）、`auth_status`（authorized/pending）、`status`、`daily_budget` + `budget_unlimited`、`roi_target`、`shop_id`（本期空）、`aweme_id`/`aweme_name`、`business_mode` | **千川账号唯一权威**。品牌面板只引用 `advertiser_id`，名称/授权状态实时读原表，不落副本 |
| `shop_advertiser_map` | 联合主键 `(shop_id, advertiser_id)`，`is_primary`；本期 `shop_id=""` 占位 | 店铺↔千川多对多已有承载，品牌账号表不重复建这层映射 |
| `live_host` | 主键 `host_id`（字符串）；`name`、`aliases`（逗号分隔）、`advertiser_ids`（逗号分隔，空=不限）、`enabled`、`note` | **主播台账唯一权威**，已用于录屏/拆解文本匹配，字段语义不可改 |
| `live_host_schedule` | 唯一键 `(advertiser_id, stat_date, start_at, host_id)`；`source=manual/inferred` | 排班是**账户维度**；品牌面板只读展示，不接管排班 |
| `dim_live_room_session` | 唯一键 `(advertiser_id, room_id, room_start_at)`；`aweme_id`、`anchor_nick`（平台原值） | 场次按 `advertiser_id + room_id` 定位；`anchor_nick` 不能当主播主数据 |
| `user_account_scope` | `(user_id, resource_type, resource_id)`，`resource_type ∈ advertiser/shop/live_room` | 行级范围唯一入口，品牌可见性由它反查 |

### 1.2 前端既定约定（新页面必须沿用）

- 菜单：`frontend/src/layouts/DefaultLayout.vue:189-198` 的 `allMenus` + `PERMISSIONS` 过滤；路由 `meta.permission`（`frontend/src/router/index.js:17-60`）。
- 页面骨架：`div.page` → `page__head`（`page__title`/`page__subtitle`）→ 工具栏 → `section.panel`（`panel__head`/`panel__title`）。
- 列表 `el-table size="small"`；次要信息 `.tag-soft`/`.mono`/`.muted`；状态 `StatusLight`；缺数 `QcUnavailable`（统一「— 不可用」+ tooltip 原因）。
- 视觉「纸面仪表」：细线、3px 圆角、无阴影、语义三色（`frontend/src/styles/index.css:1-40`），不引入新色板。

### 1.3 已知边界

1. 无 Alembic，建表靠 `create_all`，老库补列靠轻量 `ALTER`（`backend/app/db/init_db.py:41-50`）→ 本方案只新增表。
2. 报表 T+1、真实源无小时粒度、品牌投放单独成列（`docs/implementation.md:184`）→ 品牌面板**不做实时指标**。
3. 抖店侧仅预留：无店铺主数据表、`shop_id` 全空（`docs/implementation.md:159-166`）→ 抖店账号先人工建档。
4. `business_mode` 模型注释为 `live|product`，但 `init_db._seed_accounts` 写 `uni_promotion`（`backend/app/db/init_db.py:484`）。本方案不依赖该字段，登记为待确认（Q6）。

---

## 2. 数据模型

### 2.1 实体关系

```
dim_brand（品牌 = 共用基础信息的主实体，1）
  ├─ dim_brand_account（品牌下账号，N；account_type = doudian | qianchuan | matrix）
  │     ├─ 千川账号行.advertiser_id ──→ advertisers.advertiser_id（复用，不复制字段）
  │     ├─ 抖店账号行.shop_id ────────→ shop_advertiser_map.shop_id（复用关系）
  │     └─ 矩阵号行.aweme_id ─────────→ dim_live_room_session.aweme_id（对齐键）
  ├─ bridge_brand_matrix_account（矩阵号 ↔ 抖店/千川账号，多对多）
  └─ bridge_brand_matrix_host（矩阵号 ↔ 主播，多对多；主数据 = live_host）
```

读法：**品牌是主实体；账号是品牌下的三类外部实体指针；矩阵号是"开播抖音号"，主播与直播/投放都落在它上面。**

### 2.2 表定义

#### 2.2.1 `dim_brand`（品牌）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `code` | String(32) | unique, not null, index | 品牌编码：`keigan` / `nans` / `dushu` / `flowersays`（seed 幂等键） |
| `name` | String(128) | unique, not null | 品牌名（如 `KEIGAN 开间`） |
| `subtitle` | String(160) | default "" | 副标题/一句话描述，取自画像「品牌定位」首句原文 |
| `category` | String(32) | default "" | 品类，取值与 `advertisers.industry` 词表对齐：女装 / 男装 / 其他服装配饰 |
| `logo_url` | String(512) | nullable | 品牌 logo（本期留空，`null` 表示未提供，**不用空串冒充**） |
| `source_url` | String(512) | default "" | 画像来源文档链接（只记录，不代理抓取） |
| `sort_order` | Integer | default 0, index | 列表排序（品牌运营顺序） |
| `status` | String(16) | default "active" | `active` / `archived`（归档=软删，默认列表不出现） |
| `profile_json` | Text | default "{}" | 画像四段：`{audience, positioning, tone, target_customer}`，每段 `{title, content}` |
| `profile_status` | String(16) | default "empty" | `empty`（未导入）/ `draft`（已导入待业务确认）/ `confirmed`（业务已确认） |
| `profile_updated_at` | DateTime | nullable | 画像最近变更时间，同时作为乐观锁 token |
| `note` | String(400) | default "" | 备注 |
| `created_at` / `updated_at` | DateTime | `utcnow` / `onupdate` | 与现有表一致 |

索引：`uq_dim_brand_code`、`uq_dim_brand_name`、`ix_dim_brand_status`、`ix_dim_brand_sort`（`sort_order, id`）。

> 说明：v1.0 曾设计 `positioning` / `price_band_*` / `style_tags` / `category_tags` 等摘要列，因画像已统一为"四段纯文本"，这些摘要列**取消**，避免同一内容两处存储、两处不同步。列表页只展示品牌基础字段与计数。

#### 2.2.2 `dim_brand_account`（品牌下的账号）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `brand_id` | Integer | FK `dim_brand.id` `ondelete=RESTRICT`, not null, index | 归档品牌不级联删账号 |
| `account_type` | String(16) | not null | `doudian` / `qianchuan` / `matrix` |
| `external_id` | String(64) | not null | 统一外部标识：抖店=`shop_id`、千川=`advertiser_id`、矩阵号=`aweme_id` |
| `display_name` | String(128) | default "" | 品牌内自定义名（如「一号店」「直播号-1」），列表优先展示 |
| `shop_id` | String(64) | default "" | 仅 `doudian` 行（= `external_id`），对齐 `shop_advertiser_map.shop_id` |
| `advertiser_id` | String(32) | nullable, FK `advertisers.advertiser_id`, index | 仅 `qianchuan` 行（= `external_id`），对齐报表/场次 |
| `aweme_id` | String(32) | default "" | 仅 `matrix` 行（= `external_id`），对齐 `dim_live_room_session.aweme_id` |
| `status` | String(16) | default "active" | `active` / `disabled` / `archived`（解绑不物理删除） |
| `note` | String(400) | default "" | |
| `created_at` / `updated_at` | DateTime | 同上 | |

- `UniqueConstraint("account_type", "external_id", name="uq_brand_account_external")` → 同一外部账号全系统只属一个品牌。
- `Index("ix_brand_account_brand", "brand_id", "account_type")`。
- 服务层强制「类型 ↔ 专用列」一致：`doudian` 必须 `shop_id == external_id`；`qianchuan` 必须 `advertiser_id == external_id`；`matrix` 必须 `aweme_id == external_id`；其余专用列为空串。
- `external_id` 与三个专用列是有意冗余：前者做全局唯一键，后者做与现有表的 join 键，只允许服务层一处写入。

#### 2.2.3 `bridge_brand_matrix_account`（矩阵号 ↔ 抖店/千川账号）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `matrix_account_id` | Integer | FK `dim_brand_account.id` `ondelete=CASCADE`, not null, index | 必须 `account_type='matrix'` |
| `account_id` | Integer | FK `dim_brand_account.id` `ondelete=CASCADE`, not null, index | 必须 `doudian` 或 `qianchuan` |
| `role` | String(16) | default "member" | `primary_shop` / `primary_qc` / `member` |
| `created_at` | DateTime | | |

`UniqueConstraint("matrix_account_id", "account_id", name="uq_brand_matrix_member")`。服务层校验：同品牌；矩阵号不挂矩阵号；**千川账号只能属一个矩阵号**（依据：乘方后每千川账户只有一条直播计划，见 `docs/implementation.md:91`、`frontend/src/constants/index.js:104-107`）；抖店账号可多矩阵号共用（Q2）。

#### 2.2.4 `bridge_brand_matrix_host`（矩阵号 ↔ 主播）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | Integer | PK | |
| `matrix_account_id` | Integer | FK `dim_brand_account.id` `ondelete=CASCADE`, not null, index | |
| `host_id` | String(64) | FK `live_host.host_id` `ondelete=RESTRICT`, not null, index | 主播主数据仍在 `live_host` |
| `is_primary` | Boolean | default False | 主主播；同一矩阵号仅一人为真（服务层保证） |
| `effective_from` | Date | nullable | 起播日期（空=长期） |
| `effective_to` | Date | nullable | 结束日期（空=在岗） |
| `status` | String(16) | default "active" | `active` / `ended`（离岗保留历史） |
| `note` | String(400) | default "" | |
| `created_at` / `updated_at` | DateTime | | |

`UniqueConstraint("matrix_account_id", "host_id", name="uq_brand_matrix_host")`。「离岗后再上岗」用 `status` 改回 `active`，不新增行，避免与唯一键冲突。

### 2.3 冲突与错误语义

| 场景 | HTTP | `detail` |
|---|---|---|
| 缺字段 / 类型不匹配 | 400 | `{"field": "externalId", "message": "千川账号必填 advertiser_id"}`（沿用 `ManifestError.to_detail()`） |
| 品牌编码/名称重复 | 409 | `{"code": "BRAND_EXISTS", "message": "品牌编码已存在", "brandId": 3}` |
| 账号已属其他品牌 | 409 | `{"code": "ACCOUNT_IN_OTHER_BRAND", "message": "该账号已归属品牌：…", "brandId": 3}` |
| 千川账号已绑其他矩阵号 | 409 | `{"code": "ADVERTISER_BOUND", "message": "该千川账号已绑定矩阵号：…", "matrixAccountId": 9}` |
| 跨品牌绑定 | 409 | `{"code": "CROSS_BRAND", "message": "账号与矩阵号不属于同一品牌"}` |
| 品牌仍有账号时删除 | 409 | `{"code": "BRAND_HAS_ACCOUNTS", "message": "请先解绑 3 个账号，或改为归档"}` |
| 画像并发编辑 | 409 | `{"code": "PROFILE_VERSION_CONFLICT", "message": "画像已被他人修改，请刷新后重试"}` |
| 越权 | 403 | `{"message": "缺少权限：brand:view"}`（沿用 `require_permission`） |

### 2.4 与现有表的兼容方式

| 现有对象 | 兼容方式 | 明确不做 |
|---|---|---|
| `advertisers` | 仅用 `advertiser_id` 外键 + join；名称/授权状态/预算实时读原表 | ❌ 不加 `brand_id` 列；❌ 不复制 `name`/`daily_budget`/`balance`/`roi_target` |
| `live_host` | 原样复用为主播主数据，绑定关系放桥表 | ❌ 不改 `host_id` 语义、不加 `brand_id`；❌ 不自动改写 `advertiser_ids`（它服务于录屏匹配，隐式改写会污染结果）；需要时用显式「同步到账户范围」按钮 + 审计 |
| `live_host_schedule` | 只读展示矩阵号对应账户的排班 | ❌ 不改唯一键、不按品牌重存排班 |
| `dim_live_room_session` | 通过 `matrix.aweme_id` 或 `qianchuan.advertiser_id` 关联（P2 聚合） | ❌ 不用 `anchor_nick` 反推主播主数据 |
| `shop_advertiser_map` | 店铺↔账户关系继续读它 | ❌ 不在 `dim_brand_account` 重复存这层关系 |
| `user_account_scope` | 可见品牌 = 可见 `advertiser_id` 反查 `brand_id` | ❌ V1 不新增 `resource_type='brand'`（Q4） |

### 2.5 设计取舍

- 不把品牌字段塞进 `advertisers`：抖店账号与矩阵号没有宿主表，仍需新表；统一到 `dim_brand_account` 才能一次查全账号卡片。
- 不把主播直接挂品牌：见 3.3。
- 不建画像版本表：`profile_json` + `profile_status` + `profile_updated_at` 先满足"导入—确认"；需要变更留痕/回滚时再加 `dim_brand_profile_snapshot`（P2，可参照 `dim_persona_profile` 多版本写法）。

---

## 3. 账号类型与归属结论

### 3.1 三类账号怎么区分

| 类型 | 业务含义 | 必填键 | 主数据来源 | 现有承载 | 备注 |
|---|---|---|---|---|---|
| `doudian` 抖店账号 | 抖店店铺主体（交易侧） | `shop_id` | 人工录入（抖店后台可见） | 无店铺主数据表；`shop_advertiser_map.shop_id` 空占位 | 接入抖店接口前人工维护 |
| `qianchuan` 千川账号 | 千川投放账户 | `advertiser_id` | `advertisers` | 已有 | 品牌侧只存指针 |
| `matrix` 矩阵号 | 抖音号（直播/内容载体），一个矩阵号=一个开播抖音号 | `aweme_id` | 人工录入，可从 `advertisers.aweme_id` 带出候选 | `advertisers.aweme_id`、`dim_live_room_session.aweme_id` | 主播的挂载点 |

区分实现：单列枚举 `account_type` + 每类必填键不同 + 唯一键 `(account_type, external_id)`。不拆三张表（UI 上同层排列、统一排序/软删/冲突校验），也不用布尔开关组合（会出现 `is_shop && is_qc` 的非法行）。

### 3.2 一个品牌多个账号怎么挂

```
品牌（共享基础信息与四段画像）
├─ 矩阵号①（aweme_id；display_name「直播号-1」）
│    ├─ 抖店账号（shop_id）
│    ├─ 千川账号（advertiser_id）
│    └─ 主播：A（主）、B
├─ 矩阵号②（aweme_id）
│    ├─ 抖店账号（可与①共用）
│    ├─ 千川账号（advertiser_id）
│    └─ 主播：C
└─ 未归组账号：抖店账号（暂未建矩阵号）
```

- 三类账号都可多条；矩阵号是卡片容器，抖店/千川账号通过桥表进入容器。
- **未归组账号单独成区**（"未归组账号 N 个"），否则用户建了账号却看不到，会重复建。
- 抖店账号可进多个矩阵号（默认允许，Q2）；千川账号只能进一个矩阵号。

### 3.3 主播挂在哪：结论与理由

**结论：主播挂在矩阵号（账号）下；品牌下的主播列表是经矩阵号派生的只读结果；主播主数据仍在 `live_host`。**

1. **数据锚点是账户，不是品牌**：排班唯一键是 `(advertiser_id, stat_date, start_at, host_id)`，场次唯一键是 `(advertiser_id, room_id, room_start_at)`，录屏匹配靠 `live_host.aliases` + `advertiser_ids`。主播挂品牌后这些链路仍只能按账户取数，品牌层关系变成"看得到、用不上"。
2. **同品牌多矩阵号同时开播必须能定位**：挂在品牌层会产生"主播属于品牌但不知道在哪播"的歧义，排班/复盘要再问一次。
3. **主播天然可跨品牌/跨矩阵（代播、外援、轮岗）**：硬挂品牌会把主播钉死在一个品牌；矩阵号绑定表是多对多。
4. **抖店账号没有直播语义**：主播挂品牌后无法与抖店账号对齐；只有矩阵号同时具备 `aweme_id` + 直播间 + 千川账户。

### 3.4 同一主播跨多个账号：关系怎么处理（明确规则）

| 规则 | 做法 | 理由 |
|---|---|---|
| 主数据唯一 | `live_host` 只保留一条主播记录，`host_id` 全局唯一；**不为每个矩阵号复制主播** | 复制会导致别名/状态/备注多处漂移，录屏匹配也会重复 |
| 归属多对多 | `bridge_brand_matrix_host` 一行 = 一条「主播 × 矩阵号」关系，可分别设 `is_primary`、`effective_from/to`、`status` | 同主播可在 A 品牌矩阵号①和 B 品牌矩阵号②同时/先后在岗 |
| 主主播按矩阵号独立 | 同一矩阵号内最多一个 `is_primary=true`；不同矩阵号各自可为主 | "主主播"是账号级概念，不是主播级属性 |
| 品牌页去重 | 品牌详情主播表按 `host_id` 去重，`所属矩阵号` 列列出全部（换行/逗号），不重复计数 | 避免"1 个主播算 2 个" |
| 离职/离岗 | `status=ended` + `effective_to`，不删绑定、不删台账 | 保留复盘与历史归因 |
| 解绑不影响运营 | 解绑只删桥表记录，`live_host` 与 `live_host_schedule` 均不变 | 排班、录屏匹配、场次复盘依赖账户维度，不能被主数据操作打断 |
| 跨品牌显示 | A 品牌只显示与 A 的矩阵号绑定关系；B 品牌同理；`GET /brands/by-advertiser/{id}` 返回账户所属品牌，供互相跳转 | 不泄露其他品牌主播名单（若业务要求隔离，按 Q4 加品牌级授权） |

---

## 4. API 契约与权限点

### 4.1 通用约定

- 前缀 `/api/v1/brands`（`settings.api_prefix` + `api_router`，`backend/app/main.py:84`）。
- 读 `brand:view`；画像写 `brand:profile_edit`；品牌/账号/绑定写 `brand:manage`。鉴权在服务端，前端只控制入口。
- 列表返回 `{"items": [...], "total": n, "page": 1, "pageSize": 20}`；详情直接返回对象。
- 品牌基础字段响应 `camelCase`（`logoUrl`/`sourceUrl`/`sortOrder`/`profileStatus`）；**`profile` 为原样透传结构体**，键名保持 `audience`/`positioning`/`tone`/`target_customer`，不做驼峰转换。
- `null` = 不可用/未知，前端用 `QcUnavailable` 渲染；禁止用 `0`/`""` 顶替。
- 分页：`page`（默认 1）、`pageSize`（默认 20，上限 100）；时间 ISO 字符串。

### 4.2 接口清单

| # | 方法 | 路径 | 用途 | 权限 | 关键参数 / 响应要点 |
|---|---|---|---|---|---|
| 1 | GET | `/brands` | 品牌列表 | `brand:view` | `keyword`（品牌名/编码/抖音号/千川账户）、`status`（默认 active）、`category`、`profileStatus`、`hasHost`；每行含 `accountCounts{doudian,qianchuan,matrix}`、`hostCount`、`profileStatus`、`sortOrder`、`updatedAt` |
| 2 | GET | `/brands/{brandId}` | 品牌详情（一次拿全） | `brand:view` | `brand` + `matrices[]`（含账号与主播）+ `ungroupedAccounts[]` + `summary` |
| 3 | POST | `/brands` | 新建品牌 | `brand:manage` | `code`、`name`（必填）、`subtitle`、`category`、`logoUrl`、`sourceUrl`、`sortOrder` |
| 4 | PATCH | `/brands/{brandId}` | 编辑基础信息/排序 | `brand:manage` | 部分更新；`status` 仅 `active/archived` |
| 5 | PATCH | `/brands/{brandId}/profile` | 编辑画像四段 | `brand:profile_edit` | `profile` + `profileStatus` + `profileUpdatedAt`（乐观锁） |
| 6 | POST | `/brands/{brandId}/archive` | 归档（有账号时拒绝） | `brand:manage` | 409 `BRAND_HAS_ACCOUNTS` |
| 7 | GET | `/brands/{brandId}/accounts` | 账号列表 | `brand:view` | `accountType`、`matrixAccountId`（`ungrouped` 取未归组） |
| 8 | POST | `/brands/{brandId}/accounts` | 新增账号（绑定入口） | `brand:manage` | `accountType` + `externalId` + `displayName`；千川账号校验 `advertisers` 存在 |
| 9 | PATCH | `/brands/{brandId}/accounts/{accountId}` | 编辑展示名/备注/状态 | `brand:manage` | 不允许改 `accountType`/`externalId`（换 ID = 解绑后新建） |
| 10 | DELETE | `/brands/{brandId}/accounts/{accountId}` | 解绑账号（软删） | `brand:manage` | 矩阵号下仍有主播时 409 |
| 11 | POST | `/brands/{brandId}/matrices/{matrixAccountId}/accounts` | 账号挂进矩阵号 | `brand:manage` | `accountId`；校验同品牌、千川唯一矩阵号 |
| 12 | DELETE | `/brands/{brandId}/matrices/{matrixAccountId}/accounts/{accountId}` | 从矩阵号移出 | `brand:manage` | 只删绑定 |
| 13 | GET | `/brands/{brandId}/hosts` | 主播列表（按矩阵号聚合、按 host 去重） | `brand:view` | `hostId`、`name`、`aliases[]`、`matrixAccounts[]{id,name}`、`isPrimary`、`enabled`、`status` |
| 14 | POST | `/brands/{brandId}/matrices/{matrixAccountId}/hosts` | 绑定主播（绑定入口） | `brand:manage` | `hostId` 或 `host{hostId,name,aliases}`（新建台账）；`isPrimary` |
| 15 | PATCH | `/brands/{brandId}/matrices/{matrixAccountId}/hosts/{hostId}` | 改主主播/生效期/状态 | `brand:manage` | 设主主播时同矩阵号其他人置 false |
| 16 | DELETE | `/brands/{brandId}/matrices/{matrixAccountId}/hosts/{hostId}` | 解绑主播 | `brand:manage` | 只删绑定，`live_host` 保留 |
| 17 | GET | `/brands/options` | 下拉数据 | `brand:view` | `advertisers[]`（id/name/authStatus/boundBrandId）、`hosts[]`（复用 `/live-hosts`）、`doudianShops[]` |
| 18 | GET | `/brands/by-advertiser/{advertiserId}` | 账户→品牌反查 | `brand:view` | 无归属返回 `brand: null` |

不做：品牌维度指标接口、批量导入品牌、飞书文档自动抓取（链接需登录；内容由用户导出后填 seed）。

### 4.3 关键响应示例

`GET /api/v1/brands/1`：

```json
{
  "brand": {
    "id": 1,
    "code": "keigan",
    "name": "KEIGAN 开间",
    "subtitle": "中国当代都市女装标杆品牌",
    "category": "女装",
    "logoUrl": null,
    "sourceUrl": "https://my.feishu.cn/docx/G99rdLpAcow7whxdACuc9PRqnPd",
    "sortOrder": 1,
    "status": "active",
    "profileStatus": "draft",
    "profileUpdatedAt": null,
    "profile": {
      "audience": { "title": "基础人群画像", "content": "…原文…" },
      "positioning": { "title": "品牌定位", "content": "…原文…" },
      "tone": { "title": "品牌调性", "content": "…原文…" },
      "target_customer": { "title": "目标客户", "content": "…原文…" }
    }
  },
  "summary": { "accountCounts": { "doudian": 0, "qianchuan": 0, "matrix": 0 }, "hostCount": 0 },
  "matrices": [],
  "ungroupedAccounts": []
}
```

`PATCH /brands/1/profile` 请求：

```json
{
  "profileUpdatedAt": null,
  "profileStatus": "confirmed",
  "profile": {
    "audience": { "title": "基础人群画像", "content": "…" },
    "positioning": { "title": "品牌定位", "content": "…" },
    "tone": { "title": "品牌调性", "content": "…" },
    "target_customer": { "title": "目标客户", "content": "…" }
  }
}
```

校验：四段 key 必须齐全；`title` 非空；`content` 非空（`confirmed` 时强校验，`draft` 允许部分空）；`profileUpdatedAt` 与库中不一致 → 409。服务端只 trim 首尾空白，**不改写正文措辞**。

### 4.4 权限点建议

| code | 名称 | module | phase |
|---|---|---|---|
| `brand:view` | 查看品牌管理 | 品牌 | 1 |
| `brand:profile_edit` | 编辑品牌画像 | 品牌 | 1 |
| `brand:manage` | 品牌与账号维护 | 品牌 | 1 |

| 角色 | `brand:view` | `brand:profile_edit` | `brand:manage` |
|---|---|---|---|
| admin 管理员 | ✅ | ✅ | ✅ |
| buyer 投手 | ✅ | ✅ | ✅ |
| operator 运营 | ✅ | ✅ | ❌（可维护画像/主播，不改账户归属） |
| editor 剪辑 | ✅ | ❌ | ❌（只看四段画像，供素材创作参考） |

不建议把 `brand:profile_edit` 合并进 `brand:manage`：运营需要改画像，但不应改账户归属（挂错品牌会让后续按品牌汇总全错）。

行级范围：`data_scope=all` 看全部；`bound` 用 `get_visible_advertiser_ids()` 反查 `dim_brand_account.brand_id`，只返回至少有一个可见千川账号的品牌；品牌内不可见账号返回 `visible=false` + 「无权限账户」占位，**不整行隐藏**（否则"3 个账户只显示 1 个"无法解释）。抖店账号/矩阵号 V1 跟随品牌可见性（Q4）。

---

## 5. 前端信息架构与交互

### 5.1 路由与菜单

- 菜单：`allMenus` 在「商品库」后、「操作审计」前插入 `{ name: 'brands', title: '品牌管理', icon: 'Collection', permission: PERMISSIONS.BRANDS_VIEW }`。
- 路由：

```js
{ path: 'brands', name: 'brands', component: () => import('@/views/BrandsView.vue'),
  meta: { title: '品牌管理', permission: PERMISSIONS.BRANDS_VIEW } },
{ path: 'brands/:brandId', name: 'brand-detail', component: () => import('@/views/BrandDetailView.vue'),
  meta: { title: '品牌详情', permission: PERMISSIONS.BRANDS_VIEW } },
```

- `constants/index.js` 增加三个权限码；`api/modules/brand.js` 封装接口（页面不出现硬编码路径）。
- 组件：`components/brand/BrandProfileDrawer.vue`、`BrandAccountCard.vue`、`BrandHostTable.vue`、`BindAccountDialog.vue`、`BindHostDialog.vue`。

### 5.2 品牌列表 `BrandsView.vue`

```
品牌管理                                                    [新建品牌]
品牌基础信息与画像来自《四大服饰品牌详细画像报告》；账号与主播在本模块维护绑定关系。
───────────────────────────────────────────────────────────
[搜索 品牌名/编码/抖音号/千川账户] [品类▾] [画像状态▾] [状态▾] [只看有主播] [查询][重置]
───────────────────────────────────────────────────────────
排序  品牌                副标题                 品类  账号(抖店/千川/矩阵号)  主播  画像状态  更新时间  操作
```

| 列 | 展示规则 |
|---|---|
| 排序 | `sortOrder`，`el-input-number` 内联或走编辑弹窗 |
| 品牌 | logo（`logoUrl` 为空 → 首字母方块）+ `name`；下方 `.mono.muted` 显示 `code` |
| 副标题 | `subtitle`；空 → 「— 不可用」（原因「画像未导入」） |
| 品类 | `category`；空 → 「— 不可用」 |
| 账号 | `doudian / qianchuan / matrix` 三个计数（0 是真实值，正常显示 0） |
| 主播 | `hostCount`（按 host 去重） |
| 画像状态 | `empty`→info「未导入」/`draft`→warning「待确认」/`confirmed`→success「已确认」 |
| 更新时间 | `mono muted` |
| 操作 | 「查看」；`brand:manage` 时「编辑」「归档」（有账号时归档禁用并提示） |

空态/异常态：加载失败 `el-alert type="warning"` + 重试且保留旧数据（同 `DashboardView.vue:84-92`）；空列表给居中空态 + 「新建品牌」和「导入 seed（管理员）」两个出口；无权限走 `/403`。

### 5.3 品牌详情 `BrandDetailView.vue`

```
← 返回   品牌名 [已确认] [active] [女装]   来源：飞书文档（外链，标注「需登录」）   [编辑画像][编辑基础信息]
────────────────────────────────────────────────────────
① 品牌基础信息
   code / 名称 / 副标题 / 品类 / 排序 / 状态 / 来源
────────────────────────────────────────────────────────
② 品牌画像（四段）
   ┌ 基础人群画像 ──────────────┐ ┌ 品牌定位 ──────────────┐
   │ 纯文本，\n 分段，保留原文  │ │ …                      │
   └───────────────────────────┘ └────────────────────────┘
   ┌ 品牌调性 ──────────────────┐ ┌ 目标客户 ──────────────┐
   └───────────────────────────┘ └────────────────────────┘
   任一段缺失 → 「— 不可用」+ tooltip「画像内容未导入」
────────────────────────────────────────────────────────
③ 账号矩阵（0 个）                                        [添加账号]
   空态：暂无账号。先添加矩阵号（抖音号），再把抖店账号、千川账号挂到矩阵号下；主播挂在矩阵号下。
────────────────────────────────────────────────────────
④ 主播（0 人）                                            [绑定主播]
   空态：暂无主播。主播从主播台账选择或新建，绑定到具体矩阵号。
```

- 画像四段用 `white-space: pre-line` 渲染，保留 `\n` 段落与 `- ` 列表符号，**不在前端二次排版或截断**；超长默认折叠到 6 行 + 「展开」。
- 账号卡片（`BrandAccountCard.vue`）：标题 `displayName`，副标题 `.mono` 显示 `aweme_id`（空 → 「抖音号未填」+ warning 图标）；槽位 = 抖店账号 / 千川账号 / 主播列表（最多 5 个 + `+n`，主主播加 `tag-soft`「主」）；空槽位显示虚线占位 + 「未绑定」按钮（仅 `brand:manage`）。
- 千川账号显示 `authStatus`：`authorized` → `StatusLight ok`；`pending` → `StatusLight off` + 「无接口权限」（**不能**当成"没数据"）。
- 未归组账号独立面板（默认折叠展开），每行「挂到矩阵号」。
- 主播表列：`hostId`(mono)、昵称、别名（>3 折叠）、所属矩阵号（多个换行）、主主播、状态、操作（设为主播/改生效期/解绑/编辑台账）。

### 5.4 交互与误操作防护

| 动作 | 交互 | 保护 |
|---|---|---|
| 新建/编辑品牌 | `el-dialog` 520px；`code`（新建后可改？**不可改**）、`name`、`subtitle`、`category`、`logoUrl`、`sourceUrl`、`sortOrder` | `code` 唯一；`name` 必填；`category` 下拉复用现有行业词表 |
| 编辑画像 | `el-drawer` 880px，四段并列/上下折叠，`content` 用 `el-input type="textarea"` 自动高亮 `\n` 段落数；底部「保存草稿」「标记已确认」 | 乐观锁；`confirmed` 需四段非空，否则按钮禁用并列出缺失段 |
| 添加账号 | `el-dialog`：选类型 → 填 `externalId` + `displayName`；千川账号下拉来自 `/brands/options`，已属其他品牌的选项禁用并提示「已属：XX 品牌」 | 服务端二次校验 `advertisers` 存在；`shop_id` 唯一 |
| 挂到矩阵号 | 未归组账号行「挂到矩阵号」→ 选矩阵号 | 千川账号已有矩阵号 → 提示「需先移出原矩阵号」；跨品牌不可选 |
| 绑定主播 | `el-dialog`：搜索台账 + 「新建主播」内联（写 `live_host`） | 已绑定同一矩阵号 → 提示"已绑定"而非报错；主主播唯一（自动取消他人） |
| 解绑主播 | `ElMessageBox.confirm`：「解绑后 A 将不再属于矩阵号①，**主播台账、排班与录屏匹配不受影响**。确认解绑？」 | 明示影响面 |
| 解绑账号/归档品牌 | 二次确认；品牌有账号 → 直接 409 提示先解绑 | 不物理删除，全部写审计 |
| 清空画像 | 二次确认 | 防误点丢内容 |

不可用态统一规则（与 `QcUnavailable.vue` 一致）：画像段缺失 → 「— 不可用」+ 原因「画像内容未导入」；千川账号无权限 → 「— 无权限」+ 灯 off；账户名取不到 → 「— 不可用」+ 原因；矩阵号未填抖音号 → 卡片标题「抖音号未填」+ warning；计数为 0 → 正常显示 0，不用缺数组件。

视觉复用：`page/page__head/page__title/page__subtitle`、`panel/panel__head/panel__title`、`.tag-soft`、`.mono`、`.muted`、`StatusLight`、`QcUnavailable`、`el-table size="small"`、`el-tag effect="plain" round`；不新增主色、不用大圆角/阴影卡片。

---

## 6. 画像结构化结果与 seed 文件

### 6.1 四个品牌基础信息（已按原文结构化）

| code | name | subtitle（取自「品牌定位」首句原文） | category | sort_order |
|---|---|---|---|---|
| `keigan` | KEIGAN 开间 | 中国当代都市女装标杆品牌 | 女装 | 1 |
| `nans` | NANS STUDIO | 本土原创中高端设计师男装品牌 | 男装 | 2 |
| `dushu` | DuShu 独束 | 电商原生大码女装头部品牌 | 女装 | 3 |
| `flowersays` | Flower says wonderful（FLOWERSAYS） | 小众质感女装品牌 | 女装 | 4 |

- `category` 只用现有行业词表（女装/男装/其他服装配饰），"大码""小众设计师"等细分保留在 `subtitle` 与画像原文，不新增行业枚举。
- `logo_url` 全部为 `null`（未提供），页面显示首字母占位，不伪造图片。
- `source_url` 统一为飞书文档链接；`status=active`；`profile_status=draft`（已导入、待业务确认后改 `confirmed`）。

### 6.2 画像四段规范

| 段 key | 标题（title） | 内容（content） | 字数/要点校对 |
|---|---|---|---|
| `audience` | 基础人群画像 | 纯文本，`\n` 分段，保留 `- 地域分布 / 年龄区间 / 职业与收入 / 消费特征 / 生活方式` 等要点 | 4 个品牌均为 5 条要点 |
| `positioning` | 品牌定位 | 单段长文，原文照录 | 各 1 段 |
| `tone` | 品牌调性 | 4 条要点（核心风格/视觉气质或特质/精神内核或品牌精神/文化底色或面料表达/品牌氛围） | 各 4 条 |
| `target_customer` | 目标客户 | 引导句 + 5 条要点 | 各 1 引 + 5 条 |

存储与展示约定：

- 结构固定 `{"audience": {"title": "...", "content": "..."}, "positioning": {...}, "tone": {...}, "target_customer": {...}}`。
- `content` 内只允许换行与原文标点，**不改写、不合并、不删点**；前端 `pre-line` 渲染。
- 章节标题以文档原文为准（"基础人群画像 / 品牌定位 / 品牌调性 / 目标客户"），允许编辑但默认不空。

### 6.3 seed 文件

**文件：`docs/brands-seed.json`**（schema `qianchuan.brands-seed.v1`），已按第 6.1/6.2 节写入四个品牌全文，关键结构：

```json
{
  "schema": "qianchuan.brands-seed.v1",
  "source": { "type": "feishu_docx", "url": "https://my.feishu.cn/docx/…", "note": "原文结构化，未改写结论" },
  "brands": [
    {
      "code": "keigan",
      "name": "KEIGAN 开间",
      "subtitle": "中国当代都市女装标杆品牌",
      "category": "女装",
      "logo_url": null,
      "source_url": "https://my.feishu.cn/docx/…",
      "sort_order": 1,
      "status": "active",
      "profile_status": "draft",
      "profile": {
        "audience": { "title": "基础人群画像", "content": "- 地域分布：…\n- 年龄区间：…" },
        "positioning": { "title": "品牌定位", "content": "…" },
        "tone": { "title": "品牌调性", "content": "- 核心风格：…\n- 视觉气质：…" },
        "target_customer": { "title": "目标客户", "content": "核心瞄准…：\n- …\n- …" }
      },
      "accounts": [],
      "hosts": []
    }
  ],
  "account_template": {
    "account_type": "matrix | doudian | qianchuan",
    "external_id": "矩阵号=aweme_id；抖店=shop_id；千川=advertiser_id",
    "display_name": "",
    "hosts": [{ "host_id": "", "name": "", "aliases": [], "advertiser_ids": [], "is_primary": false }]
  }
}
```

- `accounts`、`hosts` 全部为空数组：**不编造千川 ID、抖店 ID、主播姓名**。
- `account_template` 只描述绑定入口形状（不是数据）：账号追加进 `accounts[]`，主播挂在 `account_type=matrix` 行的 `hosts[]`；抖店/千川账号不含 `hosts`。

### 6.4 导入脚本约定（后续实施，不在本次）

- 位置：`backend/app/scripts/import_brand_seed.py`，`python -m app.scripts.import_brand_seed --file docs/brands-seed.json --dry-run`。
- 幂等：以 `code` upsert 品牌；账号以 `(account_type, external_id)` upsert；主播以 `host_id` upsert（复用 `upsert_host` 写法，`backend/app/services/live_recording_service.py:1402-1425`）。
- 安全：`dry-run` 只输出差异不写库；`name`/四段正文为空的品牌整条跳过并计入 `skipped`；`profile_status=confirmed` 默认不覆盖（需 `--force-profile`）；导入写 `audit_logs`（`action=brand_seed_import` + 文件校验和 + 条数）；`init_db.seed_all()` **不自动调用**，避免污染演示库。

---

## 7. 实施拆分与依赖顺序

```
P0 内容确认（已完成结构化，待业务确认 profile_status）
 └→ A 后端模型/服务/接口/权限 ──→ B 前端页面 ──→ D 联调验收
        └→ C seed 导入脚本（依赖 A1 + 本 seed 文件）
```

| 阶段 | 做什么 | 依赖 | 验收点 |
|---|---|---|---|
| **P0 内容** | seed 四品牌已结构化；业务确认品牌↔现有 5 个千川账户对应关系（Q1），确认后把 `profile_status` 改 `confirmed` | — | 四段正文与原文一致（5/1/4/5 要点） |
| **A1 数据模型** | 新增 `backend/app/models/brand.py`（4 表）；`models/__init__.py` 注册；`create_all` 建表，不改现有表 | P0 | 空库与老库启动均正常 |
| **A2 服务层** | `services/brand_service.py`：唯一冲突、类型↔列一致、跨品牌、千川一矩阵号、主主播唯一、画像校验与乐观锁、行级可见性、审计 | A1 | 6 类 409 可复现；画像原文不被改写 |
| **A3 接口与权限** | `api/v1/brands.py`（18 端点）+ `router.py` 注册；`core/permissions.py` 3 个权限码与角色映射 | A2 | 400/403/409 语义正确；bound 用户只见绑定品牌 |
| **B1 入口** | `constants/index.js`、`router/index.js`、`DefaultLayout.vue` 菜单 | A3 契约冻结 | 无权限时菜单与直链都拦 |
| **B2 列表页** | `api/modules/brand.js` + `BrandsView.vue` | B1 | 空库空态；计数 0 正常显示 |
| **B3 详情页** | `BrandDetailView.vue` + `BrandAccountCard.vue` + `BrandHostTable.vue` + 未归组区 | B2 | 四段画像完整渲染；空账号/空主播有明确空态 |
| **B4 弹窗** | `BrandProfileDrawer.vue`、`BindAccountDialog.vue`、`BindHostDialog.vue` | B3 | 解绑确认含影响面；409 显示后端原因 |
| **C 数据初始化** | `app/scripts/import_brand_seed.py`（dry-run/幂等/不覆盖 confirmed/审计） | A1 + seed | dry-run 不写库；重复导入不产生重复行 |
| **D 联调验收** | 建账号 → 挂矩阵号 → 绑主播 → 跨账号同主播去重；投手只读；bound 脱敏 | A3+B4+C | 见第 8 节 |

建议先合 A1+A3（后端可独立联调，不影响现有页面），再接 B；C 与 A/B 并行。

**风险**：① 品牌↔账户对应关系若猜错，后续按品牌汇总全错 → 必须业务确认（Q1）；② 抖店账号无主数据源，`shop_id` 只能人工录，不接抖店接口就不做有效性校验；③ 若要在经营分析按品牌汇总，需把 `advertiser_id → brand_id` 接入查询（P2），本次不做。

---

## 8. 验收标准

- [ ] 4 张新表可由 `create_all` 建出，空库/老库启动正常，现有页面与接口行为不变。
- [ ] 品牌列表：四个 seed 品牌按 `sort_order` 排列，名称/副标题/品类/计数/画像状态正确；空库显示带下一步动作的空态。
- [ ] 品牌详情：四段画像与原文一致（要点数 5/1/4/5，标点与措辞无改动）；`content` 按 `\n` 分段展示；缺段显示「— 不可用」。
- [ ] 账号：三类均可新增；重复 `external_id` 返回 409 并给出已归属品牌；千川账号不在 `advertisers` 时 400；未归组账号在独立区可见。
- [ ] 绑定：千川账号不能进两个矩阵号（409）；抖店账号可多矩阵号共用；主播可从台账选择或新建。
- [ ] 同一主播绑两个矩阵号：品牌页按 `host_id` 去重，`所属矩阵号` 列出两处，主播计数不重复；解绑后 `live_host`、`live_host_schedule` 不变。
- [ ] 权限：无 `brand:view` 时菜单隐藏且直链 403；运营有 `profile_edit` 无 `brand:manage`（按钮隐藏且接口 403）；`bound` 用户只看到有绑定账户的品牌，未授权账号显示「— 无权限」。
- [ ] 画像：`confirmed` 前四段必填校验生效；并发编辑 409 不丢数据；服务端不改写正文。
- [ ] seed：dry-run 只输出差异；重复导入幂等；空品牌名整条跳过；`confirmed` 不被默认覆盖；导入写审计。
- [ ] 口径：品牌面板不出现任何投放指标，不引入第二套 ROI/预算口径。

---

## 9. 待确认清单

| # | 问题 | 建议默认值 | 影响 |
|---|---|---|---|
| Q1 | 四个品牌与现有 5 个千川账户（1721805372122123 / 1750433182156815 / 1772821825448963 / 1800998531129353 / 1866351496458307）的对应关系 | **不猜测**，由业务在 seed 的 `accounts[]` 填 `external_id` | 填错会让按品牌汇总全错 |
| Q2 | 一个抖店账号能否被多个矩阵号共用 | 允许（一店多直播间是常态） | 决定绑定校验与卡片展示 |
| Q3 | 一个千川账号能否绑定多个矩阵号 | 不允许（依据：乘方后每账户仅一条直播计划） | 若业务存在一号多直播间，需改为允许并加角色区分 |
| Q4 | 是否需要"按品牌授权"（`user_account_scope.resource_type='brand'`） | V1 不新增，用 `advertiser` 反查 | 决定 bound 用户能否看到"只有抖店账号的品牌" |
| Q5 | 画像 `profile_status` 何时改 `confirmed` | 由业务/运营确认四段内容后手动标记 | 决定详情页状态标签与是否允许编辑锁定 |
| Q6 | `business_mode` 模型注释 `live|product`，种子写 `uni_promotion` | 本方案不依赖，提请口径负责人统一 | 与品牌无关，同属账户字段口径问题 |

---

## 附：与现有代码的对应关系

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
| 结构化内容 | `docs/brands-seed.json` | 导入脚本读取，不手工二次录入 |
