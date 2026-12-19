# 全域历史冷备与容量（P1-4）

> 适用：`qianchuan-console` 单机部署；切换日按 **2026-08-01**（全域 → 乘方）执行。
> 脚本：`scripts\freeze-archive.ps1` / `scripts\archive_db.py`（仅用 Python 标准库 + SQLite）。
> 发布单：`docs\ops-release-checklist.md`（容量预估需回填到发布单第 6 节）。

---

## 1. 为什么必须做冷备

1. 千川计划升级乘方是「**剪切**」不是「复制」：全域历史数据迁到乘方后，原全域入口不再可查。
2. 本地库是全域历史数据**唯一可长期读取的副本**，一旦运行机磁盘损坏或误删，无法从平台补回。
3. 2026-08-01 起电商技术服务费不再纳入综合营销 ROI；两阶段数据不可直接合并。冷备用于保留切换前的原始行，便于审计与复盘。
4. 发布 P1-4 的验收要求：**冻结 → 校验行数 → 恢复读取**一次通过，容量预估写入发布单。

---

## 2. 冷备对象与边界

### 2.1 对象

`backend\data\qianchuan_ops.db` 的**整库一致性快照**（SQLite 在线备份 API）。

本地库没有 `report_data_period` 分区列（P0 的 `REPORT_DATA_PERIOD` 是接口参数，不是库字段），
按行裁剪会破坏 `metric_points`、`fact_*`、`bridge_*` 之间的关联，因此**不裁剪**，整库保留。
manifest 会单独统计切换日之前的行数，回答「其中多少是全域历史」。

### 2.2 全域历史核心表（容量重点）

| 表 | 用途 | 切换日列 |
| --- | --- | --- |
| `metric_points` | 账户 / 计划 / 素材日或小时指标 | `stat_date` |
| `fact_material_daily` | 素材日消耗拆分（推商品 / 推直播） | `stat_date` |
| `fact_plan_product_daily` | 计划-商品日投放快照 | `stat_date` |
| `fact_material_baseline` | 后台素材级导出基准 | `stat_date` |
| `fact_product_baseline` | 后台商品/计划级导出基准（含 `source=quanyu`） | `stat_date` |
| `manual_backend_overall` | 人工录入的后台整体成交 | `start_date` |
| `baseline_diff_snapshot` | 基准 vs 接口差额快照 | `stat_date` |

其他表（直播快照、审批、审计、RBAC 等）随整库一起进快照；无日期列的表按整表保留，
manifest 中 `rowsBeforeCutover` 记为 `null`（`—`），不做臆测切分。

---

## 3. 存储位置与命名

### 3.1 默认位置

```text
<项目根>\backups\archive\<切换日>\qianchuan_ops_UNI_<YYYYMMDD>_<YYYYMMDD_HHMMSS>.db
<项目根>\backups\archive\<切换日>\qianchuan_ops_UNI_<YYYYMMDD>_<YYYYMMDD_HHMMSS>.manifest.json
<项目根>\backups\archive\<切换日>\qianchuan_ops_UNI_<YYYYMMDD>_<YYYYMMDD_HHMMSS>.verify.json
```

例：

```text
E:\qianchuan-console\backups\archive\2026-08-01\qianchuan_ops_UNI_20260801_20261219_020500.db
```

### 3.2 生产建议位置

- 首选**非系统盘**：`D:\backup\qianchuan-archive\2026-08-01\`。
- 指定目录：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Freeze -ArchiveRoot D:\backup\qianchuan-archive
```

- 每月把最新一份复制到离线介质 / 另一台机器（冷备不能只存一份在同一块盘）。
- 归档文件生成后自动设为**只读**；不要手工去掉只读后再覆盖。

### 3.3 manifest 里有什么

| 字段 | 含义 |
| --- | --- |
| `archive.sha256` | 归档文件校验和，`verify` 会重新计算比对 |
| `summary.rowCount` / `summary.bytes` | 全库总行数 / 表与索引占用字节 |
| `summary.rowsBeforeCutover` | 有日期列的表在切换日之前的行数合计 |
| `tables[].rows` | 每张表总行数 |
| `tables[].rowsBeforeCutover` | 该表切换日前的行数（无日期列为 `null`） |
| `tables[].bytes` | 该表 + 索引占用（SQLite `dbstat` 可用时） |
| `coreAggregates` | 核心表切换日前消耗金额汇总，用于确认「行在、值也对」 |

---

## 4. 保留期与清理

| 项目 | 策略 |
| --- | --- |
| 合规保留期 | **36 个月**（从切换日起算） |
| 切换日快照 | **永久保留至少 1 份**；建议另存离线介质 |
| 日常滚动 | 保留最近 **8 份**（`prune --keep 8`）；至少 2 份 |
| 与每日备份的关系 | 每日备份 `backups\qianchuan_ops_*.db` 仍只保留 30 份，**不替代冷备** |
| 清理命令 | `scripts\freeze-archive.ps1 -Action Prune -Keep 8` |

`prune` 规则：

- 始终保护**最早的一份**（切换日快照），其余按修改时间保留最近 `Keep` 份；
- `Keep` 小于 2 直接拒绝；
- 删除归档时同时删除同名 `.manifest.json` / `.verify.json`。

---

## 5. 容量评估

### 5.1 公式

```text
单份冷备 ≈ 当前生产库大小 × 1.0（整库快照，含索引）
保留上限 ≈ 单份冷备 × 保留份数 × 增长系数
增长系数 = (1 + 年增长率) ^ 年数
```

运行机实测命令：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Estimate -Copies 8
```

输出会给出「单份 / 单份 3 年后 / 保留上限」，直接抄到发布单第 6 节。

### 5.2 演练实测（本仓库沙箱）

> 说明：沙箱无法访问运行机生产库。以下数据用仓库内 SQLAlchemy 模型建表，按 5 个账户、
> 400 天历史 + 10 天切换后数据生成演练库，验证脚本机制与单行容量；**生产行数以运行机实测为准**。

| 项目 | 数值 |
| --- | --- |
| 演练库 | 858,950 行 / 322.3 MB / 57 张表 |
| 全域历史行数（切换日前） | 838,000 行 |
| 平均单行占用 | 约 **376 B/行**（322.3 MB ÷ 858,950） |
| `metric_points` | 274,700 行 / 99.6 MB（约 380 B/行） |
| `fact_material_daily` | 246,000 行 / 98.0 MB（约 418 B/行） |
| `fact_plan_product_daily` | 184,500 行 / 74.0 MB（约 420 B/行） |
| `fact_material_baseline` | 123,000 行 / 40.1 MB（约 342 B/行） |
| `fact_product_baseline` | 30,750 行 / 9.9 MB（约 338 B/行） |
| 冻结耗时 | 11.2 秒（322 MB） |
| 校验耗时 | 5.3 秒 |
| 恢复读取耗时 | 5.9 秒 |

### 5.3 运行机容量预估（回填发布单）

按演练比例外推：

| 生产库大小 | 单份冷备 | 8 份 + 3 年 50% 增长 | 建议预留 |
| ---: | ---: | ---: | ---: |
| 300 MB | ≈ 0.3 GB | ≈ 8.1 GB | 10 GB |
| 600 MB | ≈ 0.6 GB | ≈ 16.2 GB | 20 GB |
| 1 GB | ≈ 1.0 GB | ≈ 27 GB | 30 GB |

> 计算：单份 × 8 × 1.5³（≈3.375）。上表是上限，不是当前占用。
> 实际值以运行机 `freeze` 输出的 `archive.sizeMB` 与 `estimate` 输出为准，必须回填发布单。

---

## 6. 下线前快照执行窗口

### 6.1 窗口建议

| 项目 | 建议 |
| --- | --- |
| 日期 | 发布日 T-1（与发布同一天也可以，但要在停服务前完成并校验） |
| 时间段 | 每日备份 02:00 完成之后，或发布窗口 07:00–08:00（避开直播高峰） |
| 时长 | 预留 **30 分钟**；1 GB 库预计 1 分钟内完成（演练 322 MB / 11 秒） |
| 是否停服务 | **不需要**。SQLite 在线备份 API 在服务运行时取一致副本 |
| 超时中止 | 单步超过 15 分钟、或 `integrity_check` 非 ok、或磁盘不足 2 倍库大小，立即中止 |

### 6.2 执行命令（按顺序）

```powershell
cd E:\qianchuan-console

# 1) 备份当日数据库（保险）
powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1

# 2) 冻结（生成只读快照 + manifest）
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Freeze -Cutover 2026-08-01

# 3) 校验行数 / 金额 / sha256
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Verify

# 4) 恢复读取演练（只读副本，不覆盖生产库）
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action RestoreRead

# 5) 查看清单
powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action List
```

预期输出关键行：

```text
[OK] 冻结完成：qianchuan_ops_UNI_20260801_*.db（*. MB）
     表 57 张，总行数 *,*，切换日前行数 *,*
[OK] 校验通过：sha256 一致、完整性 ok、57 张表行数与金额汇总全部一致
[OK] 恢复读取通过（只读副本，生产库未被覆盖）
```

### 6.3 冻结后核对

- [ ] `verify.json` 的 `result` 为 `pass`。
- [ ] manifest 的 `summary.rowsBeforeCutover` 与发布单记录一致。
- [ ] 归档文件属性为只读。
- [ ] 归档已复制到非系统盘 / 离线介质。
- [ ] 发布单第 6 节容量已回填。

---

## 7. 校验行数与恢复读取

### 7.1 校验（`verify`）

`verify` 做四件事：

1. 重新计算归档 `sha256`，与 manifest 比对；
2. `PRAGMA integrity_check`；
3. 逐表比对总行数、切换日前行数；
4. 比对核心表切换日前消耗金额汇总（`coreAggregates`），确认不是「行数对、值被改」。

任何一项不一致：退出码 1，输出 `problems` 列表；此时**保留现场**，不要删归档，按第 9 节处理。

### 7.2 恢复读取（`restore-read`）

- 把归档复制到 `<归档目录>\_restore\..._readonly_*.db`，再以 `PRAGMA query_only=ON` 打开；
- 不覆盖 `backend\data\qianchuan_ops.db`，不影响正在运行的服务；
- 校验完整性、行数、金额与样本行可读性；
- 演练结束可手工删除 `_restore` 目录（脚本不自动删）。

只读查询历史数据（示例）：

```powershell
# 用 Python 自带 sqlite3 查，不依赖第三方工具
backend\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect(r'backups\archive\2026-08-01\_restore\xxx_readonly.db'); print(c.execute('select count(*), round(sum(cost),2) from metric_points where stat_date < \"2026-08-01\"').fetchone())"
```

---

## 8. 回滚步骤

### 8.1 发布失败需要回滚

1. 按 `docs\ops-release-checklist.md` 第 4 节回滚代码与 env；
2. 数据库用**当日备份**恢复（冷备不覆盖生产库）；
3. 冷备归档保留不动，仅用于事后查历史。

### 8.2 冷备自身异常

| 现象 | 处理 |
| --- | --- |
| `freeze` 中途失败 | 源库未被修改；删除 `.tmp` 后重跑；先查磁盘和文件权限 |
| `integrity_check` 非 ok | 不要使用该归档；用当日备份重新冻结，记录失败原因 |
| `sha256` 不一致 | 归档被改动或复制损坏；从离线副本重新复制并校验 |
| 行数/金额不一致 | 保留现场；对比 manifest 与当日备份，确认是否冻结期间有写入（在线备份不应出现） |
| 磁盘不足 | 先 `Prune` 旧副本（保留切换日快照），或扩容后再冻结 |

### 8.3 恢复读取失败

- 先重跑 `verify`；仍失败则复制离线副本再试；
- 不要直接把归档改名为生产库路径——归档含切换后数据，覆盖会丢当天新数据。

---

## 9. 演练记录（P1-4 验收）

### 9.1 本次沙箱演练（脚本机制）

| 项目 | 内容 |
| --- | --- |
| 日期 | 2026-12-19 |
| 环境 | Linux 沙箱，Python 3.13.5 / SQLite 3.46.1；**非运行机生产库** |
| 演练库 | 按仓库模型建表，5 账户 × 410 天，858,950 行 / 322.3 MB |
| 冻结 | `archive_db.py freeze --cutover 2026-08-01`，11.2 秒，生成只读归档 + manifest |
| 校验 | `archive_db.py verify`，5.3 秒，57 张表行数 + 5 项金额汇总 + sha256 全部一致 |
| 恢复读取 | `archive_db.py restore-read`，5.9 秒，只读副本可查，生产库未覆盖 |
| WAL 验证（小库） | WAL 模式持有活动连接时写入 1 行并提交，随后冻结；归档总行数由 41,900 变为 41,901（含该行），证明在线备份包含已提交 WAL 内容 |
| 结论 | 脚本机制通过；**生产行数与容量需在运行机按第 6.2 节重跑并回填** |

### 9.2 运行机演练回填（执行人填写）

| 步骤 | 命令 | 预期 | 实际 | 执行人 / 时间 |
| --- | --- | --- | --- | --- |
| 备份 | `backup-db.ps1` | `_最新备份.json` status=ok | | |
| 冻结 | `freeze-archive.ps1 -Action Freeze` | 生成只读归档 + manifest | | |
| 校验 | `freeze-archive.ps1 -Action Verify` | `verify.json` result=pass | | |
| 恢复读取 | `freeze-archive.ps1 -Action RestoreRead` | 只读副本可查 | | |
| 容量 | `freeze-archive.ps1 -Action Estimate -Copies 8` | 输出单份/上限 | | |
| 回填发布单 | `docs\ops-release-checklist.md` 第 6 节 | 容量已填写 | | |

**验收结论**：`[ ] 通过` / `[ ] 未通过`，未通过原因：____________________

---

## 10. 已知限制

1. 沙箱演练库是**按模型生成的模拟数据**，不等于运行机真实行数；生产数据必须按第 6.2 节实测。
2. SQLite `dbstat` 在部分编译选项下不可用；此时 manifest 的 `tables[].bytes` 为 0 或 `summary.bytes=null`，容量以归档文件实际大小为准。
3. 冷备是整库快照，包含切换后新数据；它不是「仅全域行」的子库，查询历史时请带 `stat_date < '2026-08-01'` 条件。
4. `prune` 只保护最早一份；若切换日快照不在 `ArchiveRoot` 下（例如已移到离线介质），请先确认再执行清理。
5. 本次未修改 `backend/app`、`frontend/src` 与 `backend/.env.example`；env 样例由后端维护。
