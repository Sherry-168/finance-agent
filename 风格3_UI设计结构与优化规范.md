# 风格 3（粉紫玻璃）UI 设计结构与优化规范

> 版本：v1.0　日期：2026-11-30
> 来源：`风格效果图/风格3_粉紫玻璃.html`（855 行，静态效果图）
> 用途：后续把风格 3 落到真实网页、或继续优化 UI 时的**唯一事实来源**。任何样式改动都必须先对照本文档，改完按第 8 章验收清单逐项核对。
> 适用页面：对话记账、历史账目、统计图表、预算中心、演示入口（共 5 页）。

---

## 0. 优化前必读：三条铁律

1. **风格 3 是"覆盖层"，不是重写。** 它由「底层账页系统 + 上层粉紫玻璃覆盖层」两套 `<style>` 叠加而成。覆盖层靠**更高优先级 + 后置顺序**生效。优化时**只改覆盖层**，底层作为回退骨架保留；一旦删掉底层，日期选择器、动效、响应式断点全部失效。
2. **所有颜色、圆角、阴影都走 CSS 变量。** 覆盖层只重定义 `:root` 变量与少量组件选择器。禁止在组件里散写死色值，否则换肤/微调会漏改。
3. **改任何一处，必须回归三件事**：字体不出格（第 5 章）、无多余留白（第 6 章）、屏幕自适应（第 7 章）。这三件是历史上反复出问题的地方，验收清单见第 8 章。

---

## 1. 架构总览：双层 CSS 叠加

```
<style> A：账页 Ledger Sheet 底层（第 8–328 行）
  ├─ :root 设计变量（米白纸页基线）
  ├─ 全局骨架 / 侧栏 / 内容列
  ├─ 五大页面全部组件的选择器与结构样式
  ├─ 动效 keyframes
  └─ 响应式断点（1199 / 900 / 640 宽，760 高）

<style> B：粉紫玻璃覆盖层（第 330–406 行）  ← 日常优化只动这里
  ├─ :root 变量重新赋值（粉紫色板）
  ├─ body 渐变背景
  ├─ app-shell / sidebar / content-col 玻璃化
  ├─ 组件批量圆角+阴影（一条选择器覆盖 12 类卡片）
  ├─ 按钮/徽章胶囊化、渐变化
  ├─ 图表颜色定点替换
  └─ tip / bottom-tip 收尾
```

关键机制：覆盖层使用 `!important` + 后置顺序压过底层。例如底层 `.fa-panel{background:var(--fa-surface);border:1px solid var(--fa-border)}`，覆盖层用
`.fa-panel,.fa-chat-console,...{background:rgba(255,255,255,.82)!important;border:1px solid rgba(255,255,255,.95)!important;border-radius:20px!important;box-shadow:0 10px 28px rgba(140,115,200,.10)!important;backdrop-filter:blur(10px)}`
一次性统一 12 类卡片。**新增卡片组件时，必须把它加进这条选择器列表**，否则会出现"别的卡片是玻璃、新卡片是白纸"的割裂。

---

## 2. 设计 Token（覆盖层最终值）

### 2.1 色彩变量（`:root`，第 332–344 行）

| 语义 | 变量 | 值 | 用途 |
| --- | --- | --- | --- |
| 页面底 | `--fa-bg` | `#F7F4FF` | 页面基色（实际被 body 渐变覆盖） |
| 卡面 | `--fa-surface` | `rgba(255,255,255,.88)` | 半透明玻璃卡片 |
| 次面 | `--fa-surface-2` | `#F0ECFB` | 内嵌区、表头、网格线 |
| 主字 | `--fa-ink` | `#3A3358` | 正文 |
| 次字 | `--fa-ink-2` | `#524A70` | 次级文字 |
| 弱字 | `--fa-muted` | `#7E7796` | 标签、提示 |
| 描边 | `--fa-border` | `#E5DFF5` | 输入框/表格细线 |
| 品牌深 | `--fa-brand-900` | `#4C3B7A` | 大数字、标题 |
| 品牌主 | `--fa-brand-700` | `#7B62C9` | 按钮、链接、强调 |
| 品牌中 | `--fa-brand-600` | `#8B73D6` | hover |
| 品牌亮 | `--fa-brand-500` | `#9B84E0` | focus 环 |
| 品牌浅 | `--fa-brand-300` | `#C7B4F2` | 气泡左边框、提示左边框 |
| 品牌极浅 | `--fa-brand-50` | `#F0EBFC` | hover 底、选中底 |
| 印章/超支 | `--fa-seal` / `--fa-over` | `#E86FA5` | 超支、确认按钮、印章 |
| 超支底 | `--fa-over-soft` | `#FDE8F2` | 超支提示底 |
| 预警 | `--fa-warning` | `#D99A44` | 预警色 |
| 预警底 | `--fa-warning-soft` | `#FFF1DD` | 预警提示底 |
| 收入/正常 | `--fa-income` | `#55B9A8` | 收入、正常态 |
| 正常底 | `--fa-success-soft` | `#E6F8F2` | 正常态底 |

八类支出色（环形图/图例/类别点，**顺序固定，勿调换**）：
`food #F6A5C0` · `transport #A9BEF5` · `shopping #C4A6EE` · `housing #F6C98E` · `entertainment #7FD8CC` · `medical #F28FA8` · `education #8FB8F0` · `other #C2C8A8`

### 2.2 背景（第 345 行，必须整条保留）

```css
body{
  background:
    radial-gradient(circle at 12% 8%, #FFE6F2 0, transparent 32%),
    radial-gradient(circle at 88% 12%, #E5E9FF 0, transparent 30%),
    linear-gradient(145deg,#F9F5FF,#FFF6F8 55%,#F2F7FF)!important;
  background-attachment:fixed!important;
}
```
> `background-attachment:fixed` 让长页滚动时渐变不跟着动，是"粉紫玻璃"质感的关键，删掉会显得廉价。

### 2.3 字体

| 用途 | 字体栈 | 说明 |
| --- | --- | --- |
| 标题 `--font-title` | `"PingFang SC","Microsoft YaHei",sans-serif` | 覆盖层把底层衬线体改为无衬线，风格更柔和 |
| 数字 `--font-num` | `"Bahnschrift","DIN Alternate","Roboto Condensed",Consolas,monospace` | 底层定义，等宽数字 `font-variant-numeric:tabular-nums` |
| 正文 `--font-sans` | `"PingFang SC","Microsoft YaHei","Noto Sans SC",-apple-system,"Segoe UI",sans-serif` | 底层定义 |
| 基础字号 | `14px`，行高 `1.65` | `body`，窄屏 `<640px` 提升到 `16px` |

对话字号用视口高度联动（底层第 124/145 行）：
- `.fa-chat-console{--fa-chat-fs:clamp(12.5px, calc(1.35vh + 4px), 14px)}`
- `.fa-confirm-col{--fa-draft-fs:clamp(13px, calc(1.05vh + 5px), 14.5px)}`
- 矮屏 `<760px` 高时收紧为 `clamp(12px,calc(1.15vh + 4px),13px)` / `clamp(12.5px,calc(1vh + 5px),13.5px)`

### 2.4 圆角 / 阴影 / 间距 / 动效

| 类别 | 数值 |
| --- | --- |
| 外层容器（侧栏、内容列） | `24px` |
| 卡片（12 类统一） | `20px` |
| 对话框内页 / 图表画布 / 输入框 | `16px` / `14px` / `12px` |
| 气泡 / 图例块 / 分页按钮 | `16px` / `10px` / `12px` |
| 按钮 / 徽章 / 胶囊标签 / 进度条 | `999px` |
| 外阴影（容器） | `0 12px 36px rgba(130,105,190,.12)` |
| 内阴影（卡片） | `0 10px 28px rgba(140,115,200,.10)` |
| 按钮阴影 | `0 6px 16px rgba(190,130,210,.28)` |
| 选中导航阴影 | `0 6px 16px rgba(200,150,220,.28)` |
| 毛玻璃 | 侧栏 `blur(16px)`、内容列 `blur(14px)`、卡片 `blur(10px)` |
| 布局间距 | app-shell `gap:16px;padding:16px`；内容列内边距 `22px`；卡片内边距 `14–16px` |
| 动效 | `--fa-motion-fast:160ms`、`--fa-motion:220ms`、`--fa-motion-slow:320ms`，缓动 `cubic-bezier(.2,.7,.2,1)` |
| 关键帧 | `print`（气泡淡入）、`pageIn`（切页）、`pushIn`（确认卡）、`stamp`（印章）、`drop`（横幅） |
| 无障碍 | `@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}` 必须保留 |

---

## 3. 布局骨架与容器规则

```
body（粉紫渐变背景，fixed）
└─ .fa-app-shell  flex; gap:16px; padding:16px; max-width:none; 背景透明
   ├─ .fa-sidebar   sticky; top:0; 214px 宽; height:calc(100vh - 32px); 玻璃圆角 24px
   │   ├─ .fa-sidebar-brand   logo「记」+ 标题 + 副标题
   │   ├─ .fa-side-budget     本月支出 + conic-gradient 环 + 进度条 + 剩余/总额
   │   ├─ .fa-nav-group × 3   记账 / 分析 / 管理
   │   ├─ .fa-sidebar-btn × 5 对话记账 / 统计图表 / 预算中心 / 历史账目 / 演示入口
   │   └─ .fa-side-account    头像 + 账户名
   └─ .fa-content-col  flex:1; min-width:0; min-height:calc(100vh - 32px); 玻璃圆角 24px
       ├─ .fa-view-head  grid(auto 1fr auto)，标题/面包屑 + 横幅槽 + 操作按钮列
       ├─ .fa-page × 5  只一个 .is-active 可见，切页有 pageIn 动效
       └─ .fa-bottom-tip  底部固定提示条（margin-top:auto 贴底）
```

必须遵守的容器规则：
- `.fa-content-col{flex:1;min-width:0}` 和 `.fa-app-shell` 的 `min-width:0` 是防止内容把 flex 撑破的关键，**不可删**。
- 侧栏用 `position:sticky;top:0;align-self:flex-start`，实现"右侧滚动、左侧固定"。真实网页里若 Gradio 的 `.column` 默认 `flex-wrap:wrap` 会把布局冲垮，需强制 `flex-wrap:nowrap!important`。
- `.fa-view-head` 在 `≤1199px` 变为 `grid-template-columns:1fr auto`，横幅槽 `grid-column:1/-1;grid-row:2` 独占第二行；侧栏操作按钮列 `.fa-view-actions-stack{width:132px;white-space:nowrap}` 是竖排两按钮。
- 切页只切 `.fa-page.is-active`，侧栏高亮同步切 `.fa-sidebar-btn.is-active`，并用 `TITLES` 映射更新标题/面包屑。

---

## 4. 五大页面组件清单

**对话记账 `#tab-chat`**
- `.fa-chat-console`：`grid-template-columns:minmax(0,1fr) 340px;overflow:hidden`；左 `.fa-chat-main`（圆角 `20px 0 0 20px`），右 `.fa-confirm-col`（圆角 `0 20px 20px 0`）。两列**等高对齐**，交接处无白缝。
- 左列：`.fa-chat-log`（滚动日志，`min-height:235px`，矮屏 `190px`）→ `.fa-example-chips` → `.fa-composer`（输入栏）→ `.fa-tip`。
- 气泡：`.fa-bubble.ai` 白底 + 左边 4px `#C7B4F2`；`.fa-bubble.user` 粉紫渐变 + 白字；`max-width:84%`（窄屏 96%）。
- 右列：`.fa-draft`（草稿卡）→ `.fa-tip` → `.fa-draft-form`（两列表单）→ `.fa-today`（今日概览，`margin-top:auto` 贴底）。
- 草稿字段 `.fa-draft-body{display:grid;grid-template-columns:1fr 1fr;column-gap:16px}`。

**历史账目 `#tab-records`**
- `.fa-toolbar` 筛选栏：`flex;flex-wrap:wrap;align-items:flex-end;gap:11px`，字段 `.fa-field{min-width:132px}`；按钮 `min-height:38px`。
- `.fa-table-wrap > .fa-table`：表头 `.fa-surface-2` 底，单元格 `white-space:nowrap`，选中行 `box-shadow:inset 3px 0 0 var(--fa-seal)`。
- `.fa-pager` 分页：`flex;justify-content:space-between`，"上一页/下一页"同排。
- 管理模式：`.fa-manage-bar` + `.fa-flow-panel`（更正/删除二选一，用 `[hidden]{display:none!important}` 控制）。

**统计图表 `#tab-stats`**
- `.fa-toolbar`（统计月份/趋势天数/刷新统计）→ `.fa-metric-grid`（3 卡 `repeat(3,1fr)`）→ `.fa-stats-charts`（2 图 `1fr 1fr`）。
- 环形图 `.fa-donut` 180×180 SVG，扇区悬停按 `--dx/--dy` 凸出 7px；`.fa-donut-center` 88px 居中显示总额；`.fa-legend` 两列。
- 折线图 SVG viewBox `0 0 420 210`，`width/height:100%` 自适应容器。

**预算中心 `#tab-budget`**
- `.fa-budget-layout{grid-template-columns:minmax(260px,2fr) minmax(0,3fr);gap:16px}`：左设定表单，右进度列表。
- `.fa-bar{height:14px;border-radius:999px}` + `.fa-bar-fill` 按 `data-w` 动画宽度；三态 `is-warning` / `is-over` / 正常。
- 月份控件与"预算维度""预算金额"是同一 `.fa-field`，**左边界必须对齐、同宽**（历史踩坑见 9 章）。

**演示入口 `#tab-demo`**
- `.fa-demo-card{max-width:720px}` + 操作 `.fa-toolbar` + 结果区 `.fa-demo-result`。

---

## 5. ★ 防字体出格规范（最高频问题）

字体出格的根因只有三类：**不换行**、**容器被撑破**、**字号与框高不匹配**。对应规则必须成对出现：

### 5.1 需要"绝不换行"的元素 → 加 `white-space:nowrap`
| 元素 | 规则位置 | 现状 |
| --- | --- | --- |
| `.fa-banner-title` | 底层 86 行 | `white-space:nowrap`（标题一行） |
| `.fa-banner .fa-mini-btn` / `.fa-alert-badge` | 底层 89/92 行 | `white-space:nowrap` |
| `.fa-view-actions-stack .btn` | 底层 76 行 | `white-space:nowrap`，按钮列宽 132px |
| `.fa-field-value` | 底层 159 行 | `white-space:nowrap;overflow:hidden;text-overflow:ellipsis` |
| `.fa-table th/td` | 底层 190/191 行 | `white-space:nowrap` |
| `.fa-donut-center b/span` | 底层 275/276 行 | `white-space:nowrap` |
| `.fa-legend div` | 底层 278 行 | `white-space:nowrap;min-width:0` |
| 管理模式「退出管理」按钮 | 经验规则 | 按钮 `min-width:80px;white-space:nowrap;overflow:visible`，防竖排出格 |

> **新增按钮/标签时自检**：文案超过 6 个汉字（如"一键灌入演示数据"）必须 `white-space:nowrap` + 足够宽度，或显式允许换行并给足高度。历史上"退出管理"就是因为按钮只有 60px 且允许换行，文字竖排溢出框外。

### 5.2 长文本要"优雅省略或任意处换行"，不能硬撑
- 单行长值：`.fa-field-value` → `overflow:hidden;text-overflow:ellipsis`（配 `min-width:0`）。
- 多行消息：`.fa-banner-msg` → `overflow-wrap:anywhere;white-space:normal;width:100%;min-width:0`（长数字/超长文案在任意字符处断行）。
- 表格窄屏：外层 `.fa-table-wrap{overflow-x:auto}`（若真实网页表格出框，加横向滚动，不要压缩字号）。

### 5.3 容器不被撑破
- 所有 flex/grid 子项加 `min-width:0`（已在 `.fa-content-col`、`.fa-chat-main`、`.fa-confirm-col`、`.fa-banner-body`、`.fa-field-value`、`.fa-legend div`、`.fa-date-col` 应用）。
- 数字统一 `.num{font-family:var(--font-num);font-variant-numeric:tabular-nums}` 等宽，避免金额跳动导致宽度变化。
- 大数字字号靠 `clamp()` 与容器高度联动，禁止写死超大 px（`.fa-metric-value` 34px 是上限）。

**判定标准**：任何文字都必须完整显示或被省略号截断，**不允许半个字贴在边框外、不允许竖排、不允许被裁切成上下两截**。

---

## 6. ★ 防留白规范

留白指两类：① 元素周围多出的空隙/白边；② 卡片与背景色不一致形成的"白框"。

### 6.1 基础清零
```css
*{box-sizing:border-box}
html,body{margin:0;padding:0}
```
这两条在底层 23–24 行，必须保留。

### 6.2 容器间距统一
- `.fa-app-shell{padding:16px;gap:16px;background:transparent}` —— 渐变背景从缝隙透出，是风格3的呼吸感来源；**不要设成 0**（会贴边），也不要加大（留白过多）。
- 页面内边距：桌面 `14px 22px 26px`；`≤1199px` 为 `16px 18px 22px`；`≤640px` 为 `12px 12px 20px`。三档必须成套修改。
- 对话区拼接：`.fa-chat-main{border-radius:20px 0 0 20px}` 与 `.fa-confirm-col{border-radius:0 20px 20px 0}` + 父级 `overflow:hidden`，保证左右两列无缝拼接、无白角。

### 6.3 历史踩过的"白边"根因（务必避免重犯）
1. **Gradio 6 把 `border:1px solid var(--x)` 展开成空规则**，只剩 `border-left` 生效 → 卡片只有一条线、其余三边像白纸。修法：四边用**字面色值 longhand** 写全（`border-top/right/bottom/left`），不要只写 `border`。
2. **圆角优先级覆盖**：底层 `.fa-confirm-col .fa-draft{border-radius:...}`（0,2,0）会压过 `.fa-draft{border-radius:0}`（0,1,0）。风格3已统一为 `20px`，改动时注意选择器权重，别让某条 `!important` 漏网导致圆角不一致。
3. **气泡右侧 60px 外边距**：Gradio chatbot 默认给 `.message` 预留右间距，导致气泡不贴边。修法：`.fa-chat .message{max-width:100%!important;width:100%!important}` 并把外层 margin 清零。
4. **确认卡外层 12px 内边距**：Gradio HTML 容器自带 padding，形成米色留白。修法：对外层 `html-container` 显式 `padding:0`。
5. **预算表单米色块**：预算表单不在 `.fa-toolbar` 内时，会沿用 Gradio 默认 `.form{background:var(--border-color-primary)}`。修法：`.fa-panel>.form{background:transparent;border:0;padding:0}`。

### 6.4 阴影与描边的"假留白"
玻璃卡靠 `rgba(255,255,255,.82)` + `blur(10px)` 呈现，若某组件漏了覆盖层选择器，会露出底层的米白 `#FFFCF5`，看起来像"白边"。**新增组件务必加入第 1 章那条 12 类卡片选择器列表**。

---

## 7. ★ 屏幕自适应规范

### 7.1 弹性布局原则
- 一切宽度用 `fr` / `minmax(0,1fr)` / `%`，**禁止写死大宽度 px**。历史教训：表单 `min-width:640px` 会把窄屏撑破 → 统一改 `min-width:0`。
- 高度用 `vh` / `dvh` / `min-height` + `overflow-y:auto`，不要固定 `height`。
- 字号用 `clamp(下限, 视口关联值, 上限)`，让文字随屏幕缩放但有上下限。
- 兼容优先用 `100vh`；底层虽写了 `height:100dvh`，但旧版 Edge 不支持，覆盖层用 `calc(100vh - 32px)` 兜底。

### 7.2 断点表（底层 323–327 行 + 覆盖层 347/359 行）

| 断点 | 触发后的关键变化 |
| --- | --- |
| `≤1199px` | `.fa-page` 内边距缩小；`.fa-chat-console` 右列 340px；`.fa-view-head` 变两列、横幅独占第二行 |
| `≤900px` | 侧栏收为 64px 图标模式（隐藏文字/预算/分组/账户）；`.fa-chat-console`、`.fa-budget-layout`、`.fa-stats-charts` 全部单列；`.fa-edit-grid` 变 2 列 |
| `≤640px` | `body` 字号升 16px；页面内边距 12px；`.fa-chat-head` 换行；`.fa-banner-wrap` 单列；`.fa-metric-grid` 单列；气泡 `max-width:96%` |
| `≤760px`（高） | 收紧对话字号与留白；`.fa-chat-log{min-height:190px}`；对话页保持一屏可见 |

侧栏窄屏规则（900px）关键写法：
```css
.fa-sidebar{flex-basis:64px;width:64px;padding:20px 8px}
.fa-sidebar-brand>div:last-child,.fa-side-budget,.fa-nav-group,
.fa-side-account>div:last-child,.fa-sidebar-btn span{display:none}
.fa-sidebar-btn{justify-content:center;padding:10px 0}
```

### 7.3 验证视口（必须全部通过）
`1600×900`、`1000×800`、`1600×768`、窄屏 `900×800`、`640×800`。检查：无横向滚动条、侧栏固定、对话/确认卡等高、图表不溢出、字号可读。

---

## 8. ★ 优化 SOP 与验收清单

### 8.1 每次改 UI 的标准流程
1. **备份**：改前确认 `风格3_粉紫玻璃.html`（或真实 `frontend/assets/style.css`）已纳入版本管理。
2. **只改覆盖层**：静态效果图改第 330–406 行；真实网页改 `style.css` 末尾的 v3.x 覆盖层。不要动底层骨架。
3. **同步变量**：颜色/圆角/阴影变化先改 `:root` 变量，再看组件是否需要单独覆盖。
4. **新增组件**：先加进第 1 章那条 12 类卡片选择器，再单独微调。
5. **重启加载**：真实网页需重启 Gradio 前端才能加载新 CSS（注意清理代理：`unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy`）。
6. **按 8.2 清单验收**，任一项不通过就回退。

### 8.2 验收清单（逐项打勾才允许交付）
- [ ] **字体**：所有按钮/标签文字完整显示，无竖排、无出框、无上下被裁切。
- [ ] **字体**：长金额/长商户名用省略号截断，不撑破卡片。
- [ ] **留白**：卡片四边描边完整，无三边缺失的"白纸"现象。
- [ ] **留白**：对话左列与确认右列拼接处无白缝、无白角；气泡贴边。
- [ ] **留白**：app-shell 四周 16px 呼吸边距存在且均匀，非 0 也非过大。
- [ ] **对齐**：同类控件（统计月份/趋势天数、开始/结束日期、预算月份/维度/金额）等宽同高、左边界对齐。
- [ ] **适配**：1600/1000/900/640 宽 + 768 高五个视口无横向滚动、无错行。
- [ ] **固定**：右侧滚动时左侧栏不动；对话页一屏可见。
- [ ] **交互**：日期滚轮可选到 2040、可多选；批量更正/删除面板只显示一组、点击有响应；分页同排。
- [ ] **控制台**：浏览器 console 零错误。
- [ ] **文档**：改动同步回写本规范与 `优化方案.md`、当日工作日志。

---

## 9. 已知陷阱与根因速查表（真实踩坑沉淀）

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 字体竖排出框（"退出管理"） | 按钮过窄 + 允许换行 | `min-width:80px;white-space:nowrap` |
| 卡片一圈白边 | 圆角被更高权重规则覆盖 / 只写 `border` 被 Gradio 展开成空规则 | 用字面色值 longhand 写四边，统一圆角到 20px |
| 气泡不贴边、右侧留白 | Gradio chatbot 默认 60px 右边距 | `.message{max-width:100%;width:100%}` + margin 清零 |
| 确认卡米色留白 | Gradio HTML 容器 12px padding | 外层 `html-container{padding:0}` |
| 预算中心米色大块 | 表单沿用 Gradio `.form` 默认底色 | `.fa-panel>.form{background:transparent;border:0;padding:0}` |
| 日期控件缩成 65px | 包装后按隐藏的 1px 原生框收缩 | 父容器与 host 显式 `width:100%`，块宽 150–190px |
| 统计页一直转圈 | Plotly `fillgradient` 参数非法 | 改 `type:"vertical"` + `colorscale` |
| 按钮颜色不对 | Gradio 6 无 `data-variant` 属性 | 用 `.lg.primary/.lg.stop` 类名 |
| 左侧栏跟着滚动 | `.column` 默认 `flex-wrap:wrap` / 没用 sticky | `flex-wrap:nowrap` + `position:sticky;top:0` |
| 矮屏对话被挤没 | 字号/留白没随高度收紧 | `@media(max-height:760px)` 收紧 clamp 与 min-height |
| 100dvh 不生效 | 旧版 Edge 不支持 | 用 `100vh` 或 `calc(100vh - 32px)` |

---

## 附录：关键选择器索引（改哪查哪）

| 需求 | 选择器 |
| --- | --- |
| 换整体配色 | `:root` 变量（第 332–344 行） |
| 换背景渐变 | `body`（第 345 行） |
| 改侧栏宽/圆角/玻璃 | `.fa-sidebar`（第 347 行） |
| 改内容列玻璃 | `.fa-content-col`（第 359 行） |
| 改所有卡片统一外观 | 第 367 行那条 12 类选择器 |
| 改对话两列比例 | `.fa-chat-console`（第 368 行） |
| 改气泡样式 | `.fa-bubble` / `.fa-bubble.ai` / `.fa-bubble.user`（第 371–373 行） |
| 改按钮样式 | `.btn` / `.btn.secondary` / `.btn.stop`（第 380–382 行） |
| 改输入框圆角 | `.fa-field input,.fa-field select`（第 384 行） |
| 改图表配色 | `path[stroke="#0F6B5C"]` 等（第 397–399 行） |
| 改进度条 | `.fa-bar` / `.fa-bar-fill`（第 401–402 行） |
| 改提示条 | `.fa-tip`（第 404 行） |
| 改响应式 | 底层第 323–327 行 + 覆盖层第 347/359 行 |
| 改交互逻辑 | `<script>` 第 652–853 行（`go` / `buildPicker` / `initDonut` / `setManage` 等） |

---

---

## 第 10 章：风格3 线上落地记录（v3.25）

风格3 已真正落到线上 `frontend/`，不是只做效果图。落地方式与效果图不同——**效果图是静态 HTML 的两层 CSS，线上是 Gradio 生成的 DOM + 单层覆盖**，因此选择器必须映射到 Gradio 真实类名。

### 10.1 改动文件与策略

| 文件 | 改动 |
| --- | --- |
| `frontend/assets/style.css` | 末尾追加 v3.25 视觉覆盖层 + 两个补丁层。**只改视觉属性**（背景/渐变/颜色/圆角/阴影/玻璃），不动任何布局属性（width/flex/grid/margin/padding/position），完整保留 v3.1–v3.24 积累的防出格/防留白/响应式修复。 |
| `frontend/ui/theme.py` | Gradio 主题 `primary_hue` 由 teal 改 pink、标题字体改无衬线，与主色同源。 |
| `frontend/ui/charts.py` | `CHART_PALETTE` 八色改粉紫蓝系、折线渐变与环图中心字色同步。Plotly 结构与 `fillgradient` 机制不变。 |

### 10.2 线上 DOM 与效果图类名的差异（关键）

效果图的 `.fa-draft/.fa-page/.fa-panel` 等类，线上部分不存在或由 Gradio 生成时带 `.contain` 前缀。真实映射：

- 导航选中态：`.fa-sidebar-btn.lg.primary`（非效果图的 `.is-active`）
- 消息气泡：`.message-row.bubble.bot-row` / `.message .message`
- 按钮变体：`.lg.primary / .lg.secondary / .lg.stop`（Gradio 6 无 `data-variant` 属性）
- 侧栏图标：`::before` 的 `-webkit-mask-image` SVG（不是文本符号、不是 background-image）

### 10.3 落地踩坑（已修复，三条新增陷阱）

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 草稿卡/提示条/导航按钮圆角不生效 | Gradio 给 css 参数里每条规则自动加 `.contain` 前缀，前面的 `.fa-confirm-col .fa-draft`、`.fa-sidebar button` 因此特异性高于覆盖层的单层选择器 | 用重复类提升特异性：`.fa-confirm-col .fa-draft.fa-draft`、`.fa-sidebar .fa-sidebar-btn.fa-sidebar-btn`，后置 `!important` |
| 900–1200px「记账小助手」竖排出框 | 侧栏收窄到 160px，logo(34)+gap+padding 后文字区仅剩 34px | `@media(901px–1200px)` 品牌区改 `flex-direction:column`，标题/副标题 `white-space:nowrap` |
| ≤900px 侧栏 4 字标签竖排出框 | Gradio 6 侧栏文字是**纯文本节点**（非 `<span>`），原 `.fa-sidebar-btn span{display:none}` 命中不到；侧栏收窄 64px 后文字在 48px 按钮内竖排 | `.fa-sidebar .fa-sidebar-btn{font-size:0!important}` 隐藏文本节点；图标是 `::before` 的 `-webkit-mask-image`，不受 font-size 影响，保留 |
| 上面那条 font-size:0 一度不生效 | 选择器里多写了 `.gradio-container .contain`，Gradio 又自动加一层前缀，变成双层 `.contain` 匹配不到 DOM | **选择器里不要再写 `.gradio-container`/`.contain`**，Gradio 会自动加；只写 `.fa-sidebar .fa-sidebar-btn...` |

### 10.4 验收数据

在 1600×900、1600×768、1000×800、900×768、640×768 五个视口逐页截图：

- 对话/统计/预算/历史账目四页粉紫玻璃风格全部生效，控制台零错误
- 全视口无横向滚动（`scrollWidth == clientWidth`）
- 圆角命中：导航 14px、草稿卡 20px、提示条 14px、图表卡 20px
- 1000px 品牌区纵向堆叠、标题 nowrap 横排（78×22px）；≤900px 侧栏纯图标（font-size 0px）、图标 SVG 保留
- 图表八色已换粉紫蓝，环图/折线/spread 预警配色同步

截图：`style3_verify_1000.png`、`style3_vp_*.png`、`style3_final2_640.png`、`style3_final2_stats.png`、`style3_final2_budget.png`、`style3_final2_records.png`。

### 10.5 补丁 3：预算卡金额被圆环遮挡（1201–1440px）

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 中等视口（约 1300px）侧栏预算卡金额 `¥6,091.03` 末两位被右上角 100% 圆环盖住 | 侧栏在 1201–1440px 收窄，预算卡 label 仅 76px，金额在 20px 字号下需 89px，被 `.fa-side-budget-label{overflow:hidden}` 裁掉末两位；1600px 下 label 94px 刚好放得下不受影响 | 仅在 `@media(1201px–1440px)` 收紧 padding 14→12、gap 8→6，金额字号 `clamp(15px,1.2vw,20px)`，圆环 42→36px、内圈 33→28px。大屏（>1440px）零改动 |

实测四档宽度（1600/1500/1400/1300）金额 `scrollWidth == 宽`、无重叠、console 零错误；1300px 金额 15.6px 完整显示，1600px 圆环仍 42px 保持原观感。截图 `budget_fixed_final.png`。**教训：侧栏金额卡的数字要在中等视口实测 `scrollWidth`，固定字号 + `overflow:hidden` 会在临界宽度裁掉末尾数字。**

### 10.6 补丁 4：「确认入库」按钮首屏不可见

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 用户对照效果图发现网页「没有确认入库」这一块 | 功能其实存在——输入完整信息（如「昨天打车32块」，缺日期会先反问）后确认区正常出现。但确认列 `overflow:auto` 有固定高度，草稿卡 275px + 表单 405px 超出列高，按钮落在 y≈907（视口 900），刚好在首屏下方看不见 | 把只读草稿卡压成两列紧凑排版（同时更贴近效果图），省出约 41px，按钮回到正常文档流位置进入首屏（bottom=870，距视口底 30px）。不用 sticky 浮层——实测 sticky 会压住「备注」标签 |

**澄清**：效果图的「确认入库」是**已解析草稿的交互状态**，网页默认是「未入库空态」（字段显示待解析），这是正常的产品逻辑，不是缺陷。触发条件是输入信息完整的一句话。消费时间输入框看似 1×1px 是被 `DATE_PICKER_JS` 故意隐藏的原生框，外层 `.fa-date-picker`（338×32）显示触发按钮；类别看似普通 input 是 Gradio 6 Dropdown 的收起态——两者均非缺陷。实测 1600 下两按钮 bottom=870、备注标签完整、console 零错误。截图 `confirm_solution_final.png`。

### 10.7 v3.26：网页与效果图"适配度"对齐

**用户反馈**：HTML 效果图打开刚好铺满屏幕，网页却显得局促、字体偏小。

**根因（实测值对照）**：

| 维度 | 线上旧值 | 效果图风格覆盖层（基准） |
| --- | --- | --- |
| 容器 | `max-width:1440px` + `clamp(10px,2vw,32px)` 内边距 | `max-width:none` + `padding:16px` |
| 侧栏 | `clamp(64px,16vw,232px)`（1600 下 232px）、`height:100vh` | `214px`、`height:calc(100vh - 32px)` |
| 标题 | 21px | 24px |
| 对话正文 | 12.5px | 约 14px |
| 指标数字 | 30px | 34px |
| 页面内边距 | 宽屏未定义，沿用 Gradio 默认 | `14px 22px 26px` |

**根因本质**：效果图是静态 HTML（`body → .fa-app-shell → 侧栏/内容`），网页是 Gradio 生成的六层 DOM；同一份 CSS 落在不同容器里，框架的默认 gap/padding 会叠加。另外此前用的是**基础层**的 1600px 值做对照，而真正的基准是效果图第 330–406 行的**风格覆盖层**。

**改动**：`frontend/assets/style.css` 末尾追加 v3.26 两层，均在 `@media (min-width:1201px)` 下生效——第一层对齐容器/侧栏/页面/对话列宽/高度，第二层对齐字体（标题 24、对话 13.5、指标 34、表格 13）与间距（卡片 15×16、工具条 11/14、指标网格 13/15、图表 14）。窄屏 ≤1200px 完全不命中，保留 v3.1–v3.25 已验证的自适应规则。侧栏品牌区补 `white-space:nowrap`，避免 214px 下「记账小助手」及副标题折行。

**实测**：1600×900、1440×900、1280×800 三档 Edge 无头截图；无横向溢出、侧栏标题与副标题单行、卡片无重叠、字体无出格。截图 `v326_done_1600.png`、`v326_final_1440.png`、`v326_done_1280.png`。前端已重启加载新 CSS，服务正常（HTTP 200）。

**重要澄清**：本次直接 `curl` 首页 HTML 检查，当前 Gradio 6.32 的 `css=` 内容是**原样写入 `<style>`**，未见自动添加 `.contain` 前缀（10.3 节记录的前缀现象在本构建下未复现）。v3.25 的高特异性补丁保留不动（无害），但新规则不必再回避 `.gradio-container` 选择器。

**维护约定**：每次优化后在本文档顶部版本行更新版本号与日期，并在第 9 章补充新发现的陷阱。本文档与 `优化方案.md` 互为补充——前者管"风格 3 的结构与防错"，后者管"需求演进与决策记录"。
