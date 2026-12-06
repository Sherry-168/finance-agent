# 前后端接口契约 (v1.4)

> 维护：史雅萱（后端）、林丹苗（前端）
> 冻结日期：2026-11-16（v1.2 增量：2026-11-25；v1.3 兼容增量：2026-12-04；v1.4 兼容增量：2026-12-05）
> 变更原则：本文件为**唯一契约来源**，任何字段变更必须先改本文件并在群内公告，再改代码。
> 实现状态标记：`【已实现】` / `【待修正】`（代码与本文不一致）/ `【待实现】`

## 0. 变更记录

| 版本 | 日期 | 变更内容 |
|---|---|---|
| v1.0 | 2026-11-15 | 初版：parse / records(POST) / query / health |
| v1.1 | 2026-11-16 | `/records/parse` 改为草稿包装结构（`draft_id`/`fields`/`confidence`/`missing_fields`/`clarify_question`），入参增加 `session_id`；`/query` 增加 `table`、`slots`；补全明细 CRUD、统计、预算、类别、演示数据接口定义 |
| v1.2 | 2026-11-25 | 第二周增量：新增 `POST /voice`（语音录入，§12）与 `GET /alerts`（主动提醒横幅，§11）；`POST /records/ocr` 由占位升级为多笔 `drafts[]` 实现；错误码新增 `2003`；`POST /records` 响应新增 `unread_alerts`；`/alerts` 支持已读关闭 |
| v1.3 | 2026-12-04 | 向后兼容增量：`GET /alerts` 新增可选参数 `filter_month`（只过滤返回项，`month` 仍只控制扫描）；`POST /records` 新增可选 `session_id`（确认成功后清理该会话的多轮上下文）；`/query` 的 `slots` 新增 `time_inferred`（时间词未识别、兜底本月时为 `true`） |
| v1.4 | 2026-12-05 | 审计修复（后端行为，前端解包逻辑不变）：① 失败响应不再一律 HTTP 200，按业务码映射 4xx/5xx 并带 `X-Error-Code` 响应头；② 新增错误码 `1003`（未登录/会话过期，HTTP 401）；③ 新增 `§14 本地演示登录`；④ `/auth/me` 只认 `Authorization: Bearer`，不再接受 `?token=`；⑤ 金额/预算入参上限收紧到 1000 万元；⑥ Excel 导入支持账本自定义类别，未知类别降级「其他」并在 `warnings` 提示 |

## 1. 基础规范

- Base URL：`http://localhost:8000/api/v1`（容器内可通过 `API_BASE_URL` 环境变量覆盖）
- 除 OCR 上传（`multipart/form-data`）外，均为 `application/json`
- 统一响应包装：

```json
{ "code": 0, "message": "ok", "data": { } }
```

- 错误码：

| code | 含义 | HTTP 状态码 |
|---|---|---|
| 0 | 成功 | 200 |
| 1001 | 参数错误 | 422 |
| 1002 | 资源不存在 | 404 |
| 1003 | 未登录 / 会话无效或已过期 | 401 |
| 2001 | LLM 调用失败 | 502 |
| 2002 | OCR 失败 | 422 |
| 2003 | 语音识别失败（ASR 未配置 / 云端异常 / 没听清，提示改用文本输入） | 422 |

- **HTTP 状态码与业务码并存（v1.4 起）**：失败响应的 HTTP 状态码按上表映射，body 仍是 `{code, message, data}`，并附带 `X-Error-Code: <code>` 响应头。前端**仍然只按 `code` 解包**，不需要同时判断 HTTP 码；负载均衡 / APM / 网关因此能按 HTTP 码区分成功与失败（此前一律 200，404 与正常请求无法区分）。
- 前端统一解包：`code != 0` 时以提示气泡展示 `message`，不允许散落到各页面单独判断。
- 金额 `amount`：浮点数，**统一记正数支出**，前端展示加 `¥`；单位换算（「3k」「三十二块」）由后端完成。
- **金额上限**：单笔流水与单月预算的 `amount` 上限为 **10,000,000 元**（1000 万元），超出回 `1001`；下限 0.01 元。
- **金额单位（重要）**：对外接口统一使用**元**（浮点，保留两位小数）。后端/数据库内部可用「分」（整数）存储，但**必须在返回前转换为元**；入库接口（`POST /records`、`PUT /records/{id}`）接收的也是元。前端不做任何单位换算，只做 `¥` 与千分位格式化。
- 占比/使用率 `ratio`、`used_ratio`：0~1 小数（0.83 表示 83%），与金额单位无关。
- 时间 `occurred_at`：`YYYY-MM-DD`；需要时分的场景（小票）允许 `YYYY-MM-DD HH:MM`，前端按原样展示。
- 类别 `category`：固定 8 类之一，或账本里已保存的自定义类别；无法识别时落 `其他`。

## 2. 记账相关

### 2.1 自然语言解析为草稿 `【已实现】`

**POST** `/records/parse`（**不入库**，只返回草稿）

```json
// 请求
{ "text": "昨天打车32块", "session_id": "s_abc123" }

// 响应
{ "code": 0, "message": "ok", "data": {
    "draft_id": "d_001",
    "fields": {
      "amount": 32.0,
      "category": "交通",
      "merchant": null,
      "occurred_at": "2026-11-14",
      "note": null
    },
    "confidence": 0.95,
    "missing_fields": [],
    "clarify_question": null,
    "parser_engine": "rules"
} }
```

约定：

- `clarify_question` 非空时，前端**只渲染 AI 反问气泡，不渲染确认卡**；用户补充后携带同一 `session_id` 继续请求，槽位齐全时该字段返回 `null` 并给出草稿。
- `parser_engine` 为本轮实际采用的解析引擎，取值 `rules`、`dify` 或 `openai`。本轮使用规则兜底时返回 `rules`。
- `missing_fields` 取值集合：`amount` / `category` / `occurred_at`（可扩展 `merchant`、`note`）。
- `confidence` 为 0~1 浮点数，前端展示为百分比。
- `draft_id` 用于确认入库时回溯草稿。

**多轮追问（v1.2 起真正生效）**

同一个 `session_id` 连续说话就是多轮补全，后端会把未完成的槽位存进 `sessions` 表：

```text
用户：打车                     → 缺 amount/occurred_at，反问金额
用户：32 块                    → 金额并上去，类别沿用「交通」，反问日期
用户：昨天                     → 日期补齐，直接出确认卡
```

约定：

- 会话里有未完成的账时，**纯补充的一句不会被判成"非记账输入"**（否则「昨天」这种两字回复会被拒）；
- 新说到的字段覆盖旧值（支持「不对，是 35 块」这种更正），没说的沿用上一轮；
- 分类器兜底出来的「其他」不会覆盖上一轮已确定的类别；
- 补齐后会话立即清空，下一句不会被拼进已入库的那笔；
- 上下文超过 `SESSION_TTL_MINUTES`（默认 60 分钟）自动丢弃；
- 用户说「算了 / 取消 / 不记了」清空上下文并回一句引导；
- 不带 `session_id` 的调用方行为不变（单句解析，不留上下文）。

### 2.2 确认入库 `【已实现】`

**POST** `/records`

```json
// 请求（可带用户在确认卡上的修正值）
{
  "amount": 32.0,
  "category": "交通",
  "merchant": null,
  "occurred_at": "2026-11-14",
  "note": null,
  "raw_text": "昨天打车32块"
}

// 响应
{ "code": 0, "message": "ok", "data": { "id": 101, "confirmed": 1, "unread_alerts": 1 } }
```

- `amount` / `category` / `occurred_at` / `raw_text` **必填**；`merchant` / `note` 可空。
- 可选透传 `draft_id`、`source`（`text`/`ocr`/`voice`/`manual`/`demo`），`source` 会写入 `records.source`。
- 可选透传 `session_id`（v1.3）：确认成功后清掉该会话里未完成的多轮草稿，避免下一句被并进这笔旧账。
- 每张草稿使用独立的 `draft_id`。同一用户重试确认时沿用该 ID 和相同内容，返回首次写入的流水 ID。改动已确认的草稿内容或重试已删除的流水会返回业务码 1001；修正已入账流水请走修改接口。不传草稿 ID 时，每次提交均新建流水。
- `unread_alerts`（v1.2 新增）：入库后后端自动扫过预算 / 异常巡检，这里直接回最新未读数，
  前端确认成功后即可点亮顶部横幅，不必等下一次轮询。

### 2.3 小票 OCR（多笔拆单）`【已实现】`

**POST** `/records/ocr`，`multipart/form-data`，字段名 `file`（png / jpg / webp，≤ `MAX_UPLOAD_MB`）。

```json
{ "code": 0, "message": "ok", "data": {
    "drafts": [ { "draft_id": "d_002",
      "fields": { "amount": 45.5, "category": "餐饮", "merchant": "瑞幸咖啡",
                  "occurred_at": "2026-11-14 14:30", "note": null },
      "confidence": 0.88, "missing_fields": [], "clarify_question": null } ],
    "ocr_engine": "vision_api",
    "raw_text": "..."
} }
```

- 长截图 / 多商品小票返回多条 `drafts`，每笔一张确认卡，用户可勾选部分逐条调 `POST /records`。
- 识别不到金额的行（合计 / 优惠 / 找零）会被丢弃，不会生成空确认卡。
- `ocr_engine`：`vision_api`（视觉模型）/ `dify`（Dify 多模态工作流）/ `mock`（离线演示固定样例）。
- 引擎未配置或识别失败返回 `2002`；失败时 `data.raw_text` 尽可能带回原文，前端可引导用户复制到文本框继续记账。
- 没有云端 Key 的演示环境可设 `OCR_PROVIDER=mock`：不联网、返回固定两笔样例（商户名带 `MOCK_OCR` 前缀），
  `ocr_engine=mock` 会如实标注，链路（勾选 → 逐条入库）可完整走完。

### 2.4 明细列表 `【已实现】`

**GET** `/records?start=&end=&category=&page=&size=`

- `start` / `end`：`YYYY-MM-DD`，含首尾；省略表示不限
- `category`：省略表示全部
- `page`：默认 `1`；`size`：默认 `10`，可选 `10/20/50`

```json
{ "code": 0, "message": "ok", "data": {
    "items": [ { "id": 101, "amount": 32.0, "category": "交通", "merchant": null,
                 "occurred_at": "2026-11-14", "note": null, "source": "text",
                 "confirmed": 1, "created_at": "2026-11-14 20:11:03" } ],
    "total": 128, "page": 1, "size": 10, "pages": 13
} }
```

`confirmed`：`0` 草稿 / `1` 已确认，前端表格中区分展示。

### 2.5 修正记录 `【已实现】`

**PUT** `/records/{id}`

```json
// 请求（按需传需要修改的字段）
{ "amount": 30.0, "category": "交通", "merchant": "滴滴", "occurred_at": "2026-11-14", "note": "夜间加价" }
```

响应返回更新后的记录对象；id 不存在返回 `1002`。

### 2.6 删除记录 `【已实现】`

**DELETE** `/records/{id}`

```json
{ "code": 0, "message": "ok", "data": { "deleted": true } }
```

id 不存在返回 `1002`；前端删除前需二次确认。

## 3. 自然语言查账 `【已实现】`

**POST** `/query`

```json
// 请求
{ "question": "我上个月吃饭花了多少？", "session_id": "s_abc123" }

// 响应
{ "code": 0, "message": "ok", "data": {
    "slots": { "time_range": ["2026-10-01", "2026-10-31"],
               "categories": ["餐饮"], "agg": "sum", "group_by": null },
    "answer_text": "你 10 月餐饮共支出 ¥1,286.50，共 42 笔。",
    "table": [ { "category": "餐饮", "total": 1286.5, "count": 42 } ]
} }
```

- `slots` 由 LLM 解析，`answer_text` 由后端模板拼数字生成，**LLM 不参与算数**。
- 前端只渲染 `answer_text` 与 `table`，`table` 为空时隐藏表格。
- 实现进度（2026-11-18）：槽位抽取（`logic/query_parser.extract_slots`）+ 真实聚合已接入，`answer_text` 与 `table` 均由数据库计算得出；LLM 不参与算数，仅在有 Key 时辅助解析。

**支持的问法（v1.2 扩展，全部为规则 + SQL，无需模型 Key）**

| 问法 | `slots.agg` | 说明 |
|---|---|---|
| 「这个月餐饮花了多少」 | `sum` | 指定类别汇总 |
| 「这个月哪类花得最多 / 最少」 | `top` | `group_by=category`，`order=asc` 表示最少 |
| 「这个月哪天花得最多」 | `top` | `group_by=date`，按天排行 |
| 「花得最多的前 3 类」 | `top` | `limit=3`，支持「前三 / top5」 |
| 「最近 7 天支出趋势」 | `trend` | 逐日汇总，给出最高的一天 |
| 「这个月比上个月多花多少」 | `compare` | 返回本月 / 上月两组，含差额与百分比 |

`slots` 新增字段：`order`（`desc`/`asc`）、`limit`（`int|null`）、`compare_expr` / `compare_start` / `compare_end`（环比基准）。
环比时 `time_range` 仍是**当前周期**，基准区间单独放在 `compare_start` / `compare_end`。
`time_inferred`（v1.3）：句子里没有明确时间词、后端兜底成「本月」时为 `true`，前端可据此提示用户补一句时间。

## 4. 统计 `【已实现】`

### 4.1 月度概览

**GET** `/stats/summary?month=2026-11`

```json
{ "code": 0, "message": "ok", "data": {
    "month": "2026-11", "total": 3280.5, "count": 46, "daily_avg": 218.7 } }
```

`daily_avg` = 总额 ÷ 当月已过天数，由后端计算。

### 4.2 类别占比

**GET** `/stats/by-category?month=2026-11`（也支持 `start=&end=`）

```json
{ "code": 0, "message": "ok", "data": {
    "items": [ { "category": "餐饮", "total": 1286.5, "count": 42, "ratio": 0.39 } ] } }
```

### 4.3 每日趋势

**GET** `/stats/trend?days=30`

```json
{ "code": 0, "message": "ok", "data": {
    "items": [ { "date": "2026-11-01", "total": 128.0, "count": 3 } ] } }
```

统计口径：**仅统计 `confirmed=1`** 的记录，草稿不计入。

## 5. 预算 `【已实现】`

### 5.1 设定预算

**POST** `/budgets`

```json
// 请求（category 为 null 表示总额预算）
{ "month": "2026-11", "category": "餐饮", "amount": 1500 }

// 响应
{ "code": 0, "message": "ok", "data": { "id": 7, "month": "2026-11", "category": "餐饮", "amount": 1500 } }
```

### 5.2 查询预算

**GET** `/budgets?month=2026-11`

```json
{ "code": 0, "message": "ok", "data": {
    "items": [ { "id": 7, "month": "2026-11", "category": "餐饮", "amount": 1500 } ] } }
```

### 5.3 预算预警

**GET** `/budgets/alerts?month=2026-11`

```json
{ "code": 0, "message": "ok", "data": {
    "items": [ { "category": "餐饮", "amount": 1500, "used": 1240,
                 "used_ratio": 0.83, "status": "warning" } ] } }
```

- `status`：`normal` / `warning`（`used_ratio` ≥ 0.8）/ `over`（`used_ratio` ≥ 1.0），判断由后端完成。
- `category` 为 `null` 表示总预算项。

## 6. 类别枚举 `【已实现】`

**GET** `/categories`

```json
{ "code": 0, "message": "ok", "data": { "items": ["餐饮", "交通", "购物", "居住", "娱乐", "医疗", "教育", "其他"] } }
```

## 7. 演示数据 `【已实现】`

**POST** `/demo/load`

```json
{ "code": 0, "message": "ok", "data": { "records": 60, "months": 2, "receipts": 0 } }
```

**POST** `/demo/reset`

仅清空独立 `demo_ledger` 中的流水、预算与提醒。个人账本不受加载和重置影响；旧版本写入个人账本的数据保守保留。

```json
{ "code": 0, "message": "ok", "data": {
    "deleted_records": 60, "deleted_budgets": 4, "deleted_notifications": 2 } }
```

> `deleted_notifications`：只统计已删除的演示所属提醒；个人提醒及已读状态保留。
加载和重置使用独立的 `demo_ledger`。旧版本已经写入个人账本的流水及预算会保留。

**GET** `/demo/preview`

返回演示账本的 `monthly_totals`、最近十笔 `recent_records`、`budget_month` 和 `budgets`，金额单位为元。预算按样例的最近一个月展示，包含使用量、额度及提醒。

## 8. 健康检查 `【已实现】`

**GET** `/health`

```json
{ "code": 0, "message": "ok", "data": "Backend is running" }
```

## 9. 实现状态总览

| 接口 | 状态 | 备注 |
|---|---|---|
| `POST /records/parse` | 已实现 | 解析接缝：`LLM_PROVIDER` 可切 `openai` / `dify`，无 Key 走规则兜底；缺金额/时间返回 `clarify_question` |
| `POST /records` | 已实现 | 真正落库，返回自增 id（`raw_text` 必填）；入库后自动扫描提醒并回 `unread_alerts` |
| `POST /query` | 已实现 | 槽位抽取 + 真实聚合；时间/类别解析不到时兜底「本月」并回显 `slots` |
| `GET /records` | 已实现 | 分页 + 时间/类别筛选，金额按「元」返回 |
| `PUT /records/{id}` | 已实现 | 只更新传入字段；不存在返回 1002 |
| `DELETE /records/{id}` | 已实现 | 物理删除；不存在返回 1002 |
| `GET /stats/summary` | 已实现 | 日均分母按当月已过天数计算（历史月取整月） |
| `GET /stats/by-category` | 已实现 | ratio 0~1 两位小数，按金额降序 |
| `GET /stats/trend` | 已实现 | days 1~90，无消费日期补 0 |
| `POST /budgets` | 已实现 | 同月同维度覆盖；非法月份/类别返回 1001 |
| `GET /budgets` | 已实现 | `category=null` 为总额预算 |
| `GET /budgets/alerts` | 已实现 | **算**出来的实时使用率（进度条用），状态由后端判定（0.8 预警 / 1.0 超支） |
| `GET /categories` | 已实现 | 直接读词典文件，不受库状态影响 |
| `POST /demo/load` | 已实现 | 幂等：已有演示数据不重复导入；同时布置 4 条演示预算 |
| `POST /demo/reset` | 已实现 | 清空演示账本的流水、预算与提醒，返回三项删除条数 |
| `POST /records/ocr` | 已实现 | 视觉模型 / Dify 多模态 → 多笔 `drafts[]`；未配置返回 2002 |
| `GET /alerts` | 已实现 | **读** notifications 表（横幅数据源），拉取时事件驱动补扫 |
| `POST /alerts/{id}/read` | 已实现 | 关闭单条横幅；重复扫描不会把它刷回未读 |
| `POST /alerts/read-all` | 已实现 | 全部关闭 |
| `POST /alerts/replay` | 已实现 | 演示专用：已读提醒一键还原为未读 |
| `POST /voice` | 已实现 | 音频 → 云端 ASR → 文本 → 草稿（可选 `auto_commit`） |
| `GET /voice/status` | 已实现 | 语音能力探测：`available` / `engine` |
| `POST /auth/code` | 已实现 | 本地演示验证码（60 秒限流、5 分钟有效）；`AUTH_DEV_CODE=0` 时不回传 |
| `POST /auth/verify` | 已实现 | 校验并消费验证码，签发 7 天会话 token（只存摘要） |
| `GET /auth/me` | 已实现 | 只认 `Authorization: Bearer`；无效/过期回 401 + 1003 |
| `POST /auth/logout` | 已实现 | 删除会话，幂等 |
| `GET /health` | 已实现 | 前后端连通性检查 |

## 10. 固定分类字典（严禁修改）

餐饮、交通、购物、居住、娱乐、医疗、教育、其他

## 11. 语音录入 `【已实现】`（第二周新增）

**POST** `/voice`，`multipart/form-data`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | 文件 | 是 | 音频（wav / mp3 / m4a / aac / ogg / webm / amr / flac），≤ `MAX_UPLOAD_MB` |
| `session_id` | 文本 | 否 | 澄清反问的会话标识，原样回显 |
| `auto_commit` | 布尔 | 否 | 默认 `false`。`true` 且槽位齐全时直接入库（演示用） |

```json
// 响应（默认只出草稿，不入库）
{ "code": 0, "message": "ok", "data": {
    "transcript": "昨天打车 32 块",
    "asr_engine": "cloud",
    "session_id": "s_abc123",
    "record_id": null,
    "draft_id": "d_f61b7f8e",
    "fields": { "amount": 32.0, "category": "交通", "merchant": null,
                "occurred_at": "2026-11-24", "note": null },
    "confidence": 0.9,
    "missing_fields": [],
    "clarify_question": null
} }
```

约定：

- `fields` / `missing_fields` / `clarify_question` 与 §2.1 **完全同构**，前端复用同一套确认卡渲染。
- `asr_engine`：`cloud`（云端转写）/ `agent`（李语琛的 `speech_to_text`）/ `mock`（离线演示）。
  `cloud` 背后支持三种协议（`ASR_PROTOCOL=chat|openai|omni`）：团队选用**阿里云百炼 `qwen3-asr-flash`**（chat 协议）；
  换智谱走 `openai`。协议选错云端返回 404，看起来像 Key 失效——用 `scripts/check_asr.py` 一条命令区分 401/404。
  `mock` 是明确的演示态，答辩时如实说明「当前未接真实 ASR」。
- `action` 字段（前端可按需读取）：
  - 不返回 / 缺省 → 正常草稿，渲染确认卡；
  - `"reject"` → 非记账 / 越界请求，只渲染 `clarify_question` 气泡；
  - `"clarify"` → `auto_commit=true` 但槽位不全，仍按反问处理；
  - `"committed"` → 已入库，此时 `record_id` 与 `confirmed=1` 有值。
- 识别失败返回 `2003`，`message` 是可直接展示的中文；前端据此提示「改用文本输入」。

**GET** `/voice/status`

```json
{ "code": 0, "message": "ok", "data": { "available": true, "engine": "cloud", "max_upload_mb": 10.0 } }
```

`available=false` 表示没配 `ASR_API_KEY`，前端应禁用录音按钮并保留文本输入作为降级方案。

## 12. 主动提醒 `【已实现】`（第二周新增）

数据来自 `notifications` 表：后端在「确认入库后」与「前端拉取时」各扫一次，
把预算警戒（≥80% 橙 / ≥100% 红）与异常巡检（单笔远超历史均值）写进去。

**GET** `/alerts?month=2026-11&unread_only=true&refresh=true`

```json
{ "code": 0, "message": "ok", "data": {
    "items": [ { "id": 1, "type": "budget_over", "category": "餐饮", "level": "danger",
                 "title": "餐饮已超支",
                 "message": "餐饮已支出 ¥120.00，超出预算 ¥100.00，请注意控制。",
                 "data": { "category": "餐饮", "limit_cents": 10000, "spent_cents": 12000,
                           "used_ratio": 1.2, "limit": 100.0, "used": 120.0, "month": "2026-11" },
                 "is_read": 0, "created_at": "2026-11-25 18:23:26" } ],
    "unread_count": 1,
    "month": "2026-11"
} }
```

- `level`：`warning`（橙）/ `danger`（红），前端只按它选颜色，不自己算阈值。
- `type`：`budget_warning` / `budget_over` / `anomaly`。
- `data` 同时提供「分」（`*_cents`）与「元」（`limit`/`used`/`amount`/`avg`）两种视图，
  前端无需换算；`data.month` 标明这条提醒属于哪个月。
- `refresh=true`（默认）会先补扫一次再返回；`refresh=false` 只读库，适合前端轮询。
- `month`（v1.0 起）只决定**扫描哪个月**，返回项仍是全部月份的历史未读；只想看某个月时传
  `filter_month=YYYY-MM`（v1.3 新增，可选），它只过滤返回项，`unread_count` 始终是全局未读数。

**POST** `/alerts/{id}/read` → `{ "id": 1, "is_read": 1, "unread_count": 0 }`，id 不存在返回 `1002`。

**POST** `/alerts/read-all` → `{ "updated": 1, "unread_count": 0 }`。

**POST** `/alerts/replay` → `{ "replayed": 1, "unread_count": 1 }`，**演示专用**：把已读提醒重置为未读。
正常业务里「关掉就不再弹」是正确行为，这个接口只为答辩现场反复演示提供出口，不要做成常规按钮。

去重口径（重要，避免「关掉又冒出来」）：同一个月里同一 `(type, category)` 只保留一行，
重复扫描只刷新文案与数字、**保留 `is_read`**；条件已消失的未读提醒会被清掉，
已读历史保留。换月后新提醒重新出现为未读。

## 13. 统一对话入口 `【已实现】`（v1.2 新增）

**POST** `/agent/chat`

之前"这句是记账还是查账"由前端关键词表判断，不含关键词的句子（如「帮我看看最近消费」）会被当成记账。
现在判断收回后端，前端只渲染：

```json
// 请求
{ "message": "有什么要提醒我的吗", "session_id": "s_1", "auto_commit": false }

// 响应
{ "code": 0, "message": "ok", "data": {
    "intent": "alert",
    "reply": "有 1 条提醒：娱乐已超支。",
    "draft": null,
    "table": [],
    "alerts": [ { "id": 1, "type": "budget_over", "level": "danger",
                  "title": "娱乐已超支", "message": "..." } ],
    "session_id": "s_1"
} }
```

| intent | 触发 | 额外字段 |
|---|---|---|
| `record` | 记账语句（默认） | `draft`（与 §2.1 同构）、`record_id`（`auto_commit=true` 时） |
| `query` | 查账问句（多少 / 哪类 / 哪天 / 趋势 / 环比…） | `reply`、`table`、`slots` |
| `budget` | 「给餐饮设 500 预算」 | `slots.month/category/amount`，**会真的写库** |
| `alert` | 「有什么要提醒我的」 | `alerts`（未读提醒列表） |
| `reject` | 借贷套现等越界请求 | `reply` 为拒绝 + 引导文案 |

约定：

- `session_id` 与 §2.1 共用，多轮补全在统一入口同样生效；
- 记账默认只出草稿，`auto_commit=true` 且槽位齐全才入库；
- 旧接口 `/records/parse`、`/query`、`/budgets` 全部保留，前端可渐进切换。

**GET** `/agent/intents`：返回支持的能力清单（前端可据此渲染引导语，不必再硬编码词表）。


### 本地 OCR 与云端降级（2026-12 功能修复）

安装 `requirements-ocr.txt` 后，`OCR_PROVIDER=local` 真实识别上传图片，返回 `ocr_engine=rapidocr`。
云端 `api`/`dify` 未配置、报错或未返回条目时可使用同一本地引擎兜底。
该请求的实际引擎随响应返回，不会把本地结果标成 `vision_api`。
本地结果保留 `raw_text`；实付/应付优先，总额与商品行不会重复生成消费。
`GET /api/v1/records/ocr/status` 返回配置可用性；这不是对图片准确率的保证。

### 双期间消费归因分析（2026-12 功能补全）

**POST** `/analysis/compare`：只读真实已确认流水，响应遵循 `{code,message,data}`。

请求示例：

```json
{"category":"餐饮","mode":"same_period","month":"2026-11","as_of":"2026-11-15"}
```

- `category`：八类之一，`null` / `全部` 表示全部。
- `mode`：`same_period`（默认，同期）或 `full_month`（完整自然月）。上月天数不足时，同期模式两期均截取相同可用天数。
- `as_of`：截止日，缺省为今天；仅指定历史 `month` 时用该月月底。两者同时指定必须属于同月。
- `session_id` / `question`：兼容前端上下文参数；实际筛选以显式类别、模式和日期为准，页面负责沿用追问条件。
- 非法日期、月份、类别或模式返回 `1001`，不降级为演示结果。

响应 `data` 包含 `category/mode/month/as_of`，`current` 与 `baseline` 各包含 `start/end/days/total/count/avg`；对外日期含首尾，金额均为元。
`difference` 为本期减基期，`count_contribution` 与 `price_contribution` 为算术分解（两者之和等于差额，不代表因果关系）。任一期无流水时，贡献为 `null`。
`merchants` 返回全部正负商户差额，每行含 `merchant/current/baseline/difference/count`（count 为本期笔数）；`evidence` 返回两期真实流水 `id/merchant/occurred_at/amount/category/period`，period 为 `本期` 或 `基期`。
所有查询限定当前账本和 `confirmed=1`，不包含其他账本或未确认草稿。数字计算复用 Python 整数分统计，不调用模型。


### OCR AA / 垫付候选金额

`POST /records/ocr` 在严格证据充分时给单笔草稿附加 `amount_options`：
`[{"label":"本人承担 28.00 元","amount":28.0,"meaning":"原文明示 2 人 AA，由代码按分计算"}]`。
条件是原文明确合计/总额/实付，且与草稿金额一致，同时存在明确 AA 人数或本人承担/支付金额。
仅“2人就餐”不会推断 AA；零人数、矛盾金额/人数、超过总额的本人份额都不生成候选。
多笔截图不把整张图片的总额错误分配到每笔草稿。

金额按整数分计算；100元分3人时给出原金额100、本人33.33、本人33.34三个候选，明确提示余1分归属需确认。
后端不自动选候选、不改变 `fields.amount`、不写账本；用户选择并确认后按已有记录接口入库。
当前只支持原文中阿拉伯数字的明确口径；复杂多人垫付与跨票据结算不推断。


## 14. 本地演示登录 `【已实现】`（v1.4 新增）

> 定位：**演示用登录**，不是生产级账号体系。验证码不走短信，默认直接回传给客户端；
> 业务数据仍记在单用户 `DEFAULT_USER_ID` 名下。上线前必须调整两个开关（见 §14.4）。

### 14.1 获取验证码

**POST** `/auth/code`

```json
// 请求
{ "phone": "13800138000" }

// 响应（AUTH_DEV_CODE=1，默认演示模式）
{ "code": 0, "message": "ok", "data": {
    "delivery": "local_demo",
    "dev_code": "482913",
    "expires_in": 300,
    "masked_phone": "138****8000"
} }
```

- 验证码 6 位数字，有效期 300 秒；同一手机号 60 秒内重复获取返回 `1001`；
- `AUTH_DEV_CODE=0` 时响应不含 `dev_code`，`delivery` 变为 `external`（需外部短信通道投递，本仓库未集成）；
- 手机号须匹配 `^1[3-9]\d{9}$`，否则 `1001`。

### 14.2 校验验证码

**POST** `/auth/verify`

```json
// 请求
{ "phone": "13800138000", "code": "482913" }

// 响应
{ "code": 0, "message": "ok", "data": {
    "token": "…43 字符 URL-safe…",
    "masked_phone": "138****8000",
    "expires_in": 604800
} }
```

- 验证码一次性：校验通过即作废；连续错误 5 次该验证码作废，需重新获取；
- 会话有效期 7 天，token 只以 SHA-256 摘要落库，服务重启 / 多 worker 后仍有效。

### 14.3 恢复会话 / 退出

**GET** `/auth/me` —— 必须带请求头，**不接受** `?token=`（URL 会进访问日志与 Referer）：

```
Authorization: Bearer <token>
```

```json
{ "code": 0, "message": "ok", "data": { "masked_phone": "138****8000" } }
```

token 缺失 / 伪造 / 过期一律 `HTTP 401` + `code=1003` + `X-Error-Code: 1003`。

**POST** `/auth/logout`，body `{ "token": "…" }`，幂等：token 不存在也返回成功。

### 14.4 两个上线开关（环境变量）

| 变量 | 默认 | 说明 |
|---|---|---|
| `AUTH_DEV_CODE` | `1` | `1` 时验证码随响应返回（本地/答辩用）；部署到公网必须设 `0`，否则任何调用方都能读到验证码并登录 |
| `AUTH_REQUIRED` | `0` | `0` 时不校验登录态（演示模式）；设 `1` 后除 `/health`、`/auth/code`、`/auth/verify`、`/auth/me` 外的 `/api/v1` 接口都要求 `Authorization: Bearer`，未登录回 401 + `1003` |

> 注意：`AUTH_REQUIRED=1` 只约束后端。前端统一请求层目前仅在 `/auth/me` 上带 token（见 `frontend/api.py::auth_me`），业务请求还没有透传 `Authorization`；开启前需先补齐前端透传，否则页面会全部 401。

## 15. 2026-12 新增接口（增量）

以下接口在 2026-12 的迭代中加入，均已接入前端：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/records/export` | 按 `start` / `end` / `category` 导出明细，返回 JSON（`data.items`）；前端「按当前筛选导出 Excel」再写成 `.xlsx` |
| GET | `/stats/insights?month=YYYY-MM` | 消费洞察：当月明细 + 商户 / 类别排行 + 每日序列 + 与上月同期的基线 |
| POST | `/records/{id}/refund` | 登记退款，需 `amount`（退款金额），关联原消费 |
| POST | `/records/{id}/undo` | 软删除（撤销），记录保留可恢复 |
| POST | `/records/{id}/restore` | 恢复已撤销记录 |
| POST | `/records/{id}/aa` | 登记 AA / 垫付，需 `my_share`（本人承担金额） |
| POST | `/records/{id}/aa/settle` | 结算待收，需 `amount` |
| GET / POST | `/templates` | 模板列表 / 创建；`POST /templates/{id}/apply` 生成草稿 |
| GET | `/voice/status` | 语音是否可用、引擎与上传上限 |

**口径**：`records.direction` 取值 `expense / income / refund / transfer`；`/stats/*`、预算与提醒只统计 `expense`，其余方向只入账、不参与消费分析。
