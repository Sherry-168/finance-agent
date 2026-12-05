# 记账助手 · 账单识别放开 + 四项对话能力 — Product Requirements Document

## Overview
- **Summary**：放开拍照/相册录入，使其能识别「支付记录列表 / 电商订单列表」（不再局限于小票），并自动分类入账、对退款/待使用等不确定账单提醒确认；同时新增四项能力：对话改账+撤销最近一笔、退款关联原账、AA/报销待收与核销、常用账目模板。
- **Purpose**：解决实测中只能识别小票、与用户真实截图场景（微信账单、拼多多/美团/抖音订单）脱节的问题；补齐高频记账操作，提升答辩可演示性与辨识度。
- **Target Users**：个人记账用户（桌面端 7860 / 手机端 7861）。

## Goals
- G1：拍照/相册上传图2（微信账单）、图3（拼多多订单）、图4（抖音/美团订单含退款/待使用）后，能正确抽取出每一笔交易并区分收支方向。
- G2：识别出的支出自动分类入账；收入/退款/转账/待确认条目不被静默记错，而是以确认卡形式提醒用户确认。
- G3：用户可用自然语言「刚才那笔打车改成 28 元」「撤销刚才那笔咖啡」修改或撤销最近一笔，多笔匹配时可选择。
- G4：用户可记录退款并关联到原消费，账目显示已退金额与净支出（第一版仅同月）。
- G5：用户可通过对话或在支出上标记来记录垫付/分摊与待收，收到转账后核销，账本显示自己实际花费与未收回金额。
- G6：用户可把通勤/早餐/停车等存为模板，一点自动带出字段、日期默认当天，确认前可改。

## Non-Goals
- 图1 第5项「账户、收入与转账」的完整账户模块（账户表、账户余额、账户间转账统计）不在本期范围；本期仅让 records 能存 direction=income/refund/transfer 以支撑识别与退款，不做账户余额管理。
- 跨月退款的统计与预算影响规则（仅做同月，跨月给出友好提示）。
- OCR 引擎的训练、替换或自建（仅改 prompt/schema/解析规则，引擎用现有视觉模型）。
- 公网多用户部署、权限体系。

## Background & Context
代码调研证据（当前全链路按「支出小票」设计，是只识别小票的根因）：
- [app/adapters/receipt.py L58-65](file:///c:/Users/20114/Desktop/temp_20261204_01/repo/app/adapters/receipt.py#L58-L65) `_PROMPT` 写死「你是小票识别器。请识别图片里的每一笔消费」，输出字段只有 amount/category/merchant/occurred_at/note，category 限定 8 类支出；L161 Dify 路径同样限定。
- [app/services/draft.py L42/L157](file:///c:/Users/20114/Desktop/temp_20261204_01/repo/app/services/draft.py#L42) 明确「只支持记录支出，收入、退款和账户转存不会记为消费」。
- [db/schema.sql records](file:///c:/Users/20114/Desktop/temp_20261204_01/repo/db/schema.sql#L19-L31) 只有支出字段，`amount_cents CHECK(>0)`，无方向/状态/账户/退款关联/软删除/AA 字段。
- [db/dao.py init_db](file:///c:/Users/20114/Desktop/temp_20261204_01/repo/db/dao.py#L93-L99) 只跑 `CREATE TABLE IF NOT EXISTS`，**无迁移机制**。
- [app/routers/agent.py](file:///c:/Users/20114/Desktop/temp_20261204_01/repo/app/routers/agent.py) 意图路由只有 reject/budget/alert/query/record，无 modify/undo/refund/aa/template。
- [app/routers/records.py L213/245](file:///c:/Users/20114/Desktop/temp_20261204_01/repo/app/routers/records.py#L210-L254) 已有单条记录 PUT/DELETE API（物理删除），可复用。
- 环境现状：无运行时 `.env`、无 `data/` 库；venv 未装 rapidocr；**用户自备视觉模型 Key** 用于问题一验证。

## Functional Requirements

### 数据层（共享基础）
- **FR-DATA-1**：`records` 表新增列 `direction`(TEXT 默认 `expense`，取值 expense/income/refund/transfer)、`status`(TEXT 可空)、`account`(TEXT 可空)、`refund_of`(INTEGER 可空，关联原记录 id)、`deleted`(INTEGER 默认 0，软删除)、`aa_total_cents`/`aa_my_share_cents`/`aa_receivable_cents`/`aa_settled_cents`(INTEGER 默认 0)、`aa_debtor`(TEXT 可空)、`aa_status`(TEXT 默认 `none`，取值 none/open/partial/settled)。
- **FR-DATA-2**：新增 `templates` 表（user_id, name, category, merchant, amount_cents, note），用户级。
- **FR-DATA-3**：`init_db` 引入幂等迁移：启动时检查 `records` 缺哪些列，用 `ALTER TABLE ADD COLUMN` 补齐；旧记录 direction 默认 expense、deleted 默认 0，历史数据不丢、不改。
- **FR-DATA-4**：所有记录查询/统计默认过滤 `deleted=0`；软删除记录不参与消费统计。

### 问题一：账单识别放开
- **FR-OCR-1**：`_PROMPT` 与 Dify 输入文案改写为「账单识别器」，明确支持三类图：小票、支付记录列表（微信/支付宝账单）、电商订单列表（拼多多/美团/抖音）；要求一笔交易一条 item。
- **FR-OCR-2**：识别输出 schema 在原字段基础上增加 `direction`、`status`、`account`，并定义取值与规则（见 AC）。
- **FR-OCR-3**：`parser.normalize_many` 按 direction 分流：expense→支出草稿、income→收入草稿、refund→退款草稿、transfer→转账草稿；不再丢弃无「消费金额」的收入行。
- **FR-OCR-4**：`draft` 服务放开「只支持支出」的 reject，支持 expense/income/refund/transfer 四种草稿类型。
- **FR-OCR-5**：对 `status ∈ {pending, refunded, cancelled, unknown}` 或 `direction ∈ {refund, transfer}` 的条目，生成草稿时降低 confidence 并附带提醒文案，确认卡高亮展示。
- **FR-OCR-6**：统计层 `logic/stats` 只把 `direction=expense AND deleted=0` 计入消费支出；refund 若关联原单则冲减对应类别净支出。
- **FR-OCR-7**：前端确认卡渲染 direction/status/account 与提醒文案；多笔拆单勾选流程不变。
- **FR-OCR-8**：OCR 失败/无结果的降级文案去掉「小票」限定，改为通用「账单/图片」表述。

### 图1-1：对话改账 + 撤销最近一笔
- **FR-EDIT-1**：agent 意图路由新增 `modify`（改账）与 `undo`（撤销）意图，能解析「刚才那笔打车改成 28 元」「撤销刚才那笔咖啡」。
- **FR-EDIT-2**：改账时按「最近 N 笔 / 同商户 / 当天」匹配候选流水；匹配到多条时返回候选让用户选（确认卡/列表），并展示修改前后字段差异。
- **FR-EDIT-3**：用户确认后调用已有 PUT 接口执行修改；金额/类别/商户/日期/备注均可改。
- **FR-EDIT-4**：撤销对最近一笔（或选中的一笔）做软删除（`deleted=1`），不物理删除；提供恢复入口（同会话内或记录列表）。
- **FR-EDIT-5**：软删除记录从列表与统计中消失；恢复后重新出现。

### 图1-2：退款关联原账（仅同月）
- **FR-REFUND-1**：对话/输入「退了 100」「买衣服退了 100」时，列出同月最近消费候选，用户选原单确认。
- **FR-REFUND-2**：生成一条 `direction=refund` 记录，`refund_of` 指向原消费 id，金额为退款额；原消费记录金额不变。
- **FR-REFUND-3**：统计与展示原类别时显示「已退 X / 净支出 = 原支出 − 已退」。
- **FR-REFUND-4**：跨月退款不执行关联，给出友好提示（「跨月退款暂不支持自动关联，可先单独记一笔退款」）。

### 图1-3：AA/报销待收与核销（对话 + 记录标记双入口）
- **FR-AA-1**：对话入口：解析「我垫了 120，我承担 40，还有 80 待收」生成一笔 direction=expense 记录并附带 AA 字段（aa_total=120, aa_my_share=40, aa_receivable=80, aa_status=open, aa_debtor 可选）。
- **FR-AA-2**：记录入口：在一笔已有支出上标记「这是垫付」并填本人承担额，生成/更新 AA 待收字段。
- **FR-AA-3**：核销：对话「收到 80」或按钮操作，把对应待收的 aa_settled 增加、aa_status 更新（partial/settled）。
- **FR-AA-4**：统计/展示：个人实际支出 = aa_my_share 之和（对垫付记录）；待收余额 = Σ(aa_receivable − aa_settled)；列表区分「垫付/待收/已核销」。
- **FR-AA-5**：AA 字段不影响普通消费统计（非垫付记录 aa_status=none，统计按原口径）。

### 图1-4：常用账目模板
- **FR-TPL-1**：模板表支持用户级增删改查；模板字段：name/category/merchant/amount_cents/note（不含日期，使用时默认当天）。
- **FR-TPL-2**：桌面录入区与手机输入框旁提供模板入口，列出当前用户模板；点击一个模板自动填充字段到草稿，日期默认当天，确认前可修改，走现有确认卡入库。
- **FR-TPL-3**：模板管理（新增/编辑/删除）入口可用。

## Non-Functional Requirements
- **NFR-1**：数据库迁移幂等、不丢历史数据，旧记录自动获得默认值（direction=expense, deleted=0）。
- **NFR-2**：现有 pytest 测试套件全部继续通过；新增能力有对应单元/接口测试。
- **NFR-3**：OCR 无引擎或识别失败时降级路径不抛 500，前端能拿到可读提示。
- **NFR-4**：前端 CSS 改动需重启 Gradio 生效（已知约束）。
- **NFR-5**：改动向后兼容现有前端契约（确认卡结构增量加字段，不破坏旧字段）。

## Constraints
- **Technical**：SQLite `ALTER TABLE` 仅支持加列（不改列类型/约束），故 `amount_cents CHECK(>0)` 保持不变，收入/退款金额用正数存、靠 `direction` 区分方向；Gradio 页面 CSS 内联，改动需重启进程；`main` 分支受保护需走 PR。
- **Business**：第一版退款仅同月；不做账户余额管理。
- **Dependencies**：问题一端到端验证依赖用户提供视觉模型 Key（`VISION_API_KEY` + `OCR_PROVIDER=api`，或 Dify）；后端服务运行在 127.0.0.1:8000、前端 7860/7861。

## Assumptions
- A1：退款关联原单的交互采用「列出同月最近消费候选 → 用户选 → 确认」（用户未明确勾选此交互项，按此假设，审批时可修正）。
- A2：AA 字段直接加在 `records` 表（不新建关联表），v1 够用且查询简单。
- A3：模板为用户级、无数量上限（v1）。
- A4：撤销的恢复入口放在「同会话提示」与记录列表的筛选里，不单独做页面。

## Acceptance Criteria

### AC-1：识别支持支付记录列表（图2 类）
- **Type**: `rule`
- **Given**: 上传一张微信账单截图（含支出与收入/转账行，如图2）
- **When**: 调用 `/records/ocr`
- **Then**: 返回的 drafts 中，支出行 direction=expense 且有金额/商户/时间；收入行（如红包 +22.76）direction=income、转账行 direction=transfer，均不被丢弃
- **Pass Condition**: 支出行被正确抽取且方向标记正确；收入/转账行存在于返回中且 direction 不为 expense
- **Evidence**: 用图2 图片调用接口的响应 JSON（在视觉 Key 配置后），或单元测试构造模型返回断言 normalize/draft 分流

### AC-2：识别支持电商订单列表与状态（图3、图4 类）
- **Type**: `rule`
- **Given**: 上传拼多多/美团订单列表截图（含「交易完成」「待使用」「退款成功」，如图3/图4）
- **When**: 调用 `/records/ocr`
- **Then**: 每笔订单抽成一条 item，含 direction 与 status；「退款成功」标 direction=refund/status=refunded；「待使用」标 status=pending
- **Pass Condition**: 退款订单的 direction/refund 标记正确；待使用订单 status=pending 且草稿 confidence 降低并带提醒
- **Evidence**: 图3/图4 调用响应，或单测断言 status 分流与提醒文案

### AC-3：不确定账单提醒确认
- **Type**: `rule`
- **Given**: OCR 返回含 pending/refunded 条目的 items
- **When**: 走 normalize_many → build_draft
- **Then**: 对应草稿含提醒文案且前端确认卡高亮展示，用户可选择跳过或确认
- **Pass Condition**: pending/refunded 草稿的 `clarify_question`/提醒字段非空，确认卡渲染出提醒
- **Evidence**: 单元测试 + 前端截图

### AC-4：统计口径正确
- **Type**: `rule`
- **Given**: 库中存在 expense、income、refund（关联原单）、软删除记录
- **When**: 调用统计接口
- **Then**: 消费支出只含 direction=expense AND deleted=0；关联退款冲减原类别净支出；income/transfer/软删除不计入消费
- **Pass Condition**: 各方向金额在统计中归属正确，净支出 = expense − 同类别关联 refund
- **Evidence**: 单元测试构造多方向记录断言 stats 输出

### AC-5：对话改账
- **Type**: `rule`
- **Given**: 存在一笔「打车 32 元」记录
- **When**: 对话输入「刚才那笔打车改成 28 元」
- **Then**: 匹配到该记录，展示修改前后差异，用户确认后记录金额变为 28 元
- **Pass Condition**: 记录金额更新成功，列表与统计同步
- **Evidence**: 接口/单元测试断言 modify 意图命中、PUT 执行、差异展示

### AC-6：对话撤销（软删除，可恢复）
- **Type**: `rule`
- **Given**: 存在最近一笔记录
- **When**: 对话输入「撤销刚才那笔」
- **Then**: 该记录 deleted=1，从列表与统计消失；同会话可恢复，恢复后 deleted=0 重新出现
- **Pass Condition**: 软删除后查询/统计不含该记录，恢复后含
- **Evidence**: 单元测试断言软删除与恢复

### AC-7：退款关联原账（同月）
- **Type**: `rule`
- **Given**: 同月有一笔消费 399 元
- **When**: 对话「退了 100」并选中该原单确认
- **Then**: 新增一条 direction=refund、refund_of 指向原单、金额 100 的记录；原单金额不变；该类别净支出显示 299
- **Pass Condition**: 退款记录生成且关联正确，净支出计算正确
- **Evidence**: 单元测试断言 refund 记录与 stats 净支出

### AC-8：跨月退款拒绝关联
- **Type**: `rule`
- **Given**: 原消费在上月
- **When**: 本月对话「退了 100」
- **Then**: 不生成关联退款，返回跨月暂不支持的提示
- **Pass Condition**: 无 refund_of 记录生成，返回友好提示文案
- **Evidence**: 单元测试

### AC-9：AA 对话记账与待收
- **Type**: `rule`
- **Given**: 无
- **When**: 对话「我垫了 120，我承担 40，还有 80 待收」
- **Then**: 生成一笔支出 120 记录，aa_total=120、aa_my_share=40、aa_receivable=80、aa_status=open
- **Pass Condition**: AA 字段写入正确
- **Evidence**: 单元测试断言记录字段

### AC-10：AA 核销与待收余额
- **Type**: `rule`
- **Given**: 存在一笔 aa_receivable=80、aa_settled=0 的待收
- **When**: 核销 80
- **Then**: aa_settled=80、aa_status=settled；待收余额变为 0
- **Pass Condition**: 核销后待收余额为 0，状态正确
- **Evidence**: 单元测试断言核销与余额统计

### AC-11：AA 记录标记入口
- **Type**: `rule`
- **Given**: 存在一笔普通支出
- **When**: 在该记录上标记「垫付」并填本人承担额
- **Then**: 该记录 AA 字段更新为 open 待收
- **Pass Condition**: 记录 AA 字段写入正确
- **Evidence**: 接口测试

### AC-12：常用账目模板
- **Type**: `rule`
- **Given**: 用户创建了「通勤·地铁·6 元」模板
- **When**: 点击该模板
- **Then**: 生成草稿，category/merchant/amount 自动填充，occurred_at 默认当天，确认卡可改可入库
- **Pass Condition**: 模板填充正确，入库成功
- **Evidence**: 接口 + 前端截图

### AC-13：迁移与向后兼容
- **Type**: `rule`
- **Given**: 一个含旧记录（无新列）的 finance.db
- **When**: 启动后端触发 init_db
- **Then**: 新列被补齐，旧记录 direction=expense/deleted=0，旧记录可正常查询且原值不变
- **Pass Condition**: 迁移幂等可重复执行；旧数据不丢不改
- **Evidence**: 单元测试用旧 schema 库断言迁移后查询正常

### AC-14：现有测试不回归
- **Type**: `rule`
- **Given**: 改动完成
- **When**: 运行 `pytest`
- **Then**: 原有用例全部通过，新增用例通过
- **Pass Condition**: pytest exit 0
- **Evidence**: pytest 输出

### AC-15：识别准确率（图2-4 真实图）
- **Type**: `rubric`
- **Dimension**: 对图2/图3/图4 真实截图的交易抽取完整率与方向/状态标注正确率
- **Scale**: 1-5
- **Anchors**: 1 = 大部分交易抽不出或方向全错；3 = 支出能抽出但收入/退款/状态常错或漏；5 = 三类图的交易基本都抽出，方向与状态标注基本正确，不确定项能提醒
- **Pass Threshold**: >= 4
- **Evidence**: 用用户提供的图2-4 在配置视觉 Key 后实跑 `/records/ocr`，人工核对返回 drafts

## Open Questions
- [ ] 退款选原单的交互是否确认为「列候选 → 选 → 确认」（Assumption A1）？
- [ ] 视觉模型 Key 何时提供（影响 AC-1/AC-2/AC-15 的端到端验证时间）？
- [ ] 模板是否需要数量上限（Assumption A3 假定无上限）？
