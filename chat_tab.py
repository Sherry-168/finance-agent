"""Tab1 记账对话：记账草稿闭环 + 自然语言查账 + OCR 草稿勾选。

交互分流：
- 记账语句 → POST /records/parse → 草稿确认卡 → POST /records 入库；
- 查询问句 → POST /query → 只展示后端 answer_text 与 table（前端不算数）；
- 小票图片 → POST /records/ocr → 多笔 drafts 勾选后逐条入库。

clarify_question 非空时只出 AI 反问气泡，不渲染确认卡，多轮用同一 session_id。
"""

import json
import os
import re
import math
import uuid
from copy import deepcopy
from html import escape
from pathlib import Path

import gradio as gr

import api
import mock
from config import CATEGORIES, MOCK_FALLBACK
from ui import cards as c
from ui import chat as chatui
from ui.chat import GREETING


def _category_choices() -> list[str]:
    """GET /categories 优先；未连通时用本地 8 类兜底。"""
    try:
        cats = api.list_categories()
        return cats if cats else list(CATEGORIES)
    except api.ApiError:
        return list(CATEGORIES)

# 契约允许纯日期或带时分（小票 OCR 草稿会带时间），见 docs/api.md §2.2
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}(?::\d{2})?)?$")
# 意图判断已全量交后端 POST /agent/chat（后端自有 _QUERY_HINTS，口径唯一）。
# 前端不再维护查账关键词表；仅当统一入口不可用、需要走旧 /query 兜底时，
# 用极简疑问语气判断，避免把「打车32块」这类记账语句误当查账。

# 消费差异分析：后端 /agent/chat 暂不返回 analysis 意图，故分析仍需前端识别。
_ANALYSIS_KEYWORDS = (
    "为什么", "为何", "为啥", "哪家店", "哪个商户", "哪家商户", "哪几笔",
    "具体哪", "贡献", "归因", "差异", "差额", "比上月", "比上个月", "同比", "环比",
)
_EVIDENCE_KEYWORDS = ("哪几笔", "具体哪", "流水", "证据", "明细", "核对")
_CATEGORY_ALIAS = {
    "吃饭": "餐饮", "餐饮": "餐饮", "外卖": "餐饮", "饭": "餐饮",
    "打车": "交通", "交通": "交通", "地铁": "交通",
    "购物": "购物", "买东西": "购物", "网购": "购物",
    "房租": "居住", "居住": "居住", "水电": "居住",
    "娱乐": "娱乐", "电影": "娱乐",
    "医疗": "医疗", "看病": "医疗", "买药": "医疗",
    "教育": "教育", "学习": "教育", "培训": "教育",
}
_ALL = "全部"
_COMPARE_QUESTION = "本月餐饮比上月多花了多少？"
_OCR_HEADERS = ["草稿 ID", "金额 (¥)", "商户", "消费时间", "类别", "状态", "流水号"]


def new_session_id() -> str:
    """后端会话标识，供澄清反问多轮拼接上下文使用。"""
    return f"s_{uuid.uuid4().hex[:8]}"


def _append(history: list, role: str, content: str) -> list:
    history = list(history or [])
    # P1-3：气泡统一带时间戳（chatui.stamp，<sub> 由 CSS 弱化显示）
    history.append({"role": role, "content": chatui.stamp(content)})
    return history


def _parse_draft(text: str, session_id: str) -> tuple[dict | None, str]:
    """解析一句话为草稿；后端不可达时按开关降级本地 Mock。

    返回 (draft, notice)；draft 为 None 表示解析失败（notice 为错误信息）。
    """
    try:
        return api.parse_record(text, session_id), ""
    except api.ApiError as exc:
        # 网络失败或接口未实现（1002）才降级 Mock；其他业务错误照实提示，避免掩盖后端问题
        if api.should_fallback(exc):
            return mock.parse_record(text, session_id), mock.NOTICE
        return None, exc.message


def _looks_like_question(text: str) -> bool:
    """仅用于统一入口不可用时的 /query 兜底：极简疑问语气判断，不是词表路由。

    主链路的意图判断一律由后端 /agent/chat 决定；这里只在降级态识别明显的问句，
    避免「打车32块」被误当查账。
    """
    value = (text or "").strip()
    if not value:
        return False
    if value.endswith(("?", "？")):
        return True
    return value.endswith(("吗", "呢", "吧", "多少", "几笔"))


def _run_query(question: str, session_id: str) -> tuple[dict | None, str]:
    """调用 /query；后端不可达且允许时降级 Mock，业务错误照实返回。"""
    try:
        return api.query(question, session_id), ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return mock.query(question, session_id), mock.NOTICE
        return None, exc.message


def _ocr_label(index: int, draft: dict) -> str:
    fields = draft.get("fields") or {}
    merchant = fields.get("merchant") or "商户未识别"
    return f"{index + 1}. {merchant} · {c.format_yuan(fields.get('amount'))}"


def _draft_id_from_label(label: str, drafts: list) -> str | None:
    """勾选标签形如「2. 商户 · ¥12.00」，用序号回到草稿 ID。"""
    try:
        index = int(str(label).split(".", 1)[0]) - 1
    except (TypeError, ValueError):
        return None
    if 0 <= index < len(drafts):
        return str(drafts[index].get("draft_id") or "")
    return None


def _ocr_options(drafts: list) -> dict:
    """从草稿里抽 AA / 垫付候选；候选值一律由后端提供，前端不自行拆算。"""
    options = {}
    for draft in drafts or []:
        candidate = draft.get("amount_options") or draft.get("split_options") or []
        if isinstance(candidate, list) and candidate:
            options[str(draft.get("draft_id"))] = candidate
    return options


def _option_choices(options: dict) -> list[tuple[str, str]]:
    choices = []
    for draft_id, candidates in options.items():
        for index, item in enumerate(candidates):
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or f"候选 {index + 1}")
            meaning = str(item.get("meaning") or "")
            choices.append(
                (f"{draft_id} · {label}（{meaning}）", f"{draft_id}::{index}")
            )
    return choices


def _edits_from_drafts(drafts: list) -> dict:
    """按草稿 ID 建立可编辑状态：字段值 + 提交状态 + 流水号。"""
    edits = {}
    for draft in drafts or []:
        draft_id = str(draft.get("draft_id"))
        fields = draft.get("fields") or {}
        edits[draft_id] = {
            "fields": {
                "amount": fields.get("amount"),
                "category": fields.get("category") or "其他",
                "merchant": fields.get("merchant") or "",
                "occurred_at": fields.get("occurred_at") or "",
                "note": fields.get("note") or "",
            },
            "status": "pending",
            "record_id": "",
            "error": "",
            "option": "",
        }
    return edits


def _edits_to_rows(drafts: list, edits: dict) -> list:
    """把状态投影到可编辑表格；状态 / 流水号列由前端回写，用户改了也不采信。"""
    rows = []
    for draft in drafts or []:
        draft_id = str(draft.get("draft_id"))
        state = edits.get(draft_id) or {}
        fields = state.get("fields") or {}
        status = state.get("status") or "pending"
        status_text = {
            "success": f"已入库 #{state.get('record_id') or '?'}",
            "failed": "失败 · 可重试",
        }.get(status, "待入库")
        rows.append(
            [
                draft_id,
                fields.get("amount"),
                fields.get("merchant") or "",
                fields.get("occurred_at") or "",
                fields.get("category") or "其他",
                status_text,
                str(state.get("record_id") or ""),
            ]
        )
    return rows


def _merge_rows_into_edits(rows, drafts: list, edits: dict) -> dict:
    """按草稿 ID 合并用户改过的字段；已成功入库的行永远锁定。"""
    edits = deepcopy(edits or _edits_from_drafts(drafts))
    # Gradio Dataframe 的值是 pandas.DataFrame，直接 `rows or []` 会触发
    # 「truth value of a DataFrame is ambiguous」。先归一化成行列表再遍历。
    if hasattr(rows, "to_numpy"):
        rows = rows.to_numpy().tolist()
    elif hasattr(rows, "values"):
        rows = list(rows.values)
    for row in (rows if rows is not None else []):
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        draft_id = str(row[0])
        state = edits.get(draft_id)
        if not state or state.get("status") == "success":
            continue
        fields = state.setdefault("fields", {})
        amount = row[1]
        if isinstance(amount, (int, float)) and not isinstance(amount, bool):
            fields["amount"] = amount
        fields["merchant"] = str(row[2] or "").strip()
        fields["occurred_at"] = str(row[3] or "").strip()
        fields["category"] = str(row[4] or "").strip() or "其他"
    return edits


def _analysis_outputs(analysis_state: dict, evidence_merchant: str = _ALL) -> tuple:
    """分析面板的统一输出元组，所有入口保持同一组顺序。"""
    state = analysis_state or {}
    analysis = state.get("analysis")
    mode = state.get("mode") or "same_period"
    category = state.get("category") or _ALL
    merchant_choices = [_ALL] + [
        str(item.get("merchant") or "未知商户")
        for item in (analysis or {}).get("merchants", [])
    ]
    if evidence_merchant not in merchant_choices:
        evidence_merchant = _ALL
    return (
        state,
        c.analysis_card(analysis),
        gr.update(visible=bool(analysis)),
        c.analysis_evidence_card(analysis, evidence_merchant),
        gr.update(value=mode),
        gr.update(value=category),
        gr.update(choices=merchant_choices, value=evidence_merchant),
    )


def _is_analysis_intent(text: str) -> bool:
    value = text or ""
    return any(keyword in value for keyword in _ANALYSIS_KEYWORDS)


def _is_evidence_followup(text: str, analysis_state: dict) -> bool:
    value = text or ""
    return bool((analysis_state or {}).get("analysis")) and any(
        keyword in value for keyword in _EVIDENCE_KEYWORDS
    )


def _detect_category(text: str) -> str | None:
    for alias, canonical in _CATEGORY_ALIAS.items():
        if alias in (text or ""):
            return canonical
    return None


def _detect_mode(text: str, default: str = "same_period") -> str:
    if any(word in (text or "") for word in ("整月", "完整月", "自然月", "全月")):
        return "full_month"
    if any(word in (text or "") for word in ("同期", "同一天", "截至今天")):
        return "same_period"
    return default or "same_period"


def _run_analysis(text: str, session_id: str, analysis_state: dict) -> tuple[dict | None, str]:
    """分析请求：接口未就绪时用固定响应开发界面，不伪造后端算数。"""
    context = analysis_state or {}
    category = _detect_category(text) or context.get("category") or _ALL
    mode = _detect_mode(text, context.get("mode"))
    kwargs = {
        "category": None if category == _ALL else category,
        "mode": mode,
        "month": context.get("month") or "",
        "as_of": context.get("as_of") or "",
        "session_id": session_id or context.get("session_id") or "",
        "question": text,
    }
    try:
        return api.analysis_compare(**kwargs), ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            return mock.analysis_compare(**kwargs), mock.NOTICE
        return None, exc.message


def _recognize_core(file_path, history: list, *, excel=False) -> tuple:
    """预览小票或 Excel，返回共享的逐行确认状态。"""
    history = list(history or [])
    label = "Excel 导入" if excel else "小票识别"
    empty = (
        history, [], "", c.tip("请先选择要导入的 Excel 文件。" if excel else "请先选择一张小票图片。", kind="warn"),
        gr.update(choices=[], value=[]), gr.update(visible=False), [], [], {},
        gr.update(choices=[], value=None, visible=False), "", gr.update(visible=False),
    )
    if not file_path:
        return empty

    history = _append(history, "user", f"[{label}] {os.path.basename(file_path)}")
    try:
        result = api.preview_excel(file_path) if excel else api.ocr_receipt(file_path)
        notice = ""
    except api.ApiError as exc:
        # 演示模式下，OCR 引擎未配置（2002）也降级到固定响应，便于逐行编辑自测；
        # 生产模式保持真实错误提示，不掩盖后端问题，也不影响其他接口的 2002 语义。
        ocr_unavailable = MOCK_FALLBACK and exc.code == 2002
        if not excel and (api.should_fallback(exc) or ocr_unavailable):
            result = mock.ocr_receipt()
            notice = mock.NOTICE
        else:
            history = _append(history, "assistant", f"{label}失败：{exc.message}")
            return (
                history, [], "", c.tip(f"{label}失败：{escape(exc.message)}", kind="error"),
                gr.update(choices=[], value=[]), gr.update(visible=False), [], [], {},
                gr.update(choices=[], value=None, visible=False), "", gr.update(visible=False),
            )

    drafts = result.get("drafts") or []
    if not drafts:
        history = _append(history, "assistant", "未识别到消费条目，请换一张更清晰的小票。")
        return (
            history, [], "", c.empty_state("未识别到消费条目", "请换一张更清晰的小票。"),
            gr.update(choices=[], value=[]), gr.update(visible=False), [], [], {},
            gr.update(choices=[], value=None, visible=False), "", gr.update(visible=False),
        )

    options = _ocr_options(drafts)
    edits = _edits_from_drafts(drafts)
    choices = [_ocr_label(index, draft) for index, draft in enumerate(drafts)]
    choice_tuples = _option_choices(options)
    card = c.ocr_edit_card(drafts, options, result.get("ocr_engine") or "", edits)
    if notice:
        card += c.tip(notice, kind="warn")
    history = _append(history, "assistant", f"{label}生成了 {len(drafts)} 笔草稿，可先逐行修改，再勾选入库。")
    return (
        history, drafts, result.get("raw_text") or "", card,
        gr.update(choices=choices, value=choices), gr.update(visible=True),
        _edits_to_rows(drafts, edits), edits, options, (result.get("ocr_engine") or ""),
        gr.update(choices=choice_tuples, value=None, visible=bool(choice_tuples)),
        gr.update(visible=False),
    )


def recognize_receipt(file_path, history: list):
    """兼容旧入口：只返回勾选/卡片所需的前 6 项。"""
    result = _recognize_core(file_path, history)
    return result[:6]


def recognize_receipt_ui(file_path, history: list):
    """页面入口：额外返回可编辑表格、按草稿 ID 的状态与 AA 候选项。"""
    return _recognize_core(file_path, history)


def preview_excel_ui(file_path, history: list):
    return _recognize_core(file_path, history, excel=True)


def _submit_ocr(selected, drafts, raw_text, history, edits, rows=None, retry=False, *, excel=False):
    """逐条入库核心：按草稿 ID 保存编辑值与状态，失败行可单独重试。"""
    history = list(history or [])
    drafts = drafts or []
    edits = _merge_rows_into_edits(rows, drafts, edits)
    if not drafts:
        return history, edits, [], [], []

    if retry:
        targets = [
            draft_id for draft_id, state in edits.items()
            if state.get("status") == "failed"
        ]
        labels = {
            draft_id: next(
                (
                    _ocr_label(index, draft) for index, draft in enumerate(drafts)
                    if str(draft.get("draft_id")) == draft_id
                ),
                draft_id,
            )
            for draft_id in targets
        }
    else:
        targets = [value for value in (_draft_id_from_label(item, drafts) for item in selected or []) if value]
        labels = {draft_id: str(next(
            (label for label in selected or [] if _draft_id_from_label(label, drafts) == draft_id),
            draft_id,
        )) for draft_id in targets}

    if not targets:
        return history, edits, [], [], []

    saved: list[str] = []
    failed: list[str] = []
    notices: list[str] = []
    for draft_id in targets:
        state = edits.get(draft_id) or {}
        if state.get("status") == "success":
            continue  # 已成功行带着流水号锁定，重试也不会再次提交
        fields = state.get("fields") or {}
        amount = fields.get("amount")
        label = labels.get(draft_id, draft_id)
        if not isinstance(amount, (int, float)) or isinstance(amount, bool) or not math.isfinite(amount) or amount <= 0:
            state.update(status="failed", error="金额缺失")
            failed.append(f"{label}（金额缺失）")
            continue
        occurred_at = str(fields.get("occurred_at") or "").strip()
        if not _DATE_RE.match(occurred_at):
            state.update(status="failed", error="日期格式错误")
            failed.append(f"{label}（日期格式错误）")
            continue
        payload = {
            "draft_id": draft_id,
            "amount": float(amount),
            "category": fields.get("category") or "其他",
            "merchant": fields.get("merchant") or None,
            "occurred_at": occurred_at,
            "note": fields.get("note") or None,
            "raw_text": raw_text or f"小票：{fields.get('merchant') or fields.get('category') or ''}",
            "source": "manual" if excel else "ocr",
        }
        try:
            result = api.create_record(payload)
        except api.ApiError as exc:
            if not excel and api.should_fallback(exc):
                result = mock.create_record(payload)
                notices.append(mock.NOTICE)
            else:
                state.update(status="failed", error=exc.message)
                failed.append(f"{label}（{exc.message}）")
                continue
        record_id = str(result.get("id") or "?")
        state.update(status="success", record_id=record_id, error="")
        saved.append(record_id)

    if saved:
        label = "Excel" if excel else "小票"
        history = _append(history, "assistant", f"{label}已入库 {len(saved)} 笔（流水号：{'、'.join(saved)}）。")
    if failed:
        history = _append(history, "assistant", "以下条目未入库：" + "；".join(failed) + "。可点「重试失败项」只提交这些行。")
    if notices:
        history = _append(history, "assistant", f"_{notices[0]}_")
    return history, edits, saved, failed, notices


def confirm_ocr(selected, drafts: list, raw_text: str, history: list):
    """兼容旧入口：保持原 5 项输出，不读取可编辑表格。"""
    edits = _edits_from_drafts(drafts)
    history, edits, saved, failed, notices = _submit_ocr(
        selected, drafts, raw_text, history, edits
    )
    return (
        history, [], "", gr.update(choices=[], value=[]), gr.update(visible=False),
    )


def submit_ocr_rows(selected, drafts, raw_text, history, edits, rows, engine="", retry=False):
    """页面入口：读取可编辑表格，逐条提交并回写锁定状态。"""
    history, edits, saved, failed, notices = _submit_ocr(
        selected, drafts, raw_text, history, edits, rows, retry, excel=engine == "excel"
    )
    options = _ocr_options(drafts or [])
    labels = []
    failed_labels = []
    for index, draft in enumerate(drafts or []):
        label = _ocr_label(index, draft)
        state = edits.get(str(draft.get("draft_id"))) or {}
        if state.get("status") == "success":
            label += f" · 已入库 #{state.get('record_id') or '?'}"
        elif state.get("status") == "failed":
            label += " · 失败待重试"
            failed_labels.append(label)
        labels.append(label)
    card = c.ocr_edit_card(drafts or [], options, engine, edits)
    if notices:
        card += c.tip(notices[0], kind="warn")
    return (
        history,
        drafts or [],
        raw_text or "",
        card,
        gr.update(choices=labels, value=failed_labels),
        gr.update(visible=bool(drafts)),
        _edits_to_rows(drafts or [], edits),
        edits,
        gr.update(visible=bool(failed_labels)),
    )


def choose_ocr_option(choice_value, drafts, edits, rows, engine=""):
    """用户选了 AA / 垫付口径：只改对应草稿行的金额，不自行拆算。"""
    edits = _merge_rows_into_edits(rows, drafts, edits)
    if not choice_value or "::" not in str(choice_value):
        return gr.update(), edits, c.ocr_edit_card(drafts or [], _ocr_options(drafts), engine, edits)
    draft_id, raw_index = str(choice_value).split("::", 1)
    options = _ocr_options(drafts).get(draft_id) or []
    try:
        option = options[int(raw_index)]
    except (ValueError, IndexError):
        option = None
    state = edits.get(draft_id)
    if option and state and state.get("status") != "success":
        state["fields"]["amount"] = option.get("amount")
        state["option"] = option.get("label") or ""
        state["error"] = ""
    return (
        gr.update(value=_edits_to_rows(drafts or [], edits)),
        edits,
        c.ocr_edit_card(drafts or [], _ocr_options(drafts), engine, edits),
    )


def update_ocr_count(selected, drafts: list):
    """P2-1：长截图多笔场景的折叠计数「共 X 笔，已选 Y 笔」。"""
    total = len(drafts or [])
    picked = len(selected or [])
    if not total:
        return ""
    return c.tip(f"共 {total} 笔，已选 {picked} 笔。勾选需要的条目后点「入库所选」。")


def discard_ocr():
    """放弃整张小票草稿。"""
    return (
        "",  # 清空折叠计数
        [], "", c.tip("已放弃小票草稿。"),
        gr.update(choices=[], value=[]), gr.update(visible=False),
        [], {}, "", gr.update(choices=[], value=None, visible=False), gr.update(visible=False),
    )


def _template_choice_options() -> list[tuple[str, str]]:
    """构建时拉取模板列表，失败返回空（后端未启动不崩页面）。value=模板 id。"""
    options = []
    for tpl in api.list_templates():
        name = str(tpl.get("name") or "模板")
        try:
            label = f"{name} ¥{float(tpl.get('amount')):g}"
        except (TypeError, ValueError):
            label = name
        options.append((label, str(tpl.get("id"))))
    return options


def _pack_no_draft(history, session_id, analysis_state):
    return (
        list(history or []),
        "",
        session_id,
        None,
        c.draft_card_placeholder(),
        gr.update(visible=False),
        *_empty_form(),
        *_analysis_outputs(analysis_state or {}, _ALL),
    )


def apply_template_click(choice, history, session_id, draft, analysis_state):
    """点「用模板记一笔」：直接用后端 apply 生成草稿，走现有确认卡，不重新解析文本。"""
    if not choice:
        return respond("", history, session_id, draft, analysis_state)
    history = list(history or [])
    try:
        data = api.apply_template(int(choice))
    except (api.ApiError, ValueError, TypeError):
        data = None
    if not data:
        history = _append(history, "assistant", "模板加载失败，请确认后端已启动。")
        return _pack_no_draft(history, session_id, analysis_state)
    tpl_draft = data.get("draft") or {}
    tpl = data.get("template") or {}
    label = str(tpl.get("name") or "模板")
    history = _append(history, "user", f"[模板] {label}")
    new_draft = dict(tpl_draft)
    new_draft["raw_text"] = f"模板：{label}"
    history = _append(history, "assistant", chatui.draft_summary(new_draft))
    return (
        history,
        "",
        session_id,
        new_draft,
        c.draft_card(new_draft),
        gr.update(visible=True),
        *_form_values(new_draft),
        *_analysis_outputs(analysis_state or {}, _ALL),
    )


def _empty_form():
    return None, None, "", "", ""


def _form_values(draft: dict):
    fields = draft.get("fields") or {}
    return (
        fields.get("amount"),
        fields.get("category"),
        fields.get("merchant") or "",
        fields.get("occurred_at") or "",
        fields.get("note") or "",
    )


def respond(
    message: str,
    history: list,
    session_id: str,
    draft: dict | None,
    analysis_state: dict | None = None,
):
    """发送一句话 → 用户气泡 → 统一 Agent / 旧接口 → 草稿、查账、预算、提醒或分析。"""
    text = (message or "").strip()
    history = list(history or [])
    analysis_state = analysis_state or {}
    card = c.draft_card(draft) if draft else c.draft_card_placeholder()
    form_visible = gr.update(visible=draft is not None)
    form_values = _form_values(draft) if draft else _empty_form()

    def pack(state, card_value=None, form_vis=None, form_vals=None, merchant=_ALL):
        return (
            history,
            "",
            session_id,
            draft,
            card_value if card_value is not None else card,
            form_vis if form_vis is not None else form_visible,
            *(form_vals if form_vals is not None else form_values),
            *_analysis_outputs(state, merchant),
        )

    if not text:
        return pack(analysis_state)

    session_id = session_id or new_session_id()
    history = _append(history, "user", text)

    # 创新分析：追问「具体哪几笔」沿用上次期间，只展开流水，不再算一遍。
    if _is_evidence_followup(text, analysis_state):
        history = _append(history, "assistant", "已展开上次分析的对应流水，点击任意行可跳到明细核对金额。")
        return pack(analysis_state, merchant=_ALL)

    if _is_analysis_intent(text):
        analysis, notice = _run_analysis(text, session_id, analysis_state)
        if analysis is None:
            history = _append(history, "assistant", f"消费差异分析失败：{notice}")
            return pack(analysis_state)
        new_state = dict(analysis_state)
        new_state.update(
            analysis=analysis,
            mode=analysis.get("mode") or "same_period",
            category=analysis.get("category") or _ALL,
            month=analysis.get("month") or analysis_state.get("month") or "",
            as_of=analysis.get("as_of") or analysis_state.get("as_of") or "",
            session_id=session_id,
        )
        content = chatui.analysis_summary(analysis)
        if notice:
            content = f"{content}\n\n_{notice}_"
        history = _append(history, "assistant", content)
        return pack(new_state, merchant=_ALL)

    # 统一 Agent 入口：后端在线时由它判意图，页面只按 intent 渲染。
    try:
        agent = api.agent_chat(text, session_id)
    except api.ApiError:
        agent = None  # 接口未就绪 → 走下面已验证的旧接口链路

    if agent:
        intent = agent.get("intent")
        reply = agent.get("reply") or ""
        if intent == "record":
            if agent.get("record_id"):
                history = _append(history, "assistant", f"已确认入库（记录 id {agent['record_id']}）。")
                return pack(
                    analysis_state,
                    card_value=c.created_card(agent["record_id"]),
                    form_vis=gr.update(visible=False),
                    form_vals=_empty_form(),
                )
            agent_draft = agent.get("draft")
            if agent_draft:
                draft = dict(agent_draft)
                draft["raw_text"] = text
                if draft.get("clarify_question"):
                    history = _append(history, "assistant", draft["clarify_question"])
                    return pack(
                        analysis_state,
                        card_value=c.draft_card_placeholder(),
                        form_vis=gr.update(visible=False),
                        form_vals=_empty_form(),
                    )
                history = _append(history, "assistant", chatui.draft_summary(draft))
                return pack(
                    analysis_state,
                    card_value=c.draft_card(draft),
                    form_vis=gr.update(visible=True),
                    form_vals=_form_values(draft),
                )
        elif intent == "analysis" and agent.get("analysis"):
            new_state = dict(analysis_state)
            new_state.update(
                analysis=agent["analysis"],
                mode=agent["analysis"].get("mode") or "same_period",
                category=agent["analysis"].get("category") or _ALL,
                session_id=session_id,
            )
            history = _append(history, "assistant", chatui.analysis_summary(agent["analysis"]))
            return pack(new_state, merchant=_ALL)
        elif intent == "query":
            content = reply or "（后端未返回回答文案）"
            table_md = chatui.query_table_markdown(agent.get("table") or [])
            if table_md:
                content = f"{content}\n\n{table_md}"
            history = _append(history, "assistant", content)
            return pack(analysis_state)
        elif intent in ("budget", "alert", "reject"):
            content = reply or "（后端未返回回答文案）"
            for item in agent.get("alerts") or []:
                content += f"\n- {item.get('title') or '提醒'}：{item.get('message') or ''}"
            history = _append(history, "assistant", content)
            return pack(analysis_state)

    # 统一入口不可用时的查账兜底：仅识别明显问句，数字仍只取后端 /query 结果
    if _looks_like_question(text):
        result, notice = _run_query(text, session_id)
        if result is None:
            history = _append(history, "assistant", f"查账失败：{notice}")
        else:
            content = result.get("answer_text") or "（后端未返回回答文案）"
            table_md = chatui.query_table_markdown(result.get("table") or [])
            if table_md:
                content = f"{content}\n\n{table_md}"
            if notice:
                content = f"{content}\n\n_{notice}_"
            history = _append(history, "assistant", content)
        return pack(analysis_state)

    # 多轮澄清：把补充语句拼进原始输入，便于后端 / Mock 合并槽位
    prev_text = (draft or {}).get("raw_text") or ""
    raw_text = f"{prev_text} {text}".strip()

    parsed, notice = _parse_draft(raw_text, session_id)
    if parsed is None:
        history = _append(history, "assistant", f"解析失败：{notice}")
        return pack(analysis_state, form_vals=_empty_form())

    draft = dict(parsed)
    draft["raw_text"] = raw_text

    question = draft.get("clarify_question")
    if question:
        # 注意事项 5：只出反问气泡，不渲染确认卡
        history = _append(history, "assistant", question)
        if notice:
            history = _append(history, "assistant", f"_{notice}_")
        return pack(
            analysis_state,
            card_value=c.draft_card_placeholder(),
            form_vis=gr.update(visible=False),
            form_vals=_empty_form(),
        )

    content = chatui.draft_summary(draft)
    if notice:
        content = f"{content}\n\n_{notice}_"
    history = _append(history, "assistant", content)
    return pack(
        analysis_state,
        card_value=c.draft_card(draft),
        form_vis=gr.update(visible=True),
        form_vals=_form_values(draft),
    )


def refresh_analysis(mode: str, category: str, analysis_state: dict | None):
    """切换「同期／整月」或类别：沿用上次期间重新查询，明确回显日期范围。"""
    context = analysis_state or {}
    mode = mode or context.get("mode") or "same_period"
    category = category or context.get("category") or _ALL
    kwargs = {
        "category": None if category == _ALL else category,
        "mode": mode,
        "month": context.get("month") or "",
        "as_of": context.get("as_of") or "",
        "session_id": context.get("session_id") or "",
        "question": f"按{mode}比较{category}支出差异",
    }
    try:
        analysis = api.analysis_compare(**kwargs)
    except api.ApiError as exc:
        if api.should_fallback(exc):
            analysis = mock.analysis_compare(**kwargs)
        else:
            return _analysis_outputs(context)
    new_state = dict(context)
    new_state.update(
        analysis=analysis,
        mode=mode,
        category=category,
        month=analysis.get("month") or context.get("month") or "",
        as_of=analysis.get("as_of") or context.get("as_of") or "",
    )
    return _analysis_outputs(new_state)


def switch_analysis_mode(mode: str, analysis_state: dict | None):
    if not (analysis_state or {}).get("analysis"):
        return _analysis_outputs(analysis_state or {})
    return refresh_analysis(mode, (analysis_state or {}).get("category") or _ALL, analysis_state)


def switch_analysis_category(category: str, analysis_state: dict | None):
    if not (analysis_state or {}).get("analysis"):
        return _analysis_outputs(analysis_state or {})
    return refresh_analysis((analysis_state or {}).get("mode") or "same_period", category, analysis_state)


def select_analysis_merchant(merchant: str, analysis_state: dict | None):
    """点商户 / 下拉选择：只筛后端已给出的流水，不改数字。"""
    state = analysis_state or {}
    return c.analysis_evidence_card(state.get("analysis"), merchant or _ALL)


def trigger_analysis_merchant(merchant: str, analysis_state: dict | None):
    """HTML 商户按钮走隐藏 Textbox + 触发按钮，保持 Gradio 组件可控。"""
    return select_analysis_merchant(merchant, analysis_state), gr.update(value=merchant or _ALL)


def confirm_record(draft: dict | None, amount, category, merchant, occurred_at, note, history: list, session_id: str):
    """确认入库：前端只做格式校验，金额与统计口径以后端为准。"""
    history = list(history or [])
    if draft is None:
        return history, draft, c.tip("当前没有待确认的草稿，请先在左侧输入一句话。", kind="warn"), gr.update(visible=False)

    try:
        amount_value = float(amount) if not isinstance(amount, bool) else float("nan")
    except (TypeError, ValueError, OverflowError):
        amount_value = float("nan")
    if not math.isfinite(amount_value) or amount_value <= 0:
        return history, draft, c.tip("金额必须大于 0，请修改后重试。", kind="error"), gr.update(visible=True)
    if not category:
        return history, draft, c.tip("类别不能为空，请从 8 类固定枚举中选择。", kind="error"), gr.update(visible=True)
    occurred_at = (occurred_at or "").strip()
    if not _DATE_RE.match(occurred_at):
        return history, draft, c.tip("消费时间格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM，例如 2026-11-16 09:30。", kind="error"), gr.update(visible=True)

    payload = {
        "draft_id": draft.get("draft_id"),
        "amount": amount_value,
        "category": category,
        "merchant": (merchant or "").strip() or None,
        "occurred_at": occurred_at,
        "note": (note or "").strip() or None,
        "raw_text": draft.get("raw_text") or "",
        "source": "text",
    }

    notice = ""
    try:
        result = api.create_record(payload)
    except api.ApiError as exc:
        if api.should_fallback(exc):
            result = mock.create_record(payload)
            notice = mock.NOTICE
        else:
            return history, draft, c.tip(f"入库失败：{exc.message}", kind="error"), gr.update(visible=True)

    record_id = result.get("id")
    history = _append(history, "assistant", f"已确认入库（记录 id {record_id}）。可以继续记下一笔。")
    if notice:
        history = _append(history, "assistant", f"_{notice}_")
    return history, None, c.created_card(record_id, notice), gr.update(visible=False)


def discard_draft(draft: dict | None):
    """放弃当前草稿，回到占位卡。"""
    return None, c.draft_card_placeholder(), gr.update(visible=False)


def reset():
    """清空对话与草稿卡，同时收起分析面板。"""
    return (
        [{"role": "assistant", "content": GREETING}],
        "",
        new_session_id(),
        None,
        c.draft_card_placeholder(),
        gr.update(visible=False),
        *_empty_form(),
        {},
        c.analysis_card(None),
        gr.update(visible=False),
        c.analysis_evidence_card(None),
        gr.update(value="same_period"),
        gr.update(value=_ALL),
        gr.update(choices=[_ALL], value=_ALL),
    )


def reset_all():
    """清空对话、记账草稿、分析面板与 OCR 草稿。"""
    return (
        *reset(),
        [],
        "",
        c.tip("已放弃小票草稿。"),
        gr.update(choices=[], value=[]),
        gr.update(visible=False),
        [],
        {},
        "",
        gr.update(choices=[], value=None, visible=False),
        gr.update(visible=False),
    )


def transcribe_voice(audio_path, history: list):
    """录音结束 → POST /voice → 转写文本回填输入框（不直接入库）。

    设计决策（week2 文档 A1，最高性价比）：转写结果必须让用户过目一遍再发送，
    可纠正 ASR 错字、可撤回；麦克风不可用时自然降级为键盘输入。

    返回值与 outputs=[chatbot, text_input, voice_audio, *menu_outputs] 对齐：
    转写完成或用户点录音组件自带 ✕ 清空时一并收起语音浮层。
    """
    close_menu = (
        gr.update(visible=False),  # voice_menu
        gr.update(visible=False),  # ocr_menu
        "",                        # ocr_menu_mode
        False,                     # ocr_menu_state
    )
    if not audio_path:
        # 用户点了 Gradio Audio 自带的清除按钮（value→None）：也把浮层收起
        return gr.update(), gr.update(), gr.update(), *close_menu

    try:
        result = api.voice_transcribe(audio_path)
        notice = ""
    except api.ApiError as exc:
        if api.should_fallback(exc):
            result = mock.voice_transcribe(audio_path)
            notice = mock.NOTICE
        else:
            text = f"语音识别失败：{exc.message}。请直接打字输入。"
            return (
                (history or []) + [{"role": "assistant", "content": c.tip(text, kind="error")}],
                gr.update(), gr.update(value=None), *close_menu,
            )

    # 新版 /voice 直接返回完整草稿；action=clarify / reject 时只出 AI 反问气泡
    action = result.get("action") or ""
    clarify = (result.get("clarify_question") or "").strip()
    text = (result.get("transcript") or result.get("text") or "").strip()
    engine = (result.get("asr_engine") or "").strip()
    if action in ("clarify", "reject") and clarify:
        bubble = clarify
    elif not text:
        bubble = c.tip("没有识别到内容，请离麦克风近一点重试，或直接打字。", kind="warn")
    else:
        bubble = f"已转写：**{text}**\n\n请核对文字（可直接修改输入框），确认无误后点发送。"
    if engine == "mock":
        bubble += "\n\n_演示识别（mock ASR），结果仅供体验。_"
    if notice:
        bubble += f"\n\n_{notice}_"
    # 有完整草稿字段时复用确认卡：把草稿写回输入框由用户确认后发送
    fields = result.get("fields") or {}
    draft_text = text or (fields.get("amount") and f"{fields['amount']}元") or ""
    return (
        (history or []) + [{"role": "assistant", "content": bubble}],
        gr.update(value=draft_text),
        gr.update(value=None),
        *close_menu,
    )


def open_attach_menu(visible: bool, mode: str):
    """🎤 按钮：只开麦克风浮层（锚定右侧），再点一次收起。"""
    next_visible = not (bool(visible) and mode == "voice")
    return (
        gr.update(visible=next_visible),  # 🎤 浮层
        gr.update(visible=False),         # ＋ 浮层
        "voice" if next_visible else "",
        next_visible,
    )


def close_attach_menu():
    """录音组件自带 ❌：清空录音时一并收起语音/附件面板。"""
    return (
        gr.update(visible=False),  # voice_menu
        gr.update(visible=False),  # ocr_menu
        "",                        # ocr_menu_mode
        False,                     # ocr_menu_state
    )


def toggle_ocr_menu(visible: bool, mode: str):
    """＋ 按钮：只开附件浮层（锚定左侧）；🎤 开着时直接切换，不收起。"""
    next_visible = not (bool(visible) and mode == "plus")
    return (
        gr.update(visible=False),         # 🎤 浮层
        gr.update(visible=next_visible),  # ＋ 浮层
        "plus" if next_visible else "",
        next_visible,
    )


def reset_full():
    """清空对话与草稿，同时收起两个浮层。"""
    return (
        *reset_all(),
        gr.update(visible=False),
        gr.update(visible=False),
        "",
        False,
    )


def respond_to_compare_shortcut(history, session_id, draft):
    """Compare the current month to the same period last month without touching the composer."""
    result = respond(_COMPARE_QUESTION, history, session_id, draft)
    return result[0], gr.update(), *result[2:]


# 分析流水 → 明细页：只设置筛选条件并触发已有「查询」按钮，不新增后端接口。
OPEN_ANALYSIS_RECORD_JS = r"""() => {
  const input = document.getElementById('analysis-record-id');
  const field = input && (input.querySelector('textarea,input') || input);
  let data = {};
  try { data = JSON.parse((field && field.value) || '{}'); } catch (e) { return; }
  const set = (id, value) => {
    const host = document.getElementById(id);
    const el = host && (host.querySelector('textarea,input,select') || host);
    if (!el || !value) return;
    el.value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  set('records-start-input', data.start);
  set('records-end-input', data.end);
  const category = document.querySelector('#records-category-input select');
  if (category && data.category && data.category !== '全部') {
    category.value = data.category;
    category.dispatchEvent(new Event('change', { bubbles: true }));
  }
  const nav = document.getElementById('sidebar-records');
  if (nav) (nav.querySelector('button') || nav).click();
  setTimeout(() => {
    const search = document.getElementById('records-search-btn');
    if (search) (search.querySelector('button') || search).click();
  }, 180);
}"""


def build_chat_tab() -> dict:
    # Generate the conversation ID on each browser session's first message.
    session_state = gr.State(None)
    draft_state = gr.State(None)
    analysis_state = gr.State({})
    ocr_drafts_state = gr.State([])
    ocr_raw_state = gr.State("")
    ocr_edit_state = gr.State({})
    ocr_options_state = gr.State({})
    ocr_engine_state = gr.State("")  # 识别引擎标识，用于界面显式标注 mock 演示
    ocr_menu_state = gr.State(False)
    ocr_menu_mode = gr.State("")  # "" / "voice" / "plus"

    with gr.Row(elem_classes=["fa-chat-head"]):
        gr.HTML(
            '<div class="fa-section-head">'
            '<span class="fa-section-desc">一句话 → 草稿 → 确认入库</span></div>'
        )
        # 全局横幅的视觉插入位：app.py 在 load 时把 fa-banner-wrap 移到这里，
        # gr.HTML 组件本体与事件绑定保持不变。
        gr.HTML("", elem_id="chat-banner-slot", elem_classes=["fa-banner-slot"])

    with gr.Row(equal_height=False, elem_classes=["fa-chat-console", "ledger-console"]):
        with gr.Column(scale=1, min_width=0, elem_classes=["fa-chat-main", "ledger-center"]):
            chatbot = gr.Chatbot(
                label="记账对话",
                value=[{"role": "assistant", "content": GREETING}],
                autoscroll=True,  # 新消息自动滚动到底部（week2 P0-2 / P1-3）
                avatar_images=(
                    None, Path(__file__).resolve().parents[2] / "assets" / "mascot.jpg"
                ),
                elem_classes=["fa-chat"],
            )

            with gr.Row(elem_classes=["fa-example-chips"]):
                example_buttons = []
                for example in ("打车32块", "吃饭18块", "买菜50块", "买书50块", "这个月花了多少"):
                    example_buttons.append(
                        gr.Button(example, elem_classes=["fa-example-chip"], scale=0)
                    )
                compare_btn = gr.Button(
                    _COMPARE_QUESTION, elem_classes=["fa-example-chip"], scale=0,
                )

            # 常用账目模板：下拉选一个 → 点「用模板记一笔」直接生成确认草稿。
            with gr.Row(elem_classes=["fa-template-row"]):
                template_dd = gr.Dropdown(
                    choices=_template_choice_options(),
                    label="常用模板",
                    allow_custom_value=False,
                    scale=3,
                    elem_classes=["fa-template-dd"],
                )
                template_use_btn = gr.Button("用模板记一笔", scale=1, elem_classes=["fa-template-use"])
                template_refresh_btn = gr.Button("刷新", scale=0, elem_classes=["fa-template-refresh"])

            # 底部输入栏：＋ 展开附件面板 / 文本输入 / 语音输入占位 / 发送。
            # 图标统一用 CSS 数据 URI 绘制（见 style.css），避免系统字体把 ＋/➤/▣
            # 这类符号渲染成与文字重叠的图形。
            with gr.Group(elem_classes=["fa-composer-wrap"]):
                with gr.Row(elem_classes=["fa-composer"]):
                    plus_btn = gr.Button(
                        "",
                        elem_classes=["fa-icon-btn", "fa-plus-btn"],
                        min_width=44,
                        scale=0,
                    )
                    text_input = gr.Textbox(
                        show_label=False,
                        placeholder="说一句话记一笔…",
                        lines=1,
                        max_lines=3,
                        scale=1,
                        container=False,
                        elem_classes=["fa-composer-input"],
                    )
                    voice_btn = gr.Button(
                        "",
                        elem_classes=["fa-icon-btn", "fa-voice-btn"],
                        min_width=44,
                        scale=0,
                    )
                    send_btn = gr.Button(
                        "",
                        elem_classes=["fa-icon-btn", "fa-send-btn"],
                        min_width=44,
                        scale=0,
                    )

                # 两个独立浮层：🎤 面板锚定在麦克风按钮上方（靠右），
                # ＋ 面板锚定在加号上方（靠左）。各自按钮只开自己那一块。
                with gr.Group(
                    visible=False, elem_classes=["fa-attach-panel", "fa-voice-panel"]
                ) as voice_menu:
                    gr.HTML('<div class="fa-attach-title">添加内容</div>')
                    with gr.Group(elem_classes=["fa-attach-section"]):
                        with gr.Column(elem_classes=["fa-attach-list"]):
                            voice_audio = gr.Audio(
                                sources=["microphone"],
                                type="filepath",  # numpy 拿不到可上传的文件对象（week2 P1-1）
                                label="按住说话（建议 ≤60 秒，说完自动转写）",
                                interactive=True,
                                elem_classes=["fa-attach-item", "fa-item-voice"],
                            )

                with gr.Group(visible=False, elem_classes=["fa-attach-panel"]) as ocr_menu:
                    gr.HTML('<div class="fa-attach-title">添加内容</div>')
                    with gr.Column(elem_classes=["fa-attach-list"]):
                        photo_file = gr.UploadButton(
                            label="拍照识别",
                            file_types=["image"],
                            interactive=True,
                            elem_classes=["fa-attach-item", "fa-item-photo"],
                        )
                        album_file = gr.UploadButton(
                            label="相册识别",
                            file_types=["image"],
                            interactive=True,
                            elem_classes=["fa-attach-item", "fa-item-album"],
                        )
                        excel_file = gr.UploadButton(
                            label="Excel 导入",
                            file_types=[".xlsx"],
                            elem_classes=["fa-attach-item", "fa-item-excel"],
                        )
                    with gr.Row(elem_classes=["fa-attach-foot"]):
                        gr.HTML(
                            '<span class="fa-attach-note">.xlsx 首张表。首行填写日期、金额，可加类别、商户、备注。</span>'
                        )
                        clear_btn = gr.Button(
                            "清空对话与草稿",
                            elem_classes=["fa-text-btn"],
                            min_width=0,
                            scale=0,
                        )

        with gr.Column(scale=0, min_width=364, elem_classes=["fa-confirm-col", "ledger-draft"]):
            gr.HTML(c.section_head("草稿确认卡", "确认后才会入库"))
            draft_area = gr.HTML(c.draft_card_placeholder())
            with gr.Group(visible=False, elem_classes=["fa-draft-body"]) as draft_form:
                amount_in = gr.Number(label="金额 (¥)", precision=2, minimum=0)
                category_in = gr.Dropdown(
                    choices=_category_choices(),  # GET /categories 优先（P0-2），未连通时本地枚举兜底
                    label="类别",
                    interactive=True,
                )
                merchant_in = gr.Textbox(label="商户（可空）")
                occurred_in = gr.Textbox(label="消费时间（YYYY-MM-DD）", placeholder="2026-11-16", elem_classes=["fa-date-input"], elem_id="draft-date-input")
                note_in = gr.Textbox(label="备注（可空）")
                with gr.Row(elem_classes=["fa-toolbar"]):
                    confirm_btn = gr.Button(
                        "确认入库", variant="primary", scale=2,
                        elem_classes=["fa-primary-cta"],
                    )
                    discard_btn = gr.Button("放弃草稿", variant="stop", scale=1)

            with gr.Group(visible=False) as ocr_panel:
                gr.HTML(c.section_head("附件草稿", "可逐行修改后勾选入库"))
                ocr_count = gr.HTML("")  # P2-1：动态计数「共 X 笔，已选 Y 笔」
                ocr_info = gr.HTML(c.empty_state("尚未识别小票", "上传图片后将自动识别。"))
                ocr_choices = gr.CheckboxGroup(
                    label="选择要入库的条目", choices=[], value=[],
                    elem_id="ocr-choices",
                )
                ocr_edit_table = gr.Dataframe(
                    headers=_OCR_HEADERS,
                    datatype=["str", "number", "str", "str", "str", "str", "str"],
                    value=[],
                    interactive=True,
                    wrap=True,
                    row_count=0,
                    label="逐行修改（按草稿 ID 对应）",
                    elem_id="ocr-edit-table",
                    elem_classes=["fa-ocr-edit-table"],
                )
                ocr_amount_option = gr.Dropdown(
                    choices=[], value=None, label="AA / 垫付口径",
                    visible=False, elem_id="ocr-amount-option",
                )
                with gr.Row(elem_classes=["fa-toolbar"]):
                    ocr_confirm_btn = gr.Button(
                        "入库所选", variant="primary", scale=2,
                        elem_classes=["fa-primary-cta"], elem_id="ocr-confirm-btn",
                    )
                    ocr_retry_btn = gr.Button(
                        "重试失败项", variant="secondary", scale=1,
                        visible=False, elem_id="ocr-retry-btn",
                    )
                    ocr_discard_btn = gr.Button("放弃附件草稿", variant="stop", scale=1)

            with gr.Group(visible=False, elem_classes=["fa-analysis-panel"]) as analysis_panel:
                gr.HTML(c.section_head("消费差异分析", "同期 / 整月可切换"))
                analysis_area = gr.HTML(c.analysis_card(None))
                with gr.Row(elem_classes=["fa-analysis-toolbar"]):
                    analysis_mode = gr.Radio(
                        choices=[("同期", "same_period"), ("整月", "full_month")],
                        value="same_period", label="比较口径",
                        elem_id="analysis-mode",
                    )
                    analysis_category = gr.Dropdown(
                        choices=[_ALL] + list(CATEGORIES), value=_ALL, label="类别",
                        elem_id="analysis-category",
                    )
                with gr.Row(elem_classes=["fa-analysis-toolbar"]):
                    analysis_merchant = gr.Dropdown(
                        choices=[_ALL], value=_ALL, label="展开商户",
                        elem_id="analysis-merchant",
                    )
                    analysis_refresh_btn = gr.Button(
                        "重新分析", variant="secondary", scale=0,
                        elem_id="analysis-refresh-btn",
                    )
                analysis_evidence = gr.HTML(c.analysis_evidence_card(None))
                analysis_merchant_id = gr.Textbox("", visible=False, elem_id="analysis-merchant-id")
                analysis_merchant_trigger = gr.Button("", visible=False, elem_id="analysis-merchant-trigger")
                analysis_record_id = gr.Textbox("", visible=False, elem_id="analysis-record-id")
                analysis_record_trigger = gr.Button("", visible=False, elem_id="analysis-record-trigger")

            today_overview = gr.HTML(c.today_overview_skeleton(), elem_classes=["fa-today-slot"])

    # ---------------- 事件绑定 ----------------
    for button, example in zip(example_buttons, ("打车32块", "吃饭18块", "买菜50块", "买书50块", "这个月花了多少")):
        button.click(lambda value=example: value, inputs=None, outputs=[text_input])

    respond_inputs = [text_input, chatbot, session_state, draft_state, analysis_state]
    analysis_ui_outputs = [
        analysis_state, analysis_area, analysis_panel, analysis_evidence,
        analysis_mode, analysis_category, analysis_merchant,
    ]
    respond_outputs = [
        chatbot,
        text_input,
        session_state,
        draft_state,
        draft_area,
        draft_form,
        amount_in,
        category_in,
        merchant_in,
        occurred_in,
        note_in,
        *analysis_ui_outputs,
    ]
    send_btn.click(respond, inputs=respond_inputs, outputs=respond_outputs)
    text_input.submit(respond, inputs=respond_inputs, outputs=respond_outputs)
    compare_btn.click(
        respond_to_compare_shortcut,
        inputs=[chatbot, session_state, draft_state],
        outputs=respond_outputs,
    )
    template_use_btn.click(
        apply_template_click,
        inputs=[template_dd, chatbot, session_state, draft_state, analysis_state],
        outputs=respond_outputs,
    )
    template_refresh_btn.click(
        lambda: gr.update(choices=_template_choice_options()),
        inputs=None,
        outputs=[template_dd],
    )

    confirm_event = confirm_btn.click(
        confirm_record,
        inputs=[draft_state, amount_in, category_in, merchant_in, occurred_in, note_in, chatbot, session_state],
        outputs=[chatbot, draft_state, draft_area, draft_form],
    )
    discard_btn.click(discard_draft, inputs=[draft_state], outputs=[draft_state, draft_area, draft_form])

    ocr_outputs = [
        ocr_drafts_state, ocr_raw_state, ocr_info, ocr_choices, ocr_panel,
        ocr_edit_table, ocr_edit_state, ocr_options_state, ocr_engine_state,
        ocr_amount_option, ocr_retry_btn,
    ]
    ocr_event_outputs = [chatbot, *ocr_outputs]
    photo_file.upload(recognize_receipt_ui, inputs=[photo_file, chatbot], outputs=ocr_event_outputs)
    album_file.upload(recognize_receipt_ui, inputs=[album_file, chatbot], outputs=ocr_event_outputs)
    excel_file.upload(preview_excel_ui, inputs=[excel_file, chatbot], outputs=ocr_event_outputs)
    menu_inputs = [ocr_menu_state, ocr_menu_mode]
    menu_outputs = [voice_menu, ocr_menu, ocr_menu_mode, ocr_menu_state]
    voice_btn.click(open_attach_menu, inputs=menu_inputs, outputs=menu_outputs)
    # 复用 Gradio Audio 自带的 ❌ 清除按钮：点它清空录音的同时收起浮层
    voice_audio.clear(close_attach_menu, outputs=menu_outputs)
    # 录音结束自动转写：回填文本框 + 清空录音组件 + 收起浮层，等待用户确认发送
    voice_audio.change(
        transcribe_voice,
        inputs=[voice_audio, chatbot],
        outputs=[chatbot, text_input, voice_audio, *menu_outputs],
    )
    ocr_submit_outputs = [
        chatbot, ocr_drafts_state, ocr_raw_state, ocr_info, ocr_choices,
        ocr_panel, ocr_edit_table, ocr_edit_state, ocr_retry_btn,
    ]
    ocr_submit_inputs = [
        ocr_choices, ocr_drafts_state, ocr_raw_state, chatbot,
        ocr_edit_state, ocr_edit_table, ocr_engine_state,
    ]
    ocr_confirm_event = ocr_confirm_btn.click(
        submit_ocr_rows, inputs=ocr_submit_inputs, outputs=ocr_submit_outputs,
    )
    ocr_retry_event = ocr_retry_btn.click(
        lambda selected, drafts, raw, chat, edits, rows, engine: submit_ocr_rows(
            selected, drafts, raw, chat, edits, rows, engine, retry=True
        ),
        inputs=ocr_submit_inputs, outputs=ocr_submit_outputs,
    )
    ocr_amount_option.change(
        choose_ocr_option,
        inputs=[ocr_amount_option, ocr_drafts_state, ocr_edit_state, ocr_edit_table, ocr_engine_state],
        outputs=[ocr_edit_table, ocr_edit_state, ocr_info],
    )
    # P2-1：勾选变化 → 更新折叠计数
    ocr_choices.change(
        update_ocr_count,
        inputs=[ocr_choices, ocr_drafts_state],
        outputs=[ocr_count],
    )
    ocr_discard_btn.click(discard_ocr, outputs=[ocr_count, *ocr_outputs])

    # 消费差异分析：同期/整月切换与类别切换都会重新查询，日期范围随卡片回显。
    analysis_mode.change(
        switch_analysis_mode,
        inputs=[analysis_mode, analysis_state], outputs=analysis_ui_outputs,
    )
    analysis_category.change(
        switch_analysis_category,
        inputs=[analysis_category, analysis_state], outputs=analysis_ui_outputs,
    )
    analysis_refresh_btn.click(
        refresh_analysis,
        inputs=[analysis_mode, analysis_category, analysis_state], outputs=analysis_ui_outputs,
    )
    analysis_merchant.change(
        select_analysis_merchant,
        inputs=[analysis_merchant, analysis_state], outputs=[analysis_evidence],
    )
    analysis_merchant_trigger.click(
        trigger_analysis_merchant,
        inputs=[analysis_merchant_id, analysis_state],
        outputs=[analysis_evidence, analysis_merchant],
    )
    analysis_record_trigger.click(
        fn=None, inputs=[analysis_record_id], outputs=None,
        js=OPEN_ANALYSIS_RECORD_JS,
    )

    plus_btn.click(toggle_ocr_menu, inputs=menu_inputs, outputs=menu_outputs)
    clear_btn.click(
        reset_full,
        outputs=[*respond_outputs, *ocr_outputs, voice_menu, ocr_menu, ocr_menu_mode, ocr_menu_state],
    )

    return {
        "chatbot": chatbot,
        "text_input": text_input,
        "send_btn": send_btn,
        "ocr_file": album_file,
        "photo_file": photo_file,
        "album_file": album_file,
        "ocr_menu": ocr_menu,
        "voice_btn": voice_btn,
        "voice_audio": voice_audio,
        "ocr_choices": ocr_choices,
        "ocr_confirm_btn": ocr_confirm_btn,
        "ocr_discard_btn": ocr_discard_btn,
        "clear_btn": clear_btn,
        "draft_area": draft_area,
        "today_overview": today_overview,
        "draft_form": draft_form,
        "confirm_btn": confirm_btn,
        "confirm_event": confirm_event,
        "ocr_confirm_event": ocr_confirm_event,
        "ocr_retry_event": ocr_retry_event,
        "discard_btn": discard_btn,
        "session_state": session_state,
        "draft_state": draft_state,
        "analysis_state": analysis_state,
        "analysis_panel": analysis_panel,
        "analysis_area": analysis_area,
        "analysis_evidence": analysis_evidence,
        "analysis_mode": analysis_mode,
        "analysis_category": analysis_category,
        "analysis_merchant": analysis_merchant,
        "ocr_drafts_state": ocr_drafts_state,
        "ocr_raw_state": ocr_raw_state,
        "ocr_edit_table": ocr_edit_table,
        "ocr_edit_state": ocr_edit_state,
        "ocr_options_state": ocr_options_state,
        "ocr_amount_option": ocr_amount_option,
        "ocr_retry_btn": ocr_retry_btn,
    }
