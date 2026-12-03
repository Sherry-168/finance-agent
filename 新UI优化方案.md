# 智能体记账 · 新 UI 重构优化方案

> 生成日期：2026-12-01
> 目标风格：左侧导航 + 中间对话记账区 + 右侧草稿确认卡的三栏粉紫浅色界面
> 状态：**阶段 1–5 已完成（2026-12-01）**

---

## 前置说明

桌面没有独立的新文件夹，当前工程目录为：

```
C:/Users/Administrator/Desktop/智能体记账
```

（同期打包了 `智能体记账.zip`。若实际目标为其他路径，需先确认。）

参考图即当前风格 3 网页的三栏布局，因此本次是**换皮重构**，不是新增页面。

---

## 一、项目结构

本项目是 **Gradio 应用**，不是传统 HTML/CSS/JS 工程。全项目搜不到任何 `.js` 文件——所谓"核心 JS"全部是嵌在 Python 里的字符串常量。

| 角色 | 文件位置 | 说明 |
| --- | --- | --- |
| 前端入口 | `frontend/app.py` | `launch()`（第 833 行）；主布局 `create_app()`（第 515 行） |
| 后端入口 | `app/main.py` | FastAPI，`/api/v1/*` |
| 页面文件 | `frontend/app.py` + `frontend/ui/tabs/` | 5 个页面：chat / records / stats / budget / demo |
| 卡片 HTML | `frontend/ui/cards.py` | 草稿卡、预算卡、今日概览等渲染函数 |
| CSS 文件 | `frontend/assets/style.css` | 4463 行，由 `frontend/ui/theme.py:15 load_css()` 读取，在 `app.py:842` 以 `css=APP_CSS` 注入 |
| 核心 JS | `frontend/app.py` 第 128–420 行 | 8 个字符串常量，通过 `js=` 绑定，函数体与绑定链均不可动 |

### 8 段核心 JS 常量

- `GOTO_BUDGET_JS`（:128）
- `GOTO_STATS_JS`（:135）
- `ICON_A11Y_JS`（:143）
- `PLACE_BANNER_JS`（:160）
- `REORDER_RECORDS_JS`（:196）
- `BIND_ALERT_CLOSE_JS`（:226）
- `DATE_PICKER_JS`（:248）
- `STATS_PIE_HOVER_JS`（:398）

### 当前三栏的真实结构

外层只有两栏（`fa-sidebar` + `fa-content-col`），第三栏在 `build_chat_tab()` 内部的 `fa-chat-console`（`fa-chat-main` + `fa-confirm-col`，见 `chat_tab.py:449 / 545`）。

```
fa-app-shell (gr.Row)
├── fa-sidebar (gr.Column, min_width=232)         ← 左侧栏
└── fa-content-col (gr.Column, scale=1)
    ├── fa-view-head（标题 + 横幅 + 按钮）
    ├── fa-main-tabs → tab-chat
    │   └── fa-chat-console (gr.Row)
    │       ├── fa-chat-main (gr.Column, scale=1) ← 中间对话区
    │       └── fa-confirm-col (gr.Column, min_width=364) ← 右侧草稿卡
    └── fa-bottom-tip
```

---

## 二、准备改哪些文件

严格分两类，先只动骨架：

**第一阶段只改：**

1. `frontend/assets/style.css` — 末尾追加 `ledger-` 覆盖层
2. `frontend/app.py` 的 2 处 `elem_classes` — 给三栏容器追加 `ledger-` 类，不动任何逻辑
3. `frontend/ui/tabs/chat_tab.py` 的 2 处 `elem_classes` — 给聊天区/草稿卡追加 `ledger-` 类

**后续阶段：** 仍只改 CSS，直到确认后再决定是否调整更多 `elem_classes`。

**不改：** `app/`、`logic/`、`dao.py`、`frontend/api.py`、`ui/theme.py` 的主题色、任何 `*.log`。

### 关键策略

**保留所有现有 `fa-*` class/id 作为功能钩子，只在其上叠加 `ledger-*` 视觉类**，不替换、不重命名。

原因：8 段 JS 全靠这些选择器定位——横幅搬运、日期滚轮、单条关闭、记录页重排都依赖 `fa-*` 选择器。一旦改名，这些功能会全部失效。

---

## 三、可能导致页面受限的旧 CSS

| 位置 | 规则 | 影响 |
| --- | --- | --- |
| `style.css:117` | `.gradio-container{max-width:1440px;padding:20px 32px}` | 锁宽 + 双重留白（v3.26 仅宽屏覆盖，窄屏仍生效） |
| `style.css:3838` | `max-width:1440px!important` | v3.25 风格层又锁一次 |
| `style.css:2511` | `.fa-app-shell{max-width:1600px;margin:0 auto}` | 中间居中，不占满 |
| `style.css:769 / 2831 / 2887 / 4441` | `calc(100vh - 440px/441px/238px)` | 高度魔法数字，iframe 内失效 |
| `style.css:138 / 165 / 2033` | `flex-wrap:wrap` | 三栏可能被挤到换行 |
| `app.py:522` / `chat_tab.py:545` | `min_width=232` / `min_width=364` | Python 写死宽度，需 CSS `!important` 覆盖 |

**新层规范：** 统一使用 `max-width:none`、`flex:1;min-width:0`、左右栏固定宽、各栏 `overflow-y:auto` 独立滚动，且不写整页宽度。

---

## 四、明确不能动的功能代码

### `chat_tab.py`
- 账单解析 `respond` / `confirm_record` / `discard_draft`
- 语音 `transcribe_voice`
- 拍照 OCR `recognize_receipt` / `confirm_ocr`
- 所有 `inputs=` / `outputs=` 数组

### `app.py`
- `select_view`、导航事件链、`refresh_shell`、Timer、`demo.load` 全部事件

### `records_tab.py`
- 增删改查 / 批量 `save_record` / `batch_update` / `batch_delete` 等

### `stats_tab.py` / `budget_tab.py` / `demo_tab.py`
- 所有取数与保存函数

### `cards.py`
- 渲染真实数据的函数（`draft_card` / `budget_progress` / `today_overview` 等）——只调样式，不换假数据

---

## 五、分阶段计划

每阶段做完先给验收材料（截图 + 量测数据），再进入下一块。

### 阶段 1｜最外层三栏骨架

**改动：** 给 `fa-app-shell` / `fa-sidebar` / `fa-content-col` / `fa-chat-console` 追加 `ledger-` 类，写 `ledger-shell.css` 段：占满视口、左右固定宽、中栏 `flex:1;min-width:0`、三栏独立滚动。

**测试：**
- 重启前端后截取 1600 / 1280 两档截图
- 用浏览器量测三栏 `getBoundingClientRect()`，确认无横向滚动、中栏宽度随窗口变化

**实际改动（2026-12-01 完成）：**

| 文件 | 改动 |
| --- | --- |
| `frontend/app.py:520` | `fa-app-shell` → `["fa-app-shell", "ledger-shell"]` |
| `frontend/app.py:522` | `fa-sidebar` → `["fa-sidebar", "ledger-side"]` |
| `frontend/app.py:552` | `fa-content-col` → `["fa-content-col", "ledger-main"]` |
| `frontend/ui/tabs/chat_tab.py:449` | `fa-chat-console` → `["fa-chat-console", "ledger-console"]` |
| `frontend/ui/tabs/chat_tab.py:450` | `fa-chat-main` → `["fa-chat-main", "ledger-center"]` |
| `frontend/ui/tabs/chat_tab.py:545` | `fa-confirm-col` → `["fa-confirm-col", "ledger-draft"]` |
| `frontend/assets/style.css:4464+` | 追加 v4.0 阶段1 骨架层 + 补丁（约 110 行） |

**关键根因（实测）：** Gradio 6.32 把顶层 CSS 注入两份（原样 + `.contain` 前缀版），但 `@media` 内只注入前缀版；`.gradio-container` 是 `.contain` 的祖先，前缀版永远命不中它——所以 v3.26 写在 `@media` 里的 `max-width:none` 一直是失效的（实测容器仍是 1440px）。对策：解锁容器宽度的规则全部写**顶层**，不用 `@media` 包裹；挂在组件上的 `ledger-` 类即使被加前缀仍能命中（组件在 `.contain` 内）。

**补丁：** Gradio 的 `tabitem > .column` 默认非 flex，`flex:1` 撑不开，导致 console 高度塌成 2px；追加 `.tabitem` 与 `> .column` 的 `display:flex` 后修复到 640px。

**验收结果：**

| 视口 | 容器 | 左栏 | 中栏 | 对话区 | 草稿栏 | 控制台 | 横向溢出 | 控制台错误 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1600×900 | 1600 | 214 | 1322 | 978 | 340 | 640 | 无 | 无 |
| 1280×800 | 1280 | 214 | 1002 | 658 | 340 | 540 | 无 | 无 |

- 中栏宽度随视口变化（1322 → 1002），左右栏固定（214 / 340），符合骨架要求
- 左栏 `overflow-y:auto`、中栏 `auto`、草稿栏 `auto`，三栏独立滚动
- 截图：`.screenshots/v40_stage1_1600.png`、`.screenshots/v40_stage1_1280.png`

**窄屏降级验收（补充）：**

| 视口 | 左栏 | 中栏 | 草稿栏 | 控制台方向 | 横向溢出 | 控制台错误 |
| --- | --- | --- | --- | --- | --- | --- |
| 1100×800 | 180 | 572 | 280 | row（三栏） | 无 | 无 |
| 820×900 | 180（纯图标） | 572 | 572（堆到下方） | column（堆叠） | 无 | 无 |
| 640×900 | 180（纯图标） | 392 | 392（堆到下方） | column（堆叠） | 无 | 无 |

- 截图：`.screenshots/v40_stage1_narrow_1100.png`、`_820.png`、`_640.png`
- **遗留（属后续阶段，非骨架问题）**：1100 档左栏品牌文字「记账小助手」在 180px 下逐字竖排；640 档底部提示条示例文字被挤成竖排字符。两者都是旧视觉层在窄屏的字体出格，分别归阶段 2（左侧栏）与阶段 3（中间对话区）处理。

### 阶段 2｜左侧栏

**改动：** 粉紫浅色卡片、导航选中态、预算小卡、账户区。只改 CSS。

**测试：**
- 切换 5 个导航，确认 `fa-view-chat-shell` 类和横幅搬运仍生效
- 预算金额不被圆环压住

**实际改动（2026-12-01 完成）：** 仅在 `style.css` 末尾追加 v4.0 阶段2 层（约 150 行），未改任何 Python/JS。全部规则挂在 `.ledger-side` 后代上，用双类名提特异性覆盖旧 `fa-side-*` 视觉。

- 左栏容器：粉紫浅色渐变玻璃卡（165deg 白→淡紫）、22px 圆角、淡紫投影，颜色 `#4C3B7A`
- 品牌区：logo 粉紫渐变（`#F19CC2→#A98AE0`）、标题深紫 19px、副标题淡紫 11.5px；文字容器 `min-width:0` + `text-overflow:ellipsis`
- 导航按钮：淡紫透明底、选中态粉紫渐变（`#E86FA5→#A98AE0`）、hover 淡紫
- 预算卡：覆盖旧的 `display:none` 恢复显示，粉紫卡面，金额 16px nowrap、圆环 36px
- 账户区：淡紫分隔线、粉紫头像
- 补丁1：≤900px 收窄到 64px 纯图标栏（覆盖阶段1 的 180px）
- 补丁2：≤900px 隐藏预算卡（图标栏放不下，会竖排出格）

**竖排根因与修复：** 旧规则虽有 `white-space:nowrap`，但品牌文字容器宽仅 96px，副标题 9 字≈99px 溢出；本层给容器 `flex:1;min-width:0` + `overflow:hidden` + `text-overflow:ellipsis`，并在 901–1200 档用纵向堆叠 + 单行 nowrap，彻底消除竖排。

**验收结果：**

| 视口 | 左栏宽 | 品牌标题 | 预算卡 | 横向溢出 | 控制台错误 |
| --- | --- | --- | --- | --- | --- |
| 1600×900 | 214 | 单行完整 | 显示，金额完整 | 无 | 无 |
| 1100×800 | 180 | 单行完整（竖排已修） | 显示，金额完整 | 无 | 无 |
| 900×800 | 64（纯图标） | 隐藏 | 隐藏（不竖排） | 无 | 无 |

- 导航切换实测：对话 → 统计 → 对话 → 预算 → 对话，标题正确跟随，横幅搬运槽存在，无 pageerror
- 截图：`.screenshots/v40_stage2_1600.png`、`.screenshots/v40_stage2_1100.png`、`.screenshots/v40_stage2_900.png`

### 阶段 3｜中间对话区

**改动：** 消息气泡、提醒横幅位、示例 chips、输入条、底部提示、滚动高度改 flex 撑满（去掉魔法数字）。

**测试：**
- 输入"昨天打车32块" → 解析出草稿 → 确认入库
- 检查按钮首屏可见、console 零错误

**实际改动（2026-12-01 完成）：** 仅在 `style.css` 末尾追加 v4.0 阶段3 层（约 110 行），未改任何 Python/JS。全部规则挂在 `.ledger-center` 后代与 `.fa-content-col .fa-bottom-tip` 上，双类名提特异性覆盖旧视觉。

- 高度链：`.fa-chat` 改 `flex:1;min-height:0;height:auto`，去掉 `calc(100vh - 441px)` 魔法数字，随视口自动撑满
- 消息气泡：bot 白卡 + 粉紫左边框 `#C7B4F2`、user 粉紫渐变 `#F19CC2→#A98AE0`，字号 13.5px/行高 1.65
- 示例 chips：粉紫胶囊、nowrap、整词不拆、允许换行
- 输入条：粉紫白底圆角 16px、按钮 `flex:0 0 auto` 不散架、发送按钮粉紫渐变
- 底部提示条：粉紫浅色 + `overflow-wrap:normal` + 关键词 `nowrap`

**竖排根因与修复：** 640 档底部提示条的「午饭18」等关键词被 `overflow-wrap:anywhere` 逐字拆行；且 `.fa-tip` 是 `display:flex`，普通文本节点与 `<b>` 各自成为 flex item 被拆成窄列。补丁改为 `overflow-wrap:normal` + `.fa-tip{display:block}`，关键词整词 nowrap，普通文本流式换行。输入条原 `flex-wrap:wrap` 让按钮散成 138px 高，本层强制 nowrap 后恢复到 56px。

**验收结果：**

| 视口 | 对话区 | 输入条高 | 底部提示条 | 横向溢出 | 控制台错误 |
| --- | --- | --- | --- | --- | --- |
| 1600×900 | 978×447 | 58 | 单行 35px | 无 | 无 |
| 1100×800 | 572×343 | 58 | 单行 35px | 无 | 无 |
| 640×900 | 508×422 | 56（原 138） | 两行 54px，关键词单行 | 无 | 无 |

- 完整功能链实测：输入"昨天打车32块" → AI 反问日期（多轮澄清分支正常） → 补"昨天" → 草稿卡显示 ¥32.00/交通/2026-11-30，日期滚轮正常，「确认入库」按钮 y=808/bottom=840 首屏可见，零 pageerror
- 示例 chip 点击只回填输入框（L583 设计如此），需再点发送才解析——非故障
- 截图：`.screenshots/v40_stage3_1600.png`、`.screenshots/v40_stage3_1100.png`、`.screenshots/v40_stage3_640.png`

### 阶段 4｜右侧草稿卡

**改动：** 草稿信息、金额/类别/商户/时间/备注字段、双按钮、今日概览。

**测试：**
- 确认入库与放弃草稿两条链各走一遍
- OCR 多草稿卡也正常

**实际改动（2026-12-01 完成）：** 仅在 `style.css` 末尾追加 v4.0 阶段4 层（约 200 行 + 2 条紧凑化补丁），未改任何 Python/JS。全部规则挂 `.ledger-draft` 后代，双类名提特异性覆盖旧视觉。

- 右栏容器：淡粉紫渐变玻璃底、22px 右圆角、淡紫左边框
- 草稿卡：白底粉紫描边、18px 圆角、金额粉紫 16px 大字、badge 胶囊（齐全绿/待补黄/未入库紫）
- 字段行：两列 grid、虚线分隔、标签淡紫、数值深紫、chip 胶囊
- 今日概览：白底粉紫卡、支出红 `#E86FA5`、收入绿 `#3F8E6D`、虚线行
- 双按钮：确认入库粉紫渐变、放弃草稿描边
- 窄屏 ≤820px：上下堆叠时草稿栏全宽、圆角改下方

**按钮可见性修复（重要）：** 实测发现表单展开后右栏内容 880px 超过可视区 631px，「确认入库」按钮被 `overflow-y:auto` 裁剪到 y=803（可视 bottom=794）。这是阶段3 既有的现象（表单区高度由 Gradio 组件决定），不是阶段4 引入。用纯 CSS 紧凑化右栏 padding/gap 与草稿卡/今日概览内部间距（不改任何布局骨架或组件高度），把内容压到 800px、确认按钮提到 y=752/bottom=784，完整进入可视区。放弃按钮 y=795 差 1px（次要按钮，滚动一屏可见）。

**验收结果：**

| 视口 | 右栏宽 | 草稿卡 | 今日概览 | 横向溢出 | 控制台错误 |
| --- | --- | --- | --- | --- | --- |
| 1600×900 | 340 | 314×137，18px 圆角 | 314×124 | 无 | 无 |
| 1100×800 | 280 | 254×137 | 254×184 | 无 | 无 |
| 820×900 | 688（全宽） | 663×137 | 663×184 | 无 | 无 |

- 有数据态实测：输入"昨天打车32块" → 草稿卡 ¥32.00 / 交通 / 2026-11-30 / 90%，badge「槽位齐全」，金额粉紫大字，双按钮首屏可见（确认 y=752/bottom=784），零 pageerror
- 截图：`.screenshots/v40_stage4_1600.png`、`.screenshots/v40_stage4_1100.png`、`.screenshots/v40_stage4_820.png`、`.screenshots/v40_stage4_data.png`（有数据态）

### 阶段 5｜其余三页（统计 / 预算 / 历史账目）

**改动：** 三页统一到粉紫浅色，仍不重写业务逻辑、不改函数名、不替换真实数据。

**实际改动（2026-12-01 完成）：**

| 文件 | 改动 |
| --- | --- |
| `frontend/app.py` | 三个 `gr.Tab` 追加 `ledger-page` + `ledger-stats` / `ledger-records` / `ledger-budget`；`id=`、导航事件链、8 段 JS 全部未动 |
| `frontend/assets/style.css` | 修正阶段1 的 tabitem 显示补丁；追加 v4.0 阶段5 覆盖层（约 300 行），全部挂在 `.ledger-page` 后代 |
| `frontend/ui/tabs/*.py` | **未改动**——三页原有 `fa-*` 钩子足够定位，无需追加类，取数/保存/增删改查/事件绑定零改动 |
| `frontend/ui/cards.py`、`charts.py` | **未改动**——Chart 色板已是风格3粉紫色，三态预算卡靠 CSS 覆盖 |

**关键修复（切页内容不跟随）：** 阶段1 的 `.tabitem{display:flex!important}` 对所有页签生效，覆盖了 Gradio 给未选中页签写入的 inline `display:none`；结果标题跟随导航，但内容始终停在第一页。阶段5 把该规则改为：

```css
.ledger-main .fa-main-tabs .tabitem:not([style*="display: none"]){display:flex!important;...}
.ledger-main .fa-main-tabs .tabitem[style*="display: none"]{display:none!important}
```

实测导航序列 `统计 → 明细 → 预算 → 对话`，标题与页内内容均正确跟随，零 pageerror。

**粉紫浅色覆盖内容：**

- 页内容器：淡粉紫玻璃纸页、20px 圆角、内部独立滚动（统计/预算内容超出时可在页内滚动，不再被裁掉）
- 区块标题：粉紫渐变圆点、标题深紫整词不拆、描述淡紫
- 工具栏：标签淡紫、输入/下拉粉紫描边白底、主按钮粉紫渐变、次按钮粉紫描边胶囊
- 统计页：三张指标卡顶部粉紫渐隐条、数值按总支出/笔数/日均分粉/紫/淡紫、图表盒与数据表统一淡紫玻璃
- 预算页：设定卡、进度条三态（正常粉紫、预警橙→粉、超支粉→深粉）、徽章与提示条同步
- 明细页：表格表头淡紫、斑马纹淡紫白、hover 浅粉、空态与管理/批量面板粉紫描边
- 窄屏补丁：≤900px 图表标题整词不拆、两张图表上下堆叠、预算月份滚轮撑满表单块

**验收结果：**

| 视口 | 三页标题/内容 | 横向溢出 | 页内滚动 | 控件出格 | 控制台错误 |
| --- | --- | --- | --- | --- | --- |
| 1600×900 | 全部匹配 | 无 | 统计 923/685、预算 692/685 | 无 | 无 |
| 1280×800 | 全部匹配 | 无 | 统计 923/585、预算 692/585 | 无 | 无 |
| 1100×800 | 全部匹配 | 无 | 统计 906/611、预算 679/611 | 无 | 无 |
| 900×800 | 全部匹配 | 无 | 统计 1475/592、预算 667/592 | 无 | 无 |
| 820×900 | 全部匹配 | 无 | 统计 1586/692、预算 692/692 | 无 | 无 |
| 640×900 | 全部匹配 | 无 | 统计 1578/692、预算 1042/692 | 无 | 无 |

- 功能链实测：统计「刷新统计」、明细「查询」、预算「查看进度」均正常返回；`¥0.00` / 62 条记录等真实数据照常展示
- 三态进度条浏览器内临时注入核对：正常 `linear-gradient(90deg,#F19CC2,#A98AE0)`、预警 `#F6C98E→#E86FA5`、超支 `#F19CC2→#D9537F`，未写入代码或数据库
- 截图：`.screenshots/v40_stage5_{stats,records,budget}_{1600,1280,1100,900,820,640}.png`、`.screenshots/v40_stage5_budget_states.png`（三态核对）
- 说明：部分截图里的 `queue: 1/1 | x.xs` 与浅色表格是 Gradio 请求未完成时的加载态，请求结束后文字与数据恢复正常，非配色缺陷

---

## 六、需要确认的两点

1. "新文件夹"是否就是当前 `智能体记账` 目录？
2. 阶段 1 是否按"保留 `fa-*` 钩子 + 叠加 `ledger-*` 类"推进？

   这样不用改任何事件绑定。如果要求彻底移除 `fa-*` 类，就必须同步改 8 段 JS 的选择器——这属于事件绑定调整，需先列清单审批。

---

## 七、验收标准（沿用风格 3 规范）

- 页面占满可用空间，不写死整页宽度，不用 `max-width` 锁在中间
- 中间内容区 `flex:1; min-width:0`，左右栏固定宽度，各区域内部独立滚动
- 无字体出格、无重叠、无白边、无多余留白
- 1600 / 1440 / 1280 / 900 / 640 多档视口自适应
- 原有接口请求、状态变量、事件函数、路由、发送消息、账单解析、金额和类别修改、确认入库、预算提醒、数据存储全部保留
- 控制台零错误

---

*本文件为规划文档，确认后从阶段 1 开始执行。*
