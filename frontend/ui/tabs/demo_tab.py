"""演示入口区：一键灌入 / 清空演示数据，附后端连通性自检。

Day 2：接 GET /health 验证前后端连通。
Day 6：接 POST /demo/load、POST /demo/reset（评审无 Key 环境的演示通道）。
"""

import time
from html import escape

import gradio as gr

import api
import mock
from config import API_BASE_URL, MOCK_FALLBACK
from ui import cards as c


def check_backend() -> str:
    """调用健康检查，成功/失败都以提示卡展示（不抛异常）。"""
    started = time.perf_counter()
    try:
        detail = api.health()
    except api.ApiError as exc:
        elapsed = (time.perf_counter() - started) * 1000
        hint = (
            "　提示：对话解析已启用本地 Mock 兜底，仍可体验界面；入库与统计需后端启动。"
            if MOCK_FALLBACK
            else ""
        )
        return c.tip(
            f"后端未连通：{exc.message} "
            f"请求地址：{API_BASE_URL}　耗时 {elapsed:.0f} ms。{hint}",
            kind="error",
        )

    elapsed = (time.perf_counter() - started) * 1000
    return c.tip(
        f"后端连通正常：{detail} "
        f"请求地址：{API_BASE_URL}　耗时 {elapsed:.0f} ms。",
        kind="ok",
    )


def load_demo_data() -> str:
    """加载隔离样例，并在当前页展示结果。"""
    try:
        result = api.demo_load()
    except api.ApiError as exc:
        return c.tip(f"演示数据加载失败：{exc.message}", kind="error")

    return c.tip(
        f"演示账本已就绪，共 {result.get('records', 0)} 笔明细（{result.get('months', 0)} 个月）。",
        kind="ok",
    ) + preview_demo_data()


def preview_demo_data() -> str:
    try:
        preview = api.demo_preview()
    except api.ApiError as exc:
        return c.tip(f"演示账本读取失败：{exc.message}", kind="error")

    totals = preview.get("monthly_totals") or []
    if not totals:
        return c.empty_state("演示账本为空", "点击「一键灌入演示数据」加载样例。")
    months = [
        (escape(row["month"]), c.format_yuan(row["total"]), "")
        for row in totals
    ]
    records = "".join(
        f"<li>{escape(row['date'])} · {escape(row['merchant'] or row['category'])}"
        f" · {c.format_yuan(row['amount'])}</li>"
        for row in preview["recent_records"]
    )
    budgets = [
        {**item, "category": item["category"] or "", "used": item["spent"], "amount": item["limit"]}
        for item in preview["budgets"]
    ]
    return (
        c.section_head("分月支出", "") + c.metric_cards(months)
        + c.section_head("最近演示明细", "") + f"<ul>{records}</ul>"
        + c.section_head("演示预算", escape(preview["budget_month"])) + c.budget_progress(budgets)
    )


def reset_demo_data(confirm: bool):
    """POST /demo/reset：清空演示数据（不可逆，需勾选确认）。"""
    if not confirm:
        return c.tip("清空不可恢复：请先勾选「我确认清空演示数据」。", kind="warn"), False

    try:
        result = api.demo_reset()
    except api.ApiError as exc:
        return c.tip(f"清空失败：{exc.message}", kind="error"), False

    return (
        c.tip(
            f"已清空：{result.get('deleted_records', 0)} 笔演示明细、{result.get('deleted_budgets', 0)} 条演示预算。",
            kind="ok",
        ),
        False,
    )


def replay_banner() -> str:
    """POST /alerts/replay：已读提醒重置为未读，让顶部横幅重新弹出。"""
    notice = ""
    try:
        result = api.replay_alerts()
    except api.ApiError as exc:
        if api.should_fallback(exc):
            result = mock.replay_alerts()
            notice = mock.NOTICE
        else:
            return c.tip(f"重播横幅失败：{exc.message}", kind="error")
    replayed = result.get("replayed") or 0
    unread = result.get("unread_count") or 0
    if not unread:
        return c.tip("个人账本暂时没有可重播的提醒。可先加载演示数据，在下方查看演示预算超支。")
    detail = (
        f"重置 {replayed} 条已读提醒，当前未读 {unread} 条"
        if replayed
        else f"当前没有已读提醒需重置，未读 {unread} 条（横幅已重新显示）"
    )
    return c.tip(
        f"已重播提醒横幅：{detail}。"
        f"顶部横幅已重新出现，可到「记账对话」页查看。"
        f"{f' {notice}' if notice else ''}",
        kind="ok",
    )


def build_demo_tab() -> dict:
    gr.HTML(c.demo_card())

    with gr.Row(elem_classes=["fa-toolbar", "fa-demo-actions"]):
        load_btn = gr.Button("一键灌入演示数据", variant="primary", scale=2)
        reset_btn = gr.Button("清空演示数据", variant="stop", scale=1)
        replay_btn = gr.Button("重播个人提醒", variant="secondary", scale=1)
        preview_btn = gr.Button("查看演示账本", variant="secondary", scale=1)
        health_btn = gr.Button("检查后端连通性", variant="secondary", scale=1)

    confirm_reset = gr.Checkbox(label="我确认清空演示数据（不可恢复）", value=False)

    result_area = gr.HTML(
        c.empty_state(
            "尚未执行操作",
            "加载后可在这里查看演示明细、分月统计和预算。",
        )
    )

    gr.HTML(
        c.tip("点击「一键灌入演示数据」，在「演示预算」中查看预警和超支。"
              "个人账本的提醒在对话页顶部显示，关闭后可回这里重播。")
    )

    # ---------------- 事件绑定 ----------------
    health_btn.click(check_backend, outputs=result_area)
    preview_btn.click(preview_demo_data, outputs=result_area)
    replay_event = replay_btn.click(replay_banner, inputs=None, outputs=result_area)
    load_btn.click(load_demo_data, inputs=None, outputs=result_area)
    reset_btn.click(
        reset_demo_data,
        inputs=[confirm_reset],
        outputs=[result_area, confirm_reset],
    )

    return {
        "load_btn": load_btn,
        "replay_event": replay_event,
        "health_btn": health_btn,
        "confirm_reset": confirm_reset,
        "result_area": result_area,
    }
