"""记账小助手 · Gradio 前端入口。

布局对齐《记账小助手-UI优化方案-v2.md》v2.1：
左侧功能栏 / 顶部视图栏 / 中间对话区 / 右侧确认面板 / 底部提示条。

启动方式（在 frontend 目录下）：
    pip install -r requirements.txt
    python app.py

分层（week2 文档 §2）：
    app.py   只做 Blocks 编排与事件绑定，不写业务逻辑
    api.py   所有 HTTP 调用的唯一出口
    ui/cards.py    卡片与通用 HTML 原语
    ui/charts.py   Plotly 图表工厂
    ui/chat.py     聊天气泡文案层
    ui/alerts.py   顶部提醒横幅渲染
    ui/tabs/*      五个页签的构建函数
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import gradio as gr

import api
import mock
from config import APP_TITLE, SERVER_NAME, SERVER_PORT
from ui import alerts
from ui import cards as c
from ui.tabs.demo_tab import load_demo_data as demo_load
from ui.tabs import (
    build_budget_tab,
    build_chat_tab,
    build_demo_tab,
    build_records_tab,
    build_stats_tab,
)
from ui.theme import APP_CSS, app_theme

# 左侧导航：(显示名, elem_id, 目标 tab id, 视图标题, 面包屑)
NAV_ITEMS = [
    ("对话记账", "sidebar-chat", "tab-chat", "对话记账", "记账 / 对话记账"),
    ("统计图表", "sidebar-stats", "tab-stats", "统计图表", "分析 / 统计图表"),
    ("预算中心", "sidebar-budget", "tab-budget", "预算中心", "管理 / 预算中心"),
    ("历史账目", "sidebar-records", "tab-records", "历史账目", "管理 / 历史账目"),
    ("演示入口", "sidebar-demo", "tab-demo", "演示入口", "管理 / 演示入口"),
]


_WIDGET_TIMEOUT = 3.0  # 辅助卡片统一超时，不能拖慢主流程


def _safe_load(future, fallback):
    """等待并发请求；返回 (数据, 完整原因, 状态)。

    状态："" 正常 / demo 演示数据 / error 真实接口失败。
    error 时不返回 Mock 数字，避免把演示数据当成真实账目展示。
    """
    try:
        return future.result(), "", ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return fallback(), mock.NOTICE, "demo"
        return None, exc.message, "error"


def refresh_shell(dismissed):
    """首屏与定时刷新的唯一入口：一次并发拉取四块数据，只触发一次刷新。

    横幅数据来自 /alerts（落库提醒，带已读状态）；
    /budgets/alerts 只负责侧栏预算与今日概览的实时进度，两者不再混用。
    """
    month = date.today().strftime("%Y-%m")
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_alerts = pool.submit(api.alerts_list, month, True, timeout=_WIDGET_TIMEOUT)
        f_budget = pool.submit(api.budget_alerts, month, timeout=_WIDGET_TIMEOUT)
        f_summary = pool.submit(api.stats_summary, month, timeout=_WIDGET_TIMEOUT)
        f_trend = pool.submit(api.stats_trend, 1, timeout=_WIDGET_TIMEOUT)
        alert_data, alert_msg, alert_kind = _safe_load(f_alerts, lambda: mock.alerts_list(month))
        budget, budget_msg, budget_kind = _safe_load(f_budget, lambda: mock.budget_alerts(month))
        summary, summary_msg, summary_kind = _safe_load(f_summary, lambda: mock.stats_summary(month))
        trend, trend_msg, trend_kind = _safe_load(f_trend, lambda: mock.stats_trend(1))

    kinds = {alert_kind, budget_kind, summary_kind, trend_kind}
    if "error" in kinds:
        # 接口在线但返回异常：宁可显示占位符，也不拿 Mock 数字冒充真实数据
        budget, summary, trend, alert_data = {}, {}, {}, {}
        notice, notice_kind = "数据更新失败 · 自动重试", "error"
        notice_tip = next((m for m in (alert_msg, budget_msg, summary_msg, trend_msg) if m), "服务暂时不可用")
    elif "demo" in kinds:
        notice, notice_kind, notice_tip = "演示数据 · 未连接后端", "demo", mock.NOTICE
    else:
        notice, notice_kind, notice_tip = "", "", ""

    items = (budget or {}).get("items") or []
    total = next((i for i in items if not i.get("category")), None)
    trend_items = (trend or {}).get("items") or []
    if trend_items:
        day = trend_items[-1]
    elif notice_kind == "error":
        day = {"date": date.today().isoformat(), "total": None, "count": None, "income": None}
    else:
        day = {"date": date.today().isoformat(), "total": 0, "count": 0, "income": 0}

    banner_notice = ""
    if notice_kind == "demo":
        banner_notice = mock.NOTICE
    elif notice_kind == "error":
        banner_notice = "预警数据加载失败，稍后自动重试"

    alert_items = (alert_data or {}).get("items") or []
    unread = alerts.unread_count(alert_items, dismissed)
    banner = alerts.banner_html(alert_items, dismissed, banner_notice)
    visible = bool(banner)
    return (
        banner,
        alert_items,
        gr.update(visible=visible),  # 查看预算按钮
        gr.update(visible=False),  # 关闭横幅：横幅内已有单条关闭，全局方块不再显示
        c.sidebar_budget(summary, total, notice, notice_kind, notice_tip),
        c.today_overview(day, total, notice, notice_kind, notice_tip),
        gr.update(visible=unread > 0, value=f"{unread} 条提醒"),  # 跨页提醒徽标
    )


GOTO_BUDGET_JS = (
    "() => {"
    "  const el = document.getElementById('sidebar-budget');"
    "  if (el) { (el.querySelector('button') || el).click(); }"
    "}"
)

GOTO_STATS_JS = (
    "() => {"
    "  const el = document.getElementById('sidebar-stats');"
    "  if (el) { (el.querySelector('button') || el).click(); }"
    "}"
)

# 纯 SVG 图标按钮的可访问名称（Gradio Button 不支持 aria_label 参数）
ICON_A11Y_JS = """() => {
  const labels = [
    ['.fa-plus-btn', '添加附件'],
    ['.fa-voice-btn', '语音输入'],
    ['.fa-send-btn', '发送消息'],
    ['.fa-banner-close', '关闭提醒横幅'],
    ['.fa-tip-close', '关闭提示'],
  ];
  labels.forEach(([selector, label]) => {
    document.querySelectorAll(selector).forEach(node => {
      const button = node.querySelector('button') || node;
      button.setAttribute('aria-label', label);
    });
  });
}"""

# 把全局横幅组件移动到「对话记账」标题右侧；组件本体与 Gradio 事件绑定不变。
PLACE_BANNER_JS = """() => {
  const head = document.querySelector('.fa-view-head');
  const wrap = document.querySelector('.fa-banner-wrap');
  if (!head || !wrap) return;
  let slot = document.getElementById('view-banner-slot');
  if (!slot) {
    slot = document.createElement('div');
    slot.id = 'view-banner-slot';
    const stack = head.querySelector('.fa-view-actions-stack');
    if (stack) head.insertBefore(slot, stack); else head.appendChild(slot);
  }
  if (wrap.parentElement !== slot) slot.appendChild(wrap);
  [wrap, slot].forEach(node => {
    node.style.setProperty('height', 'auto', 'important');
    node.style.setProperty('min-height', '0', 'important');
  });
  const sync = () => {
    const title = document.getElementById('viewTitle');
    const isChat = !!(title && title.textContent.includes('对话记账'));
    document.body.classList.toggle('fa-view-chat', isChat);
    /* Gradio 给 CSS 选择器加 .contain 前缀，body 不在其中；
       同步给内页容器加类，让布局规则能真正命中对话页。 */
    const shell = document.querySelector('.fa-app-shell');
    if (shell) shell.classList.toggle('fa-view-chat-shell', isChat);
  };
  sync();
  const title = document.getElementById('viewTitle');
  if (title && !title.dataset.bannerSynced) {
    title.dataset.bannerSynced = '1';
    new MutationObserver(sync).observe(title, {childList:true, characterData:true, subtree:true});
  }
}"""

# 明细页：Gradio 按组件声明顺序渲染，管理模式条 / 批量面板被压在表格与
# 「修改 / 删除记录」折叠块之后。这里只调整 DOM 顺序（不碰组件与事件），
# 让它们紧跟筛选工具栏出现在表格上方。
REORDER_RECORDS_JS = """() => {
  const reorder = () => {
    const form = document.querySelector('#records-start-input')?.closest('.form');
    if (form) form.classList.add('fa-records-form');
    const bar = document.querySelector('.fa-manage-bar');
    if (!bar || !bar.parentElement) return;
    const parent = bar.parentElement;
    const toolbar = [...parent.children].find(e => e.classList.contains('fa-toolbar'));
    if (!toolbar) return;
    if (bar.previousElementSibling !== toolbar) {
      parent.insertBefore(bar, toolbar.nextSibling);
    }
    const panel = parent.querySelector('.fa-flow-panel');
    if (panel && panel !== bar.nextElementSibling) {
      parent.insertBefore(panel, bar.nextSibling);
    }
    // 有数据时隐藏空态的「去对话页记一笔」大按钮，避免批量面板上方多出一块。
    const jump = document.querySelector('.fa-jump-btn');
    if (jump) {
      const hasRows = document.querySelectorAll('.fa-table [role="row"][aria-rowindex]').length > 1;
      jump.style.display = hasRows ? 'none' : '';
    }
  };
  reorder();
  if (window.__faReorderObserver) return;
  window.__faReorderObserver = new MutationObserver(() => reorder());
  window.__faReorderObserver.observe(document.body, { childList: true, subtree: true });
}"""

# 横幅内每条关闭按钮：把 alert id 写回隐藏 Textbox 并触发单条关闭事件。
BIND_ALERT_CLOSE_JS = """() => {
  document.querySelectorAll('.fa-banner-close').forEach(btn => {
    if (btn.dataset.bound === '1') return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => {
      const row = btn.closest('[data-alert-id]');
      if (!row) return;
      const input = document.getElementById('alert-close-id');
      if (!input) return;
      const field = input.querySelector('textarea, input');
      if (!field) return;
      field.value = row.getAttribute('data-alert-id');
      field.dispatchEvent(new Event('input', { bubbles: true }));
      field.dispatchEvent(new Event('change', { bubbles: true }));
      const trigger = document.getElementById('alert-close-trigger');
      const button = trigger && (trigger.querySelector('button') || trigger);
      if (button) button.click();
    });
  });
}"""

# 全站通用日期 / 月份滑动选择器：包装已有 gr.Textbox，确定时写回原字符串。
DATE_PICKER_JS = r"""() => {
  const YEAR_MIN = 2023, YEAR_MAX = 2040;
  function pad(n) { return String(n).padStart(2, '0'); }
  function wrap(input, mode) {
    if (!input || input.dataset.pickerWrapped === '1') return;
    input.dataset.pickerWrapped = '1';
    const label = input.closest('.form, .gr-form') ? '' : (input.previousElementSibling || {}).textContent || '';
    const host = document.createElement('div');
    host.className = 'fa-date-picker';
    // Gradio 的 input-container 会按隐藏原生输入框收缩，必须撑满父块，
    // 否则日期/月份触发按钮只有 60~90px，和效果图宽度差一截。
    const parentBox = input.parentNode;
    if (parentBox && parentBox.style) {
      parentBox.style.width = '100%';
      parentBox.style.boxSizing = 'border-box';
    }
    host.style.width = '100%';
    host.style.boxSizing = 'border-box';
    parentBox.insertBefore(host, input);
    host.appendChild(input);
    input.classList.add('fa-date-native');
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'fa-date-trigger';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-expanded', 'false');
    const value = document.createElement('span');
    value.className = 'fa-date-value';
    value.textContent = input.value || (mode === 'month' ? '2026-11' : '2026-11-01');
    const chevron = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    chevron.setAttribute('class', 'fa-date-chevron');
    chevron.setAttribute('viewBox', '0 0 16 16');
    chevron.innerHTML = '<path d="M3 6l5 5 5-5"/>';
    trigger.appendChild(value);
    trigger.appendChild(chevron);
    host.appendChild(trigger);
    const pop = document.createElement('div');
    pop.className = 'fa-date-pop fa-date-pop-' + mode;
    pop.setAttribute('role', 'dialog');
    pop.hidden = true;
    const parts = mode === 'month' ? ['year', 'month'] : ['year', 'month', 'day'];
    const heads = { year: '年', month: '月', day: '日' };
    const cols = document.createElement('div');
    cols.className = 'fa-date-cols';
    parts.forEach(part => {
      const col = document.createElement('div');
      col.className = 'fa-date-col';
      const head = document.createElement('div');
      head.className = 'fa-date-col-head';
      head.textContent = heads[part];
      const scroll = document.createElement('div');
      scroll.className = 'fa-date-scroll';
      scroll.dataset.part = part;
      let values = [];
      if (part === 'year') { for (let y = YEAR_MIN; y <= YEAR_MAX; y++) values.push(String(y)); }
      if (part === 'month') { for (let m = 1; m <= 12; m++) values.push(pad(m)); }
      if (part === 'day') { for (let d = 1; d <= 31; d++) values.push(pad(d)); }
      values.forEach(v => {
        const opt = document.createElement('button');
        opt.type = 'button';
        opt.className = 'fa-date-opt';
        opt.textContent = v;
        opt.addEventListener('click', () => {
          scroll.querySelectorAll('.fa-date-opt').forEach(o => o.classList.remove('is-active'));
          opt.classList.add('is-active');
        });
        scroll.appendChild(opt);
      });
      col.appendChild(head); col.appendChild(scroll); cols.appendChild(col);
    });
    pop.appendChild(cols);
    const foot = document.createElement('div');
    foot.className = 'fa-date-pop-foot';
    const hint = document.createElement('span');
    hint.className = 'fa-date-hint';
    hint.textContent = '上下滑动选择';
    const ok = document.createElement('button');
    ok.type = 'button'; ok.className = 'fa-date-mini'; ok.textContent = '确定';
    foot.appendChild(hint); foot.appendChild(ok); pop.appendChild(foot);
    host.appendChild(pop);
    function syncFromInput() {
      const bits = (input.value || '').split('-');
      parts.forEach((part, i) => {
        const scroll = pop.querySelector('[data-part="' + part + '"]');
        const target = bits[i] || (part === 'year' ? '2026' : pad(1));
        let active = null;
        scroll.querySelectorAll('.fa-date-opt').forEach(o => {
          o.classList.toggle('is-active', o.textContent === target);
          if (o.textContent === target) active = o;
        });
        if (active) scroll.scrollTop = Math.max(0, active.offsetTop - scroll.clientHeight / 2 + active.offsetHeight / 2);
      });
      value.textContent = input.value || value.textContent;
    }
    trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = trigger.getAttribute('aria-expanded') === 'true';
      document.querySelectorAll('.fa-date-pop').forEach(p => { p.hidden = true; p.style.position = ''; });
      document.querySelectorAll('.fa-date-trigger').forEach(t => t.setAttribute('aria-expanded', 'false'));
      if (!open) {
        // 弹层用 fixed 定位，避免被 Gradio 滚动容器的 overflow 裁掉
        const r = trigger.getBoundingClientRect();
        pop.hidden = false;
        pop.style.position = 'fixed';
        const popW = pop.offsetWidth || 280;
        pop.style.left = Math.max(8, Math.min(r.left, window.innerWidth - popW - 8)) + 'px';
        pop.style.top = Math.max(8, Math.min(r.bottom + 4, window.innerHeight - 235)) + 'px';
        pop.style.zIndex = '200';
        trigger.setAttribute('aria-expanded', 'true');
        syncFromInput();
      }
    });
    ok.addEventListener('click', (e) => {
      e.stopPropagation();
      const vals = parts.map(part => {
        const o = pop.querySelector('[data-part="' + part + '"] .is-active');
        return o ? o.textContent : '';
      });
      const text = vals.join('-');
      input.value = text;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      value.textContent = text;
      pop.hidden = true;
      trigger.setAttribute('aria-expanded', 'false');
    });
    document.addEventListener('click', (e) => {
      if (!host.contains(e.target)) { pop.hidden = true; trigger.setAttribute('aria-expanded', 'false'); }
    });
    syncFromInput();
  }
  function bindAll() {
    document.querySelectorAll('.fa-date-input').forEach(el => {
      const input = el.querySelector('textarea, input') || el;
      wrap(input, 'date');
    });
    document.querySelectorAll('.fa-month-input').forEach(el => {
      const input = el.querySelector('textarea, input') || el;
      wrap(input, 'month');
    });
  }
  bindAll();
  // Gradio 6 的 Tab 是懒挂载：切页后字段才进 DOM，用观察器补绑，
  // wrap() 自带 pickerWrapped 幂等标记，不会重复包装。
  if (!window.__faDatePickerObserver) {
    window.__faDatePickerObserver = new MutationObserver(() => bindAll());
    window.__faDatePickerObserver.observe(document.body, { childList: true, subtree: true });
  }
}"""

# Plotly 环图扇区悬停凸出：静态 pull 全 0，只在 hover 期间临时写入偏移。
STATS_PIE_HOVER_JS = r"""() => {
  const gd = document.querySelector('#chart-pie .js-plotly-plot');
  if (!gd || !window.Plotly) return;
  if (gd.dataset.pieHoverBound === '1') return;
  gd.dataset.pieHoverBound = '1';
  const reset = () => {
    const trace = gd.data && gd.data[0];
    if (!trace) return;
    Plotly.restyle(gd, 'pull', [(trace.pull || []).map(() => 0)], [0]);
    gd.querySelectorAll('.slice.is-pulled').forEach(p => p.classList.remove('is-pulled'));
  };
  gd.on('plotly_hover', (ev) => {
    const point = ev.points && ev.points[0];
    if (!point || point.curveNumber !== 0) return;
    const trace = gd.data[0];
    const values = (trace.values || []).map(() => 0);
    values[point.i] = 0.08;
    Plotly.restyle(gd, 'pull', [values], [0]);
    const slice = gd.querySelectorAll('.slice')[point.i];
    if (slice) {
      const t = slice.getAttribute('transform') || '';
      const m = t.match(/translate\(([-\d.]+)[, ]+([-\d.]+)\)/);
      if (m) {
        slice.style.setProperty('--dx', (parseFloat(m[1]) * 1.8).toFixed(1) + 'px');
        slice.style.setProperty('--dy', (parseFloat(m[2]) * 1.8).toFixed(1) + 'px');
      }
      slice.classList.add('is-pulled');
    }
  });
  gd.on('plotly_unhover', reset);
}"""

# P2-2 / B7：演示态字号放大，兼顾投影可读性（按钮 ≥44px、正文 ≥14.5px）
DEMO_STYLE_CSS = """
.gradio-container { font-size: 15px !important; }
.fa-sidebar button { font-size: 15px !important; }
.fa-toolbar .btn, .fa-jump-btn { min-height: 44px !important; }
.fa-side-budget-top b { font-size: 19px !important; }
.fa-amount { font-size: 30px !important; }
.fa-banner { font-size: 15px !important; }
.fa-chat .message { font-size: 14.5px !important; }
.fa-draft { padding: 20px !important; }
.fa-budget-item { padding: 15px 16px !important; margin-bottom: 12px !important; }
"""


def demo_style_on():
    return f"<style>{DEMO_STYLE_CSS}</style>"


def demo_style_off():
    return ""


def notify_demo_ready():
    gr.Info("演示数据已就绪，已切到「统计图表」页")


def notify_demo_reset():
    gr.Info("演示数据已清空，页面回到空态")


def dismiss_banner(items: list, dismissed):
    """关闭按钮：把当前未读提醒全部标记已读，本地只做乐观隐藏。

    服务端已读是唯一真相；失败时仍本地隐藏，下一次 /alerts 拉取会纠正。
    BrowserState 只存 JSON 可序列化数据，故用 list 承载已读指纹。
    """
    keys = set(dismissed or ()) | {alerts.alert_key(item) for item in items or []}
    try:
        api.alert_read_all()
    except api.ApiError:
        pass
    html = alerts.banner_html(items, keys, "")
    visible = bool(html)
    return (
        html, sorted(keys), gr.update(visible=visible),
        gr.update(visible=visible), gr.update(visible=False),
    )


def close_one_alert(alert_id: str, items: list, dismissed):
    """单条关闭：调用后端单条已读，本地乐观隐藏这一条。"""
    keys = set(dismissed or ())
    try:
        numeric_id = int(alert_id)
    except (TypeError, ValueError):
        numeric_id = 0
    target = next((i for i in items or [] if i.get("id") == numeric_id), None)
    if target is not None:
        keys.add(alerts.alert_key(target))
    if numeric_id:
        try:
            api.alert_read(numeric_id)
        except api.ApiError:
            pass
    html = alerts.banner_html(items, keys, "")
    return (
        html, sorted(keys), gr.update(visible=bool(html)),
        gr.update(visible=bool(html)), gr.update(visible=bool(html)),
    )


def check_health():
    """启动自检：后端未连接时顶部出灰色提示条 + 重试按钮，页面不白屏。"""
    try:
        api.health()
        return gr.update(visible=False), ""
    except api.ApiError:
        tip = c.tip(
            "后端未连接：页面仍可交互，演示类功能将使用本地演示数据。"
            "点右侧「重试连接」重新检测，无需刷新页面。",
            kind="warn",
        )
        return gr.update(visible=True), tip


def create_app() -> gr.Blocks:
    """构建 Gradio Blocks 应用（v2.1 三段式布局）。"""
    with gr.Blocks(title=APP_TITLE, analytics_enabled=False) as demo:
        demo_style_area = gr.HTML("", elem_classes=["fa-demo-style"])

        with gr.Row(equal_height=False, elem_classes=["fa-app-shell", "ledger-shell"]):
            # ---------------------------------------------------------- 左侧功能栏
            with gr.Column(scale=0, min_width=232, elem_classes=["fa-sidebar", "ledger-side"]):
                gr.HTML(
                    '<div class="fa-sidebar-brand">'
                    '<div class="fa-sidebar-logo">记</div>'
                    '<div><div class="fa-sidebar-title">记账小助手</div>'
                    '<div class="fa-sidebar-sub">一句话，搞定记账</div></div>'
                    "</div>"
                )
                side_budget = gr.HTML(c.sidebar_budget_skeleton(), elem_classes=["fa-side-budget-slot"])

                gr.HTML('<div class="fa-nav-group">记账</div>')
                nav_chat = gr.Button(NAV_ITEMS[0][0], variant="primary", elem_id=NAV_ITEMS[0][1], elem_classes=["fa-sidebar-btn"])

                gr.HTML('<div class="fa-nav-group">分析</div>')
                nav_stats = gr.Button(NAV_ITEMS[1][0], variant="secondary", elem_id=NAV_ITEMS[1][1], elem_classes=["fa-sidebar-btn"])

                gr.HTML('<div class="fa-nav-group">管理</div>')
                nav_budget = gr.Button(NAV_ITEMS[2][0], variant="secondary", elem_id=NAV_ITEMS[2][1], elem_classes=["fa-sidebar-btn", "fa-nav-badge"])
                nav_records = gr.Button(NAV_ITEMS[3][0], variant="secondary", elem_id=NAV_ITEMS[3][1], elem_classes=["fa-sidebar-btn"])
                nav_demo = gr.Button(NAV_ITEMS[4][0], variant="secondary", elem_id=NAV_ITEMS[4][1], elem_classes=["fa-sidebar-btn"])

                gr.HTML(
                    '<div class="fa-side-account">'
                    '<div class="fa-account-avatar">A</div>'
                    '<div><div class="fa-account-name">我的账户</div>'
                    '<div class="fa-account-sub">管理员 · 演示</div></div>'
                    "</div>"
                )

            # ---------------------------------------------------------- 右侧内容区
            with gr.Column(scale=1, min_width=0, elem_classes=["fa-content-col", "ledger-main"]):
                # 视图标题：跨页唯一标题，切页时由 JS 更新，右侧是提醒徽标与演示入口
                with gr.Row(equal_height=True, elem_classes=["fa-view-head"]):
                    view_head = gr.HTML(
                        f'<div class="fa-view-head-inner">'
                        f'<div class="fa-view-title" id="viewTitle">{NAV_ITEMS[0][3]}</div>'
                        f'<div class="fa-view-crumb" id="viewCrumb">{NAV_ITEMS[0][4]}</div>'
                        f'</div>',
                        elem_classes=["fa-view-head-title"],
                    )
                    alert_badge_btn = gr.Button(
                        "2 条提醒", variant="secondary", scale=0, size="sm",
                        elem_classes=["fa-alert-badge"], visible=False,
                    )
                    # 右侧按钮竖排：一键演示在上、查看预算在下（GOTO_BUDGET_JS 绑定不变）
                    with gr.Column(scale=0, min_width=0, elem_classes=["fa-view-actions-stack"]):
                        quick_demo_btn = gr.Button(
                            "一键演示", variant="secondary", scale=0, size="sm",
                            elem_classes=["fa-jump-btn", "fa-icon-demo"],
                        )
                        goto_budget_btn = gr.Button(
                            "查看预算", variant="secondary", scale=0, size="sm",
                            elem_classes=["fa-jump-btn", "fa-icon-budget"], visible=False,
                        )

                # 顶部提醒横幅与后端健康提示
                # 服务端已读是唯一真相；BrowserState 只做本地乐观隐藏。
                dismissed_state = gr.BrowserState([])
                alerts_state = gr.State([])
                with gr.Row(equal_height=True, visible=True, elem_classes=["fa-banner-host"]):
                    banner = gr.HTML("", elem_classes=["fa-banner-wrap"])
                    dismiss_btn = gr.Button("", elem_classes=["fa-banner-close"], scale=0, visible=False)

                # 单条关闭：隐藏 Textbox 承载 id，隐藏按钮触发事件
                alert_close_id = gr.Textbox("", visible=False, elem_id="alert-close-id")
                alert_close_trigger = gr.Button("", visible=False, elem_id="alert-close-trigger")

                with gr.Row(equal_height=True, visible=False, elem_classes=["fa-health-row"]) as health_row:
                    health_html = gr.HTML("")
                    health_retry = gr.Button(
                        "重试连接", variant="secondary", scale=0, size="sm",
                        elem_classes=["fa-icon-retry"],
                    )

                with gr.Tabs(elem_classes=["fa-main-tabs"]) as tabs:
                    with gr.Tab("记账对话", id="tab-chat") as chat_tab_item:
                        chat_handles = build_chat_tab()
                    with gr.Tab(
                        "明细管理", id="tab-records",
                        elem_classes=["ledger-page", "ledger-records"],
                    ) as records_tab_item:
                        records_handles = build_records_tab()
                    with gr.Tab(
                        "统计图表", id="tab-stats",
                        elem_classes=["ledger-page", "ledger-stats"],
                    ) as stats_tab_item:
                        stats_handles = build_stats_tab()
                    with gr.Tab(
                        "预算中心", id="tab-budget",
                        elem_classes=["ledger-page", "ledger-budget"],
                    ) as budget_tab_item:
                        budget_handles = build_budget_tab()
                    with gr.Tab("演示入口", id="tab-demo") as demo_tab_item:
                        demo_handles = build_demo_tab()

                with gr.Row(visible=True, elem_classes=["fa-bottom-tip"]) as bottom_tip:
                    gr.HTML(
                        c.tip(
                            '支持的例子：<b class="fa-tip-key">「午饭18」</b>'
                            '<b class="fa-tip-key">「打车32块」</b>'
                            '<b class="fa-tip-key">「菜50」</b>'
                            '<b class="fa-tip-key">「存钱500」</b>。'
                            "也支持「花」「收入」「存」等动词；问句可直接查账。"
                        )
                    )
                    tip_close_btn = gr.Button("", elem_classes=["fa-tip-close"], scale=0)

        # ---------------------------------------------------------- 视图切换
        nav_buttons = [nav_chat, nav_stats, nav_budget, nav_records, nav_demo]

        def select_view(tab_id: str, nav_index: int = -1):
            active_nav = nav_index if nav_index >= 0 else next(
                (i for i, item in enumerate(NAV_ITEMS) if item[2] == tab_id), -1
            )
            return [
                gr.update(selected=tab_id),
                *[
                    gr.update(variant="primary" if i == active_nav else "secondary")
                    for i in range(len(nav_buttons))
                ],
            ]

        view_outputs = [tabs, *nav_buttons]
        nav_tab_map = {item[1]: item[2] for item in NAV_ITEMS}

        view_titles = json.dumps(
            {item[1]: [item[3], item[4]] for item in NAV_ITEMS}, ensure_ascii=False
        )

        def nav_a11y_js(elem_id: str) -> str:
            """自定义侧栏按钮补 aria-selected / aria-controls，并同步视图标题。"""
            mapping = json.dumps(nav_tab_map, ensure_ascii=False)
            return f"""() => {{
                const map = {mapping};
                const titles = {view_titles};
                document.querySelectorAll('.fa-sidebar button').forEach(b => {{
                    const tab = map[b.id];
                    if (!tab) return;
                    b.setAttribute('aria-controls', tab);
                    b.setAttribute('aria-selected', String(b.id === '{elem_id}'));
                    if (b.id === '{elem_id}' && titles[b.id]) {{
                        const t = document.getElementById('viewTitle');
                        const c = document.getElementById('viewCrumb');
                        if (t) t.textContent = titles[b.id][0];
                        if (c) c.textContent = titles[b.id][1];
                    }}
                }});
            }}"""

        for index, (_, elem_id, tab_id, _, _) in enumerate(NAV_ITEMS):
            nav_event = nav_buttons[index].click(
                lambda t=tab_id, i=index: select_view(t, i),
                inputs=None,
                outputs=view_outputs,
            )
            # 顶部页签栏已隐藏，侧栏切换不会触发 Tab.select；
            # 必须在这里显式加载各页数据，否则统计/明细/预算页会停留在占位态。
            if tab_id == "tab-records":
                nav_event.then(
                    records_handles["initial_load"],
                    inputs=None,
                    outputs=records_handles["list_outputs"],
                )
            elif tab_id == "tab-stats":
                nav_event.then(
                    stats_handles["initial_load"],
                    inputs=[stats_handles["month_input"], stats_handles["days_input"]],
                    outputs=stats_handles["stats_outputs"],
                    show_progress="hidden",
                )
            elif tab_id == "tab-budget":
                nav_event.then(
                    budget_handles["initial_load"],
                    inputs=None,
                    outputs=budget_handles["initial_outputs"],
                )
            nav_buttons[index].click(
                fn=None, inputs=None, outputs=None, js=nav_a11y_js(elem_id)
            )

        goto_budget_btn.click(fn=None, inputs=None, outputs=None, js=GOTO_BUDGET_JS)
        alert_badge_btn.click(
            lambda: None, inputs=None, outputs=None,
            js="() => { const b = document.getElementById('sidebar-chat');"
               " if (b) { (b.querySelector('button') || b).click(); } }",
        )
        tip_close_btn.click(lambda: gr.update(visible=False), inputs=None, outputs=[bottom_tip])

        alert_close_trigger.click(
            close_one_alert,
            inputs=[alert_close_id, alerts_state, dismissed_state],
            outputs=[banner, dismissed_state, goto_budget_btn, dismiss_btn, alert_badge_btn],
        )

        # ---------------------------------------------------------- 页签自动加载
        records_tab_item.select(
            records_handles["initial_load"],
            inputs=None,
            outputs=records_handles["list_outputs"],
        )
        stats_tab_item.select(
            stats_handles["initial_load"],
            inputs=[stats_handles["month_input"], stats_handles["days_input"]],
            outputs=stats_handles["stats_outputs"],
            show_progress="hidden",
        )
        budget_tab_item.select(
            budget_handles["initial_load"],
            inputs=None,
            outputs=budget_handles["initial_outputs"],
        )

        # ---------------------------------------------------------- 数据刷新
        banner_inputs = [dismissed_state]
        shell_outputs = [
            banner,
            alerts_state,
            goto_budget_btn,
            dismiss_btn,
            side_budget,
            chat_handles["today_overview"],
            alert_badge_btn,
        ]

        # 首屏只发一个合并请求，且不展示全局进度条（P0-1）
        demo.load(refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden")
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=nav_a11y_js(NAV_ITEMS[0][1]), show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=ICON_A11Y_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=PLACE_BANNER_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=REORDER_RECORDS_JS, show_progress="hidden",
        )
        records_tab_item.select(
            fn=None, inputs=None, outputs=None,
            js=REORDER_RECORDS_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=BIND_ALERT_CLOSE_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=DATE_PICKER_JS, show_progress="hidden",
        )
        for tab_item in (chat_tab_item, records_tab_item, stats_tab_item, budget_tab_item):
            tab_item.select(
                fn=None, inputs=None, outputs=None,
                js=DATE_PICKER_JS, show_progress="hidden",
            )
        # 横幅每次刷新后重新绑定单条关闭按钮
        for event in (
            chat_handles["confirm_event"],
            chat_handles["ocr_confirm_event"],
            chat_handles["ocr_retry_event"],
        ):
            event.then(fn=None, inputs=None, outputs=None, js=BIND_ALERT_CLOSE_JS)
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=STATS_PIE_HOVER_JS, show_progress="hidden",
        )
        stats_tab_item.select(
            fn=None, inputs=None, outputs=None, js=STATS_PIE_HOVER_JS,
            show_progress="hidden",
        )
        stats_handles["refresh_btn"].click(
            fn=None, inputs=None, outputs=None, js=STATS_PIE_HOVER_JS
        )
        demo.load(check_health, inputs=None, outputs=[health_row, health_html], show_progress="hidden")
        health_retry.click(check_health, inputs=None, outputs=[health_row, health_html], show_progress="hidden")

        budget_tab_item.select(refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden")
        for event in (
            chat_handles["confirm_event"],
            chat_handles["ocr_confirm_event"],
            chat_handles["ocr_retry_event"],
            budget_handles["save_event"],
            budget_handles["refresh_event"],
        ):
            event.then(refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden")

        # ---------------------------------------------------------- 一键演示编排
        style_outputs = [demo_style_area]

        def wire_demo_ready(event):
            event.then(refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden")
            event.then(demo_style_on, inputs=None, outputs=style_outputs)
            event.then(notify_demo_ready, inputs=None, outputs=None)
            event.then(fn=None, inputs=None, outputs=None, js=GOTO_STATS_JS)

        def wire_demo_reset(event):
            event.then(refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden")
            event.then(demo_style_off, inputs=None, outputs=style_outputs)
            event.then(notify_demo_reset, inputs=None, outputs=None)

        wire_demo_ready(demo_handles["load_event"])
        wire_demo_reset(demo_handles["reset_event"])

        # 重播横幅：后端已读重置后，必须同步清空本地已读指纹，否则横幅仍被乐观隐藏。
        replay_event = demo_handles["replay_event"]
        replay_event.then(lambda: [], inputs=None, outputs=[dismissed_state])
        replay_event.then(
            refresh_shell, inputs=banner_inputs, outputs=shell_outputs,
            show_progress="hidden",
        )

        quick_demo_event = quick_demo_btn.click(
            demo_load, inputs=None, outputs=[demo_handles["result_area"]],
        )
        wire_demo_ready(quick_demo_event)

        timer = gr.Timer(60)
        timer.tick(refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden")

        # ---------------------------------------------------------- 关闭横幅
        dismiss_btn.click(
            dismiss_banner,
            inputs=[alerts_state, dismissed_state],
            outputs=[banner, dismissed_state, goto_budget_btn, dismiss_btn, alert_badge_btn],
        )

    return demo


def launch() -> None:
    """启动前端服务（Gradio 6 起 theme / css 需在 launch 时传入）。"""
    os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1")
    os.environ.setdefault("no_proxy", "localhost,127.0.0.1")
    create_app().launch(
        server_name=SERVER_NAME,
        server_port=SERVER_PORT,
        show_error=True,
        theme=app_theme(),
        css=APP_CSS,
    )


if __name__ == "__main__":
    launch()
