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
from pathlib import Path
from urllib.parse import quote

import gradio as gr

import api
import mock
from config import APP_TITLE, SERVER_NAME, SERVER_PORT
from ui.cards import _CATEGORY_SLUG
from ui import alerts
from ui import cards as c
from ui.tabs.demo_tab import load_demo_data as demo_load
from ui.tabs import (
    build_account_tab,
    build_budget_tab,
    build_chat_tab,
    build_demo_tab,
    build_records_tab,
    build_stats_tab,
)
from ui.theme import APP_CSS, app_theme

MASCOT_PATH = Path(__file__).resolve().parent / "assets" / "mascot.jpg"

# 左侧导航：(显示名, elem_id, 目标 tab id, 视图标题, 面包屑)
NAV_ITEMS = [
    ("我的账户", "sidebar-account", "tab-account", "我的账户", "账户 / 今日概览"),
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


def refresh_shell(dismissed, auth=None):
    """首屏与定时刷新的唯一入口：一次并发拉取四块数据，只触发一次刷新。

    横幅数据来自 /alerts（落库提醒，带已读状态）；
    /budgets/alerts 只负责侧栏预算与今日概览的实时进度，两者不再混用。
    """
    month = date.today().strftime("%Y-%m")
    today = date.today().isoformat()
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_alerts = pool.submit(api.alerts_list, month, True, timeout=_WIDGET_TIMEOUT)
        f_budget = pool.submit(api.budget_alerts, month, timeout=_WIDGET_TIMEOUT)
        f_summary = pool.submit(api.stats_summary, month, timeout=_WIDGET_TIMEOUT)
        f_trend = pool.submit(api.stats_trend, 1, timeout=_WIDGET_TIMEOUT)
        f_records = pool.submit(api.list_records, start=today, end=today, size=6, timeout=_WIDGET_TIMEOUT)
        alert_data, alert_msg, alert_kind = _safe_load(f_alerts, lambda: mock.alerts_list(month))
        budget, budget_msg, budget_kind = _safe_load(f_budget, lambda: mock.budget_alerts(month))
        summary, summary_msg, summary_kind = _safe_load(f_summary, lambda: mock.stats_summary(month))
        trend, trend_msg, trend_kind = _safe_load(f_trend, lambda: mock.stats_trend(1))
        records_page, records_msg, records_kind = _safe_load(
            f_records, lambda: {"items": [], "total": 0, "page": 1, "size": 6, "pages": 1}
        )

    kinds = {alert_kind, budget_kind, summary_kind, trend_kind, records_kind}
    if "error" in kinds:
        # 接口在线但返回异常：宁可显示占位符，也不拿 Mock 数字冒充真实数据
        budget, summary, trend, alert_data = {}, {}, {}, {}
        records_page = None
        notice, notice_kind = "数据更新失败 · 自动重试", "error"
        notice_tip = next((m for m in (alert_msg, budget_msg, summary_msg, trend_msg, records_msg) if m), "服务暂时不可用")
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
        c.account_overview(
            day if not notice_kind else None,
            summary if not notice_kind else None,
            total if not notice_kind else None,
            records_page if not notice_kind else None,
            notice,
            notice_kind,
            notice_tip,
            identity=(auth or {}).get("phone") or "",
        ),
    )


GOTO_BUDGET_JS = (
    "() => {"
    "  const el = document.getElementById('sidebar-budget');"
    "  if (el) { (el.querySelector('button') || el).click(); }"
    "}"
)

GOTO_DEMO_JS = (
    "() => {"
    "  const el = document.getElementById('sidebar-demo');"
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

# 桌面端 composer 吸底：按视口动态设定对话列高度（顶部提醒条高度会变，写死 calc 不可靠），
# 配合 CSS 的 flex 列 + 消息区弹性自滚动，使 composer 始终贴在可视区内的列底；无需 fixed。
PIN_COMPOSER_JS = """() => {
  const pin = () => {
    const main = document.querySelector('.fa-chat-main');
    if (!main || window.innerWidth <= 900) return;
    const r = main.getBoundingClientRect();
    const h = Math.max(260, window.innerHeight - r.top - 16);
    main.style.setProperty('align-self', 'start', 'important');
    main.style.setProperty('height', h + 'px', 'important');
    main.style.setProperty('max-height', h + 'px', 'important');
    main.style.setProperty('min-height', '0', 'important');
    const chat = main.querySelector('.fa-chat');
    if (chat) {
      chat.style.setProperty('flex', '1 1 0', 'important');
      chat.style.setProperty('height', 'auto', 'important');
      chat.style.setProperty('min-height', '0', 'important');
      chat.style.setProperty('overflow-y', 'auto', 'important');
    }
  };
  window.__faPinComposer = pin;
  if (!window.__faComposerPinBound) {
    window.__faComposerPinBound = true;
    window.addEventListener('resize', () => window.__faPinComposer?.());
  }
  pin();
  [150, 600, 1500, 3000].forEach(t => setTimeout(pin, t));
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

# 横幅会被轮询替换，使用事件委托读取当前点击的提醒。
BIND_ALERT_DETAILS_JS = """() => {
  if (document.body.dataset.alertDetailsBound) return;
  document.body.dataset.alertDetailsBound = '1';
  document.addEventListener('click', event => {
    const button = event.target.closest('.fa-banner-details');
    if (!button) return;
    const trigger = document.getElementById('alert-details-trigger');
    if (!trigger) return;
    trigger.dataset.alertId = button.closest('[data-alert-id]').dataset.alertId;
    (trigger.querySelector('button') || trigger).click();
  });
}"""


# 全站通用日期 / 月份滑动选择器：包装已有 gr.Textbox，确定时写回原字符串。
DATE_PICKER_JS = r"""() => {
  const YEAR_MIN = 2023, YEAR_MAX = 2040;
  function pad(n) { return String(n).padStart(2, '0'); }
  // 月份显示成「2026 年 12 月」，底层输入仍是 2026-12，不影响接口参数。
  function displayValue(text, mode) {
    if (mode === 'month') {
      const m = /^(\d{4})-(\d{1,2})$/.exec((text || '').trim());
      if (m) return m[1] + ' 年 ' + parseInt(m[2], 10) + ' 月';
    }
    return text || '';
  }
  function parseDate(text, mode, fallbackText) {
    const s = (text || '').trim() || (fallbackText || '').trim();
    if (mode === 'month') {
      const m = /^(\d{4})-(\d{1,2})$/.exec(s);
      if (m) return { y: +m[1], m: +m[2] - 1, d: 1 };
    } else {
      const m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(s);
      if (m) return { y: +m[1], m: +m[2] - 1, d: +m[3] };
    }
    const now = new Date();
    return { y: now.getFullYear(), m: now.getMonth(), d: now.getDate() };
  }
  function wrap(input, mode) {
    if (!input) return;
    if (input.dataset.pickerWrapped === '1') {
      const value = input.parentElement.querySelector('.fa-date-value');
      const text = displayValue(input.value || input.placeholder, mode);
      if (value && value.textContent !== text) value.textContent = text;
      return;
    }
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
    value.textContent = displayValue(input.value || input.placeholder || (mode === 'month' ? '2026-11' : '2026-11-01'), mode);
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
    const head = document.createElement('div');
    head.className = 'fa-cal-head';
    const prev = document.createElement('button');
    prev.type = 'button'; prev.className = 'fa-cal-nav'; prev.textContent = '‹'; prev.dataset.nav = '-1';
    const title = document.createElement('span');
    title.className = 'fa-cal-title';
    const next = document.createElement('button');
    next.type = 'button'; next.className = 'fa-cal-nav'; next.textContent = '›'; next.dataset.nav = '1';
    head.appendChild(prev); head.appendChild(title); head.appendChild(next);
    const body = document.createElement('div');
    body.className = 'fa-cal-body';
    pop.appendChild(head); pop.appendChild(body);
    let view = parseDate(input.value, mode, input.placeholder);
    let selected = parseDate(input.value, mode, input.placeholder);
    function render() {
      title.textContent = mode === 'month'
        ? view.y + '年'
        : view.y + '年' + (view.m + 1) + '月';
      body.innerHTML = '';
      if (mode === 'month') {
        const grid = document.createElement('div');
        grid.className = 'fa-cal-grid fa-cal-months';
        for (let m = 0; m < 12; m++) {
          const cell = document.createElement('button');
          cell.type = 'button';
          cell.className = 'fa-cal-cell';
          cell.textContent = (m + 1) + '月';
          if (selected.y === view.y && selected.m === m) cell.classList.add('is-selected');
          cell.addEventListener('click', () => commit(view.y + '-' + pad(m + 1)));
          grid.appendChild(cell);
        }
        body.appendChild(grid);
      } else {
        const week = document.createElement('div');
        week.className = 'fa-cal-week';
        ['一', '二', '三', '四', '五', '六', '日'].forEach(t => {
          const s = document.createElement('span');
          s.textContent = t;
          week.appendChild(s);
        });
        body.appendChild(week);
        const grid = document.createElement('div');
        grid.className = 'fa-cal-grid';
        const first = new Date(view.y, view.m, 1);
        const start = (first.getDay() + 6) % 7;
        for (let i = 0; i < 42; i++) {
          const dt = new Date(view.y, view.m, 1 - start + i);
          const cell = document.createElement('button');
          cell.type = 'button';
          cell.className = 'fa-cal-cell';
          cell.textContent = dt.getDate();
          if (dt.getMonth() !== view.m) cell.classList.add('is-muted');
          if (selected.y === dt.getFullYear() && selected.m === dt.getMonth() && selected.d === dt.getDate()) {
            cell.classList.add('is-selected');
          }
          cell.addEventListener('click', () => commit(
            dt.getFullYear() + '-' + pad(dt.getMonth() + 1) + '-' + pad(dt.getDate())
          ));
          grid.appendChild(cell);
        }
        body.appendChild(grid);
      }
    }
    function commit(text) {
      input.value = text;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
      value.textContent = displayValue(text, mode);
      selected = parseDate(text, mode, input.placeholder);
      view = { ...selected };
      close();
    }
    function close() {
      pop.hidden = true;
      pop.remove();
      trigger.setAttribute('aria-expanded', 'false');
      window.removeEventListener('resize', placePopup);
      window.removeEventListener('scroll', placePopup, true);
    }
    function placePopup(event) {
      if (event?.target instanceof Node && pop.contains(event.target)) return;
      if (!trigger.getClientRects().length) { close(); return; }
      const r = trigger.getBoundingClientRect();
      const bounds = trigger.closest('.ledger-main')?.getBoundingClientRect();
      if (bounds && (r.bottom <= bounds.top || r.top >= bounds.bottom)) { close(); return; }
      const gutter = 8;
      const gap = 6;
      const width = Math.min(window.innerWidth - gutter * 2, mode === 'month' ? r.width : Math.max(240, r.width));
      const left = Math.max(gutter, Math.min(r.left, window.innerWidth - width - gutter));
      const below = window.innerHeight - r.bottom - gutter - gap;
      const above = r.top - gutter - gap;
      const openAbove = below < pop.scrollHeight && above > below;
      const maxHeight = Math.max(0, openAbove ? above : below);
      pop.style.setProperty('position', 'fixed', 'important');
      pop.style.setProperty('width', width + 'px', 'important');
      pop.style.setProperty('min-width', '0', 'important');
      pop.style.setProperty('left', left + 'px', 'important');
      pop.style.setProperty('top', (openAbove ? r.top - gap - Math.min(pop.scrollHeight + 2, maxHeight) : r.bottom + gap) + 'px', 'important');
      pop.style.setProperty('max-height', maxHeight + 'px', 'important');
      pop.style.setProperty('overflow-y', 'auto', 'important');
      pop.style.setProperty('z-index', '200', 'important');
    }
    function open() {
      selected = parseDate(input.value, mode, input.placeholder);
      view = { ...selected };
      render();
      // 弹层挂在页面根容器，避开标签页动画及玻璃背景形成的定位上下文。
      (host.closest('.contain') || document.body).appendChild(pop);
      pop.hidden = false;
      placePopup();
      window.addEventListener('resize', placePopup);
      window.addEventListener('scroll', placePopup, true);
      trigger.setAttribute('aria-expanded', 'true');
      value.textContent = displayValue(input.value || input.placeholder, mode) || value.textContent;
    }
    head.addEventListener('click', (e) => {
      const nav = e.target.closest('[data-nav]');
      if (!nav) return;
      e.stopPropagation();
      const step = Number(nav.dataset.nav);
      if (mode === 'month') {
        view.y += step;
      } else {
        view.m += step;
        if (view.m < 0) { view.m = 11; view.y -= 1; }
        if (view.m > 11) { view.m = 0; view.y += 1; }
      }
      render();
      placePopup();
    });
    trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      const isOpen = trigger.getAttribute('aria-expanded') === 'true';
      document.dispatchEvent(new Event('fa-close-date-picker'));
      if (!isOpen) open();
    });
    document.addEventListener('fa-close-date-picker', close);
    document.addEventListener('click', (e) => {
      if (!pop.hidden && !host.contains(e.target) && !pop.contains(e.target)) close();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') close();
    });
    value.textContent = displayValue(input.value || input.placeholder, mode) || value.textContent;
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

# 类别下拉菜单选项图标：Gradio Dropdown 的 menu li 打开时把纯文字替换为「图标+文字」。
_CATEGORY_ICON_MAP = json.dumps({
    name: "/gradio_api/file=" + quote(str(MASCOT_PATH.parent / f"category_{slug}.jpg"), safe="")
    for name, slug in _CATEGORY_SLUG.items()
    if slug != "other"
}, ensure_ascii=False)
CATEGORY_DROPDOWN_JS = f"""() => {{
  const ICON_MAP = {_CATEGORY_ICON_MAP};
  if (window.__faDropdownIconsBound) return;
  window.__faDropdownIconsBound = true;

  const injectOptionIcon = (li) => {{
    if (!li || li.dataset.faIconInjected === '1') return;
    let text = (li.textContent || '').trim();
    // Gradio 多选下拉会在每个选项前加 "✓ " 前缀，先 strip 掉
    text = text.replace(/^[✓✗]\\s*/, '');
    if (!text || li.querySelector('img.fa-dropdown-icon')) return;
    const iconSrc = ICON_MAP[text];
    if (!iconSrc) return;
    li.dataset.faIconInjected = '1';
    // 只在选项最前面插入图标，保留原始文本节点和子节点，避免破坏 Gradio 事件绑定
    const img = document.createElement('img');
    img.className = 'fa-dropdown-icon';
    img.src = iconSrc;
    img.alt = '';
    img.setAttribute('aria-hidden', 'true');
    img.loading = 'lazy';
    li.insertBefore(img, li.firstChild);
  }};

  const injectAll = () => {{
    // Gradio 6 的多选下拉用 ul.option-list > li.item 结构
    const items = document.querySelectorAll(
      '.option-list li, .gr-dropdown-options li, .dropdown-menu li, .item, .gr-checkboxgroup label, .gr-radiogroup label'
    );
    items.forEach(injectOptionIcon);
  }};

  document.addEventListener('click', (ev) => {{
    const t = ev.target;
    const parent = t.closest(
      '.gr-dropdown, .gr-dropdown-options, .dropdown-menu, .option-list, .options, [role="combobox"], [role="listbox"]'
    );
    if (parent) {{
      setTimeout(injectAll, 60);
      setTimeout(injectAll, 260);
      setTimeout(injectAll, 600);
    }}
  }}, true);
  if (window.MutationObserver) {{
    new MutationObserver(injectAll).observe(document.body, {{ childList: true, subtree: true }});
  }}
  injectAll();
  // 兜底：每 1.5s 重扫一次，应对动态渲染延迟
  setInterval(injectAll, 1500);
}}"""

# 启动屏 IP 挥手动画：Gradio gr.Image 的 img 渲染有 transform 重置，用 JS 直接设内联样式确保生效。
SPLASH_WAVE_JS = r"""() => {
  const apply = () => {
    const imgs = document.querySelectorAll('.fa-splash-mascot img');
    imgs.forEach((img) => {
      if (img._faWaveApplied) return;
      img._faWaveApplied = true;
      img.style.animation = 'fa-splash-wave 3.2s ease-in-out infinite';
      img.style.transformOrigin = '50% 82%';
      img.style.filter = 'drop-shadow(0 6px 16px rgba(169,138,224,.28))';
    });
  };
  if (window.__faSplashWaveBound) return;
  window.__faSplashWaveBound = true;
  apply();
  if (window.MutationObserver) {
    new MutationObserver(apply).observe(document.body, { childList: true, subtree: true });
  }
}"""

# Plotly 环图扇区悬停凸出：静态 pull 全 0，只在 hover 期间临时写入偏移。
STATS_PIE_HOVER_JS = r"""() => {
  // 环图动态圆环：Plotly 画完后对每个扇区做 stroke 扫过，再整体圆揭示
  (function setupPieRing() {
    const pieBox = document.querySelector('#chart-pie-box');
    if (!pieBox) return;
    if (window.__faPieRing) { window.__faPieRing.replay(); return; }

    let timer = null, moTimer = null;
    const surface = () => pieBox.querySelector('.svg-container');
    const gd = () => pieBox.querySelector('#chart-pie .js-plotly-plot');
    const isVisible = () => pieBox.offsetParent !== null && pieBox.getBoundingClientRect().height > 0;

    const hidePie = () => {
      const s = surface();
      if (!s) return;
      s._pieToken = (s._pieToken || 0) + 1;
      s.querySelectorAll('.slice path').forEach(p => {
        p.style.transition = 'none';
        p.style.strokeDasharray = '';
        p.style.strokeDashoffset = '';
      });
      s.querySelectorAll('.slice').forEach(g => g.classList.remove('fa-slice-revealed'));
    };

    const playRing = () => {
      const s = surface(); const plot = gd();
      if (!s || !plot) return;
      const token = (s._pieToken || 0) + 1;
      s._pieToken = token;

      // 图表按容器宽度重排一次，修复窄屏下环图右侧被裁切
      try { if (window.Plotly) Plotly.Plots.resize(plot); } catch (e) {}

      // 逐扇区 stroke 扫过：纯 stroke-dashoffset 过渡，由合成线程处理，不逐帧重绘 mask
      const pathArr = Array.from(plot.querySelectorAll('.slice path'));
      pathArr.forEach(p => {
        p.style.transition = 'none';
        p.style.willChange = 'stroke-dashoffset';
      });
      plot.querySelectorAll('.slice').forEach(g => g.classList.remove('fa-slice-revealed'));

      pathArr.forEach((p, i) => {
        requestAnimationFrame(() => {
          if (token !== s._pieToken) return;
          const len = p.getTotalLength ? p.getTotalLength() : 200;
          p.style.strokeDasharray = `${len} 9999`;
          p.style.strokeDashoffset = `${len}`;
          p.style.transition = `stroke-dashoffset .62s cubic-bezier(.2,.7,.2,1) ${i * 50}ms`;
          requestAnimationFrame(() => {
            if (token !== s._pieToken) return;
            p.style.strokeDashoffset = '0';
            setTimeout(() => {
              if (token !== s._pieToken) return;
              const g = p.closest('.slice');
              if (g) g.classList.add('fa-slice-revealed');
            }, i * 50 + 700);
          });
        });
      });
    };

    const replay = (attempt) => {
      attempt = attempt || 0;
      if (!isVisible()) { if (attempt < 6) setTimeout(() => replay(attempt + 1), 100); return; }
      hidePie();
      if (timer) clearTimeout(timer);
      timer = setTimeout(playRing, 120);
    };

    window.__faPieRing = { replay };
    document.addEventListener('click', (ev) => { if (ev.target.closest('[role="tab"]')) hidePie(); }, true);

    // 视口变化时让两张图表重新按容器宽度排版，避免窄屏被裁切
    if (!window.__faChartResizeBound) {
      window.__faChartResizeBound = true;
      let rzTimer = null;
      const resizeCharts = () => {
        if (!window.Plotly) return;
        document.querySelectorAll('#chart-pie .js-plotly-plot, #chart-trend .js-plotly-plot').forEach(node => {
          try { Plotly.Plots.resize(node); } catch (e) {}
        });
      };
      window.addEventListener('resize', () => {
        clearTimeout(rzTimer);
        rzTimer = setTimeout(resizeCharts, 160);
      });
      window.addEventListener('orientationchange', () => setTimeout(resizeCharts, 260));
    }
    setTimeout(() => {
      if (!window.Plotly) return;
      document.querySelectorAll('#chart-pie .js-plotly-plot, #chart-trend .js-plotly-plot').forEach(node => {
        try { Plotly.Plots.resize(node); } catch (e) {}
      });
    }, 300);

    let wasVisible = isVisible(); replay();
    if (window.IntersectionObserver) {
      new IntersectionObserver(entries => {
        const v = entries[0].isIntersecting;
        if (v && !wasVisible) { wasVisible = true; replay(); }
        else if (!v) wasVisible = false;
      }, { threshold: 0.01 }).observe(pieBox);
    }
    new MutationObserver(() => {
      if (!isVisible()) return;
      hidePie();
      if (moTimer) clearTimeout(moTimer);
      moTimer = setTimeout(playRing, 160);
    }).observe(pieBox, { childList: true, subtree: true });
  })();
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


def send_login_code(phone: str) -> str:
    """发送本地演示验证码，并在登录卡内明确展示。

    后端 `AUTH_DEV_CODE=0`（生产模式）时不再回传验证码，这里改为提示"已发送"，
    不要展示占位数字，否则用户会以为"没收到验证码是页面坏了"。
    """
    try:
        result = api.auth_code((phone or "").strip())
    except api.ApiError as exc:
        return c.tip(exc.message, kind="error")
    code = result.get("dev_code")
    if not code:
        return c.tip("验证码已发送，请查收短信（当前为生产模式，页面不回显验证码）", kind="ok")
    return (
        '<div class="fa-login-code"><span>本地演示验证码</span>'
        f'<b>{code}</b>'
        '<small>5 分钟内有效，无需真实短信</small></div>'
    )


def verify_login(phone: str, code: str):
    """验证码登录成功后才显示应用，并默认进入我的账户。"""
    try:
        result = api.auth_verify((phone or "").strip(), (code or "").strip())
    except api.ApiError as exc:
        return (
            gr.update(), gr.update(), gr.update(), gr.update(),
            c.tip(exc.message, kind="error"),
        )
    state = {
        "authenticated": True,
        "mode": "phone",
        "token": result.get("token", ""),
        "phone": result.get("masked_phone", ""),
    }
    return (
        gr.update(visible=False), gr.update(visible=True),
        gr.update(selected="tab-account"), state, "",
    )


def enter_demo():
    """演示入口只跳过登录；示例账本仍由原有演示页隔离管理。"""
    state = {"authenticated": True, "mode": "demo", "token": "", "phone": "演示访客"}
    return (
        gr.update(visible=False), gr.update(visible=True),
        gr.update(selected="tab-account"), state, "",
    )


def exit_account(auth_state):
    token = (auth_state or {}).get("token")
    if token:
        try:
            api.auth_logout(token)
        except api.ApiError:
            pass
    return gr.update(visible=True), gr.update(visible=False), {}, "", ""


def restore_after_splash(auth_state):
    """启动屏结束后恢复有效会话；否则进入登录页。"""
    state = auth_state or {}
    restored = dict(state)
    token = state.get("token", "")
    if token:
        try:
            me = api.auth_me(token)
            restored.update(authenticated=True, phone=me.get("masked_phone", state.get("phone", "")))
        except api.ApiError:
            restored = {}
    elif not (state.get("authenticated") and state.get("mode") == "demo"):
        restored = {}
    if restored.get("authenticated"):
        return (
            gr.update(visible=False), gr.update(visible=False), gr.update(visible=True),
            gr.update(selected="tab-account"), restored,
        )
    return (
        gr.update(visible=False), gr.update(visible=True), gr.update(visible=False),
        gr.update(), {},
    )


def create_app() -> gr.Blocks:
    """构建 Gradio Blocks 应用（v2.1 三段式布局）。"""
    with gr.Blocks(title=APP_TITLE, analytics_enabled=False) as demo:
        auth_state = gr.BrowserState({})

        with gr.Column(visible=True, elem_classes=["fa-auth-screen", "fa-splash-view"]) as splash_view:
            with gr.Column(elem_classes=["fa-splash-content"]):
                gr.Image(
                    value=str(MASCOT_PATH), type="filepath", show_label=False,
                    interactive=False, container=False, buttons=[], min_width=0,
                    alt_text="记账小助手产品 IP", elem_classes=["fa-splash-mascot"],
                )
                gr.HTML(
                    '<div class="fa-splash-title">记账小助手</div>'
                    '<div class="fa-splash-subtitle">一句话，搞定记账</div>'
                    '<div class="fa-splash-click-hint">任意点击</div>'
                )
            splash_entry_btn = gr.Button(
                "任意点击", elem_classes=["fa-splash-hitarea"],
            )

        with gr.Column(visible=False, elem_classes=["fa-auth-screen", "fa-login-view"]) as login_view:
            with gr.Column(elem_classes=["fa-login-card"]):
                gr.Image(
                    value=str(MASCOT_PATH), type="filepath", show_label=False,
                    interactive=False, container=False, buttons=[], min_width=0,
                    alt_text="记账小助手产品 IP", elem_classes=["fa-login-mascot"],
                )
                gr.HTML(
                    '<div class="fa-login-title">欢迎回来</div>'
                    '<div class="fa-login-subtitle">登录后，先看看今天花了多少</div>'
                )
                phone_input = gr.Textbox(
                    label="手机号", show_label=False,
                    placeholder="请输入 11 位手机号", max_lines=1,
                    elem_classes=["fa-login-input"],
                )
                with gr.Row(equal_height=True, elem_classes=["fa-login-code-row"]):
                    code_input = gr.Textbox(
                        label="验证码", show_label=False,
                        placeholder="6 位验证码", max_lines=1, scale=1,
                        elem_classes=["fa-login-input"],
                    )
                    send_code_btn = gr.Button("获取验证码", variant="secondary", scale=1, min_width=0)
                login_btn = gr.Button("登录并查看我的账户", variant="primary", elem_classes=["fa-login-submit"])
                demo_entry_btn = gr.Button("演示入口 · 免登录", variant="secondary", elem_classes=["fa-login-demo"])
                login_notice = gr.HTML("", elem_classes=["fa-login-notice"])

        demo_style_area = gr.HTML("", elem_classes=["fa-demo-style"])

        with gr.Row(equal_height=False, visible=False, elem_classes=["fa-app-shell", "ledger-shell"]) as app_shell:
            # ---------------------------------------------------------- 左侧功能栏
            with gr.Column(scale=0, min_width=232, elem_classes=["fa-sidebar", "ledger-side"]):
                gr.HTML(
                    '<div class="fa-sidebar-brand">'
                    '<div class="fa-sidebar-logo">记</div>'
                    '<div><div class="fa-sidebar-title">记账小助手</div>'
                    '<div class="fa-sidebar-sub">一句话，搞定记账</div></div>'
                    "</div>",
                    elem_classes=["fa-sidebar-detail"],
                )
                side_budget = gr.HTML(c.sidebar_budget_skeleton(), elem_classes=["fa-side-budget-slot"])

                gr.HTML('<div class="fa-nav-group">记账</div>', elem_classes=["fa-sidebar-detail", "fa-nav-group-slot"])
                nav_chat = gr.Button(NAV_ITEMS[1][0], variant="secondary", elem_id=NAV_ITEMS[1][1], elem_classes=["fa-sidebar-btn"])

                gr.HTML('<div class="fa-nav-group">分析</div>', elem_classes=["fa-sidebar-detail", "fa-nav-group-slot"])
                nav_stats = gr.Button(NAV_ITEMS[2][0], variant="secondary", elem_id=NAV_ITEMS[2][1], elem_classes=["fa-sidebar-btn"])

                gr.HTML('<div class="fa-nav-group">管理</div>', elem_classes=["fa-sidebar-detail", "fa-nav-group-slot"])
                nav_budget = gr.Button(NAV_ITEMS[3][0], variant="secondary", elem_id=NAV_ITEMS[3][1], elem_classes=["fa-sidebar-btn", "fa-nav-badge"])
                nav_records = gr.Button(NAV_ITEMS[4][0], variant="secondary", elem_id=NAV_ITEMS[4][1], elem_classes=["fa-sidebar-btn"])
                nav_demo = gr.Button(NAV_ITEMS[5][0], variant="secondary", elem_id=NAV_ITEMS[5][1], elem_classes=["fa-sidebar-btn"])

                nav_account = gr.Button(
                    NAV_ITEMS[0][0], variant="primary", elem_id=NAV_ITEMS[0][1],
                    elem_classes=["fa-sidebar-btn", "fa-account-nav"],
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
                alert_details_id = gr.Textbox("", visible="hidden")
                alert_details_trigger = gr.Button("", visible="hidden", elem_id="alert-details-trigger")

                with gr.Row(equal_height=True, visible=False, elem_classes=["fa-health-row"]) as health_row:
                    health_html = gr.HTML("")
                    health_retry = gr.Button(
                        "重试连接", variant="secondary", scale=0, size="sm",
                        elem_classes=["fa-icon-retry"],
                    )

                with gr.Tabs(selected="tab-account", elem_classes=["fa-main-tabs"]) as tabs:
                    with gr.Tab("我的账户", id="tab-account", elem_classes=["ledger-page", "ledger-account"]) as account_tab_item:
                        account_handles = build_account_tab()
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
                            '支持的例子：「午饭18」'
                            '「打车32块」'
                            '「菜50」'
                            '「买书50块」。'
                            "当前记录支出；问句可直接查账。"
                        )
                    )
                    tip_close_btn = gr.Button("", elem_classes=["fa-tip-close"], scale=0)

        # ---------------------------------------------------------- 视图切换
        nav_buttons = [nav_account, nav_chat, nav_stats, nav_budget, nav_records, nav_demo]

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
                    inputs=records_handles["filter_inputs"],
                    outputs=records_handles["list_outputs"],
                ).then(
                    records_handles["refresh_categories"],
                    outputs=records_handles["category_outputs"],
                    show_progress="hidden",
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
                    inputs=[budget_handles["month_input"]],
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

        alert_details_outputs = [*view_outputs, *records_handles["open_filtered_outputs"]]

        def open_alert_details(alert_id, items, size):
            target = next(
                (item for item in (items or []) if str(item.get("id")) == alert_id), None,
            )
            filters = alerts.budget_records_filter(target) if target else None
            if filters is None:
                return [gr.update() for _ in alert_details_outputs]
            return [
                *select_view("tab-records"),
                *records_handles["open_filtered"](*filters, size),
            ]

        alert_details_trigger.click(
            open_alert_details,
            inputs=[alert_details_id, alerts_state, records_handles["page_size_input"]],
            outputs=alert_details_outputs,
            js="(_, items, size) => [document.getElementById('alert-details-trigger').dataset.alertId, items, size]",
            show_progress="hidden",
        ).then(
            fn=None, inputs=None, outputs=None, js=nav_a11y_js("sidebar-records"),
        ).then(fn=None, inputs=None, outputs=None, js=DATE_PICKER_JS)

        def open_today_records(size):
            today = date.today().isoformat()
            return [*select_view("tab-records"), *records_handles["open_filtered"](today, today, "全部", size)]

        account_handles["today_records"].click(
            open_today_records,
            inputs=records_handles["page_size_input"],
            outputs=alert_details_outputs,
            show_progress="hidden",
        ).then(
            fn=None, inputs=None, outputs=None, js=nav_a11y_js("sidebar-records"),
        ).then(
            records_handles["refresh_categories"],
            outputs=records_handles["category_outputs"],
            show_progress="hidden",
        ).then(fn=None, inputs=None, outputs=None, js=DATE_PICKER_JS)
        account_handles["logout"].click(
            exit_account,
            inputs=auth_state,
            outputs=[login_view, app_shell, auth_state, code_input, login_notice],
            show_progress="hidden",
        )

        # ---------------------------------------------------------- 页签自动加载
        records_tab_item.select(
            records_handles["initial_load"],
            inputs=records_handles["filter_inputs"],
            outputs=records_handles["list_outputs"],
        ).then(
            records_handles["refresh_categories"],
            outputs=records_handles["category_outputs"],
            show_progress="hidden",
        )
        stats_tab_item.select(
            stats_handles["initial_load"],
            inputs=[stats_handles["month_input"], stats_handles["days_input"]],
            outputs=stats_handles["stats_outputs"],
            show_progress="hidden",
        )
        budget_tab_item.select(
            budget_handles["initial_load"],
            inputs=[budget_handles["month_input"]],
            outputs=budget_handles["initial_outputs"],
        )

        # ---------------------------------------------------------- 数据刷新
        banner_inputs = [dismissed_state, auth_state]
        shell_outputs = [
            banner,
            alerts_state,
            goto_budget_btn,
            dismiss_btn,
            side_budget,
            chat_handles["today_overview"],
            alert_badge_btn,
            account_handles["overview"],
        ]

        def maybe_refresh(auth, dismissed):
            """启动屏 / 登录页不请求业务数据，进入应用后才刷新。"""
            if not (auth or {}).get("authenticated"):
                return [gr.update() for _ in shell_outputs]
            return refresh_shell(dismissed, auth)

        account_tab_item.select(
            refresh_shell, inputs=banner_inputs, outputs=shell_outputs, show_progress="hidden"
        )
        send_code_btn.click(send_login_code, inputs=[phone_input], outputs=[login_notice], show_progress="hidden")
        login_event = login_btn.click(
            verify_login,
            inputs=[phone_input, code_input],
            outputs=[login_view, app_shell, tabs, auth_state, login_notice],
            show_progress="hidden",
        )
        login_event.then(
            maybe_refresh, inputs=[auth_state, dismissed_state], outputs=shell_outputs,
            show_progress="hidden",
        )
        demo_event = demo_entry_btn.click(
            enter_demo,
            inputs=None,
            outputs=[login_view, app_shell, tabs, auth_state, login_notice],
            show_progress="hidden",
        )
        demo_event.then(
            maybe_refresh, inputs=[auth_state, dismissed_state], outputs=shell_outputs,
            show_progress="hidden",
        )
        splash_entry_btn.click(
            restore_after_splash,
            inputs=[auth_state],
            outputs=[splash_view, login_view, app_shell, tabs, auth_state],
            show_progress="hidden",
        ).then(
            maybe_refresh, inputs=[auth_state, dismissed_state], outputs=shell_outputs,
            show_progress="hidden",
        )

        # 首屏只在完成登录 / 恢复会话后发合并请求，且不展示全局进度条
        demo.load(maybe_refresh, inputs=[auth_state, dismissed_state], outputs=shell_outputs, show_progress="hidden")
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
            js=PIN_COMPOSER_JS, show_progress="hidden",
        )
        # 对话页按需渲染，首屏 load 时可能还没有 .fa-chat-main；
        # 侧栏与原生页签两条进入路径都重新执行，避免输入栏被旧固定高度裁切。
        nav_chat.click(
            fn=None, inputs=None, outputs=None,
            js=PIN_COMPOSER_JS, show_progress="hidden",
        )
        chat_tab_item.select(
            fn=None, inputs=None, outputs=None,
            js=PIN_COMPOSER_JS, show_progress="hidden",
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
            js=BIND_ALERT_DETAILS_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=DATE_PICKER_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=CATEGORY_DROPDOWN_JS, show_progress="hidden",
        )
        demo.load(
            fn=None, inputs=None, outputs=None,
            js=SPLASH_WAVE_JS, show_progress="hidden",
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
        quick_demo_event.then(demo_style_on, inputs=None, outputs=[demo_style_area])
        quick_demo_event.then(fn=None, inputs=None, outputs=None, js=GOTO_DEMO_JS)

        timer = gr.Timer(60)
        timer.tick(maybe_refresh, inputs=[auth_state, dismissed_state], outputs=shell_outputs, show_progress="hidden")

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
        allowed_paths=[str(MASCOT_PATH.parent)],
    )


if __name__ == "__main__":
    launch()
