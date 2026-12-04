"""前端交互逻辑测试：查账分流、表格渲染、预算清单与 OCR 勾选入库。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))

import api  # noqa: E402
from ui import cards as c  # noqa: E402
from ui import chat as chatui  # noqa: E402
from ui.tabs import budget_tab, chat_tab  # noqa: E402


def test_query_intent_routes_to_answer_text(monkeypatch):
    # 意图判断已交后端；前端词表删除，仅降级态用极简疑问语气识别。
    assert not hasattr(chat_tab, "_QUERY_KEYWORDS"), "前端不应再维护查账词表"
    assert chat_tab._looks_like_question("昨天打车32块") is False
    assert chat_tab._looks_like_question("我上个月吃饭花了多少？") is True

    def fake_query(question, session_id):
        assert "多少" in question
        return {
            "slots": {},
            "answer_text": "你 11 月餐饮共支出 ¥128.50，共 3 笔。",
            "table": [{"category": "餐饮", "total": 128.5, "count": 3}],
        }

    monkeypatch.setattr(api, "query", fake_query)
    # 统一 Agent 未就绪时退回旧查账接口；这样测试不依赖本地是否启动了后端。
    monkeypatch.setattr(
        api, "agent_chat",
        lambda *args, **kwargs: (_ for _ in ()).throw(api.ApiError("unavailable", 1002)),
    )
    result = chat_tab.respond("我这个月吃饭花了多少？", [], "s_test", None)
    history = result[0]
    assert history[-1]["role"] == "assistant"
    assert "¥128.50" in history[-1]["content"]
    assert "| 类别 | 金额 | 笔数 |" in history[-1]["content"]
    assert result[3] is None  # 查账不应改动记账草稿


def test_query_table_markdown_uses_backend_numbers():
    markdown = chatui.query_table_markdown(
        [{"category": "餐饮", "total": 1286.5, "count": 42}]
    )
    category_cell, amount, count = markdown.splitlines()[-1][2:-2].split(" | ")
    assert "category_food.jpg" in category_cell and category_cell.endswith("餐饮</span>")
    assert (amount, count) == ("¥1,286.50", "42")


def test_query_table_markdown_displays_merchant_as_text():
    markdown = chatui.query_table_markdown(
        [{"merchant": "餐饮", "total": 1286.5, "count": 42}]
    )
    assert markdown.splitlines()[0] == "| 商户 | 金额 | 笔数 |"
    assert markdown.splitlines()[-1] == "| 餐饮 | ¥1,286.50 | 42 |"


def test_budget_list_uses_get_budgets(monkeypatch):
    monkeypatch.setattr(
        api,
        "list_budgets",
        lambda month: {"items": [{"id": 7, "month": month, "category": "餐饮", "amount": 1500.0}]},
    )
    html = budget_tab.load_budgets("2026-11")[0]
    assert "GET /budgets" in html
    assert "¥1,500.00" in html
    assert "餐饮" in html


def test_ocr_multi_draft_selection(monkeypatch):
    drafts = [
        {
            "draft_id": "d_1",
            "fields": {
                "amount": 45.5, "category": "餐饮", "merchant": "瑞幸咖啡",
                "occurred_at": "2026-11-18", "note": None,
            },
            "confidence": 0.88, "missing_fields": [], "clarify_question": None,
        },
        {
            "draft_id": "d_2",
            "fields": {
                "amount": 12.0, "category": "交通", "merchant": "地铁",
                "occurred_at": "2026-11-18", "note": None,
            },
            "confidence": 0.86, "missing_fields": [], "clarify_question": None,
        },
    ]
    monkeypatch.setattr(
        api,
        "ocr_receipt",
        lambda path: {"drafts": drafts, "ocr_engine": "mock", "raw_text": "瑞幸 45.5 / 地铁 12"},
    )
    history, parsed, raw_text, card, choices, panel = chat_tab.recognize_receipt("receipt.png", [])
    assert len(parsed) == 2
    assert "瑞幸咖啡" in card
    assert len(choices["value"]) == 2
    assert panel["visible"] is True

    created: list[dict] = []

    def fake_create(payload):
        created.append(payload)
        return {"id": 100 + len(created)}

    monkeypatch.setattr(api, "create_record", fake_create)
    result = chat_tab.confirm_ocr(choices["value"][:1], parsed, raw_text, history)
    assert len(created) == 1
    assert created[0]["source"] == "ocr"
    assert created[0]["amount"] == 45.5
    assert "小票已入库 1 笔" in result[0][-1]["content"]
    assert result[4]["visible"] is False


def _three_drafts():
    """构造验收用三笔草稿：首笔 328 元，第三笔带 AA / 垫付候选。"""
    today = "2026-12-02"
    return [
        {
            "draft_id": "d_1",
            "fields": {"amount": 328.0, "category": "餐饮", "merchant": "瑞幸咖啡",
                       "occurred_at": today, "note": None},
            "confidence": 0.9, "missing_fields": [], "clarify_question": None,
        },
        {
            "draft_id": "d_2",
            "fields": {"amount": 12.0, "category": "交通", "merchant": "地铁",
                       "occurred_at": today, "note": None},
            "confidence": 0.9, "missing_fields": [], "clarify_question": None,
        },
        {
            "draft_id": "d_3",
            "fields": {"amount": 56.0, "category": "购物", "merchant": "永辉超市",
                       "occurred_at": today, "note": "两人平摊"},
            "confidence": 0.8, "missing_fields": [], "clarify_question": None,
            "amount_options": [
                {"label": "实付 56.00 元", "amount": 56.0, "meaning": "实际垫付"},
                {"label": "本人承担 28.00 元", "amount": 28.0, "meaning": "AA 平摊"},
            ],
        },
    ]


def test_ocr_editable_amount_and_status_lock(monkeypatch):
    """验收：把 328 元改成 32.80 元；第三行失败后重试，前三行流水号各不相同。"""
    drafts = _three_drafts()
    edits = chat_tab._edits_from_drafts(drafts)
    rows = chat_tab._edits_to_rows(drafts, edits)
    # 用户把首行金额从 328 改成 32.80
    rows[0][1] = 32.80

    call_count = {"n": 0}

    def fake_create(payload):
        call_count["n"] += 1
        # 第三行第一次提交失败，重试成功
        if payload["draft_id"] == "d_3" and call_count["n"] == 3:
            raise api.ApiError("模拟第三行失败", 5001)
        return {"id": 200 + call_count["n"], "confirmed": 1}

    monkeypatch.setattr(api, "create_record", fake_create)

    selected = ["1. 瑞幸咖啡 · ¥328.00", "2. 地铁 · ¥12.00", "3. 永辉超市 · ¥56.00"]
    history, edits, saved, failed, notices = chat_tab._submit_ocr(
        selected, drafts, "小票原文", [], edits, rows
    )
    assert edits["d_1"]["fields"]["amount"] == 32.80
    assert len(saved) == 2
    assert len(failed) == 1
    assert edits["d_1"]["status"] == "success"
    assert edits["d_3"]["status"] == "failed"

    # 重试：只提交失败行，已成功行不再重复提交（流水号锁定）
    before = call_count["n"]
    history, edits, saved2, failed2, _ = chat_tab._submit_ocr(
        selected, drafts, "小票原文", history, edits,
        chat_tab._edits_to_rows(drafts, edits), retry=True,
    )
    assert call_count["n"] == before + 1, "重试应只提交失败的一行"
    assert not failed2
    ids = [edits[d]["record_id"] for d in ("d_1", "d_2", "d_3")]
    assert all(ids), f"三行都应有流水号: {ids}"
    assert len(set(ids)) == 3, f"流水号应各不相同: {ids}"


def test_ocr_aa_option_changes_amount_only():
    """验收：AA / 垫付候选只改对应草稿行的金额，候选值来自后端。"""
    drafts = _three_drafts()
    edits = chat_tab._edits_from_drafts(drafts)
    rows = chat_tab._edits_to_rows(drafts, edits)
    _, edits, _ = chat_tab.choose_ocr_option("d_3::1", drafts, edits, rows)
    assert edits["d_3"]["fields"]["amount"] == 28.0
    assert edits["d_3"]["option"] == "本人承担 28.00 元"
    assert edits["d_1"]["fields"]["amount"] == 328.0, "不应改动其他行"


def test_dataframe_merge_accepts_pandas_like():
    """回归：Gradio Dataframe 传 pandas.DataFrame 时不应抛真值歧义错误。"""
    class FakeDF:
        def to_numpy(self):
            class A:
                def tolist(self):
                    return [["d_1", 32.80, "瑞幸咖啡", "2026-12-02", "餐饮", "待入库", ""]]
            return A()

    drafts = _three_drafts()
    edits = chat_tab._merge_rows_into_edits(FakeDF(), drafts, chat_tab._edits_from_drafts(drafts))
    assert edits["d_1"]["fields"]["amount"] == 32.80


def test_ocr_mock_engine_visible_in_card():
    """后端要求：ocr_engine=mock 必须在界面上显式标注，且反复重绘不丢失。"""
    drafts = _three_drafts()
    edits = chat_tab._edits_from_drafts(drafts)
    card = c.ocr_edit_card(drafts, chat_tab._ocr_options(drafts), "mock", edits)
    assert "演示识别" in card and "mock" in card
    card2 = c.ocr_edit_card(drafts, chat_tab._ocr_options(drafts), "", edits)
    assert "演示识别" not in card2, "真实引擎不应标注 mock"


def test_replay_alerts_api(monkeypatch):
    """后端要求：POST /alerts/replay 重播横幅，前端有封装且演示模式可降级。"""
    assert hasattr(api, "replay_alerts"), "api.py 缺少 replay_alerts 封装"
    calls = []
    monkeypatch.setattr(api, "request", lambda *a, **k: calls.append((a, k)) or {"replayed": 2})
    result = api.replay_alerts()
    assert result["replayed"] == 2
    assert calls[0][0] == ("POST", "/alerts/replay")


def test_agent_chat_query_intent_does_not_need_keywords(monkeypatch):
    """后端要求：查账意图由 /agent/chat 判定，前端无词表也能渲染 reply+table。"""
    monkeypatch.setattr(
        api, "agent_chat",
        lambda message, session_id: {
            "intent": "query", "reply": "你 11 月餐饮花了 ¥128.50，共 3 笔。",
            "table": [{"category": "餐饮", "total": 128.5, "count": 3}],
            "draft": None, "alerts": [], "session_id": session_id,
        },
    )
    # 这句不含任何疑问语气，旧词表也不会命中；只有后端 intent 能识别为查账
    result = chat_tab.respond("帮我看看最近消费", [], "s_agent", None)
    content = result[0][-1]["content"]
    assert "¥128.50" in content
    assert "| 类别 | 金额 | 笔数 |" in content
    assert result[3] is None, "查账不应生成记账草稿"


def test_agent_chat_alert_renders_list(monkeypatch):
    """后端要求：intent=alert 渲染 reply，alerts 可渲染成列表。"""
    monkeypatch.setattr(
        api, "agent_chat",
        lambda message, session_id: {
            "intent": "alert", "reply": "有 1 条提醒。",
            "alerts": [{"id": 1, "title": "娱乐超支", "message": "娱乐已花 120 元"}],
            "draft": None, "table": [], "session_id": session_id,
        },
    )
    result = chat_tab.respond("有什么提醒", [], "s_agent", None)
    content = result[0][-1]["content"]
    assert "有 1 条提醒" in content
    assert "娱乐超支" in content
