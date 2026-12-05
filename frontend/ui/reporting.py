"""Shared reporting controls for both frontend entry points."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import mkdtemp

import gradio as gr
from openpyxl import Workbook

import api

HEADERS = ["ID", "消费时间", "金额（元）", "类别", "商户", "备注"]
FIELDS = ("id", "occurred_at", "amount", "category", "merchant", "note")


def evidence_rows(items):
    return [[row.get(field) for field in FIELDS] for row in items]


def export_xlsx(start, end, category):
    params = {key: value for key, value in
              (("start", start), ("end", end), ("category", category))
              if value and value != "全部"}
    try:
        result = api.request("GET", "/records/export", params=params)
    except api.ApiError as exc:
        return None, str(exc)
    path = Path(mkdtemp(prefix="finance-export-")) / "消费账单.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "已确认支出"
    sheet.append(HEADERS)
    for values in evidence_rows(result["items"]):
        sheet.append(values)
        # Explicit text cells prevent workbook applications evaluating user input.
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    book.save(path)
    book.close()
    return str(path), f"已导出 {len(result['items'])} 笔已确认支出"


def money(cents):
    return f"¥{cents / 100:,.2f}"


def load_insights(month):
    try:
        data = api.request("GET", "/stats/insights", params={"month": month})
        budgets = api.budget_alerts(month)["items"]
    except api.ApiError as exc:
        return str(exc), None, None, gr.update(choices=[], value=None)
    items = data["items"]
    total = data["total_cents"]
    largest = max(items, key=lambda row: row["amount"], default=None)
    first = date.fromisoformat(month + "-01")
    dates = [first + timedelta(days=offset) for offset in range(data["elapsed"])]
    daily = dict(data["daily"])
    groups = [[day for day in dates if (day.weekday() >= 5) == weekend]
              for weekend in (False, True)]
    averages = [money(sum(daily.get(day.isoformat(), 0) for day in group) / len(group))
                if group else "暂无可比天数" for group in groups]
    compare = (
        f"上月同期前 {data['comparison_days']} 天 {money(data['baseline_cents'])}，"
        f"本月同期 {money(data['comparison_cents'])}，"
        f"差额 {money(data['comparison_cents'] - data['baseline_cents'])}"
        if data["comparison_days"] else "暂无可比期间"
    )
    summary = [
        f"### {month} 消费洞察",
        f"- 已确认支出 {money(total)}，共 {len(items)} 笔",
        f"- 平均每笔 {money(total / len(items)) if items else '暂无支出'}",
        f"- 最大单笔 {money(largest['amount'] * 100) if largest else '暂无支出'}",
        f"- 同期变化：{compare}",
        f"- 工作日日均 {averages[0]}，周末日均 {averages[1]}（含零支出日）",
    ]
    merchant_choices = {}
    summary.append("#### 商户排行")
    # Render arbitrary labels as plain text; Markdown escapes structural characters.
    def safe(text):
        return "".join(f"\\{char}" if char in r"\`*_{}[]<>!|#&" else char
                       for char in str(text).replace("\n", " ").replace("\r", " "))

    for rank, (name, amount) in enumerate(data["merchants"][:10], 1):
        label = f"{rank}. {name or '未填写商户'}"
        merchant_choices[label] = name
        summary.append(f"- {safe(label)} · {money(amount)} · {(amount / total if total else 0):.1%}")
    if not merchant_choices:
        summary.append("暂无商户数据")
    report = summary + ["", "### 类别", *(f"- {safe(name)}：{money(amount)}" for name, amount in data["categories"]),
                        "", "### 每日趋势", *(f"- {day}：{money(amount)}" for day, amount in data["daily"]),
                        "", "### 预算"]
    report.extend(f"- {safe(row.get('category') or '总预算')}：已用 ¥{row['used']:,.2f} / ¥{row['amount']:,.2f}"
                  for row in budgets)
    if not budgets:
        report.append("本月未设置预算。")
    path = Path(mkdtemp(prefix="finance-report-")) / f"{month}-消费月报.md"
    path.write_text("\n".join(report) + "\n", encoding="utf-8")
    state = {"items": items, "largest": largest, "comparison_end": data["comparison_end"],
             "merchants": merchant_choices, "baseline": data["baseline_items"],
             "elapsed_end": data["elapsed_end"]}
    choices = ["全部流水", "最大单笔", "本月同期流水", "上月同期流水", "工作日", "周末", *merchant_choices]
    return "\n".join(summary), str(path), state, gr.update(choices=choices, value="全部流水")


def filter_evidence(state, selection):
    if not state:
        return []
    items = state["items"]
    if selection == "最大单笔":
        items = [state["largest"]] if state["largest"] else []
    elif selection == "本月同期流水":
        items = [row for row in items if row["occurred_at"][:10] < state["comparison_end"]]
    elif selection == "上月同期流水":
        items = state["baseline"]
    elif selection in ("工作日", "周末"):
        items = [row for row in items
                 if row["occurred_at"][:10] < state["elapsed_end"] and
                 (date.fromisoformat(row["occurred_at"][:10]).weekday() >= 5) == (selection == "周末")]
    elif selection in state["merchants"]:
        items = [row for row in items if (row.get("merchant") or "").strip() == state["merchants"][selection]]
    return evidence_rows(items)


def build_insights(month):
    with gr.Accordion("消费洞察与月报", open=False):
        load = gr.Button("生成所选月份的消费洞察")
        summary = gr.Markdown()
        report = gr.File(label="下载 Markdown 月报", interactive=False)
        state = gr.State()
        source = gr.Dropdown(label="查看对应流水")
        table = gr.Dataframe(headers=HEADERS, datatype=["number", "str", "number", "str", "str", "str"],
                             interactive=False)
        load.click(load_insights, inputs=month, outputs=[summary, report, state, source]).then(
            filter_evidence, inputs=[state, source], outputs=table)
        source.change(filter_evidence, inputs=[state, source], outputs=table)
