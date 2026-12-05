"""卡片与通用 HTML 原语（week2 文档 §2 分层：cards.py）。

Gradio 原生组件对卡片、进度条支持有限，
按《前端注意事项》第 7 条：复杂结构统一用 gr.HTML + 自定义 CSS（fa-* 类）承载。
"""

import json
from html import escape
from pathlib import Path
from urllib.parse import quote

from config import APP_SUBTITLE, APP_TITLE

# B2/B6：类别 chip 与图表色板共用同一组颜色，保证视觉记忆一致
_CATEGORY_SLUG = {
    "餐饮": "food",
    "交通": "transport",
    "购物": "shopping",
    "居住": "housing",
    "娱乐": "entertainment",
    "医疗": "medical",
    "教育": "education",
    "其他": "other",
}
_ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"


def category_icon(category: str | None, class_name: str = "fa-inline-category-icon") -> str:
    """返回本地类别 IP 图标；由 Gradio 静态文件路由提供。"""
    slug = _CATEGORY_SLUG.get(str(category or ""), "other")
    filename = f"category_{slug}.jpg" if slug != "other" else "mascot.jpg"
    src = quote(str(_ASSETS_DIR / filename), safe="")
    return (
        f'<img class="{escape(class_name)}" src="/gradio_api/file={src}" '
        'alt="" aria-hidden="true" loading="lazy">'
    )


def category_label(category: str | None) -> str:
    """带图标的行内类别名；总预算、全部等聚合项不添加图标。"""
    text = str(category or "其他")
    icon = category_icon(text) if text in _CATEGORY_SLUG and text != "其他" else ""
    return f'<span class="fa-category-label">{icon}{escape(text)}</span>'

# 方向 / 状态展示标签（v2 放开四方向后前端用于区分支出/收入/退款/转账）
_DIRECTION_LABEL = {"expense": "支出", "income": "收入", "refund": "退款", "transfer": "转账"}
_DIRECTION_BADGE = {
    "expense": "fa-badge",
    "income": "fa-badge is-ok",
    "refund": "fa-badge is-over",
    "transfer": "fa-badge is-warn",
}
_STATUS_LABEL = {
    "completed": "已完成", "pending": "待使用/待处理",
    "refunded": "已退款", "cancelled": "已取消", "unknown": "状态未知",
}
_UNCERTAIN_STATUSES = {"pending", "refunded", "cancelled", "unknown"}


def direction_badge(direction) -> str:
    d = str(direction or "expense")
    return f'<span class="{_DIRECTION_BADGE.get(d, "fa-badge")}">{escape(_DIRECTION_LABEL.get(d, d))}</span>'


def status_chip(status) -> str:
    if not status:
        return ""
    label = _STATUS_LABEL.get(str(status), str(status))
    cls = "fa-badge is-warn" if str(status) in _UNCERTAIN_STATUSES else "fa-badge"
    return f'<span class="{cls}">{escape(label)}</span>'


def notice_banner(notice) -> str:
    if not notice:
        return ""
    return f'<div class="fa-notice"><span class="fa-notice-ico">!</span>{escape(str(notice))}</div>'


# 侧栏预算压力三档：分界值集中在此，便于评审时调整
_PRESSURE_WARN = 0.8
_PRESSURE_OVER = 1.0


def pressure_tier(ratio) -> str:
    """按后端 used_ratio 分档；缺失 / 非数值返回 neutral，不误判为正常绿。"""
    if not isinstance(ratio, (int, float)):
        return "neutral"
    if ratio >= _PRESSURE_OVER:
        return "over"
    if ratio >= _PRESSURE_WARN:
        return "warning"
    return "ok"


# ------------------------------------------------------------------ 页面骨架


def header() -> str:
    return f"""
    <div class="fa-header">
      <div>
        <h1 class="fa-header-title">{APP_TITLE}</h1>
        <p class="fa-header-sub">{APP_SUBTITLE}</p>
      </div>
      <div class="fa-header-tags">
        <span class="fa-tag">文本记账</span>
        <span class="fa-tag">自动分类统计</span>
        <span class="fa-tag">自然语言查账</span>
        <span class="fa-tag">预算提醒</span>
      </div>
    </div>
    """


def view_header(title: str, breadcrumb: str) -> str:
    """顶栏：标题 + 面包屑，分段切换与通知按钮由 app.py 以原生组件承载。"""
    return f"""
    <div class="fa-view-head">
      <div class="fa-view-title">{title}</div>
      <div class="fa-view-crumb">{breadcrumb}</div>
    </div>
    """


def sidebar_budget(
    summary: dict,
    total_budget: dict | None,
    notice: str = "",
    notice_kind: str = "",
    notice_tip: str = "",
) -> str:
    """侧栏预算小部件：本月支出 + 进度条 + 剩余 / 总预算。"""
    spent = format_yuan((summary or {}).get("total"))
    amount = (total_budget or {}).get("amount")
    used = (total_budget or {}).get("used")
    ratio = (total_budget or {}).get("used_ratio")
    status = (total_budget or {}).get("status") or "normal"
    tier = pressure_tier(ratio)
    pct = min(max(round(float(ratio) * 100), 0), 100) if isinstance(ratio, (int, float)) else "--"
    pct_num = 0 if pct == "--" else pct
    ratio_text = "已达预算上限" if tier == "over" else ("接近上限" if tier == "warning" else "正常")
    remaining = (float(amount) - float(used)) if isinstance(amount, (int, float)) and isinstance(used, (int, float)) else None
    remaining_text = format_yuan(abs(remaining)) if remaining is not None else "--"
    if remaining is not None and remaining < 0:
        remaining_text = f"-{remaining_text}"
    notice_html = ""
    if notice:
        title = f' title="{escape(notice_tip or notice)}"'
        notice_html = (
            f'<div class="fa-side-budget-note is-{notice_kind}"{title}>'
            '<i class="fa-state-dot"></i>'
            f"<span>{escape(notice)}</span></div>"
        )
    return f"""
    <div class="fa-side-budget">
      <div class="fa-side-budget-top">
        <div class="fa-side-budget-label">
          <span>本月支出</span><b>{spent}</b>
        </div>
        <div class="fa-side-ring is-{tier}" style="--pct:{pct_num}" role="img" aria-label="本月支出预算使用率 {pct}%,{ratio_text}"><span>{pct}%</span></div>
      </div>
      <div class="fa-side-budget-bar is-{tier}" style="--pct:{pct_num}"><i style="width:{pct_num}%"></i></div>
      <div class="fa-side-budget-meta">
        <span><i>剩余</i><b>{remaining_text}</b></span><span><i>总预算</i><b>{format_yuan(amount)}</b></span>
      </div>
      {notice_html}
    </div>
    """


def today_overview(
    day: dict,
    total_budget: dict | None,
    notice: str = "",
    notice_kind: str = "",
    notice_tip: str = "",
) -> str:
    """右侧今日概览：支出笔数 / 支出合计 / 预算剩余。"""
    count = day.get("count", 0)
    count_text = f"{count} 笔" if isinstance(count, int) else "--"
    spent = format_yuan(day.get("total"))
    amount = (total_budget or {}).get("amount")
    used = (total_budget or {}).get("used")
    remaining = (float(amount) - float(used)) if isinstance(amount, (int, float)) and isinstance(used, (int, float)) else None
    remaining_text = format_yuan(abs(remaining)) if remaining is not None else "--"
    if remaining is not None and remaining < 0:
        remaining_text = f"-{remaining_text}"
    notice_html = ""
    if notice:
        title = f' title="{escape(notice_tip or notice)}"'
        notice_html = (
            f'<div class="fa-dash-notice is-{notice_kind}"{title}>'
            '<i class="fa-state-dot"></i>'
            f"<span>{escape(notice)}</span></div>"
        )
    return f"""
    <div class="fa-today">
      <div class="fa-section-head"><span class="fa-section-title">今日概览</span></div>
      <div class="fa-today-row"><span>支出笔数</span><b>{count_text}</b></div>
      <div class="fa-today-row is-out"><span>支出合计</span><b>{spent}</b></div>
      <div class="fa-today-row"><span>预算剩余</span><b>{remaining_text} / {format_yuan(amount)}</b></div>
      {notice_html}
    </div>
    """


def account_overview(
    day: dict | None,
    summary: dict | None,
    total_budget: dict | None,
    records_page: dict | None,
    notice: str = "",
    notice_kind: str = "",
    notice_tip: str = "",
    *,
    identity: str = "",
) -> str:
    """我的账户：身份、支出概览与今日流水。"""
    day = day or {}
    summary = summary or {}
    spent = format_yuan(day.get("total"))
    count = day.get("count")
    count_text = f"{count} 笔" if isinstance(count, int) else "--"
    month_spent = format_yuan(summary.get("total"))
    amount = (total_budget or {}).get("amount")
    used = (total_budget or {}).get("used")
    remaining = (
        float(amount) - float(used)
        if isinstance(amount, (int, float)) and isinstance(used, (int, float))
        else None
    )
    remaining_text = format_yuan(remaining) if remaining is not None else "¥ --"
    budget_action = "设总预算" if total_budget is None and not notice else "查看预算"
    identity_html = (
        f'<div class="fa-account-identity"><span class="fa-account-avatar" aria-hidden="true">我</span>'
        f'<b>{escape(identity)}</b>'
        '<button class="fa-account-link" type="button" '
        'onclick="document.getElementById(\'account-logout\')?.click()">退出</button></div>'
        if identity else ""
    )

    notice_html = ""
    if notice:
        notice_html = (
            f'<div class="fa-dash-notice is-{notice_kind}" title="{escape(notice_tip or notice)}">'
            f'<i class="fa-state-dot"></i><span>{escape(notice)}</span></div>'
        )

    if records_page is None:
        records_html = '<div class="fa-account-empty">正在读取今日流水…</div>'
    else:
        items = records_page.get("items") or []
        if not items:
            records_html = (
                '<div class="fa-account-empty"><b>今天还没有支出记录</b>'
                '<span>去「对话记账」说一句话，记下今天的每一笔。</span></div>'
            )
        else:
            rows = []
            for item in items[:6]:
                occurred_at = str(item.get("occurred_at") or "")
                time_text = escape(occurred_at[11:16] or "--:--")
                category_name = str(item.get("category") or "其他")
                category = escape(category_name)
                icon = category_icon(
                    category_name, "fa-account-record-dot fa-account-record-icon"
                )
                title = escape(str(item.get("merchant") or item.get("note") or category_name))
                rows.append(
                    '<li class="fa-account-record">'
                    f'{icon}'
                    f'<span class="fa-account-record-main"><b>{title}</b><i>{category} · {time_text}</i></span>'
                    f'<strong>{format_yuan(item.get("amount"))}</strong></li>'
                )
            records_html = '<ul class="fa-account-records">' + "".join(rows) + "</ul>"

    return f"""
    <div class="fa-account-inner">
      {identity_html}
      <section class="fa-account-hero">
        <span class="fa-account-hero-label">今日支出</span>
        <div class="fa-account-hero-amount">{spent}</div>
        <span class="fa-account-hero-sub">清晰记录，让每一天都心里有数</span>
      </section>
      <div class="fa-account-metrics">
        <div><span>今日笔数</span><b>{count_text}</b></div>
        <div><span>本月支出</span><b>{month_spent}</b></div>
        <div><span>预算剩余</span><b>{remaining_text}</b>
          <button class="fa-account-link" type="button"
            onclick="document.getElementById('sidebar-budget')?.click()">{budget_action}</button></div>
      </div>
      <section class="fa-account-list-card">
        <div class="fa-section-head"><span class="fa-section-title">今日流水</span>
          <button class="fa-account-link" type="button"
            onclick="document.getElementById('account-today-records')?.click()">查看全部</button></div>
        {records_html}
      </section>
      {notice_html}
    </div>
    """


def sidebar_budget_skeleton() -> str:
    """首帧占位：只画结构不填数据，避免先展示 Mock 数字与「示范模式」提示。"""
    return """
    <div class="fa-side-budget">
      <div class="fa-side-budget-top">
        <div class="fa-side-budget-label"><span>本月支出</span><b>¥ --</b></div>
        <div class="fa-side-ring is-neutral" style="--pct:0"><span>--</span></div>
      </div>
      <div class="fa-side-budget-bar is-neutral" style="--pct:0"><i style="width:0%"></i></div>
      <div class="fa-side-budget-meta"><span>剩余 --</span><span>总预算 --</span></div>
    </div>
    """


def today_overview_skeleton() -> str:
    """右侧今日概览首帧占位，语义与正式卡片保持一致。"""
    return """
    <div class="fa-today">
      <div class="fa-section-head"><span class="fa-section-title">今日概览</span></div>
      <div class="fa-today-row"><span>支出笔数</span><b>-- 笔</b></div>
      <div class="fa-today-row is-out"><span>支出合计</span><b>¥ --</b></div>
      <div class="fa-today-row"><span>预算剩余</span><b>-- / --</b></div>
    </div>
    """


def footer_note() -> str:
    return (
        '<div class="fa-tip" style="margin-top:12px">'
        "金额、统计与预算判断全部由后端计算，前端只负责渲染结果，不做任何算数。"
        "</div>"
    )


def section_head(title: str, desc: str = "") -> str:
    desc_html = f'<span class="fa-section-desc">{desc}</span>' if desc else ""
    return (
        '<div class="fa-section-head">'
        f'<span class="fa-section-title">{title}</span>{desc_html}'
        "</div>"
    )


def tip(text: str, kind: str = "info") -> str:
    """kind: info / ok / warn / error（对应 CSS 里的状态配色）。"""
    extra = "" if kind == "info" else f" is-{kind}"
    role = "alert" if kind == "error" else "status"
    # Keep only our harmless line break convention; all server/user HTML is text.
    safe_text = escape(str(text)).replace("&lt;br&gt;", "<br>").replace("\n", "<br>")
    return f'<div class="fa-tip{extra}" role="{role}">{safe_text}</div>'


def empty_state(title: str, desc: str, action: tuple[str, str] | None = None) -> str:
    """B4 空态：引导文案 + 可选跳转按钮。

    action=(按钮文案, 侧栏导航 elem_id)，如 ("去记一笔", "sidebar-chat")。
    gr.HTML 内按钮无法绑 Gradio 事件，用内联 onclick 点击侧栏导航实现跳转。
    """
    action_html = ""
    if action:
        label, nav_id = action
        action_html = (
            '<button type="button" class="fa-empty-action" '
            f"onclick=\"var el=document.getElementById('{escape(nav_id)}');"
            "if(el){(el.querySelector('button')||el).click();}\">"
            f"{escape(label)}</button>"
        )
    return (
        '<div class="fa-empty">'
        f'<div class="fa-empty-title">{title}</div>'
        f'<div class="fa-empty-desc">{desc}</div>'
        f"{action_html}"
        "</div>"
    )


def todo_notice(feature: str, day: str) -> str:
    """骨架阶段按钮的占位反馈，接口接入后替换为真实渲染。"""
    return (
        '<div class="fa-tip">'
        f"「{feature}」尚未接入，计划 {day} 联调后启用。当前为 Day 1 界面骨架。"
        "</div>"
    )


# ------------------------------------------------------------------ 展示格式化


def format_yuan(value) -> str:
    """金额展示格式化：¥1,286.50。

    约定（docs/api.md §1）：对外接口的金额单位统一为「元」，前端不做换算，
    只负责展示格式；value 非法时返回占位符。
    """
    if isinstance(value, (int, float)):
        return f"¥{value:,.2f}"
    return "¥ --"


def format_ratio(value) -> str:
    """占比 / 使用率展示：0.83 → 83%（约定为 0~1 小数）。"""
    if isinstance(value, (int, float)):
        return f"{value * 100:.0f}%"
    return "--%"


def category_chip(category: str | None) -> str:
    """类别 chip：图标使用负外边距占据原圆点槽位，不改变 chip 总宽度。"""
    if not category:
        return f'<span class="fa-cat-chip is-other">{category_icon(None, "fa-cat-dot fa-cat-icon")}待补充</span>'
    slug = _CATEGORY_SLUG.get(str(category), "other")
    return (
        f'<span class="fa-cat-chip is-{slug}">'
        f'{category_icon(str(category), "fa-cat-dot fa-cat-icon")}{escape(str(category))}</span>'
    )


def confidence_mark(confidence) -> str:
    """B2：置信度用小圆点 + 数值；圆点按 ≥0.8 / ≥0.6 / <0.6 分档着色。"""
    if not isinstance(confidence, (int, float)):
        return '<span class="fa-conf-mark"><i class="fa-conf-dot"></i>--</span>'
    level = "high" if confidence >= 0.8 else ("mid" if confidence >= 0.6 else "low")
    return (
        f'<span class="fa-conf-mark">'
        f'<i class="fa-conf-dot is-{level}"></i>{format_ratio(confidence)}</span>'
    )


# ------------------------------------------------------------------ 指标卡


def metric_cards(items: list[tuple[str, str, str]]) -> str:
    """items: [(label, value, hint), ...]"""
    tones = ("total", "count", "avg")
    cards = "".join(
        f"""
        <div class="fa-metric" data-tone="{tones[i] if i < len(tones) else "total"}">
          <div class="fa-metric-label">{label}</div>
          <div class="fa-metric-value">{value}</div>
          <div class="fa-metric-hint">{hint}</div>
        </div>
        """
        for i, (label, value, hint) in enumerate(items)
    )
    return f'<div class="fa-metric-grid">{cards}</div>'


# ------------------------------------------------------------------ 草稿确认卡


def _field_row(label: str, value_html: str, unconf: bool = False) -> str:
    """字段行；unconf=True 时加虚线黄描边（P0-3 低置信度提示）。"""
    return (
        f'<div class="fa-field-row{" is-unconf" if unconf else ""}">'
        f'<span class="fa-field-label">{label}</span>'
        f'<span class="fa-field-value">{value_html}</span>'
        "</div>"
    )


def _conf_badge(show: bool) -> str:
    return ' <span class="fa-unconf">请确认</span>' if show else ""


def draft_card_placeholder() -> str:
    """无草稿时的占位卡。"""
    fields = "".join(
        [
            _field_row("金额", '<span class="fa-amount">¥ --</span>'),
            _field_row("类别", "待解析"),
            _field_row("商户", "待解析"),
            _field_row("消费时间", "待解析"),
            _field_row("备注", "待解析"),
            _field_row("置信度", "待解析"),
        ]
    )
    return f"""
    <div class="fa-draft">
      <div class="fa-draft-head">
        <span class="fa-draft-head-title">草稿确认卡</span>
        <span class="fa-badge">未入库</span>
      </div>
      <div class="fa-draft-body">{fields}</div>
    </div>
    <div class="fa-tip" style="margin-top:10px">
      在左侧输入一句话生成草稿；解析只生成草稿，点击「确认入库」才会写入数据库。
    </div>
    """


def draft_card(draft: dict) -> str:
    """渲染归一化后的草稿确认卡（只读展示，修改走下方表单）。

    信息层级（week2 文档 B2）：金额最大字号 → 类别 chip → 商户/时间次要灰 → 置信度。
    """
    fields = draft.get("fields") or {}
    missing = draft.get("missing_fields") or []

    def missing_mark(key: str) -> str:
        return ' <span class="fa-missing">待补充</span>' if key in missing else ""

    # P0-3：置信度 < 0.8 时，金额/类别两个字段加黄色描边 + 「请确认」角标
    confidence = draft.get("confidence")
    low_conf = isinstance(confidence, (int, float)) and confidence < 0.8

    amount = fields.get("amount")
    amount_html = (
        '<div class="fa-draft-amount">'
        f'<span class="fa-amount">{format_yuan(amount)}</span>'
        '<span class="fa-draft-amount-hint">可修改后入库</span>'
        "</div>"
        if amount is not None
        else '<div class="fa-draft-amount"><span class="fa-amount" style="font-size:18px">待补充</span></div>'
    )
    rows = "".join(
        [
            _field_row("方向", direction_badge(fields.get("direction"))),
            _field_row(
                "金额",
                amount_html + missing_mark("amount") + _conf_badge(low_conf),
                unconf=low_conf,
            ),
            _field_row(
                "类别",
                category_chip(fields.get("category"))
                + missing_mark("category")
                + _conf_badge(low_conf),
                unconf=low_conf,
            ),
            _field_row("商户", escape(str(fields.get("merchant") or "—"))),
            _field_row(
                "发生时间",
                escape(str(fields.get("occurred_at") or "待补充")) + missing_mark("occurred_at"),
            ),
        ]
    )
    status = fields.get("status")
    if status and status != "completed":
        rows += _field_row("状态", status_chip(status))
    if fields.get("account"):
        rows += _field_row("账户", escape(str(fields.get("account"))))
    if fields.get("note"):
        rows += _field_row("备注", escape(str(fields.get("note"))))

    rows += _field_row("置信度", confidence_mark(confidence))
    parser_label = {
        "rules": "规则解析",
        "dify": "Dify 工作流",
        "openai": "直连文本模型",
    }.get(draft.get("parser_engine"))
    if parser_label:
        rows += _field_row("本轮解析", parser_label)

    notice_html = notice_banner(draft.get("notice"))
    badge = "fa-badge is-ok" if not missing else "fa-badge is-warn"
    badge_text = "槽位齐全" if not missing else "待补充"
    title = "草稿确认卡"

    return f"""
    <div class="fa-draft">
      <div class="fa-draft-head">
        <span class="fa-draft-head-title">{title}</span>
        {direction_badge(fields.get("direction"))}
        <span class="{badge}">{badge_text}</span>
      </div>
      <div class="fa-draft-body">{notice_html}{rows}</div>
    </div>
    <div class="fa-tip" style="margin-top:10px">
      解析只生成草稿（不入库）。信息不全时继续在左侧对话补充；
      字段有误可直接在下方表单修改后确认。
    </div>
    """


def ocr_edit_card(drafts: list, options: dict | None = None, engine: str = "", edits: dict | None = None) -> str:
    """小票可编辑草稿说明卡：逐行摘要 + AA / 垫付候选 + 提交状态。

    真正的可编辑表单由 chat_tab 的 gr.Dataframe 承载；这里只做信息层级，
    不让用户在 HTML 卡片里改值，避免「卡片显示一套、提交另一套」。
    """
    if not drafts:
        return empty_state("尚未识别小票", "上传图片后将自动识别。")

    options = options or {}
    edits = edits or {}
    rows = []
    for index, draft in enumerate(drafts, start=1):
        fields = draft.get("fields") or {}
        draft_id = escape(str(draft.get("draft_id") or ""))
        state = edits.get(draft_id) or {}
        status = state.get("status") or "pending"
        record_id = state.get("record_id")
        badge = {
            "success": f'<span class="fa-badge is-ok">已入库 #{escape(str(record_id))}</span>',
            "failed": f'<span class="fa-badge is-over">失败：{escape(str(state.get("error") or "重试"))}</span>',
        }.get(status, '<span class="fa-badge">待入库</span>')
        chosen = state.get("option")
        chosen_text = f' · 已选 {escape(str(chosen))}' if chosen else ""
        rows.append(
            '<div class="fa-ocr-row">'
            f'<span class="fa-ocr-row-idx">{index}. {escape(str(fields.get("merchant") or "商户未识别"))}</span>'
            f'<span class="fa-ocr-row-val">{format_yuan(fields.get("amount"))}{chosen_text}</span>'
            f'{badge}</div>'
        )

    candidate_rows = []
    for draft_id, candidates in options.items():
        if not candidates:
            continue
        draft = next((d for d in drafts if d.get("draft_id") == draft_id), {})
        merchant = (draft.get("fields") or {}).get("merchant") or "该笔"
        items = "".join(
            '<div class="fa-split-option">'
            f'<b>{escape(str(item.get("label") or ""))}</b>'
            f'<span>{escape(str(item.get("meaning") or ""))}</span>'
            "</div>"
            for item in candidates
            if isinstance(item, dict)
        )
        candidate_rows.append(
            '<div class="fa-split-group">'
            f'<div class="fa-split-title">{escape(str(merchant))} · 金额有歧义，先选记账口径</div>'
            f"{items}</div>"
        )

    engine = (engine or "").strip()
    # 演示引擎必须在界面上显式标注，避免把 mock 结果当成真实识别。
    demo_badge = (
        '<span class="fa-badge is-demo">演示识别 · OCR mock</span>' if engine == "mock" else ""
    )
    engine_text = f" · 引擎 {escape(engine)}" if engine and engine != "excel" else ""
    label = "Excel 草稿" if engine == "excel" else "小票草稿"
    return (
        '<div class="fa-draft fa-ocr-card">'
        f'<div class="fa-draft-head"><span class="fa-draft-head-title">{label}（{len(drafts)} 笔）</span>'
        '<span class="fa-badge is-ok">可逐行修改</span>'
        f"{demo_badge}</div>"
        + "".join(rows)
        + "".join(candidate_rows)
        + "</div>"
        + '<div class="fa-tip" style="margin-top:8px">'
        "在下方表格按草稿 ID 修改金额 / 商户 / 时间 / 类别，再勾选入库；"
        "部分失败时已成功行会锁定并显示流水号，只重试失败行。"
        f"{engine_text}</div>"
    )


def created_card(record_id, notice: str = "") -> str:
    """确认入库成功后的提示卡。"""
    text = f"已确认入库：记录 id {record_id}（confirmed=1），可到「明细管理」查看。"
    if notice:
        text += f"<br><br>{notice}"
    return tip(text, kind="ok")


def ocr_drafts_card(drafts: list, engine: str = "") -> str:
    """账单多草稿卡片：逐条展示，勾选动作由下方 CheckboxGroup 承载。"""
    if not drafts:
        return empty_state("未识别到交易条目", "请换一张更清晰的图片，或手动在左侧记一笔。")
    rows = []
    has_notice = False
    for index, draft in enumerate(drafts, start=1):
        fields = draft.get("fields") or {}
        missing = draft.get("missing_fields") or []
        direction = fields.get("direction")
        status = fields.get("status")
        meta_bits = [fields.get("merchant") or "商户未识别", fields.get("occurred_at") or "时间未识别"]
        if fields.get("account"):
            meta_bits.append(fields.get("account"))
        meta = " / ".join(str(part) for part in meta_bits if part)
        extras = []
        if direction and direction != "expense":
            extras.append(direction_badge(direction))
        if status and status != "completed":
            extras.append(status_chip(status))
        if draft.get("notice"):
            has_notice = True
            extras.append('<span class="fa-missing">需确认</span>')
        extras_html = " ".join(extras)
        warn = f' <span class="fa-missing">待补充 {escape("、".join(str(item) for item in missing))}</span>' if missing else ""
        rows.append(
            '<div class="fa-field-row">'
            f'<span class="fa-field-label">{index}. {category_label(str(fields.get("category") or "其他"))}</span>'
            f'<span class="fa-field-value">{format_yuan(fields.get("amount"))} · {escape(meta)} {extras_html}{warn}</span>'
            "</div>"
        )
    engine_text = f" · 引擎 {escape(str(engine))}" if engine else ""
    notice_tip = ' <b style="color:#B45309">含待确认/退款/待使用条目，请逐笔核对。</b>' if has_notice else ""
    return (
        '<div class="fa-draft">'
        f'<div class="fa-draft-head"><span class="fa-draft-head-title">账单草稿（{len(drafts)} 笔）</span>'
        '<span class="fa-badge is-ok">待勾选</span></div>'
        + "".join(rows)
        + "</div>"
        + f'<div class="fa-tip" style="margin-top:8px">仅勾选的条目会入库，金额由后端返回，前端不换算。{notice_tip}{engine_text}</div>'
    )


# ------------------------------------------------------------------ 预算卡


def budget_progress(items: list, notice: str = "") -> str:
    """渲染预算预警列表：used_ratio / status 完全取后端（§6 契约）。

    状态 → 样式：normal 正常 / warning ≥80% 预警 / over ≥100% 超支。
    """
    status_labels = {"normal": "正常", "warning": "预警", "over": "超支"}
    rows = []
    for item in items:
        name = category_label(str(item.get("category") or "总预算"))
        amount = item.get("amount")
        used = item.get("used")
        ratio = item.get("used_ratio")
        status = item.get("status")
        if status not in ("normal", "warning", "over"):
            if isinstance(ratio, (int, float)):
                status = "over" if ratio >= 1 else ("warning" if ratio >= 0.8 else "normal")
            else:
                status = "normal"

        meta = f"{format_yuan(used)} / {format_yuan(amount)}"
        pct = round(float(ratio) * 100, 1) if isinstance(ratio, (int, float)) else 0
        width = min(max(pct, 2.0), 100.0)
        numeric = isinstance(used, (int, float)) and isinstance(amount, (int, float))
        if status == "over":
            over = (float(used) - float(amount)) if numeric else None
            if over and over > 0:
                # P0-6：超 100% 的条目右侧显示超出金额（红）
                meta += f" · <b style='color:var(--fa-over)'>超 {format_yuan(over)}</b>"
            alert = "已超出预算，尽快控制消费"
        elif status == "warning":
            remaining = (float(amount) - float(used)) if numeric else None
            # P0-6：超 80% 的条目右侧显示剩余额度
            if remaining is not None:
                meta += f" · 剩 {format_yuan(remaining)}"
            alert = f"已用 {format_ratio(ratio)}，接近预算上限"
        else:
            alert = f"已用 {format_ratio(ratio)}，额度充足"
        rows.append(
            f"""
        <div class="fa-budget-item">
          <div class="fa-budget-top">
            <span>{name}　<span class="fa-badge{' is-ok' if status == 'normal' else (' is-warn' if status == 'warning' else ' is-over')}">{status_labels.get(status, status)}</span></span>
            <span class="fa-budget-meta">{meta}</span>
          </div>
          <div class="fa-bar"><div class="fa-bar-fill is-{status}" style="width:{width}%"></div></div>
          <div class="fa-budget-alert is-{status}">{alert}</div>
        </div>
        """
        )
    body = "".join(rows) or '<div class="fa-empty" style="padding:24px 0;text-align:center;opacity:.65">本月暂未设定预算</div>'
    notice_html = f"<br><i style='opacity:.7'>{escape(str(notice))}</i>" if notice else ""
    return body + f'<div class="fa-tip" style="margin-top:10px">已用 ≥80% 预警、≥100% 超支；使用率由后端聚合（仅已确认记录）。{notice_html}</div>'


def budget_list(items: list, notice: str = "") -> str:
    """GET /budgets 的已设预算清单（只读展示，不参与计算）。"""
    if not items:
        body = '<div class="fa-empty" style="padding:20px 0;text-align:center;opacity:.7">本月暂未设定预算</div>'
    else:
        rows = "".join(
            "<tr>"
            f"<td>{category_label(str(item.get('category') or '总预算'))}</td>"
            f"<td style='text-align:right'>{format_yuan(item.get('amount'))}</td>"
            f"<td style='text-align:right;opacity:.65'>#{escape(str(item.get('id', '—')))}</td>"
            "</tr>"
            for item in items
        )
        body = (
            '<table class="fa-table" style="width:100%;border-collapse:collapse;font-size:13px">'
            '<thead><tr><th style="text-align:left">维度</th>'
            '<th style="text-align:right">预算上限</th><th style="text-align:right">ID</th></tr></thead>'
            f"<tbody>{rows}</tbody></table>"
        )
    extra = f'<div class="fa-tip" style="margin-top:8px"><i>{escape(str(notice))}</i></div>' if notice else ""
    return (
        '<div class="fa-section-head"><span class="fa-section-title">已设预算</span>'
        '<span class="fa-section-desc">GET /budgets</span></div>'
        + body
        + extra
    )


# ------------------------------------------------------------------ 仪表盘首屏（P1-3 / B5）


def dashboard_card(summary: dict, total_budget: dict | None, notice: str = "") -> str:
    """左侧仪表盘：本月支出 / 预算剩余两个大数字 + 迷你环形进度。

    无论在哪个 Tab，预算压力始终可见（呼应「主动提醒」选题点）。
    数字全部来自后端 /stats/summary 与 /budgets/alerts，前端不计算。
    """
    spent = format_yuan(summary.get("total"))
    count = summary.get("count")
    daily = format_yuan(summary.get("daily_avg"))
    sub = f"{count} 笔 · 日均 {daily}" if isinstance(count, (int, float)) else f"日均 {daily}"

    amount = (total_budget or {}).get("amount")
    used = (total_budget or {}).get("used")
    ratio = (total_budget or {}).get("used_ratio")
    status = (total_budget or {}).get("status") or "normal"
    if isinstance(amount, (int, float)) and isinstance(used, (int, float)):
        remaining = float(amount) - float(used)
        remaining_text = format_yuan(abs(remaining))
        remaining_text = f"-{remaining_text}" if remaining < 0 else remaining_text
        remaining_label = "预算超出" if remaining < 0 else "预算剩余"
    else:
        remaining_text = "--"
        remaining_label = "预算剩余"
        amount = None
    pct = min(round(float(ratio) * 100), 100) if isinstance(ratio, (int, float)) else 0

    status_text = {"normal": "状态正常", "warning": "接近预算上限", "over": "已超支"}.get(status, "状态正常")
    notice_html = f'<div class="fa-dash-notice">{escape(str(notice))}</div>' if notice else ""
    return f"""
    <div class="fa-dash">
      <div class="fa-dash-label">本月支出</div>
      <div class="fa-dash-main">
        <div class="fa-dash-figure">
          <div class="fa-dash-big">{spent}</div>
          <div class="fa-dash-sub">{sub}</div>
        </div>
        <div class="fa-dash-ring-wrap">
          <div class="fa-ring is-{status}" style="--pct:{pct}"><div class="fa-ring-pct">{pct}%</div></div>
        </div>
      </div>
      <div class="fa-dash-row">
        <span>{remaining_label}</span>
        <b>{remaining_text}</b>
      </div>
      <div class="fa-dash-row is-muted">
        <span>总预算</span><b>{format_yuan(amount)}</b>
      </div>
      <div class="fa-dash-status">已用 {pct}% · {status_text}</div>
      {notice_html}
    </div>
    """


# ------------------------------------------------------------------ 消费差异分析


def _signed_yuan(value) -> str:
    """只做符号与格式化，不做任何金额计算。"""
    if not isinstance(value, (int, float)):
        return "--"
    sign = "+" if value > 0 else ("-" if value < 0 else "")
    return f"{sign}{format_yuan(abs(value))}"


def _tone(value) -> str:
    if isinstance(value, (int, float)):
        return "is-pos" if value > 0 else ("is-neg" if value < 0 else "is-flat")
    return "is-flat"


def analysis_card(analysis: dict) -> str:
    """双期对比卡：两个区间、差额、次数 / 单价贡献、商户差额。

    所有数字直接取自后端 analysis 响应；正负贡献都展示，负向抵消不隐藏。
    """
    if not analysis:
        return empty_state("还没有分析结果", "问一句「这个月餐饮为什么比上个月花得多」即可生成。")

    current = analysis.get("current") or {}
    baseline = analysis.get("baseline") or {}
    mode_label = "整月对比" if analysis.get("mode") == "full_month" else "同期对比"
    category = analysis.get("category") or "全部"

    def period_html(title: str, data: dict, tone: str) -> str:
        count = data.get("count")
        count_text = f"{int(count)} 笔" if isinstance(count, (int, float)) else "-- 笔"
        avg = data.get("avg")
        avg_text = f"均价 {format_yuan(avg)}" if avg is not None else ""
        return (
            f'<div class="fa-analysis-period {tone}">'
            f'<span class="fa-analysis-period-label">{title}</span>'
            f'<b>{format_yuan(data.get("total"))}</b>'
            f'<span>{data.get("start") or "--"} ~ {data.get("end") or "--"}</span>'
            f'<span>{count_text}{" · " + avg_text if avg_text else ""}</span>'
            "</div>"
        )

    merchants = analysis.get("merchants") or []
    merchant_rows = []
    for row in merchants:
        diff = row.get("difference")
        name = escape(str(row.get("merchant") or "未知商户"))
        merchant_rows.append(
            '<button type="button" class="fa-analysis-merchant" '
            f'data-merchant="{name}" '
            "onclick=\"var i=document.getElementById('analysis-merchant-id');"
            "var t=document.getElementById('analysis-merchant-trigger');"
            "if(i){var f=i.querySelector('textarea,input')||i;f.value=this.dataset.merchant;"
            "f.dispatchEvent(new Event('input',{bubbles:true}));}"
            "if(t){(t.querySelector('button')||t).click();}\">"
            f'<span>{name}</span>'
            f'<span class="fa-analysis-mini">{format_yuan(row.get("baseline"))} → {format_yuan(row.get("current"))}</span>'
            f'<b class="{_tone(diff)}">{_signed_yuan(diff)}</b>'
            "</button>"
        )
    merchant_body = "".join(merchant_rows) or '<div class="fa-analysis-empty">暂无商户差额</div>'

    note = analysis.get("note") or ""
    note_html = f'<div class="fa-tip" style="margin-top:8px">{escape(note)}</div>' if note else ""
    return (
        '<div class="fa-analysis-card">'
        '<div class="fa-analysis-head">'
        '<span class="fa-section-title">消费差异分析</span>'
        f'<span class="fa-badge">{category_label(str(category))} · {mode_label}</span></div>'
        '<div class="fa-analysis-periods">'
        f'{period_html("本期", current, "is-current")}'
        f'{period_html("基期", baseline, "is-baseline")}'
        "</div>"
        '<div class="fa-analysis-metrics">'
        f'<div class="fa-analysis-metric"><span>支出差额</span><b class="{_tone(analysis.get("difference"))}">{_signed_yuan(analysis.get("difference"))}</b></div>'
        f'<div class="fa-analysis-metric"><span>次数贡献</span><b class="{_tone(analysis.get("count_contribution"))}">{_signed_yuan(analysis.get("count_contribution"))}</b></div>'
        f'<div class="fa-analysis-metric"><span>单价贡献</span><b class="{_tone(analysis.get("price_contribution"))}">{_signed_yuan(analysis.get("price_contribution"))}</b></div>'
        "</div>"
        '<div class="fa-analysis-subhead">商户差额（正负都显示）</div>'
        f'<div class="fa-analysis-merchants">{merchant_body}</div>'
        f"{note_html}</div>"
    )


def analysis_evidence_card(analysis: dict, merchant: str = "全部") -> str:
    """展开某一商户的流水：只筛选后端给出的 evidence，不自行计算。"""
    if not analysis:
        return empty_state("暂无对应流水", "先生成一次消费差异分析。")
    rows = analysis.get("evidence") or []
    if merchant and merchant != "全部":
        rows = [row for row in rows if (row.get("merchant") or "") == merchant]
    if not rows:
        return empty_state("没有可核对的流水", "换个商户或重新分析一次。")

    body = []
    for row in rows:
        record_id = escape(str(row.get("id") or ""))
        payload = escape(
            json.dumps(
                {
                    "id": row.get("id"),
                    "start": (analysis.get("current") or {}).get("start") if row.get("period") != "基期" else (analysis.get("baseline") or {}).get("start"),
                    "end": (analysis.get("current") or {}).get("end") if row.get("period") != "基期" else (analysis.get("baseline") or {}).get("end"),
                    "category": analysis.get("category") or "全部",
                },
                ensure_ascii=False,
            ),
            quote=True,
        )
        # 跳转完全在浏览器内完成，不依赖 visible=False 隐藏组件
        # （Gradio 6 不把这类组件渲染进 DOM），且需先切到明细页等懒加载控件出现后再设值。
        body.append(
            '<tr class="fa-analysis-record" '
            f'data-payload="{payload}" '
            "onclick=\"var p={};try{p=JSON.parse(this.dataset.payload||'{}')}catch(e){};"
            "var nav=document.getElementById('sidebar-records');"
            "if(nav)(nav.querySelector('button')||nav).click();"
            "var n=0,t=setInterval(function(){"
            "var s=document.getElementById('records-start-input'),"
            "e=document.getElementById('records-end-input'),"
            "q=document.getElementById('records-search-btn');"
            "if(!s||!e||!q){if(++n>60)clearInterval(t);return;}clearInterval(t);"
            "var set=function(h,v){var el=h&&(h.querySelector('textarea,input,select')||h);"
            "if(!el||!v)return;el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));"
            "el.dispatchEvent(new Event('change',{bubbles:true}));};"
            "set(s,p.start);set(e,p.end);"
            "var c=document.querySelector('#records-category-input select');"
            "if(c&&p.category&&p.category!=='全部'){c.value=p.category;"
            "c.dispatchEvent(new Event('change',{bubbles:true}));}"
            "setTimeout(function(){(q.querySelector('button')||q).click();},220);"
            "},100);\">"
            f'<td>{record_id}</td>'
            f'<td>{escape(str(row.get("period") or "—"))}</td>'
            f'<td>{escape(str(row.get("occurred_at") or "—"))}</td>'
            f'<td>{escape(str(row.get("merchant") or "—"))}</td>'
            f'<td style="text-align:right">{format_yuan(row.get("amount"))}</td>'
            "</tr>"
        )
    return (
        '<div class="fa-analysis-evidence">'
        '<div class="fa-analysis-subhead">'
        f'对应流水 · {escape(str(merchant or "全部"))}（点击行可跳到明细核对）</div>'
        '<table class="fa-table" style="width:100%;border-collapse:collapse">'
        '<thead><tr><th>ID</th><th>期间</th><th>日期</th><th>商户</th>'
        '<th style="text-align:right">金额</th></tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


# ------------------------------------------------------------------ 演示入口


def demo_card() -> str:
    return """
    <div class="fa-demo-card">
      <div class="fa-demo-title">演示数据一键灌入</div>
      <div class="fa-demo-desc">
        加载预置账单后，可在这里查看演示明细、分月统计和预算提醒。
        演示账本与个人账本独立存放。
      </div>
    </div>
    """
