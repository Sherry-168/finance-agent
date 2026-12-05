# 数据库与规则设计文档（数据层 · 蔡适伶）

> 金额决策、接口字段、时间约定若变更，需在群内公告。

---

## 1. 核心约定

1. **金额存「分」整数**：存储层用 `amount_cents`（INTEGER，单位分），接口层仍用「元」。  
   换算由 DAO 完成，前端与 LLM 无感知，SQL 聚合全整数，杜绝浮点误差。
2. **LLM 不参与算术**：LLM 只输出槽位（金额原文、类别名、时间描述等），  
   单位换算（「3k」「三十二块」）、SUM/COUNT、预算比较、归因分解全部由本层代码完成。
3. **时间统一 TEXT**：格式 `YYYY-MM-DD HH:MM:SS`，字符串比较即时间比较。
4. **时间区间左闭右开 `[start, end)`**：`end` 为次日 / 下月 1 日零点，  
   避免 DATETIME 含时分秒时右闭漏掉当天记录（队长 §5.2 示例里的 `06-30` 仅作示意）。
5. **账本 = user_id**：单用户项目里 `user_id` 即账本标识——个人账本 `demo_user`
   （`DEFAULT_USER`）、演示账本 `demo_ledger`（`DEMO_LEDGER`）。
   `demo/reset` 只清演示账本，个人流水、预算、提醒保留。
6. **并发写走 WAL**：`dao.connect()` / `init_db()` 统一执行
   `journal_mode=WAL` + `busy_timeout=5000` + `synchronous=NORMAL`。
   默认的 `DELETE` journal 会锁整库，而所有路由是同步 `def`（FastAPI 丢线程池并发），
   评审现场多人同时操作或前端轮询 `/alerts` 时容易撞出 `database is locked`。
   WAL 下读写不互斥，写冲突最多排队 5 秒再报错。WAL 是**库级持久设置**，
   建库时写进文件头，之后每条连接自动生效（`:memory:` 库会保持 `memory`，属正常）。
7. **金额上限**：单笔流水与单月预算最多 10,000,000 元（`MAX_AMOUNT_YUAN`）。
   路由层由 pydantic 拦截，DAO 写入路径再由 `checked_amount_cents()` 兜一道，
   覆盖「解析后自动入库」「脚本灌数据」这些不经过路由模型的入口。

---

## 2. 表结构

SQLite，文件 `data/finance.db`（Docker 挂载卷持久化）。完整 DDL 见 `db/schema.sql`。

### records（消费记录，核心表）

| 字段           | 类型         | 说明                                           |
| ------------ | ---------- | -------------------------------------------- |
| id           | INTEGER PK | 自增                                           |
| user_id      | TEXT       | 账本标识（个人 `demo_user` / 演示 `demo_ledger`）       |
| amount_cents | INTEGER    | 金额，单位「分」，CHECK > 0                           |
| category     | TEXT       | 类别名（8 类之一）                                   |
| merchant     | TEXT       | 商户                                           |
| occurred_at  | TEXT       | 消费时间（≠ 记账时间）                                 |
| source       | TEXT       | `text` / `ocr` / `voice` / `manual` / `demo` |
| raw_text     | TEXT       | 用户原始输入 / OCR 原文                              |
| note         | TEXT       | 备注                                           |
| confirmed    | INTEGER    | 0 草稿 / 1 已确认，默认 0                            |
| created_at   | TEXT       | 记账时间                                         |

索引：`(user_id, occurred_at)`、`(user_id, category)`。
幂等确认凭据独立存于 `draft_confirmations` 表（见 §7），不占用 records 列。

### categories（类别，8 类）

| 字段       | 类型      | 说明                                    |
| -------- | ------- | ------------------------------------- |
| name     | TEXT PK | 餐饮 / 交通 / 购物 / 居住 / 娱乐 / 医疗 / 教育 / 其他 |
| keywords | TEXT    | 逗号分隔关键词，规则分类兜底用                       |

### budgets（预算）

| 字段           | 类型      | 说明             |
| ------------ | ------- | -------------- |
| user_id      | TEXT    | 账本标识           |
| category     | TEXT    | 空串 `''` 表示总预算  |
| month        | TEXT    | `YYYY-MM`      |
| amount_cents | INTEGER | 上限，单位「分」       |

联合唯一 `(user_id, category, month)`。

### sessions（会话上下文，供澄清反问）

| 字段         | 类型      | 说明            |
| ---------- | ------- | ------------- |
| session_id | TEXT PK |               |
| context    | TEXT    | JSON：待补全的草稿槽位 |
| updated_at | TEXT    |               |

### notifications（主动提醒，第二周新增）

| 字段         | 类型         | 说明                                           |
| ---------- | ---------- | -------------------------------------------- |
| id         | INTEGER PK | 自增                                           |
| user_id    | TEXT       | 账本标识                                         |
| type       | TEXT       | `budget_warning` / `budget_over` / `anomaly` |
| category   | TEXT       | 关联分类；总额预算为 NULL                              |
| level      | TEXT       | `warning`（橙）/ `danger`（红）                    |
| title      | TEXT       | 标题                                           |
| message    | TEXT       | 内容                                           |
| data       | TEXT       | JSON 附加数据（金额/`month`/ratio 等）                |
| is_read    | INTEGER    | 0 未读 / 1 已读，默认 0                             |
| created_at | TEXT       | 生成时间                                         |

索引：`(user_id, is_read, created_at)`。

### auth_codes（本地演示登录验证码，第三周新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| phone | TEXT PK | 手机号 |
| code_hash | TEXT | `sha256(phone:code)`，**不存明文验证码** |
| expires_at | REAL | 过期时间（Unix 秒） |
| attempts | INTEGER | 连续错误次数，达 5 次即作废 |
| sent_at | REAL | 用于 60 秒重发限流 |

### auth_sessions（登录会话，第三周新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| token_hash | TEXT PK | `sha256(token)`，**不存明文 token** |
| phone | TEXT | 手机号 |
| expires_at | REAL | 过期时间（默认 7 天） |
| created_at | REAL | 签发时间 |

索引：`(expires_at)`，供 `purge_expired_auth` 清理。

> 为什么落库：早期验证码/会话放在进程内存的 `dict` 里，`uvicorn --workers > 1` 时
> 验证码存在 worker A、校验请求打到 worker B 必然失败，进程重启也会丢登录态。
> 落库后多 worker / 重启行为一致；配合 §1 的 WAL 设置，写入不会互相阻塞。
> `auth_codes` / `auth_sessions` 与业务表一样由 `init_db()` 的 `CREATE TABLE IF NOT EXISTS` 幂等建表，
> 老库升级无需手工迁移。

---

## 3. 分类体系与规则词典

8 类：`餐饮 交通 购物 居住 娱乐 医疗 教育 其他`。完整词典在 `config/categories.json`，  
每类 ≥10 个关键词，初始化时写入 `categories` 表。

**分类流程（LLM 与规则的边界）**：

1. LLM 优先输出 `category`；
2. 本层 `normalize_category()` 校验是否落在 8 类内，非法 / 空 → 落「其他」；
3. LLM 失败时，`classify()` 用关键词词典兜底（命中数最多者胜，无命中 → 「其他」）。

`logic/classify.py` 提供：`known_categories()`、`is_valid_category()`、  
`normalize_category()`、`classify()`。

---

## 4. 金额处理

`logic/money.py`：

- `yuan_to_cents(amount)`：元 → 分，接受 int / float / str（`25` / `25.5` / `"25.50"`），负值抛错。
- `cents_to_yuan(cents)`：分 → 元字符串（`2550` → `"25.50"`）。

**接口层金额单位说明**（供后端/前端对齐）：所有 API 的请求/响应金额字段用「元」，  
DAO 内部一律「分」。后端在出入参边界调用上述两个函数即可。

---

## 5. 统计与预算逻辑

`logic/stats.py`（纯函数，输入 records 列表，输出统计结果）：

| 函数                 | 说明              | 对应接口                 |
| ------------------ | --------------- | -------------------- |
| `filter_by_period` | [start, end) 过滤 | —                    |
| `total_expense`    | 总支出             | —                    |
| `summary`          | 总额 / 笔数 / 日均    | `/stats/summary`     |
| `by_category`      | 分类汇总（降序）        | `/stats/by-category` |
| `category_share`   | 分类占比 %          | `/stats/by-category` |
| `trend`            | 按 day/month 趋势  | `/stats/trend`       |
| `month_over_month` | 环比              | 可选加分项                |
| `top_category`     | 前 N 分类          | —                    |
| `compare_ranges`   | 双期间日期解析        | 分析接口（第三周）             |
| `compare_periods`  | 两期差额 + 归因分解    | 分析接口（第三周）             |
| `merchant_diff`    | 商户差额汇总         | 分析接口（第三周）             |

`logic/budget.py`（纯函数）：

| 函数                              | 说明                                         |
| ------------------------------- | ------------------------------------------ |
| `check_budget(limit, spent)`    | 返回 `{status, used_ratio, ratio_percent, remaining_cents}` |
| `remind_text(category, result)` | 提醒文案                                       |

**预算状态枚举（对齐 `/budgets/alerts`）**：`normal`（<80%）、`warning`（≥80%）、`over`（≥100%）。

### 主动提醒（第二周新增，事件驱动）

`logic/anomaly.py`（异常巡检，纯函数）：

- `average_per_category(records)`：按类别算历史平均单笔金额。
- `detect_anomalies(records, history, multiplier=3.0, min_cents=10000)`：
  单笔 > 历史平均 × 3 且 > 100 元 → 判定「畸形大额消费」。阈值可调。

`logic/notify.py`（通知生成，纯函数）：

- `build_budget_notifications(alerts)`：把 `budget_alerts` 结果转通知（仅 warning/over）。
- `build_anomaly_notifications(anomalies)`：把异常结果转通知。

`db/dao.py` notifications DAO：`insert_notifications` / `list_notifications` /
`mark_notification_read` / `mark_all_unread` / `count_unread_notifications` / `clear_notifications`。

**事件驱动入口** `scan_and_notify(conn, month)`：扫描预算警戒 + 异常巡检 → 生成通知落库。
由后端在「确认入库后」与「前端拉取 /alerts 时」调用。

去重口径：业务主键 `(type, category, month)`——生成时按主键归并（同类多笔异常只留金额最大一笔）、
收敛库内历史冗余行、重复扫描原地刷新且保留 `is_read`、条件消失的未读提醒被清掉、换月后重新出现。

返回值：`{budget, anomaly, total, inserted, updated, detected_anomalies}`，
`budget/anomaly/total` 为归并后条数。

### 双期间比较与归因（第三周新增，纯函数）

`logic/stats.py` 新增：

| 函数 | 说明 |
|---|---|
| `compare_ranges(as_of, mode)` | 解析两期日期区间；`same_period` 同期 / `full_month` 整月，上月较短时两边取相同可用天数并返回实际日期 |
| `compare_periods(current, base)` | 两期金额 / 笔数 / 差额 + 归因分解（次数贡献 / 单价贡献） |
| `merchant_diff(current, base)` | 按商户汇总两期差额，未知商户单独一组，各组之和 = 总差额 |

归因口径（对齐《五人分工与验收计划》§3）：

- 次数贡献 = (本期笔数 − 基期笔数) × 基期平均单价；
- 单价贡献 = 本期笔数 × (本期平均单价 − 基期平均单价)；
- 两者之和恒等于总差额；均价用 float 保留精度，贡献 round 到分，尾差统一归入单价贡献；
- 某期无消费：`mode = new_only / removed_only`，跳过分解，`diff` 即新增/减少的实际金额；
- 基期金额为 0：`change_pct = None`。

验收样例：基期 10 笔 200 元、本期 12 笔 300 元 → 总增 100 元、次数贡献 40 元、单价贡献 60 元。

---

## 6. 查账流程（对齐 §5.2 / §9）

「我上个月吃饭花了多少？」的处理链路：

1. LLM 只解析槽位：`{"time": "上月", "categories": ["餐饮"], "agg": "sum"}`
2. `resolve_time_range("上月")` → `("2026-10-01", "2026-11-01")`（左闭右开）
3. `query_records(start, end, category="餐饮", confirmed=1)` 取数
4. `total_expense(...)` 算数 → 后端模板拼接 `answer_text`

`logic/query_parser.py` 的 `resolve_time_range()` 支持：今天 / 昨天 / 本周 / 上周 /  
本月 / 上月 / 今年 / 去年 / 近 N 天 / 近 N 月，无法识别兜底「本月」。

---

## 7. 幂等确认与账本隔离（第三周新增）

### 幂等确认（confirm_once，与史雅萱方案对齐）

幂等确认由 `db/dao.py` 的 `confirm_once(conn, record, user_id, draft_id)` 承担
（史雅萱在 main 实现，接入 `app/services/draft.py` 草稿确认流程）：

- 以 `draft_id` 为幂等键，`payload_hash`（record 序列化后的 sha256）做内容指纹，凭据存于 `draft_confirmations` 表；
- **同 draft_id 同内容** → 返回原记录 id（`is_new=False`），重试不重复入账；
- **同 draft_id 不同内容** → 抛 `ValueError`（草稿已确认，修改请走流水明细）；
- **记录已删除后迟到重试** → 抛 `ValueError`（不重新记入）；
- 写入与凭据落在同一事务（`BEGIN IMMEDIATE` 先取写锁），并发重试安全。

> 早期 `confirm_key` 草案（records 加列 + 唯一索引）在合并 main 时已被本方案取代，代码已回退。

### 演示数据来源隔离（实际路由）

- DAO 以 `user_id` 隔离个人账本与 `demo_ledger` 演示账本；启动禁止把个人账本配置为保留的演示标识。
- `/demo/load` 在事务中为演示账本加载样例及预算；`/demo/preview` 展示演示专属分月统计、近期流水和预算。
- `/demo/reset` 仅删除独立演示账本中的流水、预算及提醒。个人账本和旧版本已写入其中的数据保留。

---

## 8. 与其他模块的接口契约

- **↔ 李语琛（AI）**：完整字段契约见 §8.1。核心边界不变——8 类枚举由 `known_categories()` 注入 Prompt；
  分析类问句只解析 `类别 / 时间 / 比较对象 / 口径`，算数交给本层；歧义走 `clarify_question` 澄清、不落库。
- **↔ 史雅萱（后端）**：只调 DAO 函数，不拼 SQL。函数清单见 `db/dao.py` 顶部 docstring。  
  金额出入参用元，内部用分；确认键幂等语义见 §7；演示数据按独立账本限定清理范围。
- **↔ 林丹苗（前端）**：`/stats/*` 与 `/budgets/alerts` 返回的金额单位——统计结果内部为分，  
  后端应在返回前转元，前端展示「元」。`status` 取值 `normal/warning/over`。
- **↔ 江为（测试）**：demo CSV 字段 `date,time,description,merchant,amount,payment_method`，  
  其中 `amount` 为元，`category` 由规则词典从 `description+merchant` 推断（`scripts/load_sample.py`）。

### 主动提醒接口契约（已与 api.md §12 对齐）

- **GET `/alerts?month=&unread_only=&refresh=`**：返回 `{items, unread_count, month}`；`data` 同时给「分」和「元」两种视图。
- **POST `/alerts/{id}/read`** / **POST `/alerts/read-all`**：关闭单条 / 全部。
- **POST `/alerts/replay`**：演示专用，已读重置为未读（调 `mark_all_unread`）。
- 前端按 `level` 上色（`warning` 橙 / `danger` 红），`message` 已是成品文案，前端不换算金额。

### 消费差异分析接口（第三周，待史雅萱写入 api.md）

- 计算函数（本层交付，见 `logic/stats.py`）：`compare_ranges` / `compare_periods` / `merchant_diff`。
- 后端只读接口：校验查询范围、类别与比较口径后，用「账本内已确认流水」喂给上述函数，返回
  两期金额/笔数/差额/次数贡献/单价贡献 + 商户证据（明细与摘要共用同一套筛选条件）。
- 明细口径：按期间 + 商户取流水明细，确保「点开商户 → 看到构成金额的流水与所属期间」。

### AI 模块接口契约（李语琛 · Dify，2026-12-02 对齐）

底层引擎：Dify 云端 Workflow/Chatflow，模型 `DeepSeek-v4-pro` / `DeepSeek-flash`。以下对齐其端到端测试日志。

**① 记账输出（字段可为数组，一句话可拆多笔）**

| 字段 | 类型 | 本层处理 |
|---|---|---|
| amount | float（元） | `yuan_to_cents` 转分，Decimal 兜底浮点精度 |
| category | str | `normalize_category` 归一化，非法落「其他」 |
| merchant | str / null | 可空 |
| occurred_at | str / null | 空则兜底当前时间 |
| note | str | 备注 |
| clarify_question | str / null | 非空 = 歧义待澄清，**暂不入库**，走 sessions 澄清流程 |

**② 查账输出**：`time_range: [start, end]`（左闭右开）、`categories: [..]`、`agg: sum/trend/top/compare`、`group_by: null/category/date`。

**③ 归因分析输出**：
- `intent` 四分类：`comparison`（类别对比）/ `merchant_comparison`（商户对比）/ `detail`（看明细）/ `unknown`（非归因）。
- `time_range` 仅 `same_period` 一个值，代表「本月 vs 上月 / 本周 vs 上周」等同期对比。
- `category`：类别数组（comparison 用）；多轮追问（「那交通呢」）依赖 `conversation_id` 维持上下文。

意图 → 本层函数路由：

| intent | 本层函数 |
|---|---|
| `comparison` | `compare_ranges` + `compare_periods` |
| `merchant_comparison` | `compare_ranges` + `merchant_diff` |
| `detail` | `query_records`（明细下钻） |
| `unknown` | 不调归因函数（走记账 / 查账 / 预算常规路由） |

`same_period` 统一按「月」口径实现（本月 1 日 ~ as_of vs 上月同期），**不做「周」维度**——
验收样例与测试用例均为月维度，Dify 无需区分月 / 周。若后续要支持「本周 vs 上周」，
由后端从原始问句判断周期单位后扩展 `compare_ranges`，不动 Dify。

**④ 超支文案入参**：`category` + `ratio`（**0~100 整数**）。本层 `check_budget` 已提供 `ratio_percent` 对齐。

### 接口对齐决定（史雅萱 2026-12-02 确认）

1. **查账字段命名**：对外（接口层）统一 `time_range: [start, end]` 数组，内部（本层）保持 `start`/`end`，
   由后端在入口做一次转换；查账目前不调 Dify，直接走本层 `extract_slots` 规则解析。
2. **ratio 单位**：`ratio_percent`（0~100 整数）收口到 `check_budget` 返回值，后端喂给 Dify 直接用，不再乘 100。
3. **澄清会话**：由后端维护 `session_id` + 本层 `sessions` 表，Dify 不存状态；草稿槽位走 `save_session` / `load_session`。
4. **归因枚举**：已明确——`time_range` 仅 `same_period` 一个值，映射到本层 `compare_ranges(mode="same_period")`；`intent` 四种值（`comparison` / `merchant_comparison` / `detail` / `unknown`）的路由见 §8.1。
5. **容灾兜底**：Dify 失败一律回落本层规则兜底（`classify` + `extract_slots`），不向前端报错。

> 仍待确认：记账输出为数组（一句话多笔）时后端是否已遍历逐笔入库；
> 数组内带 `clarify_question` 的条目先走澄清、不入库。

---

## 9. 测试

```bash
python scripts/selfcheck.py      # 自检，无需 pytest
pytest -q                        # 单元测试
```

覆盖：金额换算、规则分类、查账时间解析、统计、预算、DAO 入库往返、
主动提醒归并、确认键幂等、账本隔离、迁移一致性、双期间归因分解、商户汇总。
