# 千川 P1 发布检查单（P1-5 · 发布单）

> 适用：`qianchuan-console` 乘方 P0 / P1 发布，运行机为 Windows 单机部署。
> 目标：非作者拿到本单也能照着执行；六项状态缺一项，发布脚本直接失败，禁止发布。
> 配套脚本：`scripts\release-check.ps1`（六项门禁）、`scripts\freeze-archive.ps1`（全域历史冷备）。
> 配套文档：`docs\ops-archive-freeze.md`（P1-4 冷备与容量）。

---

## 0. 发布单信息（执行前填写）

| 项目 | 内容 |
| --- | --- |
| 发布版本 / commit | |
| 发布分支 | `master`（合入 `feat/p1-ops` 后） |
| 运行机 | `E:\qianchuan-console`（以实际路径为准） |
| 发布窗口 | 例：2026-__-__ 07:00–08:00（避开直播高峰） |
| 执行人 / 复核人 | |
| 数据库备份文件 | `backups\qianchuan_ops___________.db` |
| 冷备归档文件 | `backups\archive\2026-08-01\__________.db` |
| 发布单状态 | [ ] 进行中 / [ ] 通过 / [ ] 回滚 |

**执行原则**

1. 先备份、再变更；任何一步失败，先停在原地，按本单「失败处理」执行，不继续往下走。
2. 所有命令在**运行机**上执行；路径含空格时加引号。
3. `backend\.env.example` 由后端维护，本单**不修改**它；运行机只改 `backend\.env`。
4. 六项状态以**运行中的服务回读值**为准，不以记事本里写了什么为准。

---

## 1. 六项发布检查（发布门禁）

前端顶栏四态字段与本表 **同名同义**：`DATA_SOURCE`、`EXECUTOR`、`BOOST_REAL_EXECUTE`、`REPORT_DATA_PERIOD`
分别对应 `/api/v1/meta/system` 的 `dataSource`、`executor`、`boostRealExecute`、`reportDataPeriod`。
`AUTO_BOOST_REAL_EXECUTE` 与 `PRODUCT_PLAN_CREATE_API` 不在顶栏展示，按 env 与对应页面/接口核对。

| # | 检查项（env） | 发布值 | 回滚演练值 | 前端同名同义字段 | 含义 / 核对位置 | 勾选 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `DATA_SOURCE` | `qianchuan` | 同左 | `/meta/system.dataSource`（派生 `mockDataSource` 驱动顶栏「模拟数据源」标签，仅 mock 时出现） | 取数源；`mock` 时看板是模拟数据，不得当生产数据发布 | [ ] |
| 2 | `EXECUTOR` | `qianchuan` | 同左 | `/meta/system.executor`（派生 `mockExecutor` 驱动顶栏「模拟执行器」标签，仅 mock 时出现） | 批量执行器；`mock` 时只写本地库，不会真正下发 | [ ] |
| 3 | `BOOST_REAL_EXECUTE` | `false` | 同左 | `/meta/system.boostRealExecute`；顶栏「调控真实执行已开启」标签（true 时出现） | 调控任务真实下单总开关；发布默认关闭 | [ ] |
| 4 | `REPORT_DATA_PERIOD` | `OVER_ALL_DATA` | 同左 | `/meta/system.reportDataPeriod`；顶栏「乘方数据 / 全域数据（历史）/ 合并口径（乘方+全域）」 | 报表分区；乘方期间默认 `OVER_ALL_DATA` | [ ] |
| 5 | `AUTO_BOOST_REAL_EXECUTE` | `false` | 同左 | 顶栏不展示；批量页场景日志标签「自动追投真实执行」 | 自动追投真实执行；必须与第 3 项同时为 true 才会建任务 | [ ] |
| 6 | `PRODUCT_PLAN_CREATE_API` | `overall_video` | `uni_aweme` | 顶栏不展示；看新建计划返回文案「已创建乘方商品推广计划 / 已创建商品推广计划」 | 新建商品计划写接口；回滚时切旧全域入口 | [ ] |

**门禁规则（脚本硬失败，不靠人眼）**

```powershell
cd E:\qianchuan-console
powershell -ExecutionPolicy Bypass -File scripts\release-check.ps1 -JsonOut logs\release-check-2026xxxx.json
```

- 六项任意一项**缺项、为空、取值非法**：退出码 1，禁止发布。
- 服务回读 `/api/v1/meta/system` 与 env **不一致**：退出码 1（说明后端没重启或 env 没生效）。
- `REPORT_DATA_PERIOD` 在 `release` 档不是 `OVER_ALL_DATA`、`PRODUCT_PLAN_CREATE_API` 不是 `overall_video`：退出码 1。
- `rollback` 档要求 `PRODUCT_PLAN_CREATE_API=uni_aweme`，用于回滚演练前核对。
- 服务未启动时可加 `-SkipApi` 只查 env；**发布前必须再跑一次在线检查**。

> **前提**：后端已合入 P0 代码，`/meta/system` 会返回 `reportDataPeriod`。若第 4 项报「顶栏字段缺失」，
> 说明后端版本不对，先合代码/重启，**不要改 env 绕过**。
>
> 后端当前 P0 分支只向 `/meta/system` 下发了前四项；第 5、6 项脚本会提示「API 未下发，按 env 为准」，
> 这是提醒不是失败。后端补齐 `autoBoostRealExecute` / `productPlanCreateApi` 后会自动转为严格比对。

---

## 2. 发布前准备

### 2.1 备份与磁盘

- [ ] 手动备份数据库：

```powershell
cd E:\qianchuan-console
powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1
Get-Content backups\_最新备份.json
```

预期：`"status": "ok"`，并记下备份文件名填到第 0 节。

- [ ] 检查磁盘剩余空间（冷备 + 数据库备份 + 前端 dist 都需要空间）：

```powershell
Get-PSDrive -PSProvider FileSystem | Select-Object Name, @{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}}
```

要求：至少是当前数据库大小的 **3 倍**；执行 P1-4 冷备时至少预留 `2 × 数据库大小 + 10 GB`。

- [ ] 执行 P1-4 全域历史冷备（详见 `docs\ops-archive-freeze.md`）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Freeze
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Verify
```

### 2.2 env 变更（只改运行机 `backend\.env`）

在 `backend\.env` 增加或确认以下两行（其余四项按第 1 节核对）：

```dotenv
REPORT_DATA_PERIOD=OVER_ALL_DATA
PRODUCT_PLAN_CREATE_API=overall_video
```

- 回滚值：`PRODUCT_PLAN_CREATE_API=uni_aweme`（只切这一项，`REPORT_DATA_PERIOD` 保持 `OVER_ALL_DATA`）。
- 如果 `backend\.env` 里同名键出现多次，以后出现的为准；发布前用脚本回读确认，不要靠猜。
- **不要**把真实密钥写进发布单或提交到仓库。

### 2.3 前端构建（必须在运行机做）

云端无法验证运行机的前端产物，发布单必须保留下面这句原文：

> **前端 build 未在云端验证，需在运行机构建后核对。**

```powershell
cd E:\qianchuan-console\frontend
# 先备份旧产物，build 失败时可直接换回
if (Test-Path dist) { Copy-Item dist "dist.bak-$(Get-Date -Format yyyyMMddHHmm)" -Recurse }
npm ci
npm run build
```

> 发布形态确认：若运行机是 **8000 同源模式**（后端托管 `frontend\dist`），build 后必须重启后端或刷新静态缓存；
> 若仍是 **5173 Vite dev 模式**，`dist` 不参与页面渲染，需与发布负责人确认本次是否切换为同源产物。
> 两种形态都不要跳过 build，否则无法证明产物可构建。

核对：

- [ ] `frontend\dist\index.html` 修改时间是本次发布窗口。
- [ ] 页面可打开，浏览器 Console 无红色报错。
- [ ] 顶栏出现第 4 项对应的「乘方数据」标签。

### 2.4 变更对运行机的影响（发布前告知团队）

| 变更 | 对运行机的影响 | 是否可回滚 |
| --- | --- | --- |
| `backend\.env` 新增 2 个键 | 必须重启后端才生效；不改数据库结构，无迁移 | 改回值并重启即可 |
| 前端重新 `npm run build` | 覆盖 `frontend\dist`；旧产物需先备份 | 恢复旧 `dist` |
| 全域历史冷备 | 新增只读归档，占磁盘（演练 322 MB；生产按库大小） | 可删除非切换日副本；切换日快照不建议删 |
| 端口 / 防火墙 / 计划任务 | **无变更**（仍为 5173/8000） | 不涉及 |

---

## 3. 发布步骤

1. **停服务**（同时停计划任务，避免自动拉起）：

```powershell
cd E:\qianchuan-console
powershell -ExecutionPolicy Bypass -File scripts\stop-service.ps1 -StopTasks
```

2. **更新代码到发布 commit**（按团队发布流程执行；保留第 2.1 步的数据库备份）。
3. **确认 env**：第 2.2 步六项齐全。
4. **构建前端**：第 2.3 步。
5. **启动服务**：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1 -StartNow
powershell -ExecutionPolicy Bypass -File scripts\status.ps1
```

预期：`status.ps1` 退出码 0，前后端端口监听正常。

6. **跑发布门禁**（必须在线）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\release-check.ps1 -JsonOut logs\release-check-2026xxxx.json
```

预期：`六项齐全 6/6`、`发布门禁：通过`、退出码 0。把 JSON 与屏幕输出一起归档。

7. **冒烟核对**：

- [ ] 顶栏四态：模拟数据源 / 模拟执行器 **不应出现**（生产为 qianchuan）；「调控真实执行已开启」不应出现；出现「乘方数据」。
- [ ] `GET http://127.0.0.1:8000/api/v1/meta/system` 中四项与第 1 节一致。
- [ ] 看板能出数，报表分区不报错。
- [ ] 新建商品计划返回文案为「已创建乘方商品推广计划」（仅在指定测试账户做，见 4.2）。

8. **填写第 8 节签署表**，发布完成。

### 失败处理

| 失败点 | 处理 |
| --- | --- |
| 备份失败 | 停止发布，先解决备份（磁盘/权限/占用） |
| 冷备失败 | 停止发布；源库未改动，按 `docs\ops-archive-freeze.md` 排查 |
| 前端 build 失败 | 停止发布，保留旧的 `dist`；修构建或回滚代码 |
| 发布门禁失败 | 按 `[X]` 项修正 env 或重启后端；**不得跳过** |
| 服务起不来 | 看 `logs\后端.log` / `logs\前端.log`，按 `docs\局域网部署与运维.md` 排查；必要时回滚 |

---

## 4. 回滚方案

### 4.1 触发条件

- 新建商品计划在 `overall_video` 下持续 502 / 参数校验失败，且短期无法修复；
- 乘方报表分区导致看板不可用；
- 发布门禁或冒烟核对失败，无法在窗口内修复。

### 4.2 回滚步骤（商品计划接口）

1. 停服务：`scripts\stop-service.ps1 -StopTasks`
2. 改 `backend\.env`：`PRODUCT_PLAN_CREATE_API=uni_aweme`（**只改这一项**）
3. 启动：`scripts\install-autostart.ps1 -StartNow`
4. 回滚档门禁：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\release-check.ps1 -Profile rollback
```

预期：`六项齐全 6/6`（第 6 项为 `uni_aweme`），退出码 0。

5. 建计划验证（**会真实下单，必须在指定测试账户做**）：

- 选 1 个测试商品、最低预算、控成本/放量按测试账户常规设置；
- 提交后记录返回的 `adId` / `requestId`；
- 立即在千川后台暂停该计划，避免产生消耗；
- 截图保存到发布单附件。

6. 若回滚后仍需恢复新接口：把 `PRODUCT_PLAN_CREATE_API` 改回 `overall_video`，重启，重跑 `release-check.ps1`。

### 4.3 数据库回滚

- 冷备归档**不用于覆盖生产库**；它只用于历史只读查询。
- 需要回滚数据时，按 `docs\局域网部署与运维.md`「恢复备份」用当日 `backups\qianchuan_ops_*.db` 恢复。
- 恢复前先复制当前库为 `qianchuan_ops.before-restore.db`，恢复后删除 `-wal` / `-shm`。

---

## 5. 回滚演练记录（P0 验收）

> 真实建计划会下单，云端沙箱无法执行；本节必须在运行机由执行人完成后回填。
> 演练前先做一次数据库备份与冷备（第 2.1 节）。

| 步骤 | 操作 / 命令 | 预期 | 实际（回填） | 执行人 / 时间 |
| --- | --- | --- | --- | --- |
| 1 | 改 `PRODUCT_PLAN_CREATE_API=uni_aweme`，重启 | 服务正常 | | |
| 2 | `release-check.ps1 -Profile rollback` | 6/6，退出码 0 | | |
| 3 | 指定测试账户建 1 个商品计划 | 返回 `adId`/`requestId`，文案「已创建商品推广计划」 | | |
| 4 | 千川后台暂停该计划 | 状态已暂停，无持续消耗 | | |
| 5 | 改回 `overall_video`，重启 | 服务正常 | | |
| 6 | `release-check.ps1` | 6/6，退出码 0 | | |
| 7 | 冷备 `freeze → verify → restore-read` | 三步全部通过（见 P1-4 文档） | | |

**验收结论**：`[ ] 通过` / `[ ] 未通过`，未通过原因：____________________

---

## 6. 容量预估（P1-4，写入发布单）

公式与演练数据见 `docs\ops-archive-freeze.md` 第 5 节。

### 6.1 演练基线（已填，出自 2026-12-19 沙箱演练）

| 项目 | 数值 |
| --- | --- |
| 演练库 | 858,950 行 / 322.3 MB / 57 张表 |
| 平均单行占用 | 约 376 B/行 |
| 保留份数 | 8 份（含切换日永久快照） |
| 单份 3 年增长系数（50%/年） | 3.375 |
| 容量预估 = 322.3 MB × 8 × 3.375 | 约 **8.5 GB** |
| 建议预留磁盘 | **10 GB** |

### 6.2 运行机实测（发布时回填）

| 项目 | 数值（回填） |
| --- | --- |
| 当前生产库大小 | ______ MB |
| 单份冷备大小（`freeze` 输出的 archive sizeMB） | ______ MB |
| 每条记录平均占用（单份大小 ÷ 总行数） | ______ B/行 |
| 容量预估 = 单份 × 8 × 3.375 | ______ MB（建议向上取整到 GB） |
| 实际预留磁盘 | ______ GB（不得低于 10 GB） |

> 若 `freeze` 的 `summary.bytes` 为 `null`（SQLite 未编译 dbstat），用归档文件实际大小代替单份大小。
> 实测值覆盖 6.1 的演练基线；两者差异超过 2 倍时，在备注里说明原因。

---

## 7. P0 发布配合专项

| 要求 | 本单对应位置 | 状态 |
| --- | --- | --- |
| 新增 `REPORT_DATA_PERIOD=OVER_ALL_DATA`（默认） | 2.2 / 第 1 节第 4 项 | [ ] |
| 新增 `PRODUCT_PLAN_CREATE_API=overall_video`（回滚 `uni_aweme`） | 2.2 / 第 1 节第 6 项 / 4.2 | [ ] |
| 前端重新构建产物 | 2.3 | [ ] |
| 发布单注明「前端 build 未在云端验证，需在运行机构建后核对」 | 2.3 原文 | [ ] |
| 回滚演练一次（切 `uni_aweme` 仍可建计划） | 第 5 节，运行机回填 | [ ] |
| 发布单可被非作者照着执行 | 全篇：命令、预期、失败处理均给出 | [ ] |

**当前状态说明（2026-12-19）**：六项门禁脚本、冷备脚本、发布单与回滚步骤已就绪；
真实「切 `uni_aweme` 建计划」与运行机冷备演练会真实下单/落盘，云端沙箱无法执行，
必须由运行机执行人完成后在第 5 节与 `docs\ops-archive-freeze.md` 第 9.2 节回填。

### 非作者执行自查

- [ ] 能看懂每一步在哪个目录执行。
- [ ] 每个脚本都有预期输出与失败处理。
- [ ] 不需要作者的口头补充即可判断「通过 / 回滚 / 中止」。
- [ ] 所有敏感信息（密钥、token）不在发布单里。

---

## 8. 发布单签署

| 项目 | 签名 / 时间 |
| --- | --- |
| 六项检查执行人 | |
| 前端构建核对人 | |
| 冒烟核对人 | |
| 回滚演练执行人 | |
| 发布负责人 | |

**发布结论**：`[ ] 通过` / `[ ] 回滚` / `[ ] 中止`

备注（异常、回滚原因、后续动作）：

```text

```
