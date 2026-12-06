# 交付要求核对与验收记录

核对日期：2026-12-05。范围依据用户提供的六张交付要求截图；本次不新增 PPT 和“示例数据与使用说明”。现有演示数据与测试夹具仍随源码保留。

## 仓库与工程要求

- GitHub 仓库为 public，正式交付分支为 main。修改按功能拆分提交，保留完整协作历史。
- README 已覆盖项目定位、技术栈、目录、Python 版本、依赖安装、Docker 与本地启动、验证命令、团队分工及已知限制。
- [工程设计说明](engineering.md) 记录模块数据流、AI 使用约束、问题解决、未完成项及原因。
- Docker Compose 包含后端、桌面和可选手机服务，持久化路径和端口已写入 README。配置模板不含密钥。
- 源码、文档采用 UTF-8。图片在 frontend/assets，测试图片在 tests/fixtures，运行时不依赖其他人的磁盘路径。
- 已删除 13 个旧 UI 草案、重复计划、未使用样式和一次性迁移脚本。6 份旧报告迁入 history，保留为过程记录。
- 现用图片、兼容入口、业务模块和测试夹具保留。个人数据库、虚拟环境、模型缓存、编辑器配置不进入源码交付包。
- 当前跟踪文件和 663 个历史 Git blob 的疑似密钥模式检查通过。此检查覆盖常见 sk-/app-/GitHub token 格式，不是对所有可能秘密的数学保证。
- 源码包由 scripts/package_release.py 从已提交 Git 树生成，CI 同时提供 ZIP artifact。包名携带提交号，避免把旧包当作新源码。

## MVP 核对

四项均已实现，并有 tests/ 下的对应验证。

### 自然语言记账和图片 OCR

文本意图路由、字段提取、缺失字段追问、用户修正后确认入库。OCR 接收小票或截图，提取金额、日期和商户并生成草稿。商户取自识别文本，不使用固定店名补全。未知商户留空。AA 场景保留候选金额并让用户选择。

主要回归：test_agent_chat.py、test_parser_rules.py、test_multiturn.py、test_ocr_api.py、test_multimodal_audit.py、test_record_confirmation.py。真实图片识别由容器里的 smoke_local_ocr.py 使用 RapidOCR 验证。

### 自动分类与统计

八大默认类别和账本自定义类别，分类 / 日期筛选，月度概览、类别占比、日趋势。只统计已确认流水，内部金额以整数分计算。

主要回归：test_classify.py、test_stats.py、test_record_confirmation.py、test_frontend_audit.py。

### 自然语言查账

时间、类别、聚合方式先解析为槽位，再查询数据库。支持分类汇总、商户汇总、趋势与结果证据。答案不是把原问题直接交给模型自由生成。

主要回归：test_query_parser.py、test_query_slots.py、test_query_enhance.py、test_query_compat.py、test_analysis_api.py。

### 预算与主动提醒

支持月度总额预算和类别预算，包括自定义类别。80% 阈值预警，达到预算额度进入超支状态；超出金额按实际支出减预算计算。提醒持久化、可关闭，同月同类去重。界面轮询与入账后扫描共用后端逻辑。

主要回归：test_budget.py、test_alerts_api.py、test_notify.py、test_notifications.py、test_regression_e2e.py。

## 加分项核对

- 已实现多轮追问、可修改草稿、预算与消费异常提醒、分类与趋势可视化。
- 已实现消费差异分析及商户 / 流水证据，属于金额变化的数学分解。
- 统一 Agent 入口有借贷套现等越界请求拒绝边界。
- 增加 Excel 草稿导入、自定义类别、独立手机界面与确认幂等性。
- 不宣称有未实现的 RAG、收入退款账本、生产多租户或对所有复杂票据的高准确率。

## 本次实测

- 修改前后完整回归均为 480 passed，7 项核心自检全部通过。
- 本机依赖 pip check 和全部应用 / 脚本编译通过。
- 新百炼密钥在北京兼容接口返回 HTTP 200，engine=cloud。
- 采用 Windows 本地语音合成生成测试句“昨天打车花了三十二元”，云端正确转写。该音频是合成测试音频，不作为真人识别效果评测样本。
- 经过真实 /api/v1/voice 路由得到金额 32.00 元、类别“交通”、昨天日期的草稿。确认前记录数为零。使用独立临时数据库，未改个人账本。
- 独立后端 HTTP 检查通过文本记账、确认重试不重复、Excel 预览不落库、自定义类别、查询总额、预算超支、提醒及演示账本隔离。
- 上一轮手机界面在 402 × 874 CSS 像素、DPR 3 的 iPhone 16 Pro 模拟视口验证贴边布局、输入栏和底部导航。模拟结果不等同实体设备验收。
- 本机未提供 Docker 命令。完整容器验证由 GitHub Linux runner 执行，检查两端页面及图片、真实 OCR、完整 API 流程、重建后的账本读回。最终运行结论以本次 PR 的 CI 状态为准。

### Windows 本机补测（2026-12-05 收尾）

上一段“本机未提供 Docker 命令”的原因是 Docker Desktop 未启动，不是镜像问题。本轮在本机启动 Docker 后补测，并修掉两个会让评审从零部署失败的问题：

- **apt 走 https**：基础镜像默认的 Debian 源是 `http://deb.debian.org`，有校园 / 公司网络封 80 端口，构建停在 `apt-get update`（502 / Connection refused），看起来像镜像源挂了。Dockerfile 现在统一把源改写成 `https://`，并支持 `APT_MIRROR` 换国内镜像（`mirrors.tuna.tsinghua.edu.cn` 已验证），apt 与 pip 都加了重试。
- **测试隔离**：容器内跑测试曾出现 `43 failed`，宿主机却 `480 passed`。原因是部署环境的 `DEFAULT_USER_ID=delivery_check` 泄漏进用例：接口按 `delivery_check` 查、DAO 默认按 `demo_user` 写。现在 `conftest.py` 一并钉死 `DEFAULT_USER_ID` 与鉴权开关，容器内同样 `480 passed`。

本机 Docker 补测结果：

| 项 | 结果 |
|---|---|
| `docker compose --profile mobile up -d --build --wait` | 三服务 healthy（backend / 桌面 / 手机） |
| 容器内 `pytest` | 480 passed |
| 真实本地 OCR（`scripts/smoke_local_ocr.py`） | PASS：草稿不落库 → 确认 → 一条记录 |
| `scripts/smoke_delivery.py --phase seed` / `verify` | PASS：文本、确认重试、Excel、查询、统计、预算、提醒、演示隔离 |
| 两个前端页面 / `/config` / 本地图片资源 | PASS（手机页含 `ledger-layout` / `ledger-phone`） |
| 重建 backend 后读回账本 | PASS |

### 评审视角复验：干净克隆 + 空 `.env`（2026-12-05）

不依赖开发机残留，按评委流程从 `main` 重新克隆（183 个文件），只 `cp .env.example .env`（**不填任何 Key**）：

| 项 | 结果 |
|---|---|
| 全量测试 | 480 passed |
| `scripts/check_repository.py --history` | PASS（扫描 703 个历史 blob，无真实 Key） |
| 交付冒烟 seed（文本 / 确认 / 确认重试 / Excel / 查询 / 统计 / 预算 / 提醒 / 演示隔离） | PASS |
| 后端边界探测 19 项 | 全 PASS |
| 重启后端后数据仍在 | PASS |

边界探测覆盖：确认幂等（同一 `draft_id` 两次返回同一流水）、负数 / 零金额 / 非法日期被拒绝、`size` 超上限拒绝、删除不存在记录返回错误、预算重复写覆盖而非叠加、统计 summary / trend / by-category、Excel 拒 `.csv` 与空文件、OCR 拒空文件、**无 LLM Key 仍走规则解析**、**无语音 Key 返回明确错误而非 500**、自然语言查账返回结果。

一个容易讲错的点：确认入账接口是 `POST /api/v1/records` 并带 `draft_id`，**没有** `/records/confirm` 这个路由；重复提交同一 `draft_id` 幂等。


### 语音与 Dify 复核（2026-12-05）

- **语音（百炼 `qwen3-asr-flash`，chat 协议）已端到端实测**：新 Key 在 `compatible-mode` 鉴权通过
  （此前 401 的原因是 `.env` 里给 Key 加了引号，引号被当成密钥的一部分）；用 Windows 语音合成
  生成「昨天打车花了三十二块」，经 `POST /api/v1/voice` 返回转写「昨天打车花了三十二块。」，
  草稿为金额 `32.00`、类别「交通」、日期「昨天」，`asr_engine=cloud`。
- 静音探活（`scripts/check_asr.py`）返回 `engine=cloud`，说明鉴权与协议都正确；静音内容为
  「嗯。」属模型对空音频的正常反应，不代表识别质量。
- **Dify 已接入并实测**：`DIFY_BASE_URL=https://api.dify.ai/v1`，工作流返回 JSON 数组，
  后端按验收口径取首条并归一化；`POST /records/parse` 返回
  `amount 32.00 / 交通 / 2026-12-04`，`parser_engine=dify`；多轮追问（打车 → 32 块 → 昨天）
  在 Dify 分支同样能拼成一笔。Dify 返回的「2026-12-04 00:00:00」会收敛成日期，
  非零点保留时分（小票场景）。校验命令：`python scripts/check_dify.py`。


### 增量功能复核（2026-12-06）

本轮代码新增收支方向、退款 / 撤销 / 恢复、AA 结算、模板、消费洞察与 Excel 导出，文档已同步：

- `GET /stats/insights?month=`：返回当月明细与聚合（商户 / 类别排行、每日序列、与上月同期的基线），统计页渲染为「本月洞察」；
- `GET /records/export`：返回 JSON，前端「按当前筛选导出 Excel」再写成 `.xlsx` 下载；
- `POST /records/{id}/refund` 需要退款金额；`/undo`、`/restore` 是软删除与恢复；`/records/{id}/aa` 需要 `my_share`，`/aa/settle` 需要结算金额；
- `GET /templates` 初始为空，由对话创建后套用；
- 统计与预算只统计 `direction=expense`，收入 / 退款 / 转账只入账、不参与分析。

实测：上述接口联调通过，全量 480 passed。

**容器复验（2026-12-06）**：用 `.env.example`（零密钥）+ 旧 schema 的 `data/finance.db` 构建启动，
三服务 healthy；容器内 481 passed；迁移自动补上 `direction / refund_of / aa_*` 列；
真实本地 OCR PASS；双前端页面与图片正常；重建 backend 后流水数不变。

**顺带修掉一个账务 bug**：退款与 AA 的内部查询漏传 `user_id`，会落到 DAO 默认的 `demo_user`；
把 `DEFAULT_USER_ID` 配成别的账号（如 `delivery_check`）时退款 / AA 会报「找不到这笔消费」。
已改为按当前用户查询，并补了一条非默认用户的回归用例。

## 交付边界

无真实密钥时仍可启动、使用文本规则解析、本地 OCR、统计和预算。云端语音与 Dify 需要接收方自己的有效配置。提供真实密钥不会自动完成账号授权、配额或网络设置。

本地演示登录、单人账本和局域网访问是当前范围；未交付公网多用户服务。手机 HTTP 麦克风可能受浏览器限制，需要可信 HTTPS。模型效果未做足量真人 / 多票据统计，不能保证每次识别正确，用户确认是流程的一部分。

详细的未完成项、原因和技术取舍见 [工程设计说明](engineering.md)，启动步骤见 [README](../README.md)。
