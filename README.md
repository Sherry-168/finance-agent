# 个人记账与消费分析 AI 助手（Finance Agent）

> 2026 GDUF AI Studio 考核项目 · 选题 A
>
> 一句话：**说一句话、拍一张照，钱就记好了；问一句话，答案就出来了。**

## 1. 项目说明（Project Description）

* **做了什么**：面向个人日常消费记录与分析的智能记账助手，用户可通过自然语言或上传账单截图，快速完成记账。
* **面向场景**：把「录入一笔账要点击五六次」压成「一句话 / 一张小票」，把「查一个数要翻筛选器」压成「随口一问」，解决传统手动记账繁琐、分类困难的问题。
* **设计原则**：**LLM 只做理解和生成，所有算账、统计、预算判断一律由 Python + SQL 完成。** 模型输出结构化槽位，金额换算、时间区间、SUM/COUNT、预算比较全部走代码，杜绝模型算错账。

## 2. 技术栈与架构简述（Brief description of technical line and architecture）

* **前端**：Gradio 6 + 自定义 CSS + ECharts（五区界面：记账对话 / 明细 / 统计 / 预算 / 演示）
* **后端**：Python 3.11+ · FastAPI · Uvicorn（`/api/v1`，统一响应包装 `{code, message, data}`）
* **数据**：SQLite（标准库 sqlite3，金额以「分」整数存储，避免浮点误差）
* **AI 核心**：Dify 工作流（Workflow）+ DeepSeek 多模态视觉大模型
* **部署**：Docker · docker-compose（一条命令启动后端 + 前端）

## 3. AI 核心模块说明（Description of AI core module）

本项目核心 AI 驱动层采用 **Dify 工作流** 搭建，接入 **DeepSeek 多模态视觉大模型**。

### 核心功能（Core Functions）

* **自然语言输入**：支持直接输入一句话（如“打车花了25块”），AI 自动提取结构化数据。
* **多模态图片识别**：支持上传购物小票、外卖订单、淘宝账单截图，AI 直接读取图片内容。
* **多笔账单拆分**：遇到包含多笔消费的长截图，AI 可精准拆分为 JSON 数组（Array）形式输出。
* **结构化输出（JSON）**：通过严格的 Prompt 约束，强制大模型输出标准的 JSON 格式，方便后端直接解析入库。

### 数据输出示例（多笔图片识别）

```json
[
  {
    "amount": 16.01,
    "category": "购物",
    "description": "meiji明治雪吻夹心巧克力29g*2盒",
    "date": "11-10"
  },
  {
    "amount": 159,
    "category": "购物",
    "description": "RK R75Pro客制化无线机械键盘",
    "date": "11-10"
  }
]
```

## 4. 目录结构（Directory Structure）

```text
finance-agent/
├── app/                    # 后端应用（FastAPI）
│   ├── main.py             # 应用装配：生命周期建库、CORS、全局异常处理、路由注册
│   ├── core/               # 基础设施：配置、响应包装、数据库连接
│   ├── adapters/           # 外部能力接缝：parser（解析）/ dify（工作流）/ asr（语音）/ receipt（小票）
│   ├── services/           # 业务编排：draft（解析→草稿→入库，三条链路共用）
│   └── routers/            # HTTP 路由：health / records / ocr / voice / alerts / query / stats / budgets / meta / demo
├── db/                     # 数据层：建表 SQL + DAO
├── logic/                  # 规则层：金额换算、分类词典、统计、预算、异常巡检、提醒文案（纯函数）
├── frontend/               # Gradio 前端（api 客户端 / ui 组件 / Tab）
├── scripts/                # 演示数据导入、自检、接口冒烟、ASR 评测、提醒造数、录屏分镜生成
├── tests/                  # pytest 用例（数据层、规则层、解析、接口、CORS、语音/OCR 降级）
├── docs/                   # 接口契约、数据库设计、Prompt 说明、进度与工作日志
├── data/                   # SQLite 文件与示例账单（容器内挂载为数据卷）
├── Dockerfile
├── docker-compose.yml
├── main.py                 # 兼容入口：uvicorn main:app
├── requirements.txt
└── .env.example
```

## 5. 快速启动（Quick Start）

### Docker 方式（推荐）

```bash
# 1. 配置密钥
cp .env.example .env        # Windows 用户请手动复制并重命名

# 2. 构建并启动后端 + 前端
docker compose up --build
```

启动后访问：

* **前端界面**：http://localhost:7860/
* **后端健康检查**：http://localhost:8000/api/v1/health
* **后端接口文档**：http://localhost:8000/docs

### 手机端入口

[电脑版](http://127.0.0.1:7860/) 和 [手机版](http://127.0.0.1:7861/) 共用同一个后端账本。手机端在窄屏使用底部导航，并沿用电脑版的登录、对话记账、导入、类别、预算和统计功能。

- **Docker**：执行 `docker compose --profile mobile up --build`，同时启动后端、电脑版和手机版。
- **直接运行**：保持原有后端运行，在仓库根目录执行 `python frontend/mobile_app.py`。如果后端地址有变，继续使用 `API_BASE_URL` 指定它。

如需在同一局域网的手机访问，在启动前把 `MOBILE_FRONTEND_HOST`（直接运行）或 `MOBILE_BIND_ADDRESS`（Docker）设为电脑的局域网 IP，再从手机打开该 IP 的 `7861` 端口。两端默认入口均供本机使用，登录和数据模型沿用现有演示账本。

### 前端页面预览

前端共 5 个 Tab，启动后访问 http://localhost:7860/ 即可切换：

```text
┌────────────┬─────────────────────────────────────────────┐
│ 功能导航    │ 记账小助手 · 说一句话记账，问一句话查账       │
├────────────┼─────────────────────────────────────────────┤
│ 记账对话    │ Tab1: 聊天流 + 胶囊输入栏（加号菜单）        │
│            │       + 草稿确认卡 + 查账表格               │
├────────────┼─────────────────────────────────────────────┤
│ 明细管理    │ Tab2: 日期/类别筛选 + 分页明细 + 修改/删除   │
├────────────┼─────────────────────────────────────────────┤
│ 统计图表    │ Tab3: 月度指标卡 + 类别饼图 / 每日趋势折线   │
├────────────┼─────────────────────────────────────────────┤
│ 预算中心    │ Tab4: 预算设定 + 已设清单 + 三态进度预警     │
├────────────┼─────────────────────────────────────────────┤
│ 演示入口    │ Tab5: 一键灌入/清空演示数据 + 后端自检       │
└────────────┴─────────────────────────────────────────────┘
```

| Tab | 主要接口 | 说明 |
|---|---|---|
| 记账对话 | `/records/parse`、`/query`、`/records/ocr`、`/records` | 记账语句出草稿；问句只展示后端 `answer_text`/`table`；小票支持多笔勾选 |
| 明细管理 | `GET/PUT/DELETE /records` | 分页、筛选、修正、二次确认删除 |
| 统计图表 | `/stats/summary`、`/stats/by-category`、`/stats/trend` | 图表数据全部来自后端聚合 |
| 预算中心 | `POST/GET /budgets`、`/budgets/alerts`、`/categories` | 类别/总额双维度，80% 预警、100% 超支 |
| 演示入口 | `/health`、`/demo/load`、`/demo/reset` | 无 Key 评审环境一键体验全链路 |
| 语音 / 全局横幅（第二周） | `POST /voice`、`GET /voice/status`、`GET /alerts`、`POST /alerts/{id}/read` | 录音转文字出草稿；顶部红 / 橙提醒横幅，可单条或全部关闭 |

> 页面截图：当前开发环境没有浏览器自动化工具，无法生成真实截图；请在可浏览环境打开前端后，将各 Tab 截图保存到 `docs/screenshots/` 并在本表补充引用。

> **数据持久化**：`docker-compose.yml` 用**目录挂载**（宿主 `./data` ⇄ 容器 `/app/data`），数据库文件为容器内 `/app/data/finance.db`，容器重建、镜像升级都不丢数据。
> Compose 只在本机回环地址开放端口。重建容器时继续挂载同一个 `./data` 目录即可读回旧库。启动会补建缺少的表。界面「清空演示数据」只清理演示账本，旧版本已写入个人账本的记录会保留。
> 端口：后端 `8000`、前端 `7860`，均由 compose 显式声明。
>
> 已实测（Windows 11 + Docker Desktop 29.9.3）：`docker compose up --build` 后 backend 状态 `healthy`、前端 `7860` 返回 200、`/api/v1/stats/summary` 等接口返回真实数据；容器重建后 `./data/finance.db` 中的流水与预算仍在。
> pip 默认走清华镜像（`Dockerfile` 的 `PIP_INDEX_URL` 构建参数），国内网络下构建约 45 分钟（其中 apt 源 12 分钟）；网络较好时数分钟即可。

### 本地开发（不使用 Docker）

```bash
# 1. 安装依赖
pip install -r requirements.txt
pip install -r frontend/requirements.txt

# 2. 配置环境变量
cp .env.example .env

# 3. 启动后端（项目根目录）
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 4. 另开终端启动前端
cd frontend && python app.py
```

## 6. 环境变量（Environment Variables）

| 变量 | 默认值 | 说明 |
|---|---|---|
| LLM_PROVIDER | openai | 解析后端开关：`openai` 直连模型 / `dify` 走 Dify 工作流（第二周验收项「LLM 调用可切 Dify」） |
| LLM_API_KEY | 空 | 大模型 API 密钥（OpenAI 兼容接口）；留空则解析走规则兜底，功能不受影响 |
| LLM_BASE_URL | https://api.deepseek.com/v1 | API 地址 |
| LLM_MODEL | deepseek-chat | 模型名 |
| LLM_TIMEOUT | 30 | 单次模型调用超时（秒） |
| DIFY_API_KEY | 空 | Dify 工作流密钥（`app-` 开头）；`LLM_PROVIDER=dify` 时必填，缺失会自动回退 openai |
| DIFY_BASE_URL | https://api.dify.ai/v1 | Dify API 地址（私有部署改这里） |
| DIFY_INPUT_KEY | user_input | 工作流开始节点接收用户输入的变量名 |
| ASR_PROVIDER | auto | `auto` 云端转写 / `agent` 调李语琛的 `speech_to_text` / `mock` 离线演示；**镜像内不含本地语音模型** |
| ASR_PROTOCOL | chat | 协议：`chat` = `/chat/completions` + `input_audio`（**当前选用**：百炼 qwen3-asr-flash）/ `openai` = `/audio/transcriptions`（智谱 glm-asr）/ `omni` = 同 chat 另加指令并关深度思考（qwen3.8-omni-flash）。**选错会 404** |
| ASR_AUDIO_STYLE | base64 | `input_audio.data` 的形态：`base64`（OpenAI 规范）/ `data_url`（部分网关要 `data:audio/...` 前缀） |
| ASR_API_KEY | 空（回退 LLM_API_KEY） | 云端语音识别密钥；留空时 `/voice` 明确返回 2003 并提示改用文本输入 |
| ASR_BASE_URL / ASR_MODEL | https://dashscope.aliyuncs.com/compatible-mode/v1 / qwen3-asr-flash | 团队选用百炼 compatible-mode；换智谱改 `https://open.bigmodel.cn/api/paas/v4` + `glm-asr` + `ASR_PROTOCOL=openai` |
| ASR_MOCK_TEXT | 昨天打车 32 块 | `ASR_PROVIDER=mock` 时固定返回的演示转写文本 |
| OCR_PROVIDER | local | `api` 走视觉模型（支持多笔）/ `dify` 走多模态工作流 / `mock` 离线演示返回固定两笔（`engine=mock`）/ `local` 使用可选 RapidOCR CPU 模型（先安装 `requirements-ocr.txt`），云端失败也会尝试本地识别 |
| VISION_API_KEY / VISION_BASE_URL / VISION_MODEL | 空 / 同 LLM_BASE_URL / glm-4v-flash | 视觉模型凭据；解析模型不一定能读图，所以单独一组 |
| CORS_ORIGINS | * | 逗号分隔的允许来源；`*` 方便评审机器直连 8000。**生产必须改成具体前端域名**，否则任意网站都能跨域调用写接口 |
| AUTH_DEV_CODE | 1 | 本地演示登录：`1` 时 `/auth/code` 直接回传验证码（默认）；**部署到公网必须设 0**，否则任何人拿到验证码就能登录 |
| AUTH_REQUIRED | 0 | `0` 时业务接口不校验登录态（演示模式）；`1` 时除健康检查与登录接口外的 `/api/v1` 都要求 `Authorization: Bearer` |
| MAX_UPLOAD_MB | 10 | 语音与图片上传体积上限 |
| DB_PATH | data/finance.db | SQLite 路径；容器内被 compose 覆盖为 `/app/data/finance.db` |
| DEFAULT_USER_ID | demo_user | 本机个人账本标识，`demo_ledger` 保留给样例 |
| API_BASE_URL | http://localhost:8000/api/v1 | 前端请求地址；容器内为 `http://backend:8000/api/v1` |
| FRONTEND_HOST / FRONTEND_PORT | 0.0.0.0 / 7860 | 前端监听地址与端口 |
| MOCK_FALLBACK | 0 | `1` 时前端在接口不可用时降级到本地假数据；**默认关闭**，评审须看到数据库真实数据 |

Compose 从项目的 `.env` 和进程环境读取后端配置，缺省值由 `app/core/config.py` 提供。默认语音设置为百炼 `qwen3-asr-flash`、`chat` 协议、`base64` 音频格式。本地和容器共用这组默认值。

文本草稿的 `parser_engine` 会显示本轮采用 Dify、直连文本模型或规则解析。Dify 记账可用 `python scripts/check_dify.py` 验证。查账和预算提醒目前由本地数据和规则计算。`app/agent_analysis.py` 与 `app/agent_remind.py` 是独立原型，接入页面前需确认团队选型、工作流契约和授权。

> 真实密钥不得提交到仓库（`.env` 已在 `.gitignore` 中）。

### 6.1 上线前必改的 3 项（生产 checklist）

演示默认值只适合本地 / 答辩环境，对外部署前逐项确认：

| 项 | 演示默认 | 生产要求 | 不改的后果 |
|---|---|---|---|
| `CORS_ORIGINS` | `*` | 具体前端域名，如 `https://bookkeeping.example.com` | 任意网站都能在浏览器里跨域调用写接口 |
| `AUTH_DEV_CODE` | `1` | `0`（并接入短信通道） | 验证码直接回给调用方，登录等于没有 |
| `AUTH_REQUIRED` | `0` | `1`（需要登录才能用） | 未登录也能读写账本 |

> `AUTH_REQUIRED=1` 目前只覆盖后端：前端业务请求还没有统一带上 `Authorization` 头（`frontend/api.py` 只对 `/auth/me` 使用 token），开启前需要先给统一请求层补 token 透传。演示默认关闭，不影响现有页面。

另外：`/auth` 是**本地演示登录**，业务数据仍记在单用户 `DEFAULT_USER_ID` 下（见 `app/routers/auth.py` 文件头与 `docs/api.md §14`）。SQLite 已默认开启 WAL + 5 秒 busy_timeout，可支撑小规模并发写；若要多实例部署，请把数据库换成 PostgreSQL 一类的服务端数据库。

## 7. 当前进度（Current Progress）

### 7.0 审计修复（2026-12-05）

按《代码审计报告-后端数据库工作流测试-2026-12-05.md》逐项落地，全部由 `tests/` 覆盖：

| 编号 | 问题 | 修复 |
|---|---|---|
| D1【高】 | SQLite 未开 WAL/busy_timeout，并发写易 `database is locked` | `db/dao.py` 的 `connect()` / `init_db()` 统一开 `journal_mode=WAL` + `busy_timeout=5000` + `synchronous=NORMAL` |
| D2【低】 | `/budgets/alerts` 每条预算查一次流水（N+1） | 改成一次 `GROUP BY category` 聚合，再在内存匹配预算行 |
| D3【低】 | `_month_range` 非法入参直接抛解包错误 | 正则校验 + 取值范围校验，抛带说明的 `ValueError` |
| B1【中】 | 所有错误一律 HTTP 200，破坏 HTTP 语义 | 参数错误 422 / 不存在 404 / 未登录 401 / 上游失败 502，body 仍是统一包装，并带 `X-Error-Code` 头 |
| B2【中】 | 登录模块存在但没有接口校验会话 | 新增 `AUTH_REQUIRED` 开关与鉴权中间件（默认关闭＝演示模式），并在 `auth.py`/README/`api.md §14` 明确「演示登录」定位 |
| B3【中】 | 验证码明文回传、token 可走 URL query | 验证码回传由 `AUTH_DEV_CODE` 控制；`/auth/me` 只认 `Authorization: Bearer`，前端同步改造 |
| B4【中】 | 验证码/会话存进程内存，多 worker 失效 | 落 `auth_codes` / `auth_sessions` 两张表（只存 SHA-256 摘要），多 worker 与重启后仍有效 |
| B5【中】 | CORS 默认 `*` | 保留演示默认值，README 增加「上线前必改」清单 |
| B6【低】 | 金额上限 90 万亿元脱离业务 | 收紧到 `MAX_AMOUNT_YUAN = 10_000_000`（1000 万元）；流水/预算/Agent 设预算三处入参共用，DAO 写入路径再加一道 `checked_amount_cents`（覆盖解析自动入库与脚本灌数据） |
| W1【低】 | Excel 导入不认自定义类别，整批拒绝 | 导入时合并账本自定义类别；未知类别降级「其他」并在响应 `warnings` 里点名行号 |
| W2【低】 | `parser.py` 裸 `except Exception` 无日志 | 保留降级行为，补 `logger.exception` / `logger.warning` 留痕 |
| T1【中】 | 本地 `*_1.py` 陈旧副本被 pytest 收集，3 个假失败 | 删除本地重复副本；`pytest.ini` + 根/`tests` 的 `collect_ignore_glob` 排除 `*_1.py` |
| T2【中】 | `auth.py` / `meta.py` 无测试 | 新增 `tests/test_auth.py`、`tests/test_meta.py`，并补 `tests/test_audit_fixes_2026_12_05.py` 回归上述全部修复 |

### 7.1 第二周新增（2026-11-25）

| 能力 | 状态 | 说明 |
|---|---|---|
| Dify 接入开关 | 已实现 | `LLM_PROVIDER=dify` 走李语琛的 Dify 工作流，`openai` 直连模型；输出是数组时自动取首条，对象 / 数组双兼容 |
| `/alerts` 主动提醒 | 已实现 | 读 `notifications` 表，`level` 决定横幅红/橙；支持单条已读、全部已读；同月同类提醒去重，关闭后不会被轮询刷回 |
| 入库后事件驱动扫描 | 已实现 | `POST /records` 落库后自动扫预算警戒 + 异常巡检，并把 `unread_alerts` 一并返回 |
| `/voice` 语音录入 | 已实现 | 音频 → 云端 ASR → 复用文本解析 → 草稿；`/voice/status` 供前端决定是否禁用录音按钮 |
| `/records/ocr` 多笔拆单 | 已实现 | 视觉模型 / Dify 多模态 → `drafts[]`，每笔一张确认卡；识别不到金额的行自动丢弃；无 Key 时可用 `OCR_PROVIDER=mock` 离线演示（标注 `engine=mock`） |
| CORS 跨域 | 已实现 | `CORS_ORIGINS` 可配，默认 `*` 方便评审机器直连 |
| 三条链路共用草稿层 | 已实现 | `app/services/draft.py` 统一「解析 → 草稿 → 入库」，text / ocr / voice 结构完全一致 |
| 多轮追问 | 已实现 | 同一 `session_id` 连续补全：「打车」→「32 块」→「昨天」拼成一笔；补全后自动清空会话，跨会话/过期自动隔离（此前 `sessions` 表建了但没人用，多轮是假的） |
| 统一对话入口 | 已实现 | `POST /agent/chat` 由后端判意图（记账 / 查账 / 设预算 / 看提醒 / 越界拒绝），前端不必再用关键词表分流；「给餐饮设 500 预算」这类话可直接写库 |
| 查账问法增强 | 已实现 | 环比（「比上个月多花多少」）、按天排行（「哪天花得最多」）、最少（「哪类花得最少」）、Top-N（「前 3 类」），全部规则 + SQL，无需模型 Key |

### 7.2 第一周已完成

| 能力 | 状态 | 说明 |
|---|---|---|
| 健康检查 / 统一响应包装 | 已实现 | `/api/v1/health` 返回标准 `{code, message, data}` |
| 启动自动建表 | 已实现 | 首次启动自动建 5 张表（含 `notifications`）并初始化分类字典 |
| 自然语言记账 `/records/parse` | 已实现 | 有 Key 走 LLM / Dify，无 Key 走规则兜底；缺金额/时间返回 `clarify_question` |
| 记账入库 / 明细增删改查 | 已实现 | `/records` 五个接口全部打通，金额按「分」存储、「元」返回 |
| 消费自动分类与统计 | 已实现 | `/stats/summary`、`/stats/by-category`、`/stats/trend` 全部基于真实入库数据 |
| 自然语言查账 `/query` | 已实现 | 槽位抽取（时间/类别/聚合）→ 数据库聚合 → 模板生成回答，模型不参与算数 |
| 预算与超支提醒 | 已实现 | `/budgets` 三个接口，0.8 预警 / 1.0 超支由后端判定 |
| 演示数据一键灌入 / 清空 | 已实现 | `/demo/load`（幂等）、`/demo/reset` |
| 前端 Gradio 界面 | 已实现 | 五个 Tab 全部对接真实接口，`MOCK_FALLBACK` 默认关闭 |

## 8. 功能清单与验证方式（Feature Checklist & Verification）

评审按下面顺序在界面上点一遍，即可覆盖必做清单的全部四项（括号内为对应的接口）。

### 8.1 准备演示数据

在「演示入口」点击「一键灌入演示数据」（`POST /demo/load`），即可查看样例分月支出、近期明细和样例最近一月的 4 条预算。重复加载沿用已导入的演示账本。

### 8.2 功能 1：自然语言记账 + 入库

在「记账」Tab 输入 `昨天打车 32 块`（`POST /records/parse`）：

* 预期返回 `fields.amount = 32`、`category = 交通`、`occurred_at` 为昨天、`confidence` 0.62~0.9；
* 点「确认入库」（`POST /records`），刷新「明细」Tab 能看到这条记录；
* 若输入 `花了点钱`，不会瞎猜金额，而是返回 `clarify_question = 请输入金额`。

### 8.3 功能 2：自动分类与统计

「明细」Tab 顶部展示当月总额与笔数，「统计」Tab 展示三类视图（`GET /stats/summary`、`/stats/by-category`、`/stats/trend`）。
以示例账单为准，2026-11 预期为：总额 `¥2410.40`、9 笔、日均 `¥133.91`；分类占比中「居住」`¥2000.00` 占 `83%`。

### 8.4 功能 3：自然语言查账

「记账」Tab 下方问句框（或「统计」Tab 的提问入口，`POST /query`）。示例与预期回答（时间以 2026-11 为「本月」基准）：

| 提问 | 预期 `answer_text` |
|---|---|
| 我上个月吃饭花了多少？ | `10 月，「餐饮」共支出 ¥160.50，共 2 笔。` |
| 这个月哪类花得最多？ | `11 月，花得最多的是「居住」，共 ¥2,000.00（83%），1 笔。` |
| 最近 7 天一共花了多少钱 | `最近 7 天，共支出 ¥174.00，共 2 笔。` |
| 最近 30 天支出趋势 | 返回逐日 `table`，最高的一天为 `2026-11-01`（`¥2,000.00`） |

回答中的数字全部由 SQL 聚合得出；`slots` 会回显解析出的时间区间与类别，便于核对「有没有真的解析」。

### 8.5 功能 4：预算与超支提醒

「预算」Tab 设置「娱乐」类 100 元（`POST /budgets`），进度条应立刻变红并显示 `113%`（已用 `¥113.00`、`status = over`）；设总额 4000 元则为 `normal`（`60%`）。预警阈值 80%（`warning`），判断在后端完成。

### 8.6 功能 5：语音输入与主动提醒（第二周）

**语音记账**（`POST /voice`，前端录音按钮）：

* 浏览器允许麦克风后说「昨天打车 32 块」，返回 `transcript` + 与文本链路同构的草稿，点确认入库；
* 若未配置 `ASR_API_KEY`，接口返回 `2003` 并提示「请改用文本输入」——**文本输入始终可用**，这是硬性降级要求；
* 没有麦克风的评标环境：设置 `ASR_PROVIDER=mock`，录音后固定返回 `ASR_MOCK_TEXT`，可完整演示链路；
  响应里 `asr_engine=mock` 会如实标注，不会把演示结果冒充成真实识别。

**主动提醒横幅**（`GET /alerts`）：
1. 在「预算」Tab 给「娱乐」设 100 元，再记一笔 90 元娱乐 → 横幅为**橙色**（`level=warning`，已用 90%）；
2. 再记一笔 30 元娱乐（累计 120 元）→ 横幅变**红色**（`level=danger`，已超支）；
3. 点横幅上的「×」（`POST /alerts/{id}/read`）→ 横幅消失；刷新页面**不会**再冒出来（同月同类去重）；
4. 点「全部关闭」（`POST /alerts/read-all`）→ 一次清空；
5. 要**反复演示**弹出效果：`POST /alerts/replay` 把已读提醒还原成未读（返回 `replayed` 条数），再刷新即可。

> 已修复的端到端 Bug：前端曾把 `/voice` 的 `transcript` 误读成 `text`，录音识别成功却永远回填空串；
> 横幅曾直接读实时预算进度，点关闭后刷新会复活。现在横幅以 `/alerts` 的持久化已读状态为准，
> 关闭会调用 `POST /alerts/read-all`。修正 / 删除撑爆预算的记录后也会立即重扫并撤掉横幅。

### 8.7 自动化测试

```bash
pytest tests -q            # 数据层 / 规则层 / 解析 / 接口 / CORS / 语音与 OCR 降级 / 端到端回归 / Dify 兼容 / 多轮追问 / 统一入口 / 查账增强（190 passed）

python scripts/selfcheck.py   # 不装 pytest 也能跑的核心逻辑自检（7 项）
python scripts/check_asr.py    # 语音接入自检：静音探活，区分 401(Key) 与 404(协议/地址)
python scripts/check_dify.py   # Dify 接入自检：打印真实返回与最终槽位

python scripts/smoke_api.py   # 需先启动后端：按前端客户端的调用方式跑一遍全部接口，
                              # 并用前端渲染函数消费返回字段，验证前后端无字段错位

docker compose exec backend python -m pytest tests -q   # 镜像内已包含 tests/，容器内同样可自检
```

### 8.8 全模态与提醒专项测试

**三份正式交付物**（都在仓库里，可直接查阅）：

| 交付物 | 文件 | 内容 |
|---|---|---|
| 端到端测试与专项报告 | `端到端测试与全模态提醒专项报告.md` | 文本/语音/OCR/提醒四条链路 HTTP 实测、发现并修复的 3 个 Bug、回归用例与复现命令 |
| 语音准确率报告 | `asr-benchmark-report.md` | 6 条样本（笔记本麦克风 × 安静/风扇噪音）字符准确率 100%（CER=0） |
| 横幅验证快照 | `alert-banner-sample.html` | 爆表数据触发的橙/红两条真实横幅 HTML |

> ⚠️ **以下工具尚未提交到仓库**（截至 2026-11-30 核对）：
> `scripts/asr_benchmark.py`、`scripts/asr_sample_helper.py`、`scripts/load_alert_fixture.py`、
> `scripts/record_gui_demo.py`、`scripts/demo_record.py`、`scripts/replay_alert_banner.py`，
> 以及它们依赖的 `data/alert_fixture.json`、`data/asr_samples/` 和录屏产物。
> 这些只存在于测评同学的本地副本，下面的命令请在该副本里执行，或让对应同学提交上来。
> 需要「把已读提醒重置为未读」做反复演示时，主分支已提供 **`POST /alerts/replay`**（见 §8.6）；
> 前端「🔄 重播横幅」按钮**尚未实现**，目前用接口调用。
>
> **ASR 三种云端协议已经在主分支实现**（`chat` / `openai` / `omni`），下面三组配置可直接用；
> 协议选错会 404，是最容易误判成「Key 失效」的坑。配好后跑 `python scripts/check_asr.py` 一条命令验证。

**语音准确率实测**（不同麦克风 / 环境噪音）：

```bash
python scripts/asr_benchmark.py self-test            # 无麦克风自检：CER/分组/报告链路
# 1) 把原始录音按 <设备>__<噪声>__<phrase01|02|03>.m4a 命名，一键转 WAV 并生成 manifest：
python scripts/asr_sample_helper.py --input "C:/path/to/raw_recordings"
# 2) 也可手工填 data/asr_samples/manifest.template.csv；若只有安静环境录音，可派生噪声仿真样本：
python scripts/asr_benchmark.py derive --input data/asr_samples/manifest.template.csv
# 3) 配好 ASR_API_KEY 并启动后端后实测；结果写入 asr-benchmark-report.md
python scripts/asr_benchmark.py run --manifest data/asr_samples/manifest.csv --backend api \
  --base-url http://127.0.0.1:8000/api/v1 --report asr-benchmark-report.md
```

云端协议按供应商三选一（`.env` 里配，容器由 compose 注入）：

```ini
# 智谱 GLM：OpenAI 标准 /audio/transcriptions
ASR_PROVIDER=auto
ASR_BASE_URL=https://open.bigmodel.cn/api/paas/v4
ASR_MODEL=glm-asr
ASR_PROTOCOL=openai

# 阿里云百炼 DashScope：没有 /audio/transcriptions，需走 chat/completions + input_audio
ASR_PROVIDER=auto
ASR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
ASR_MODEL=qwen3-asr-flash
ASR_PROTOCOL=chat

# 阿里云百炼全模态模型（当前默认，有免费额度）：除 audio 外还要给文字指令、
# 显式关掉深度思考；模型不认 asr_options，改用指令要求金额写阿拉伯数字。
ASR_PROVIDER=auto
ASR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
ASR_MODEL=qwen3.8-omni-flash
ASR_PROTOCOL=omni
```

> `qwen3.8-omni-flash` 是**全模态模型**（文本/图片/音频/视频输入），语音转写是能力之一，
> 不是专用 ASR；实测 6 条真实样本（笔记本麦克风 × 安静/风扇噪音）**CER=0 / 准确率 100%**。
> `qwen-mt-uni` 是**翻译模型**（需 `target_lang`，音频翻译为音频），**不能**用于语音识别。

换配置后 `docker compose up -d --build --force-recreate backend`（改了源码必须 rebuild，只 recreate 会跑旧镜像）。
`chat` 协议下 ITN 默认开启，把「三十二」规范化成「32」；`omni` 协议下由文字指令达到同样效果。

报告按「设备 × 噪声条件」给出字符准确率 `1 - CER`、完全匹配率与失败数。
若样本含 `engine=mock`，报告标题与开头会自动标注「不可作为真实准确率交付」，防止误交。
`derive` 只做增益/噪声仿真，不能替代真实麦克风录音；`mock` 引擎的数字只用于验证工具链，
答辩时请如实说明。输入需为 16-bit 单声道 WAV（`ffmpeg -i in.webm -ac 1 -ar 16000 -c:a pcm_s16le out.wav`）。

**预算爆表数据 + 横幅验证**：

```bash
python scripts/load_alert_fixture.py                  # 临时库跑通，绝不碰 data/finance.db
# 或灌入正在运行的后端用于现场演示：
python scripts/load_alert_fixture.py --mode api --base-url http://127.0.0.1:8000/api/v1
```

数据文件 `data/alert_fixture.json` 会同时制造：餐饮 90/100（橙色 warning）、
娱乐 130/100（红色 over）、交通 500/总预算 2000（正常）。脚本会断言 `/alerts` 同时返回
橙、红两条提醒；仓库根目录的 `alert-banner-sample.html` 就是从这条链路抓下来的横幅快照。

### 8.9 答辩演示录屏物料

**真实界面录屏**（推荐用作答辩主视频）：

```bash
# 前置：docker compose up -d --build，浏览器打开 http://localhost:7860 并置于前台
python scripts/record_gui_demo.py --out demo-recording.mp4 --seconds 50
```

脚本用 mss 抓屏 + ffmpeg 编码，按「片头横幅 → 对话追问 → 草稿生成 → 统计图表」四幕
自动点击真实 Gradio 界面，产出 `demo-recording.mp4`（约 68 秒、1280×720）。
依赖 `mss / pyautogui / opencv-python / imageio-ffmpeg`。

**分镜预演动画**（备用/先讲故事线）：

```bash
python scripts/demo_record.py            # 生成 demo-storyboard.mp4 + 分镜说明（脚本未入库）
```

动画底层数据全部来自真实接口链路，但不是 Gradio 界面录屏；
真实录屏步骤、旁白文案与镜头时长见 `docs/答辩演示录屏脚本.md`。

**横幅弹不出来时（数据已读/已保存）**：横幅读的是 `/alerts` 持久化提醒，点过「✕」后
`is_read=1` 会一直保留，普通刷新/重扫不会复活（这是正确行为）。答辩要反复演示弹出时，
调 `POST /alerts/replay` 一键重置为未读（返回 `replayed` 条数），再刷新页面即可重新弹出；
前端如需按钮，可直接接这个接口。`scripts/replay_alert_banner.py` 属于本地副本工具，主分支未收录。

### 8.10 Dify 接入自检

`LLM_PROVIDER=dify` 这条分支过去只有单元测试里的假响应，**从没对真工作流发过请求**，
答辩时很难自证。用一条命令给出可复现的判定：

```bash
python scripts/check_dify.py                 # 退出码 0=调通 1=调通但解析不出 2=未配置
python scripts/check_dify.py "瑞幸咖啡25块"
```

配置三行（写进 `.env`，容器由 compose 注入）：

```ini
LLM_PROVIDER=dify
DIFY_API_KEY=app-xxxxxxxx                  # Dify 应用 →「API 访问」→ 创建密钥
DIFY_INPUT_KEY=user_input                   # 必须等于工作流「开始节点」的输入变量名
```

排错要点（脚本失败时它会直接提示）：

* 应用类型必须是 **工作流 Workflow**；Chatflow 走的是 `/chat-messages`，调 `/workflows/run` 会 404；
* Key 过期 / 地址错（私有部署改 `DIFY_BASE_URL`）/ 代理拦截；
* 工作流输出必须是 JSON 对象或数组，字段名为 `amount / category / merchant / occurred_at / note`。

> **降级兜底（现场不会挂）**：选了 `dify` 却没配 Key，后端会自动回退 `openai`（再退回规则解析），
> `check_dify.py` 会打印「生效解析后端」来揭示这一点——别只看 `LLM_PROVIDER` 就以为在用 Dify。
>
> **代码只有一份**：`app/adapters/dify.py` 是唯一传输层；`app/agent.py` 与根目录 `agent.py`
> 只是保留 `add_expense()` 签名的兼容壳（历史上三份实现并存过，已由 `tests/test_dify_compat.py` 锁死）。
>
> **查账同样收口**：`agent_query.py` 只是 `query_expense()` 的兼容壳，实际走
> `logic/query_parser`（槽位）+ `app/routers/query`（SQL 聚合 + 模板拼句）。
> 李语琛原先那版会把金额交给第二个 Dify 工作流一起算，违反「LLM 不算数」红线，
> 已改为本地计算；`tests/test_query_compat.py` 锁死「单一实现 + 不联网」。

## 9. 团队分工（Team Division）

| 成员 | 负责内容 |
|---|---|
| 史雅萱 | 后端与工程化（队长）：FastAPI 接口开发、Docker 容器化、接口契约制定、Git 合并 |
| 李语琛 | AI 核心：Dify 工作流搭建、Prompt 设计、多模态图片识别、结构化解析 |
| 蔡适伶 | 数据与规则：SQLite 建表、分类词典维护、统计 SQL 编写、预算预警逻辑 |
| 林丹苗 | 前端：Gradio 界面开发、图表可视化、前后端接口联调 |
| 江为 | 测试与交付：示例账单数据准备、测试用例编写、README 维护、答辩 PPT 与演示视频 |

> 启动命令以本文与仓库实际文件为准；后续接口变更请先修改 `docs/api.md` 再变更代码。






### 本地真实 OCR（无 Key）

执行 `pip install -r requirements-ocr.txt`，设置 `OCR_PROVIDER=local` 后重启服务。
该可选依赖包内置中文 ONNX 模型，安装完成后识别图片无需联网，返回 `ocr_engine=rapidocr`。
`api`/`dify` 仍优先走云端；未配置或识别失败时，如果已安装本地依赖，自动尝试 RapidOCR。
未安装时返回明确的 2002 提示；`mock` 仍仅为固定演示数据，不能证明真实识别准确率。

本地规则优先提取实付/应付金额；有总额时只生成一笔，避免商品与合计重复记账。
没有总额时按商品行生成草稿；订单号、优惠、找零行排除。识别不到日期会要求补全。
复杂长截图、优惠分摊和模糊照片需人工核对草稿，本地规则不承诺通用票据结构理解。

依赖说明：当前选用带模型的 `rapidocr-onnxruntime` 1.4.x，便于离线评审。
其上游现推荐新包 `rapidocr`（首次运行需要准备模型），后续升级应先验证离线部署与准确率。
官方资料：https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/install/


Docker 构建默认 `INSTALL_LOCAL_OCR=1`，包含本地 OCR 及 OpenCV 所需系统库。
如果只用云端识别，可在 `.env` 设 `INSTALL_LOCAL_OCR=0` 后重建；该模式下无 Key 无法真实识别图片。
本次已在 Windows 与 Linux 容器完成回归，真实 OCR 和前后端 HTTP 链路已验证；详见 docs/audit-2026-12-03.txt。
真实本地样例验证命令：`python scripts/smoke_local_ocr.py tests/fixtures/receipts/receipt.png`，使用临时数据库。

目前账本只支持支出；收入、存钱和退款语句会明确拒绝，防止被误计为支出。
