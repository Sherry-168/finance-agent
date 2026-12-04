"""提醒横幅渲染（对应 GET /alerts 的落库提醒）。

规则：
- 数据源是 /alerts 返回的未读提醒，每条含 id / title / message / level；
- 只渲染后端原文，不自行改写 title / message；
- level=danger 用红色、warning 用琥珀色，anomaly 按其 level 取色并带文字标签；
- 每条横幅独立关闭（POST /alerts/{id}/read），已读状态以后端为准；
- 无未读提醒时返回空串，不占位。
"""

import html
from calendar import monthrange
from datetime import date

_TOTAL_LABEL = "总预算"
_LEVEL_TEXT = {"danger": "超支提醒", "warning": "预算预警", "anomaly": "异常提醒"}


def alert_key(item: dict) -> str:
    """去重指纹：优先用后端 id，缺失时退回 category + level。"""
    if item.get("id") is not None:
        return f"id:{item['id']}"
    return f"{item.get('category') or _TOTAL_LABEL}:{item.get('level') or item.get('status')}"


def active_alerts(items: list, dismissed=None) -> list[dict]:
    """过滤出需要展示的提醒（未读且未被本地乐观隐藏）。"""
    dismissed = set(dismissed or ())
    active = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if item.get("is_read"):
            continue
        if alert_key(item) in dismissed:
            continue
        active.append(item)
    return active


def unread_count(items: list, dismissed=None) -> int:
    """未读条数：服务端 unread_count 与本地列表取较大值，避免乐观隐藏后徽标提前消失。"""
    return len(active_alerts(items, dismissed))


def budget_records_filter(item: dict) -> tuple[str, str, str] | None:
    """Return the inclusive date range and category for a budget notification."""
    if item.get("type") not in ("budget_warning", "budget_over"):
        return None
    data = item.get("data") or {}
    try:
        start = date.fromisoformat(f"{data.get('month')}-01")
    except ValueError:
        return None
    category = item.get("category") or data.get("category") or "全部"
    end = start.replace(day=monthrange(start.year, start.month)[1])
    return start.isoformat(), end.isoformat(), category


def banner_html(items: list, dismissed=None, notice: str = "") -> str:
    """渲染对话页内联提醒横幅；无未读时返回空串。

    每条横幅带 data-alert-id，供单条关闭事件读取；title / message 全部转义后原样展示。
    """
    active = active_alerts(items, dismissed)
    if not active:
        return ""

    parts = []
    for item in active:
        level = str(item.get("level") or "warning").lower()
        if level not in ("danger", "warning", "anomaly"):
            level = "warning"
        title = html.escape(str(item.get("title") or _LEVEL_TEXT[level]))
        message = html.escape(str(item.get("message") or ""))
        label = html.escape(_LEVEL_TEXT[level])
        alert_id = item.get("id")
        data_id = f' data-alert-id="{html.escape(str(alert_id))}"' if alert_id is not None else ""
        icon = (
            '<svg class="fa-banner-ico" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2" aria-hidden="true">'
            '<path d="M12 3L2 21h20L12 3z"/><path d="M12 9v5M12 17h.01"/></svg>'
            if level == "danger"
            else '<svg class="fa-banner-ico" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2" aria-hidden="true">'
            '<circle cx="12" cy="12" r="9"/><path d="M12 7v5M12 16h.01"/></svg>'
        )
        notice_text = (
            f'<span class="fa-banner-notice-text">{html.escape(notice)}</span>' if notice else ""
        )
        details = (
            '<button class="fa-mini-btn fa-banner-details" type="button">查看明细</button>'
            if data_id and budget_records_filter(item) else ""
        )
        actions = (
            f'<div class="fa-banner-actions">{notice_text}{details}'
            '<button class="fa-mini-btn fa-banner-budget" type="button" data-goto="tab-budget">查看预算</button>'
            '<button class="fa-icon-btn fa-banner-close" type="button" aria-label="关闭提醒横幅">×</button>'
            "</div>"
        )
        parts.append(
            f'<div class="fa-banner is-{level}" role="alert"{data_id}>'
            f"{icon}"
            f'<div class="fa-banner-body"><div class="fa-banner-title">{title}'
            f'<span class="fa-banner-level"> · {label}</span></div>'
            f'<div class="fa-banner-msg">{message}</div></div>'
            f"{actions}</div>"
        )

    notice_html = (
        f'<div class="fa-banner-notice" role="status">{html.escape(notice)}</div>' if notice else ""
    )
    return f'<div class="fa-banner-list">{notice_html}{"".join(parts)}</div>'
