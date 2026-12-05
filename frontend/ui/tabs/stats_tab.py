"""Tab3 统计图表：月度指标卡 + 类别饼图 + 每日趋势折线。

第二周口径（week2-plan P0-5）：图表库统一 **Plotly + gr.Plot**。
契约（docs/api.md §5，仅统计 confirmed=1）：
- GET /stats/summary?month=      → 指标卡（总额 / 笔数 / 日均，后端计算）
- GET /stats/by-category?month=  → 环形饼图（占比 <3% 合并为「其他」）
- GET /stats/trend?days=         → 折线图（hover：日期 · ¥金额 · N 笔）
前端只渲染聚合结果，不做任何统计计算。
"""

import re
from datetime import date
from html import escape

import gradio as gr

import api
import mock
from config import MOCK_FALLBACK  # noqa: F401  保留与周计划一致的降级开关说明
from ui import cards as c
from ui import charts
from ui.reporting import build_insights

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _fetch_summary(month: str):
    try:
        return api.stats_summary(month), ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return mock.stats_summary(month), mock.NOTICE
        return None, exc.message


def _fetch_by_category(month: str):
    try:
        return api.stats_by_category(month=month), ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return mock.stats_by_category(month=month), mock.NOTICE
        return None, exc.message


def _fetch_trend(days: int):
    try:
        return api.stats_trend(days=days), ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return mock.stats_trend(days=days), mock.NOTICE
        return None, exc.message


def _merge_notices(*notices: str) -> str:
    """合并去重三路接口的降级/异常提示，避免只展示其中一条。"""
    seen = []
    for text in notices:
        value = (text or "").strip()
        if value and value not in seen:
            seen.append(value)
    return "；".join(seen)


def _data_table_html(title: str, headers: list, rows: list, intro: str = "") -> str:
    """图表的等价文本视图：读屏、打印、Plotly 不可用时都能读到数据。"""
    head = "".join(f'<th scope="col">{escape(str(item))}</th>' for item in headers)
    body = "".join(
        "<tr>" + "".join(
            f"<td>{c.category_label(str(value)) if headers[index] == '类别' else escape(str(value))}</td>"
            for index, value in enumerate(row)
        ) + "</tr>"
        for row in rows
    )
    intro_html = f'<div class="fa-chart-data-intro">{escape(intro)}</div>' if intro else ""
    caption = escape(title)
    return (
        '<details class="fa-chart-data">'
        f"<summary>查看数据表：{caption}</summary>"
        f"{intro_html}"
        '<div class="fa-chart-data-scroll">'
        f'<table><caption class="fa-sr-only">{caption}</caption>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
        "</div>"
        "</details>"
    )


def _pie_rows(items: list) -> list:
    total = sum(float(item.get("total") or 0) for item in items)
    rows = []
    for item in items:
        value = float(item.get("total") or 0)
        ratio = float(item.get("ratio") or 0)
        if not ratio and total:
            ratio = value / total
        rows.append(
            (
                item.get("category") or "其他",
                c.format_yuan(value),
                f"{ratio * 100:.1f}%",
            )
        )
    return rows


def _trend_rows(items: list) -> list:
    return [
        (
            item.get("date", ""),
            c.format_yuan(float(item.get("total") or 0)),
            f'{int(item.get("count") or 0)} 笔',
        )
        for item in items
    ]


def load_stats(month: str, days):
    """刷新统计内容；返回 (指标卡, 饼图, 趋势图, 饼图数据表, 趋势数据表)。"""
    month = (month or "").strip()
    days = int(days) if days else 30
    invalid = charts.empty_figure("月份格式应为 YYYY-MM，修正后刷新")
    if not _MONTH_RE.match(month):
        error_tip = c.tip("月份格式应为 YYYY-MM，例如 2026-11。", kind="error")
        return (
            error_tip,
            invalid,
            invalid,
            _data_table_html("类别占比", ["类别", "金额", "占比"], [], "月份格式不正确"),
            _data_table_html("每日趋势", ["日期", "金额", "笔数"], [], "月份格式不正确"),
        )

    summary, notice_1 = _fetch_summary(month)
    by_cat, notice_2 = _fetch_by_category(month)
    trend, notice_3 = _fetch_trend(days)
    notice = _merge_notices(notice_1, notice_2, notice_3)

    if summary is None:
        error_msg = escape(notice_1 or "统计服务暂时不可用")
        err = charts.empty_figure("统计加载失败，请稍后重试")
        err_data = _data_table_html(
            "统计数据", ["状态"], [["加载失败"]], f"统计加载失败：{error_msg}"
        )
        return c.tip(f"统计加载失败：{error_msg}", kind="error"), err, err, err_data, err_data

    metrics = c.metric_cards(
        [
            (f"{month} 支出总额", c.format_yuan(summary.get("total")), "按已确认记录统计"),
            ("笔数", f"{summary.get('count', 0)} 笔", "本月已确认记录数"),
            ("日均支出", c.format_yuan(summary.get("daily_avg")), "总额 ÷ 当月已过天数"),
        ]
    )
    if notice:
        metrics += c.tip(escape(notice), kind="warn")

    if by_cat is None:
        pie = charts.empty_figure("分类统计加载失败，请稍后重试")
        pie_data = _data_table_html(
            "类别占比",
            ["类别", "金额", "占比"],
            [],
            f"分类统计加载失败：{escape(notice_2 or '请稍后重试')}",
        )
    else:
        cat_items = (by_cat or {}).get("items") or []
        pie = (
            charts.pie_figure(cat_items)
            if cat_items
            else charts.empty_figure("本月还没有已确认记录，先记一笔吧")
        )
        pie_data = _data_table_html(
            "类别占比",
            ["类别", "金额", "占比"],
            _pie_rows(cat_items),
            "本月暂无分类数据时表格为空。",
        )

    if trend is None:
        trend_fig = charts.empty_figure("趋势数据加载失败，请稍后重试")
        trend_data = _data_table_html(
            "每日趋势",
            ["日期", "金额", "笔数"],
            [],
            f"趋势数据加载失败：{escape(notice_3 or '请稍后重试')}",
        )
    else:
        trend_items = (trend or {}).get("items") or []
        trend_fig = (
            charts.trend_figure(trend_items)
            if trend_items
            else charts.empty_figure("近期暂无支出记录")
        )
        trend_data = _data_table_html(
            "每日趋势",
            ["日期", "金额", "笔数"],
            _trend_rows(trend_items),
            "近期暂无支出记录时表格为空。",
        )

    return metrics, pie, trend_fig, pie_data, trend_data


def build_stats_tab() -> dict:
    today = date.today().strftime("%Y-%m")
    with gr.Row(elem_classes=["fa-toolbar", "fa-stats-toolbar"]):
        month_input = gr.Textbox(
            label="统计月份",
            value=today,
            placeholder="2026-11",
            scale=1,
            elem_classes=["fa-month-input", "fa-stats-select"],
            elem_id="stats-month-input",
        )
        days_input = gr.Dropdown(
            label="趋势天数",
            choices=[7, 14, 30],
            value=30,
            scale=1,
            elem_classes=["fa-stats-select"],
            elem_id="stats-days-input",
        )
        refresh_btn = gr.Button("刷新统计", variant="primary", scale=1)

    metrics = gr.HTML(
        c.metric_cards(
            [
                (f"{today} 支出总额", "¥ --", "按已确认记录统计"),
                ("本月笔数", "-- 笔", "本月已确认记录数"),
                ("日均支出", "¥ --", "总额 ÷ 当月已过天数"),
            ]
        )
    )

    with gr.Row(equal_height=True, elem_classes=["fa-stats-charts"]):
        with gr.Column(scale=1, elem_classes=["fa-chart-box"], elem_id="chart-pie-box"):
            gr.HTML(c.section_head("类别占比", "按已确认支出聚合"))
            pie_chart = gr.Plot(
                value=charts.empty_figure("正在加载类别占比…"),
                elem_id="chart-pie",
                elem_classes=["fa-chart"],
                show_label=False,
            )
            gr.HTML(
                '<p class="fa-sr-only" role="img" aria-label="类别占比图：展示本月各消费类别的支出比例，完整数据见下方数据表。"></p>'
            )
            pie_data = gr.HTML(
                '<details class="fa-chart-data"><summary>查看数据表：类别占比</summary></details>'
            )
        with gr.Column(scale=1, elem_classes=["fa-chart-box"], elem_id="chart-trend-box"):
            gr.HTML(c.section_head("每日趋势", "近期每日支出与笔数"))
            trend_chart = gr.Plot(
                value=charts.empty_figure("正在加载每日趋势…"),
                elem_id="chart-trend",
                elem_classes=["fa-chart"],
                show_label=False,
            )
            gr.HTML(
                '<p class="fa-sr-only" role="img" aria-label="每日趋势图：展示近期每日支出金额与笔数，完整数据见下方数据表。"></p>'
            )
            trend_data = gr.HTML(
                '<details class="fa-chart-data"><summary>查看数据表：每日趋势</summary></details>'
            )

    gr.HTML(
        c.tip("所有金额与统计均由后端计算，页面只展示结果。")
    )

    build_insights(month_input)

    stats_outputs = [metrics, pie_chart, trend_chart, pie_data, trend_data]
    stats_inputs = [month_input, days_input]
    refresh_btn.click(
        load_stats, inputs=stats_inputs, outputs=stats_outputs, show_progress="hidden"
    )

    def initial_load(month, days):
        return load_stats(month, days)

    return {
        "month_input": month_input,
        "days_input": days_input,
        "refresh_btn": refresh_btn,
        "metrics": metrics,
        "pie_chart": pie_chart,
        "pie_data": pie_data,
        "trend_chart": trend_chart,
        "trend_data": trend_data,
        "initial_load": initial_load,
        "stats_outputs": stats_outputs,
    }
