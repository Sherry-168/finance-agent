"""Shared editor for saved ledger categories."""

import gradio as gr

import api
from ui import cards as c


def build_category_editor(add_btn=None):
    with gr.Row(elem_classes=["fa-custom-category-tools"]):
        if add_btn is None:
            add_btn = gr.Button("＋ 自定义类别", variant="secondary", size="sm", scale=0)
        with gr.Row(visible=False, elem_classes=["fa-custom-category-form"]) as form:
            name_input = gr.Textbox(
                label="新类别名称", show_label=False, placeholder="新类别名称",
                max_lines=1, min_width=0, container=False,
            )
            save_btn = gr.Button("保存类别", variant="primary", size="sm", scale=0, min_width=0)
            cancel_btn = gr.Button("取消", variant="secondary", size="sm", scale=0, min_width=0)
    notice = gr.HTML("")

    def bind(on_saved, outputs):
        def save_category(name):
            try:
                saved = api.create_custom_category((name or "").strip())
            except api.ApiError as exc:
                return c.tip(exc.message, kind="error"), gr.update(), gr.update(), *(gr.update() for _ in outputs)
            return (
                c.tip(f"已保存类别「{saved['name']}」。", kind="ok"),
                "", gr.update(visible=False), *on_saved(saved),
            )

        add_btn.click(lambda: gr.update(visible=True), outputs=form)
        cancel_btn.click(lambda: (gr.update(visible=False), "", ""), outputs=[form, name_input, notice])
        gr.on(
            triggers=[save_btn.click, name_input.submit],
            fn=save_category,
            inputs=name_input,
            outputs=[notice, name_input, form, *outputs],
            show_progress="hidden",
        )

    return bind
