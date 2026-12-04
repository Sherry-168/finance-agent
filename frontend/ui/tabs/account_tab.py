"""我的账户：今日支出与今日流水首页。"""

from pathlib import Path

import gradio as gr

from ui import cards as c

MASCOT_PATH = Path(__file__).resolve().parents[2] / "assets" / "mascot.jpg"


def build_account_tab() -> dict:
    with gr.Column(elem_classes=["fa-account-page"]):
        overview = gr.HTML(
            c.account_overview(None, None, None, None),
            elem_id="account-overview",
        )
        today_records = gr.Button("", visible="hidden", elem_id="account-today-records")
        logout = gr.Button("", visible="hidden", elem_id="account-logout")
        gr.Image(
            value=str(MASCOT_PATH),
            type="filepath",
            show_label=False,
            interactive=False,
            container=False,
            buttons=[],
            alt_text="记账小助手产品 IP",
            elem_classes=["fa-account-mascot"],
        )
    return {"overview": overview, "today_records": today_records, "logout": logout}
