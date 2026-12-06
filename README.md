# 个人记账与消费分析 AI 助手

2026 GDUF AI Studio 考核项目 · 选题 A。面向日常消费记录，用自然语言、语音、小票图片或 Excel 生成可修改的草稿，由用户确认后入账。查询、分类统计、预算与消费差异分析使用数据库中的已确认流水。

## 项目简介

- **做了什么**：一个能在网页和手机上用的个人记账助手。说一句话、拍一张小票、传一份 Excel 或录一段语音，系统给出**可修改的草稿**，确认后入账；随后可以自然语言查账、看分类统计与趋势、设月度预算并接收超支 / 异常提醒，还能做双期间消费差异（次数 / 单价 / 商户）的归因。
- **解决什么问题**：传统记账「录一笔点五六次、选分类靠猜、查一个数要翻筛选器、月底才知道超支」。这里把录入压成一句话或一张图，把查账压成一句问话，把预算管理变成主动提醒；同时**不让模型算数**，所有金额、占比、预算判断由 Python / SQL 计算，答案可解释、可复核。
- **技术栈**：Python 3.11 · FastAPI + Uvicorn（`/api/v1`）· SQLite（金额以「分」整数存储，WAL）· Gradio 6 + 自定义 CSS + Plotly（桌面与手机两套入口）· RapidOCR + ONNX Runtime（本地小票识别，无需云端密钥）· 阿里云百炼 `qwen3-asr-flash`（语音）· OpenAI 兼容模型或 Dify 工作流（文本解析，失败自动回退规则）· Docker Compose 一键部署。
- **创新点**：
  1. **LLM 只理解、不算数**——模型只产出结构化槽位，算账全部交给 SQL，同一个问题不会出现两个答案；
  2. **多轮追问 + 澄清**——缺金额 / 日期时先反问，同一会话内补充或更正（「不对，是 35 块」）都能合并成一笔；
  3. **确认幂等**——同一草稿重复点确认不会重复入账；
  4. **消费差异归因**——双期间对比拆成次数贡献 × 单价贡献，并给出商户差额证据；
  5. **全模态但不依赖云端**——小票默认本地 OCR 就能识别，语音和文本模型按需接入，缺 Key 自动降级；
  6. **统一 Agent 入口**——一个接口判断「记账 / 查账 / 设预算 / 看提醒 / 越界拒绝」，前端不必自己写意图规则；
  7. **演示与个人数据隔离**——独立演示账本，一键灌入 / 清空不影响真实流水。

本项目当前交付范围是**本机或可信局域网的单人账本演示**。桌面版与手机版共用后端、账本和功能。登录是演示验证码流程，尚不具备公网多租户隔离和短信服务。

## 示例数据与验收示例

交付物附带的示例数据与逐步演示动线见 **[fixtures/README.md](fixtures/README.md)**：60 笔演示账本、3 张小票、30 行 Excel 样本、预算提醒夹具、双月归因夹具，以及配套的两个加载脚本。不需要自己造数据即可跑完主流程。

## 启动后访问

| 入口 | 地址 |
|---|---|
| 桌面端 | <http://localhost:7860/> |
| 手机端 | <http://localhost:7861/>（手机：`http://电脑局域网IP:7861/`） |
| 接口文档 | <http://localhost:8000/docs> |
| 健康检查 | <http://localhost:8000/api/v1/health> |

## 技术与运行入口

- Python 3.11，FastAPI + Uvicorn 提供 `/api/v1` 接口。
- Gradio 6.32 + 自定义 CSS + Plotly 提供桌面与手机独立入口。图片随源码分发。
- SQLite 使用整数分存金额，开启 WAL 与 busy timeout，启动时初始化并兼容旧表。
- 文本解析可用 OpenAI 兼容模型或 Dify 工作流，未配置时明确回退规则解析。
- 小票默认采用 CPU RapidOCR + ONNX Runtime，不需要云端密钥。可另配支持图片的视觉模型或 Dify。
- 语音采用百炼 `qwen3-asr-flash`，调用兼容协议 `/chat/completions`。需要个人有效密钥。
- 金额加总、预算判断与双期间比较由 Python / SQL 计算，不依赖模型算数。

源码入口为 [后端](app/main.py)、[桌面版](frontend/app.py) 和 [手机版](frontend/mobile_app.py)。
具体 API 可在启动后的 [接口文档](http://localhost:8000/docs) 查看。
完整配置以 [.env.example](.env.example) 为准，直接依赖版本范围见 [后端依赖](requirements.txt)、[前端依赖](frontend/requirements.txt) 和 [OCR 依赖](requirements-ocr.txt)。

### 架构简述

一次请求从 Gradio 页面进入 `/api/v1`，逐层收敛：

- `routers/`：只做参数校验、异常映射与统一响应，不写业务计算；
- `services/draft.py`：串起「解析 → 草稿 → 确认入库」与多轮会话合并；
- `adapters/`：隔离 LLM / Dify / 语音 / OCR，四种外部能力可替换、可降级（无 Key 走规则或本地 OCR）；
- `logic/`：分类、统计、预算、消费差异归因等纯计算，全部用 Python；
- `db/`：SQLite 连接、DDL 与迁移，金额统一以「分」存储。

**模型只负责理解**（输出金额、类别、日期等结构化槽位），**算账、排序、占比、预算判断一律由 Python / SQL 计算**，所以同一问题不会因模型不同得到两个答案。数据流与取舍详见 [docs/engineering.md](docs/engineering.md)。

## 用 Docker 在另一台电脑启动

准备 Git、Docker Engine / Docker Desktop 与 Docker Compose v2。Windows 使用 Docker Desktop 的 Linux 容器模式。首次构建需联网下载依赖，启动过程中不需要外部数据库服务。

```bash
git clone https://github.com/Sherry-168/finance-agent.git
cd finance-agent
```

Windows PowerShell 复制配置：

```powershell
Copy-Item .env.example .env
```

Linux / macOS 复制配置：

```bash
cp .env.example .env
```

在项目根目录执行，启动后端、桌面和手机三个服务：

```bash
docker compose --profile mobile up -d --build --wait --wait-timeout 180
docker compose --profile mobile ps
```

启动完成后，按下面地址访问：

| 入口 | 地址 | 说明 |
|---|---|---|
| **桌面界面** | <http://localhost:7860/> | 宽屏布局，默认入口 |
| **手机界面** | <http://localhost:7861/> | 窄屏布局；手机访问用 `http://电脑局域网IP:7861/` |
| 后端健康检查 | <http://localhost:8000/api/v1/health> | 返回 `Backend is running` |
| API 文档 | <http://localhost:8000/docs> | Swagger，可直接试接口 |

只启动桌面端时执行 `docker compose up -d --build --wait`（不带 `--profile mobile` 就没有 7861）。
看到 Gradio 启动日志后再打开网页；页面暂未响应时先看日志：

```bash
docker compose --profile mobile logs --tail=100
docker compose --profile mobile down
```

`down` 停止容器，保留项目 `data` 目录中的账本。后续更新先提交或保存自己的源码修改，然后执行：

```bash
git pull --ff-only origin main
docker compose --profile mobile up -d --build --wait --wait-timeout 180
```

默认 pip 镜像是清华源。如下载失败，可改用官方源构建，再启动：

```bash
docker compose build --build-arg PIP_INDEX_URL=https://pypi.org/simple backend
docker compose --profile mobile up -d --wait --wait-timeout 180
```

apt 源默认走 `https://deb.debian.org`（Dockerfile 内已强制 https）。部分校园 / 公司网络封了 80 端口，
构建会停在 `apt-get update` 报 502 或 `Connection refused`——在 `.env` 里加一行换国内镜像再重建即可：

```dotenv
APT_MIRROR=mirrors.tuna.tsinghua.edu.cn
```

```bash
docker compose build backend
docker compose --profile mobile up -d --wait --wait-timeout 180
```

不需要本地 OCR 时可用 `INSTALL_LOCAL_OCR=0` 构建，能少装 `libgl1` / `libglib` 两个系统依赖。

### 数据保留与迁移

宿主机 `./data` 挂载到后端容器的 `/app/data`，数据库为 `finance.db`。重建镜像保留同一挂载目录即可继续读取原账本。另一台电脑克隆源码后会创建自己的空库，个人流水不会通过 Git 同步。

迁移个人账本时，先停止所有使用数据库的进程或容器，再备份并复制整个 `data` 目录到目标项目。目标电脑原有数据应先另行备份，避免覆盖。不要在 SQLite 正在写入时只复制主数据库文件。演示加载和清空使用独立演示账本，不删除个人账本。

### 用实体手机访问

手机和电脑连接同一可信局域网。在 `.env` 中设置 `MOBILE_BIND_ADDRESS=0.0.0.0`，重新执行带 `--profile mobile` 的启动命令。电脑防火墙允许局域网访问 7861，然后在手机打开 `http://电脑局域网IP:7861/`。手机里的 `localhost` 指手机自身。

手机端页面支持窄屏、底部导航与安全区域。**手机浏览器录音通常要求 HTTPS 安全上下文**，局域网 HTTP 页面可用文本、文件上传等功能，麦克风需另配可信 HTTPS。当前未交付公网在线 Demo。

## 不使用 Docker 的本地开发

推荐 Python 3.11，与 CI / 容器一致。Python 3.13 曾在开发机通过测试，其他版本以实际依赖支持为准。在仓库根目录创建并激活环境。

依赖用**版本范围**声明（`>=x,<y`），下面是实际跑通的版本，供排查"装到新版本行为不同"时对照：

| 组件 | 本机实测（Windows） | 容器内（Docker） |
|---|---|---|
| Python | 3.13.9 | 3.11.18 |
| FastAPI | 0.165.0 | 0.165.1 |
| Uvicorn | 0.54.0 | 0.55.0 |
| Pydantic | 2.14.4 | 2.14.4 |
| Gradio | 6.32.0 | 6.32.0 |
| Plotly | 6.9.0 | 6.9.0 |
| OpenPyXL | 3.1.5 | 3.1.5 |
| RapidOCR | —（本机测试不装） | 3.10.0 |
| ONNX Runtime | — | 1.32.0 |

Windows PowerShell：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r frontend/requirements.txt -r requirements-ocr.txt
Copy-Item .env.example .env
```

Linux / macOS：

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r frontend/requirements.txt -r requirements-ocr.txt
cp .env.example .env
```

已有 `.env` 时保留原文件，不重复覆盖。三个终端均激活同一环境，并在仓库根目录分别执行：

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
python frontend/app.py
python frontend/mobile_app.py
```

对应地址与 Docker 一致：桌面 <http://localhost:7860/>、手机 <http://localhost:7861/>、接口 <http://localhost:8000/docs>。
端口可用 `FRONTEND_PORT` / `MOBILE_FRONTEND_PORT` 覆盖；手机端要局域网访问时把 `MOBILE_FRONTEND_HOST` 设为 `0.0.0.0`。

没有安装可选 OCR 依赖时，文本、查询、预算仍可用，本地图片识别会提示不可用。Docker 默认安装本地 OCR。

## AI 配置与失败排查

密钥填写在本机 `.env` 或系统环境变量，真实值不进入 Git、镜像和源码交付包。修改后重启对应后端；Docker 使用 `docker compose up -d --force-recreate backend`，仅 `restart` 不会重新读取 Compose 环境配置。

**仓库不附带 `.env`**：`.env` 被 `.gitignore` 排除，评审拿到的是 `.env.example`（值全空）。按下面的方式二选一：

```bash
cp .env.example .env        # 不填任何 Key：规则解析 + 本地 OCR + 演示数据全部可用
# 或：在 .env 里填自己的 LLM / Dify / 语音 / 视觉 Key，启用对应云端能力
```

### 零密钥能用到什么

| 能力 | 不填 Key | 填自己的 Key |
|---|---|---|
| 文本记账、查账、统计、预算、提醒、演示数据 | ✅ 规则解析 | ✅ 走模型（失败自动回退规则） |
| 小票 OCR（三张 AIGC 小票） | ✅ Docker 默认装本地 OCR | ✅ 可选云端 |
| 支付截图 / 账单列表 | ⚠️ 本地 OCR 易误读 | ✅ `VISION_*`（如百炼 `qwen3-vl-plus`） |
| 语音记账 | ❌ 返回明确错误，提示改用文本 | ✅ `ASR_*`（百炼 `qwen3-asr-flash`） |
| Dify 工作流 | ❌ 回退规则解析 | ✅ `LLM_PROVIDER=dify` + `DIFY_API_KEY` |

### 文本与 Dify

- 直连文本模型设置 `LLM_PROVIDER=openai`、`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`。
- Dify 设置 `LLM_PROVIDER=dify`、`DIFY_API_KEY`、`DIFY_BASE_URL`、`DIFY_INPUT_KEY`，输入变量必须与已发布工作流一致。
- 图片工作流还需对应 `DIFY_IMAGE_KEY`。本仓库包含调用适配层，不包含已验证可直接导入的 Dify DSL，也不托管队友云端应用。
- 文本模型与图片模型分别配置，`deepseek-chat` 不能按视觉模型使用。
- `parser_engine` / `ocr_engine` / `asr_engine` 返回实际引擎。规则回退与 mock 不算真实模型识别。
- 接入自检：`python scripts/check_dify.py`（退出码 0 通 / 1 通但解析不出 / 2 未配置），会指出应用类型、开始节点变量名、Key 与网络问题。没有 Key 但想验证「后端 → 工作流」通路时，可用 `python scripts/mock_dify.py` 起一个本地假工作流，再把 `DIFY_BASE_URL` 指过去。

### 百炼语音

```dotenv
ASR_PROVIDER=auto
ASR_PROTOCOL=chat
ASR_AUDIO_STYLE=data_url
ASR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
ASR_MODEL=qwen3-asr-flash
ASR_API_KEY=
```

在最后一行填自己的有效密钥。区域、权限和接口地址必须匹配。项目当前北京兼容接口已经实测成功；如控制台为工作空间分配其他地址，使用其对应地址。

> **密钥不要加引号**：`.env` 写成 `ASR_API_KEY='sk-...'` 会把引号当成密钥的一部分，
> 云端返回 401 "Incorrect API key provided"，很容易误判成密钥失效。去掉引号即可。

```bash
python scripts/check_asr.py
python scripts/check_asr.py path/to/recording.wav
```

静音探活只验证连通性，不能证明识别准确率。真实录音会显示转写结果。401 应检查密钥及区域，403 检查授权，404 检查协议 / 地址 / 模型，网络超时检查连通性。没有语音密钥时接口明确报错，可继续文本记账。

### 登录与运行配置

`AUTH_DEV_CODE=1`、`AUTH_REQUIRED=0` 为本地演示默认值。后端支持 `AUTH_REQUIRED=1` 的 API 鉴权，但前端业务层尚未完整透传登录 token，不能把这两个开关当成已完成的公网多用户方案。手机号登录仍共用 `DEFAULT_USER_ID` 账本。

其他配置包括上传上限 `MAX_UPLOAD_MB`、跨域来源 `CORS_ORIGINS`、数据库 `DB_PATH`、前端后端地址 `API_BASE_URL`。容器内前端使用 `http://backend:8000/api/v1`，不能使用容器自己的 localhost 访问后端。

## 功能与验证

四项 MVP 均有实现和自动化验证：

1. 自然语言记账 / OCR 录入：文本、图片生成草稿，缺字段追问，支持修改与确认。相同草稿确认重试不会重复入账。
2. 自动分类 / 统计：八个默认类别、自定义类别、按类别和日期筛选，月度总额、占比与趋势。
3. 自然语言查账：解析时间、类别与聚合方式，使用真实已确认流水返回答案及证据。
4. 月度预算 / 提醒：总预算或类别预算，达到 80% 预警，达到预算额度进入超支状态，提醒支持已读。

其他已实现能力：

- **四类收支方向**：`expense / income / refund / transfer`。消费统计与预算只统计 `expense`，其余方向只入账、不参与分析。
- **退款 / 撤销 / 恢复**：`POST /records/{id}/refund` 登记退款并关联原消费；`/undo` 软删除、`/restore` 恢复，不物理删数据。
- **AA / 垫付**：草稿阶段选择分摊口径，记录页登记待收并结算（`/records/{id}/aa`、`/aa/settle`）。
- **记账模板**：对话里说一句常用账目即可建模板，之后一键套用（`/templates`）。
- **消费洞察**：`GET /stats/insights?month=` 返回当月汇总、商户 / 类别排行、每日序列，以及与上月同期的对比基线；统计页有「本月洞察」卡片。
- **导出 Excel**：明细页「按当前筛选导出 Excel」，前端把 `/records/export` 的结果写成 `.xlsx` 下载。
- **语音**：`/voice` 与 `/voice/status`，无密钥时返回明确错误而不是 500。

数学分解说明金额差异的构成，不证明消费动机的因果关系。

**已知限制**

- 统计与预算只覆盖支出：收入、退款、转账可以记录，但不进入消费统计、不参与预算；跨期分摊未实现。
- 单人账本演示：登录是验证码流程，未做公网多租户隔离与短信服务；手机号登录共用 `DEFAULT_USER_ID`。
- 多币种、RAG、公网在线 Demo 未实现。
- 模型能力未做规模化评测：Dify 工作流、云端语音、视觉 OCR 都需要接收方自己的有效 Key 与额度；仓库不附带 Key，也不保证特定票据的识别准确率。
- 本地 OCR 与云端识别是两套引擎：本地不需要密钥但速度与精度有限，云端需要配置。深色支付截图、手写体金额与账单列表用本地 OCR 容易误读；配 `VISION_API_KEY` + `VISION_MODEL`（如百炼 `qwen3-vl-plus`）后支付截图与账单列表可正确识别（见 `fixtures/README.md` 实测对比）。
- 手机浏览器录音通常要求 HTTPS 安全上下文，局域网 HTTP 页面只能用文本与文件上传。
- `data/` 里的个人流水不会通过 Git 同步。

未完成项与原因见下文「工程设计说明」链接。

在已安装依赖的环境执行（当前 48 个测试文件、480 条用例全过）：

```bash
python -m pytest -q -p no:cacheprovider
python scripts/selfcheck.py
python scripts/check_repository.py
python -m compileall -q app db logic scripts frontend
python scripts/smoke_local_ocr.py tests/fixtures/receipts/receipt.png --amount 20 --date 2026-11-20 --merchant 瑞幸咖啡
```

pytest 使用临时数据库并屏蔽真实密钥。真实 OCR 自检也使用临时账本。
GitHub [CI](.github/workflows/ci.yml) 在 Linux 从零安装，运行测试，并构建容器验证两个前端、图片资源、真实 OCR、记账确认、Excel、查询、预算、演示隔离及容器重建后读回账本。

最新交付核对与限制见 [交付验收记录](docs/delivery.md)，设计、问题解决和未完成项见 [工程设计说明](docs/engineering.md)。

## 目录结构

```text
app/              FastAPI 路由（记录 / 查询 / 统计 / 报表 / 模板 / 账务）、配置、AI 适配层、草稿与账务服务
db/               SQLite DAO 和建表脚本
logic/            金额、分类、查询解析、预算、统计与分析
frontend/         桌面 / 手机启动入口、共用组件、随仓库分发的图片与 CSS
config/           八大类别配置
scripts/          自检、导入、仓库检查与源码打包
fixtures/         固定测试数据：示例账单、双月账本、小票图片与标注
tests/            回归测试及 OCR 测试图片
docs/             API、数据库、工程设计、验收记录与团队协作记录
data/             运行时数据库目录及已有样例账单，个人数据不入 Git
Dockerfile        共用 Python 3.11 应用镜像
docker-compose.yml 后端、桌面、可选手机服务与数据挂载
.env.example      不含真实密钥的配置模板
```

根目录 `agent.py` / `agent_query.py` / `main.py` 保留兼容导入与启动入口。
`fixtures/` 存放测试与团队交接用的固定数据：`demo_bills.csv`（示例账单）、`two_month_ledger.json`（双月账本）、
`load_two_month_ledger.py`（灌库脚本）、`demo_parse_cases.json`（解析用例）、`sample_annotations.md` /
`three_receipts.md`（小票标注）以及 `fixtures/receipts/` 下三张小票图片。它们被测试与 `demo` 接口直接引用，
不属于可随意删除的重复文件。

## 团队分工

- 史雅萱（队长）：统筹进度与技术方案；搭建后端框架与记录 / 查询 / 统计 / 预算 / 报表等核心模块；负责前后端联调、问题排查、容器化与最终交付打包。
- 李语琛：Agent、文本 / 多模态工作流、语音与澄清逻辑。
- 蔡适伶：数据库、统计、预算与消费差异算法。
- 林丹苗：桌面 / 手机前端、交互、响应式界面与可视化。
- 江为：测试、数据夹具、效果评测与复现验证。

详细任务交接记录见 [五人分工与验收计划](docs/五人分工与验收计划.md)。此处说明模块分工，具体代码变更以 Git 提交历史为准。

## 答辩演示 PPT

[第八组-个人记账与消费分析助手.pptx](docs/第八组-个人记账与消费分析助手.pptx)（21 页，在 GitHub 页面点 Download 即可直接打开）。

- 正文 12 页：问题背景、产品形态、四项 MVP、核心原则（模型理解 / 代码算对）、查账与预算、消费差异归因、双端布局、验证与边界、团队分工；
- 备用页 9 页：系统架构、核心链路、AI 模块与结构化契约、工程韧性（幂等 / 隔离 / 降级）、接口清单、数据表、学习路线、演示流程。

## 源码交付包

提交全部待交付源码后，在干净工作区执行：

```bash
python scripts/package_release.py
```

生成 `dist/finance-agent-提交号.zip`，只包含当前 Git 提交的文件，不包含本机密钥、虚拟环境或个人数据库。CI 的 `finance-agent-source` artifact 也提供该包。仓库以 main 的可克隆源码为正式交付，避免把重复 ZIP 再提交回 Git。PPT 与“示例数据与使用说明”按本次范围不新增编写，已有运行 / 测试所需样例保持原样。
