"""Tab2 明细管理：筛选 + 分页表格 + 点行载入编辑 + 二次确认删除。

Day 4 契约（docs/api.md §2.4）：
- GET /records?start=&end=&category=&page=&size=
- PUT /records/{id}（amount/category/merchant/occurred_at/note）
- DELETE /records/{id}，不可逆，必须勾选确认框
前端只渲染后端分页结果，金额展示统一 format_yuan（分→元转换在后端完成）。
"""

import re
import math
from datetime import date, timedelta
import calendar
import uuid

import gradio as gr

import api
import mock
from config import (
    CATEGORIES,
    DEFAULT_PAGE,
    DEFAULT_PAGE_SIZE,
    PAGE_SIZE_CHOICES,
)
from ui import cards as c
from ui.reporting import export_xlsx
from ui.category_editor import build_category_editor

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SOURCE_LABELS = {"text": "对话", "ocr": "小票", "manual": "手动"}
_ALL = "全部"


def period_dates(period, anchor):
    """Calculate inclusive calendar bounds; custom dates stay untouched."""
    if period == "自定义":
        return gr.update(), gr.update()
    try:
        day = date.fromisoformat((anchor or "").strip())
    except ValueError:
        raise gr.Error("基准日期请输入有效的 YYYY-MM-DD 日期")
    if period == "按年":
        start, end = date(day.year, 1, 1), date(day.year, 12, 31)
    elif period == "按月":
        start, end = day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])
    elif period == "近七天":
        start, end = day - timedelta(days=6), day
    else:
        start = end = day
    return start.isoformat(), end.isoformat()


def add_manual_entry(kind, amount, occurred, category, merchant, note, confirm, draft_id):
    if not confirm:
        return "请核对金额、日期和类型，再勾选确认。", draft_id
    mapping = {"支出": ("expense", category), "收入": ("income", "收入"),
               "工资": ("income", "工资"), "还款": ("transfer", "还款"), "转账": ("transfer", "转账")}
    direction, resolved = mapping[kind]
    try:
        result = api.create_record(dict(amount=amount, occurred_at=occurred, category=resolved,
            direction=direction, merchant=merchant or None, note=note or None,
            raw_text=f"手动录入：{kind}", source="manual", draft_id=draft_id))
    except api.ApiError as exc:
        return f"保存失败：{exc.message}", draft_id
    return f"已保存{kind}，记录 ID {result['id']}。请按对应日期查询查看。", draft_id


def add_refund_entry(record_id, amount, confirm):
    if not confirm:
        return "请核对原消费记录 ID 和退款金额，再勾选确认。", False
    if not _as_int(record_id):
        return "请输入原消费记录 ID。", False
    try:
        result = api.request("POST", f"/records/{int(record_id)}/refund", json_body={"amount": amount})
    except api.ApiError as exc:
        return f"退款登记失败：{exc.message}", False
    return f"退款已登记，记录 ID {result['id']}，已关联原消费。", False


def _fmt_amount(value) -> str:
    if isinstance(value, (int, float)):
        return f"{value:,.2f}"
    return "--"


def _rows(items: list) -> list:
    rows = []
    for item in items:
        source = item.get("source")
        rows.append(
            [
                str(item.get("id") or "--"),
                item.get("occurred_at") or "--",
                _fmt_amount(item.get("amount")),
                c.category_chip(str(item.get("category") or "--")),
                c.direction_badge(item.get("direction")),
                item.get("merchant") or "—",
                item.get("note") or "—",
                _SOURCE_LABELS.get(source, source or "—"),
                "已确认" if item.get("confirmed") in (1, True, "1") else "草稿",
            ]
        )
    return rows


def _fetch(start, end, category, page: int, size: int, show_deleted: bool = False):
    """请求明细分页；网络失败且 MOCK_FALLBACK 开启时降级本地数据。"""
    category_arg = None if category in (None, "", _ALL) else category
    kwargs = dict(
        start=start or None, end=end or None, category=category_arg,
        page=page, size=size, deleted=bool(show_deleted),
    )
    try:
        return api.list_records(**kwargs), ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return mock.list_records(**kwargs), mock.NOTICE
        return None, exc.message


def _page_info_html(result: dict | None, notice: str) -> str:
    if result is None:
        return '<div class="fa-section-desc">第 - 页 · 共 - 条</div>'
    text = f"第 {result.get('page')} / {result.get('pages')} 页 · 共 {result.get('total')} 条"
    if notice:
        text += f"　<i style='opacity:0.75'>({notice})</i>"
    return f'<div class="fa-section-desc">{text}</div>'


def _query(start, end, category, size: int, page: int, show_deleted: bool = False):
    """统一查询入口：返回 (rows, page_info, status, page, items)。"""
    start = (start or "").strip()
    end = (end or "").strip()
    if start and not _DATE_RE.match(start) or end and not _DATE_RE.match(end):
        return [], _page_info_html(None, ""), c.tip("日期格式应为 YYYY-MM-DD，例如 2026-11-01。", kind="error"), page, []

    try:
        start_date = date.fromisoformat(start) if start else None
        end_date = date.fromisoformat(end) if end else None
    except ValueError:
        return [], _page_info_html(None, ""), c.tip("请输入有效的日期。", kind="error"), page, []
    if start_date and end_date and start_date > end_date:
        return [], _page_info_html(None, ""), c.tip("开始日期不能晚于结束日期。", kind="error"), page, []

    result, notice = _fetch(start, end, category, page, size, show_deleted)
    if result is None:
        return [], _page_info_html(None, ""), c.tip(f"查询失败：{notice}", kind="error"), page, []

    items = result.get("items") or []
    rows = _rows(items)
    status = c.tip(f"已加载 {len(items)} / {result.get('total')} 条明细。", kind="ok") if notice else c.empty_state(
        "本页已加载",
        "点击表格任意一行可载入下方编辑区进行修正或删除。",
    ) if items else c.empty_state(
        "暂无数据", "换个筛选条件，或先在「记账对话」里记几笔。",
        action=("去记一笔", "sidebar-chat"),
    )
    return rows, _page_info_html(result, notice), status, int(result.get("page") or page), items


def search_records(start, end, category, size: int, _page: int, show_deleted: bool = False):
    """查询按钮：回到第 1 页。"""
    return _query(start, end, category, int(size), DEFAULT_PAGE, show_deleted)


def prev_page(start, end, category, size: int, page: int, show_deleted: bool = False):
    return _query(start, end, category, int(size), max(DEFAULT_PAGE, int(page or 1) - 1), show_deleted)


def next_page(start, end, category, size: int, page: int, show_deleted: bool = False):
    # 越界页码由后端/ Mock 自动夹取合法页，无需前端判断
    return _query(start, end, category, int(size), int(page or 1) + 1, show_deleted)


def reset_filters():
    """重置筛选并重新加载。"""
    return (*_query("", "", _ALL, DEFAULT_PAGE_SIZE, DEFAULT_PAGE, False), "", "", _ALL, DEFAULT_PAGE_SIZE, False)


def load_row(evt: gr.SelectData, items: list):
    """点击表格行 → 载入编辑区（等价于「修改」入口）。已撤销行显示「恢复」、隐藏「删除」。"""
    index = evt.index
    row = index[0] if isinstance(index, (list, tuple)) else index
    if not isinstance(row, int) or not (0 <= row < len(items)):
        return gr.update(), gr.update(), gr.update(), gr.update(), gr.update(), gr.update(), c.tip("请先查询出明细后，再点击行载入。"), gr.update(), gr.update()
    item = items[row]
    is_deleted = bool(item.get("deleted"))
    tip = c.tip(f"已载入记录 id {item.get('id')}。" + ("该记录已撤销，可点击「恢复记录」找回。" if is_deleted else "可修改后保存，或勾选确认后删除。"))
    return (
        item.get("id"),
        item.get("amount"),
        item.get("category"),
        item.get("merchant") or "",
        item.get("occurred_at") or "",
        item.get("note") or "",
        tip,
        gr.update(visible=is_deleted),
        gr.update(visible=not is_deleted),
    )


def _refresh_same_page(start, end, category, size: int, page: int, show_deleted: bool = False):
    """增删改成功后刷新当前页。"""
    return _query(start, end, category, int(size), int(page or 1), show_deleted)


def _as_int(value) -> int | None:
    """record_id 兜底转换：组件可能传来 dict（gr.update）/ 空串等非法值。"""
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def save_record(record_id, amount, category, merchant, occurred_at, note, start, end, category_filter, size, page, show_deleted: bool = False):
    """PUT /records/{id}：前端只做格式校验，金额口径以后端为准。"""
    current = _refresh_same_page(start, end, category_filter, size, page, show_deleted)
    record_id = _as_int(record_id)
    if record_id is None:
        return (c.tip("请先点击表格某一行载入要修改的记录。", kind="warn"), *current)
    try:
        amount = float(amount) if not isinstance(amount, bool) else float("nan")
    except (TypeError, ValueError, OverflowError):
        amount = float("nan")
    if not math.isfinite(amount) or amount <= 0:
        return (c.tip("金额必须大于 0。", kind="error"), *current)
    occurred_at = (occurred_at or "").strip()
    if occurred_at and not _DATE_RE.match(occurred_at):
        return (c.tip("消费时间格式应为 YYYY-MM-DD，留空表示不修改。", kind="error"), *current)

    payload = {
        "amount": float(amount),
        "category": category,
        "merchant": (merchant or "").strip() or None,
        "occurred_at": occurred_at or None,
        "note": (note or "").strip() or None,
    }
    notice = ""
    try:
        api.update_record(int(record_id), payload)
    except api.ApiError as exc:
        if api.should_fallback(exc):
            mock.update_record(int(record_id), payload)
            notice = mock.NOTICE
        else:
            return (c.tip(f"修改失败：{exc.message}", kind="error"), *current)

    return (
        c.tip(f"记录 id {int(record_id)} 已保存修改。{f' {notice}' if notice else ''}", kind="ok"),
        *_refresh_same_page(start, end, category_filter, size, page, show_deleted),
    )


def remove_record(record_id, confirm_delete, start, end, category_filter, size, page, show_deleted: bool = False):
    """DELETE /records/{id}：必须勾选确认框（注意事项：不可逆）。"""
    current = _refresh_same_page(start, end, category_filter, size, page, show_deleted)
    record_id = _as_int(record_id)
    if record_id is None:
        return (c.tip("请先点击表格某一行载入要删除的记录。", kind="warn"), False, *current)
    if not confirm_delete:
        return (c.tip("删除不可恢复：请先勾选「我确认删除该记录」。", kind="warn"), False, *current)

    notice = ""
    try:
        api.delete_record(int(record_id))
    except api.ApiError as exc:
        if api.should_fallback(exc):
            mock.delete_record(int(record_id))
            notice = mock.NOTICE
        else:
            return (c.tip(f"删除失败：{exc.message}", kind="error"), False, *current)

    return (
        c.tip(f"记录 id {int(record_id)} 已删除。{f' {notice}' if notice else ''}", kind="ok"),
        False,
        *_refresh_same_page(start, end, category_filter, size, page, show_deleted),
    )


def restore_record_action(record_id, start, end, category_filter, size, page, show_deleted: bool = False):
    """POST /records/{id}/restore：恢复已撤销记录，成功后刷新当前页。"""
    current = _refresh_same_page(start, end, category_filter, size, page, show_deleted)
    record_id = _as_int(record_id)
    if record_id is None:
        return (c.tip("请先点击已撤销的记录。", kind="warn"), *current)
    notice = ""
    try:
        api.restore_record(int(record_id))
    except api.ApiError as exc:
        if api.should_fallback(exc):
            try:
                mock.restore_record(int(record_id))
            except AttributeError:
                pass
            notice = mock.NOTICE
        else:
            return (c.tip(f"恢复失败：{exc.message}", kind="error"), *current)
    return (
        c.tip(f"记录 id {int(record_id)} 已恢复。{f' {notice}' if notice else ''}", kind="ok"),
        *_refresh_same_page(start, end, category_filter, size, page, show_deleted),
    )


def toggle_manage(managed):
    """管理模式开关：退出时清空选择。"""
    on = not bool(managed)
    return (
        on,
        gr.update(value="退出管理" if on else "管理"),
        gr.update(visible=on, value="点击任意行选中要处理的记录（可多选）"),
        gr.update(visible=False),
        gr.update(visible=False),
        [],
    )


def pick_rows(evt: gr.SelectData, items: list, managed: bool, picked: list):
    """管理模式多选：点行加入 / 移出选择，返回帮助文案与操作条。"""
    if not managed:
        return picked or [], gr.update(), gr.update(visible=False)
    index = evt.index
    row = index[0] if isinstance(index, (list, tuple)) else index
    if not isinstance(row, int) or not (0 <= row < len(items)):
        return picked or [], gr.update(), gr.update(visible=False)
    current = set(picked or ())
    if row in current:
        current.remove(row)
    else:
        current.add(row)
    ordered = sorted(current)
    ids = [str((items[i] or {}).get("id")) for i in ordered if i < len(items)]
    help_text = (
        f"已选 {len(ordered)} 条 · 选择更正或删除（id: {', '.join(ids)}）"
        if ordered else "点击任意行选中要处理的记录（可多选）"
    )
    return (
        ordered,
        gr.update(value=help_text),
        gr.update(visible=bool(ordered)),
    )


def batch_update(picked, items, amount, category, merchant, occurred_at, note, start, end, category_filter, size, page, show_deleted: bool = False):
    """批量更正：只把用户改动过的字段写入每条选中记录，逐条调用 PUT。"""
    current = _refresh_same_page(start, end, category_filter, size, page, show_deleted)
    selected = [items[i] for i in (picked or []) if isinstance(i, int) and 0 <= i < len(items or [])]
    if not selected:
        return (c.tip("请先在「管理」模式下选择记录。", kind="warn"), *current)
    occurred_at = (occurred_at or "").strip()
    if occurred_at and not _DATE_RE.match(occurred_at):
        return (c.tip("消费时间格式应为 YYYY-MM-DD，留空表示不修改。", kind="error"), *current)
    if category == _ALL:
        category = None
    payload = {}
    if amount not in (None, ""):
        try:
            payload["amount"] = float(amount)
        except (TypeError, ValueError):
            return (c.tip("金额必须大于 0。", kind="error"), *current)
        if not math.isfinite(payload["amount"]) or payload["amount"] <= 0:
            return (c.tip("金额必须大于 0。", kind="error"), *current)
    if category:
        payload["category"] = category
    if (merchant or "").strip():
        payload["merchant"] = merchant.strip()
    if occurred_at:
        payload["occurred_at"] = occurred_at
    if (note or "").strip():
        payload["note"] = note.strip()
    if not payload:
        return (c.tip("不修改请留空；至少填写一个要修改的字段。", kind="warn"), *current)
    notice, failed = "", []
    for item in selected:
        try:
            api.update_record(int(item.get("id")), dict(payload))
        except api.ApiError as exc:
            if api.should_fallback(exc):
                mock.update_record(int(item.get("id")), dict(payload))
                notice = mock.NOTICE
            else:
                failed.append(str(item.get("id")))
    tip = (
        c.tip(f"已批量更正 {len(selected) - len(failed)} 条记录。{f' {notice}' if notice else ''}", kind="ok")
        if not failed else c.tip(f"以下记录修改失败：{', '.join(failed)}", kind="error")
    )
    return (tip, *_refresh_same_page(start, end, category_filter, size, page, show_deleted))


def batch_delete(picked, items, confirm, start, end, category_filter, size, page, show_deleted: bool = False):
    """批量删除：逐条二次确认后按顺序 DELETE，文案按选中条数切换。"""
    current = _refresh_same_page(start, end, category_filter, size, page, show_deleted)
    selected = [items[i] for i in (picked or []) if isinstance(i, int) and 0 <= i < len(items or [])]
    if not selected:
        return (c.tip("请先在「管理」模式下选择记录。", kind="warn"), False, *current)
    if not confirm:
        label = "我确认删除选中的 %d 条记录（不可恢复）" % len(selected) if len(selected) > 1 else "我确认删除该记录（不可恢复）"
        return (c.tip(f"删除不可恢复：请先勾选「{label}」。", kind="warn"), False, *current)
    notice, failed = "", []
    for item in selected:
        try:
            api.delete_record(int(item.get("id")))
        except api.ApiError as exc:
            if api.should_fallback(exc):
                mock.delete_record(int(item.get("id")))
                notice = mock.NOTICE
            else:
                failed.append(str(item.get("id")))
    tip = (
        c.tip(f"已删除 {len(selected) - len(failed)} 条记录。{f' {notice}' if notice else ''}", kind="ok")
        if not failed else c.tip(f"以下记录删除失败：{', '.join(failed)}", kind="error")
    )
    return (tip, False, *_refresh_same_page(start, end, category_filter, size, page, show_deleted))


def batch_confirm_text(picked):
    """删除确认文案：单条用原文，多条用新增文案。"""
    n = len(picked or [])
    return gr.update(
        label="我确认删除选中的 %d 条记录（不可恢复）" % n if n > 1 else "我确认删除该记录（不可恢复）",
        value=False,
    )


def build_records_tab() -> dict:
    gr.HTML(c.section_head("消费明细", "按时间与类别筛选，支持修正与删除"))

    with gr.Row(elem_classes=["fa-records-period"]):
        period_input = gr.Dropdown(label="时间范围", choices=["按年", "按月", "按日", "近七天", "自定义"], value="自定义", filterable=False, min_width=140)
        anchor_input = gr.Textbox(label="基准日期（选择要查询的年、月或日）", value=date.today().isoformat(), min_width=200, elem_classes=["fa-date-input"])
    with gr.Row(elem_classes=["fa-toolbar", "fa-records-filter"]):
        start_input = gr.Textbox(label="开始日期", placeholder="2026-11-01", scale=2, elem_classes=["fa-date-input"], elem_id="records-start-input")
        end_input = gr.Textbox(label="结束日期", placeholder="2026-11-30", scale=2, elem_classes=["fa-date-input"], elem_id="records-end-input")
        category_input = gr.Dropdown(
            label="类别", choices=[_ALL, *CATEGORIES], value=_ALL, scale=2,
            filterable=False, interactive=True, elem_id="records-category-input",
        )
        page_size_input = gr.Dropdown(
            label="每页", choices=PAGE_SIZE_CHOICES, value=DEFAULT_PAGE_SIZE, scale=1,
            elem_id="records-page-size-input",
        )
        search_btn = gr.Button("查询", variant="primary", scale=1, elem_id="records-search-btn")
    with gr.Row(elem_classes=["fa-records-actions"]):
        reset_btn = gr.Button("重置", variant="secondary", scale=0, min_width=0)
        manage_btn = gr.Button("管理", variant="secondary", scale=0, min_width=0, elem_classes=["fa-manage-btn"])
        show_deleted_chk = gr.Checkbox(
            label="仅看已撤销", value=False, scale=0, min_width=0,
            container=False, elem_classes=["fa-voided-filter"],
        )

        custom_category_btn = gr.Button("＋ 自定义类别", variant="secondary", scale=0, min_width=0)
    bind_category_editor = build_category_editor(custom_category_btn)
    gr.on(triggers=[period_input.change, anchor_input.change], fn=period_dates,
          inputs=[period_input, anchor_input], outputs=[start_input, end_input])

    with gr.Accordion("新增收支 / 工资 / 还款", open=False):
        gr.Markdown("工资计入收入；还款按资金转出记录，不重复计入消费预算。利息或手续费请另记为支出。")
        manual_key = gr.State(lambda: "manual_" + uuid.uuid4().hex)
        with gr.Row():
            manual_kind = gr.Dropdown(label="记账类型", choices=["支出", "收入", "工资", "还款", "转账"], value="支出", min_width=140)
            manual_amount = gr.Number(label="金额（元）", minimum=0.01, precision=2, min_width=140)
            manual_date = gr.Textbox(label="日期 YYYY-MM-DD", value=date.today().isoformat(), min_width=140)
        with gr.Row():
            manual_category = gr.Dropdown(label="支出类别", choices=CATEGORIES, value=CATEGORIES[0], min_width=140)
            manual_merchant = gr.Textbox(label="商户 / 收付款方", min_width=140)
            manual_note = gr.Textbox(label="备注", min_width=140)
        manual_confirm = gr.Checkbox(label="已核对，确认入账", value=False)
        manual_save = gr.Button("保存这笔账", variant="primary")
        manual_status = gr.Textbox(label="保存结果", interactive=False)
        manual_fields = [manual_kind, manual_amount, manual_date, manual_category, manual_merchant, manual_note]
        gr.on(triggers=[field.input for field in manual_fields],
              fn=lambda: ("manual_" + uuid.uuid4().hex, False), outputs=[manual_key, manual_confirm])
        manual_save.click(add_manual_entry, inputs=[*manual_fields, manual_confirm, manual_key], outputs=[manual_status, manual_key])
    with gr.Accordion("登记关联退款", open=False):
        gr.Markdown("在下方明细中找到原消费 ID，再登记退款。当前支持当月原消费的全部或部分退款，累计退款不能超过原金额。")
        with gr.Row():
            refund_id = gr.Number(label="原消费记录 ID", precision=0, minimum=1)
            refund_amount = gr.Number(label="退款金额（元）", precision=2, minimum=0.01)
        refund_confirm = gr.Checkbox(label="已核对原消费与退款金额", value=False)
        refund_btn = gr.Button("确认登记退款")
        refund_status = gr.Textbox(label="退款结果", interactive=False)
        refund_btn.click(add_refund_entry, inputs=[refund_id, refund_amount, refund_confirm], outputs=[refund_status, refund_confirm])

    with gr.Accordion('账单导出', open=False):
        export_btn = gr.Button('按当前筛选导出 Excel')
        export_file = gr.File(label='下载账单', interactive=False)
        export_status = gr.Textbox(label='导出状态', interactive=False)
        export_btn.click(export_xlsx, inputs=[start_input, end_input, category_input],
                         outputs=[export_file, export_status])

    table = gr.Dataframe(
        headers=["ID", "发生时间", "金额 (¥)", "类别", "方向", "商户", "备注", "来源", "状态"],
        datatype=["str", "str", "str", "html", "html", "str", "str", "str", "str"],
        value=[],
        interactive=False,
        wrap=True,
        row_count=0,
        elem_classes=["fa-table"],
    )

    manage_state = gr.State(False)
    picked_state = gr.State([])
    manage_bar = gr.HTML("", elem_classes=["fa-manage-bar"], visible=False)

    page_state = gr.State(DEFAULT_PAGE)
    last_items = gr.State([])

    with gr.Row(elem_classes=["fa-toolbar", "fa-page-nav"]):
        prev_btn = gr.Button("上一页", variant="secondary", scale=1)
        page_info = gr.HTML(_page_info_html(None, ""))
        next_btn = gr.Button("下一页", variant="secondary", scale=1)

    status_area = gr.HTML(
        c.empty_state("暂无数据", "点击「查询」加载明细；后端未启动时展示本地演示数据。")
    )

    action_status = gr.HTML("", elem_id="records-action-status")

    # P0-4 空态跳转：gr.HTML 内按钮无法绑事件，用真实 Button + js 直点页签
    jump_chat_btn = gr.Button(
        "去对话页记一笔",
        variant="secondary",
        size="sm",
        elem_classes=["fa-jump-btn"],
    )
    jump_chat_btn.click(
        fn=None,
        inputs=None,
        outputs=None,
        js=(
            "() => {"
            "  const nav = document.getElementById('sidebar-chat');"
            "  if (nav) { nav.click(); return; }"
            "  const btn = [...document.querySelectorAll('button')]"
            "    .find(b => b.textContent.includes('对话记账'));"
            "  if (btn) btn.click();"
            "}"
        ),
    )

    with gr.Accordion("修改 / 删除记录（点击表格行自动载入）", open=False, elem_classes=["fa-legacy-edit"]):
        gr.HTML(
            c.tip(
                "金额统一记正数支出，展示为 ¥；草稿（confirmed=0）与已确认记录在「状态」列区分。"
                "删除为不可逆操作，必须先勾选确认框。"
            )
        )
        with gr.Row(elem_classes=["fa-toolbar"]):
            record_id_input = gr.Number(label="记录 ID", precision=0, scale=1, minimum=1, interactive=False)
            amount_input = gr.Number(label="金额 (¥)", precision=2, minimum=0, scale=2)
            category_edit = gr.Dropdown(label="类别", choices=CATEGORIES, scale=2)
            occurred_edit = gr.Textbox(label="消费时间（YYYY-MM-DD）", placeholder="2026-11-16", scale=2, elem_classes=["fa-date-input"], elem_id="records-occurred-input")
        with gr.Row(elem_classes=["fa-toolbar"]):
            merchant_input = gr.Textbox(label="商户", scale=2)
            note_input = gr.Textbox(label="备注", scale=3)
        with gr.Row(elem_classes=["fa-toolbar"]):
            update_btn = gr.Button("保存修改", variant="primary", scale=1)
            confirm_delete = gr.Checkbox(label="我确认删除该记录（不可恢复）", value=False, scale=2)
            delete_btn = gr.Button("删除记录", variant="stop", scale=1)
            restore_btn = gr.Button("恢复记录", variant="primary", scale=1, visible=False)

    # 管理模式批量面板：选中记录后直接给出可编辑字段，不再先点「更正」再点「保存修改」。
    with gr.Group(visible=False, elem_classes=["fa-flow-panel"]) as batch_panel:
        gr.HTML('<div class="fa-flow-hint">批量更正 · 不修改请留空（只写入填写过的字段）</div>')
        with gr.Row(elem_classes=["fa-toolbar", "fa-batch-form"]):
            batch_amount = gr.Number(value=None, label="金额 (¥)", precision=2, minimum=0, scale=1)
            batch_category = gr.Dropdown(label="类别", choices=[_ALL] + CATEGORIES, value=_ALL, scale=1)
            batch_occurred = gr.Textbox(
                label="消费时间（YYYY-MM-DD）", placeholder="留空表示不修改",
                scale=1, elem_classes=["fa-date-input"], elem_id="batch-occurred-input",
            )
        with gr.Row(elem_classes=["fa-toolbar", "fa-batch-form"]):
            batch_merchant = gr.Textbox(label="商户", placeholder="留空表示不修改", scale=1)
            batch_note = gr.Textbox(label="备注", placeholder="留空表示不修改", scale=1)
        with gr.Row(elem_classes=["fa-toolbar", "fa-batch-actions"]):
            batch_save_btn = gr.Button("保存更正", variant="primary", scale=1)
            batch_delete_toggle = gr.Button("删除选中", variant="secondary", scale=1)
            batch_cancel_btn = gr.Button("取消", variant="secondary", scale=1)
        with gr.Group(visible=False) as batch_delete_area:
            batch_confirm = gr.Checkbox(label="我确认删除选中的记录（不可恢复）", value=False)
            batch_delete_btn = gr.Button("确认删除", variant="stop", interactive=False)

    # ---------------- 事件绑定 ----------------
    list_outputs = [table, page_info, status_area, page_state, last_items]
    list_inputs = [start_input, end_input, category_input, page_size_input, page_state, last_items]

    clear_pick_outputs = [
        picked_state, manage_bar, batch_panel, batch_delete_area,
        batch_amount, batch_category, batch_merchant, batch_occurred, batch_note,
        batch_confirm, batch_delete_btn,
    ]
    def clear_pick():
        return (
            [], gr.update(visible=False), gr.update(visible=False), gr.update(visible=False),
            None, _ALL, "", "", "", gr.update(value=False), gr.update(interactive=False),
        )
    search_btn.click(
        search_records,
        inputs=[start_input, end_input, category_input, page_size_input, page_state, show_deleted_chk],
        outputs=list_outputs,
    ).then(clear_pick, inputs=None, outputs=clear_pick_outputs)
    page_inputs = [start_input, end_input, category_input, page_size_input, page_state, show_deleted_chk]
    prev_btn.click(prev_page, inputs=page_inputs, outputs=list_outputs).then(
        clear_pick, inputs=None, outputs=clear_pick_outputs
    )
    next_btn.click(next_page, inputs=page_inputs, outputs=list_outputs).then(
        clear_pick, inputs=None, outputs=clear_pick_outputs
    )
    reset_btn.click(
        reset_filters,
        outputs=[*list_outputs, start_input, end_input, category_input, page_size_input, show_deleted_chk],
    ).then(clear_pick, inputs=None, outputs=clear_pick_outputs).then(
        lambda: "自定义", outputs=period_input
    )

    table.select(
        load_row,
        inputs=[last_items],
        outputs=[record_id_input, amount_input, category_edit, merchant_input, occurred_edit, note_input, status_area, restore_btn, delete_btn],
    )
    # 管理模式：点行切换多选状态；原 load_row 仍保留，供非管理模式与旧入口使用
    table.select(
        pick_rows,
        inputs=[last_items, manage_state, picked_state],
        outputs=[picked_state, manage_bar, batch_panel],
        show_progress="hidden",
    )
    manage_btn.click(
        toggle_manage,
        inputs=[manage_state],
        outputs=[manage_state, manage_btn, manage_bar, batch_panel, batch_delete_area, picked_state],
    )
    batch_delete_toggle.click(
        lambda: gr.update(visible=True),
        inputs=None, outputs=[batch_delete_area],
    )
    batch_cancel_btn.click(clear_pick, inputs=None, outputs=clear_pick_outputs)
    batch_save_btn.click(
        batch_update,
        inputs=[picked_state, last_items, batch_amount, batch_category, batch_merchant,
                batch_occurred, batch_note, *page_inputs],
        outputs=[action_status, *list_outputs],
    ).then(clear_pick, inputs=None, outputs=clear_pick_outputs)
    batch_confirm.change(
        lambda checked: gr.update(interactive=bool(checked)),
        inputs=[batch_confirm], outputs=[batch_delete_btn],
    )
    picked_state.change(
        batch_confirm_text, inputs=[picked_state], outputs=[batch_confirm]
    )
    batch_delete_btn.click(
        batch_delete,
        inputs=[picked_state, last_items, batch_confirm, *page_inputs],
        outputs=[action_status, batch_confirm, *list_outputs],
    ).then(clear_pick, inputs=None, outputs=clear_pick_outputs)

    update_btn.click(
        save_record,
        inputs=[record_id_input, amount_input, category_edit, merchant_input, occurred_edit, note_input, *page_inputs],
        outputs=[action_status, *list_outputs],
    )
    delete_btn.click(
        remove_record,
        inputs=[record_id_input, confirm_delete, *page_inputs],
        outputs=[action_status, confirm_delete, *list_outputs],
    )
    restore_btn.click(
        restore_record_action,
        inputs=[record_id_input, *page_inputs],
        outputs=[action_status, *list_outputs],
    )

    category_outputs = [category_input, category_edit, batch_category]

    def category_choices(custom):
        choices = [*CATEGORIES, *custom]
        return (
            gr.update(choices=[_ALL, *choices]),
            gr.update(choices=choices),
            gr.update(choices=[_ALL, *choices]),
        )

    def refresh_categories():
        try:
            return category_choices(api.list_custom_categories())
        except api.ApiError:
            return gr.update(), gr.update(), gr.update()

    bind_category_editor(lambda saved: category_choices(saved["items"]), category_outputs)

    filter_inputs = [start_input, end_input, category_input, page_size_input]

    def initial_load(start, end, category, size, show_deleted: bool = False):
        return _query(start, end, category, int(size), DEFAULT_PAGE, show_deleted)

    def open_filtered(start, end, category, size, show_deleted: bool = False):
        selected = category
        if category not in [_ALL, *CATEGORIES]:
            selected = {**refresh_categories()[0], "value": category}
        return start, end, selected, *initial_load(start, end, category, size, show_deleted), *clear_pick()

    return {
        "table": table,
        "page_info": page_info,
        "status_area": status_area,
        "page_state": page_state,
        "last_items": last_items,
        "start_input": start_input,
        "end_input": end_input,
        "category_input": category_input,
        "page_size_input": page_size_input,
        "manage_btn": manage_btn,
        "manage_state": manage_state,
        "picked_state": picked_state,
        "batch_panel": batch_panel,
        "initial_load": initial_load,
        "list_outputs": list_outputs,
        "filter_inputs": filter_inputs,
        "refresh_categories": refresh_categories,
        "category_outputs": category_outputs,
        "open_filtered": open_filtered,
        "open_filtered_outputs": [*filter_inputs[:3], *list_outputs, *clear_pick_outputs],
    }
