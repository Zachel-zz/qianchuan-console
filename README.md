# 千川多账户盯盘后台（第一阶段）

投手用的多账户盯盘 + 批量操作 Web 后台。前后端分离：Vue 3 + Element Plus + Pinia / FastAPI + SQLAlchemy，本地默认 SQLite，生产切 PostgreSQL。

## 一键启动（推荐）

**双击项目根目录的 `启动.bat`** 即可，不需要打开命令行。

- 数据库：本地 SQLite 文件（`backend\data\qianchuan_ops.db`），**不需要安装 PostgreSQL / MySQL**。
- 数据源：模拟数据，不消耗千川额度。
- 首次运行会自动创建 `backend\.venv`、安装前后端依赖、建表并灌入演示数据（约 1~3 分钟）；之后再次启动通常 **10 秒内**就能打开页面。
- 启动过程分 6 步显示中文进度（检查依赖 → 准备数据库 → 检查前端依赖 → 启动后端 → 启动前端 → 检查结果），每一步都有超时上限，不会无声卡住。
- 前端一就绪就立刻自动打开浏览器 `http://localhost:5173`；演示账号 `admin / Admin@123`。
- 关闭服务：关掉弹出的「后端」「前端」两个黑色窗口。

### 出问题了怎么看

1. 先双击项目根目录的 **`诊断.bat`**：它不启动服务，只检查 Python / Node / 依赖 / 数据库 / 端口，输出一句话结论，并生成 `诊断报告.txt`。
2. 启动过程会同时写入项目根目录的 **`启动日志.txt`**（后端、前端的详细输出分别在 `logs\后端.log`、`logs\前端.log`）。
3. 把 `启动日志.txt` 或 `诊断报告.txt` 发给技术同学即可，不用截图。

> Windows 默认把 `.ps1` 关联为「用记事本打开」，所以**双击 `start.ps1` 不会启动**，请双击 `启动.bat`。

### 备选：用命令启动

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

### 启动失败怎么办

脚本会用中文提示「接下来该做的一件事」，常见情况：

| 提示 | 处理 |
|---|---|
| 没有找到 Python | 安装 Python 3.11+，安装时务必勾选 Add Python to PATH |
| 没有找到 Node.js / npm | 安装 Node.js 18 LTS（https://nodejs.org） |
| 依赖安装失败 | 检查网络后重新双击 `启动.bat` |
| 端口已被占用 | 关闭旧的「后端」「前端」黑色窗口后重新启动 |
| 后端 60 秒内没有就绪 | 看「后端」窗口红字，或把 `启动日志.txt` 发给技术同学 |
| 前端 90 秒内没有就绪 | 看「前端」窗口红字，或把 `启动日志.txt` 发给技术同学 |

首次启动会自动建表并灌入种子数据（5 个真实账户、计划/素材、演示员工）。


### 手动启动

```powershell
# 后端
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000

# 前端（另开窗口）
cd frontend
npm install
npm run dev
```

后端接口文档：`http://127.0.0.1:8000/docs`

> 注意：上面这段只用于本地开发调试。本机正式服务请用隐藏方式托管，不要直接跑 `python -m uvicorn`——前台启动会弹出一个可见的控制台窗口，并且绕过守护脚本。
> 重启正式服务：`powershell -ExecutionPolicy Bypass -File scripts\restart-hidden.ps1`（停服务后由计划任务 `QianchuanOps-Web` 隐藏拉起）。

## 发布前自检（飞书卡片改动必跑）

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # 首次
.\.venv\Scripts\python.exe -m pytest tests -q                      # 发布前跑一次
```

覆盖：卡片 2.0 元素数悬崖（4 间房 11 条任务=191 元素可发、12 条=202 元素必超飞书 200 上限）、拆卡后每张 ≤190 元素、控本追投只有「暂停」、头部「在播 X / 共 Y」用全局总数、每日预算提醒卡。

## 演示账号

| 账号 | 密码 | 角色 | 能看到什么 |
|---|---|---|---|
| admin | Admin@123 | 管理员 | 全部功能 + 员工管理 + 全员审计 |
| buyer01 | Buyer@123 | 投手 | 全部账户、盯盘、素材、批量、自己的审计 |
| operator01 | Operator@123 | 运营（占位） | 仅绑定的 1 个账户；无批量/审计/员工管理 |
| editor01 | Editor@123 | 剪辑（占位） | 仅素材排行 |

> 首次登录后建议在右上角「修改密码」。管理员重置密码后，员工下次登录需再改密码（`must_change_password`）。

## 本期范围

- 员工登录 / 停用 / 重置密码 / 按角色分配权限，**鉴权在服务端接口级完成**（前端隐藏入口只是体验）。
- 多账户盯盘：全部汇总与单账户切换（不刷新页面）、汇总卡、账户列表、消耗趋势（日/小时）、账户→计划→计划详情下钻、素材排行与单素材趋势、异常提示。
- 批量操作：多选计划改预算/出价/开关；变更预览（原值→新值）二次确认；审计留痕；条数/小时调用/冷却保护；可中止、可回滚。**执行器为模拟实现**。
- 数据接入：`MockSource` / `QianchuanSource` 双实现，默认走 Mock；指标表幂等写入。
- 直播运营端（话术诊断、场后复盘）**本期不做**，权限码与路由位置已预留。

## 目录结构

```
backend/
  app/
    api/v1/          # auth / users / dashboard / creatives / batch / audit / system
    core/            # 配置、JWT、密码哈希、权限定义
    models/          # rbac / advertising / metrics / ops
    services/        # 数据源聚合、同步、批量、审计、行级范围
    datasource/      # base 接口 + mock + qianchuan 骨架 + factory
    executor/        # 计划执行器：mock 实现 + qianchuan 占位
  sql/schema.sql     # PostgreSQL 建表脚本（由模型导出）
  scripts/           # dump_schema.py
frontend/
  src/
    api/             # axios 封装与接口模块
    components/      # dashboard / plans / creative / batch / users / common
    composables/     # useDashboardData / useBatchOperation
    layouts/ views/ stores/ router/ constants/ utils/ styles/
docs/
  implementation.md     # 真实 vs 模拟、切换真实数据源、缺口清单
  business-checklist.md # 需要业务方提供的东西
```

## 关键口径

- **数据源已切换为「全域推广」报表**：5 个账户都已从标准推广迁移到全域推广，标准推广接口 `/v1.0/qianchuan/report/advertiser/get/` 对它们返回全零，不能用来判断「没投放」。消耗看板走 `/v1.0/qianchuan/report/uni_promotion/get/`；**成交 / ROI / 退款类字段必须走 `/v1.0/qianchuan/report/uni_promotion/data/get/`**——旧接口对这些字段会静默返回空（`code=0` 且 `data={}`），易误判成没数据。新接口需带 `data_topic`（直播 `OVERALL_ROI_LIVE_AWEME` / 商品 `OVERALL_ROI_PRODUCT_PROJECT`）、`dimensions`、`metrics`、`filters=[]`、`order_by`（必填，缺了报 `40000`）、`start_time`/`end_time`；字段契约见 [docs/implementation.md](docs/implementation.md) 4.1.1。
- **三视图口径不能混**：`promotion_scope=live`（直播全域，`LIVE_PROM_GOODS`）与 `product`（商品全域，`VIDEO_PROM_GOODS`）互斥、可相加；后台「整体消耗」默认只勾「仅直播间」= 直播全域，不含商品全域。看板提供「直播 / 商品 / 合计」三视图，**「合计」= 两者相加，不单独落库**，避免重复计数。
- **ROI 口径（三者不可互换）**：`roi` = 综合营销ROI = 净成交 / 消耗（如 97.68），`pay_roi` = 整体支付ROI = 整体成交 / 消耗（如 130.2），`refund_rate` = 退款金额 / 整体成交 × 100。**不要用 `revenue / cost` 当综合ROI**。`/meta/system` 返回 `roiAvailable=true` 与口径说明；接口未返回的字段一律 `NULL` → 界面「— 不可用」，绝不用 0 冒充。
- **调控任务已接开放平台**：素材追投走 `uni_promotion/ad/control_task/create`（放量 / 控成本 / 控ROI，单次 ≤20 个视频素材，时长 0.5~24h），预览 → 二次确认 → 审计 → 支持回滚；当前 `EXECUTOR=mock`，只写本地批次，不调用千川写接口。搜索抢首屏、人群追投开放平台未提供，界面置灰并跳千川后台。
- **账户余额 / 日限额 / 综合ROI目标**：分属 `account/balance/get`、`account/budget/get`、计划级 `roi2_goal` 三个来源。日预算类型为「不限」时接口返回 0，界面显示「不限」而不是 ¥0；ROI 目标按计划聚合，缺失显示「—」。mock 数据源下这三项为模拟值。
- **报表 T+1**：真实接口没有小时粒度（`supports_hourly=False`），页面默认展示最新可取数日；Mock 演示数据截止 2026-11-11，与后台核对窗口一致。
- **三种「没数」必须区分**：`permission_denied`（code=40002）/ `empty`（code=0 且列表为空）/ `zero_cost`（code=0 但消耗全 0，多为口径不匹配，适配层写 `logger.warning`）。上层只看归一结果，不自己判断 code。
- 账户状态三态：可用且有数据 / 可用但当日无数据 / 无权限（pending，前端灰显并注明原因）。
- 批量执行默认「模拟执行器」，只改本地库，不调用千川写接口。

### 已验证的 7 天真实数据（2026-11-05 ~ 11-11）

| advertiser_id | 账户 | 行业 | 直播全域 | 商品全域 | 合计 |
|---|---|---|---|---|---|
| 1721805372122123 | 开间KEIGAN旗舰店 | 女装 | 113,484.12 | 25,559.06 | 139,043.18 |
| 1750433182156815 | 开间KEIGAN服饰旗舰店 | 女装 | 27,079.66 | 9,730.82 | 36,810.48 |
| 1772821825448963 | 上海桉牧诗实业发展有限公司 | 男装 | 16,599.12 | 13,585.61 | 30,184.73 |
| 1800998531129353 | 独束女装 | 女装 | 12,766.99 | 539.97 | 13,306.96 |
| 1866351496458307 | Flower says wonderful服饰旗舰店 | 其他服装配饰 | 4,048.20 | 346.50 | 4,394.70 |

以上 5 个账户全部纳入、全部有数据（旧的「无数据/不可取数」白名单标记已作废）。

更多实现边界与接真数据的改动点见 [docs/implementation.md](docs/implementation.md)，需要业务方提供的材料见 [docs/business-checklist.md](docs/business-checklist.md)。
