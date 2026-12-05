from html import escape
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'frontend'))
from ui import alerts, cards
from ui.tabs import records_tab


@pytest.mark.parametrize('field', ['merchant', 'note', 'occurred_at'])
def test_draft_fields_render_as_text(field):
    attack = '<img src=x onerror=alert(1)>'
    html = cards.draft_card({'fields': {field: attack}})
    assert attack not in html
    assert escape(attack) in html


def test_error_tip_escapes_server_content():
    attack = '<img src=x onerror=alert(1)>'
    assert attack not in cards.tip(attack, kind='error')
    assert escape(attack) in cards.tip(attack, kind='error')


@pytest.mark.parametrize('start,end', [('2026-02-30',''), ('2026-12-03','2026-11-01')])
def test_invalid_date_range_never_fetches(monkeypatch, start, end):
    def unexpected(*args, **kwargs):
        pytest.fail('Invalid date range reached API')
    monkeypatch.setattr(records_tab, '_fetch', unexpected)
    result = records_tab.search_records(start, end, '全部', 10, 1)
    assert 'is-error' in result[2]


def test_record_action_outputs_are_unique(monkeypatch):
    import gradio as gr
    with gr.Blocks() as demo:
        records_tab.build_records_tab()
    for event in demo.config['dependencies']:
        outputs = event['outputs']
        assert len(outputs) == len(set(outputs)), 'action feedback must not be overwritten by list refresh'

@pytest.mark.parametrize('ratio,expected', [(0.6,'ok'), (0.79,'ok'), (0.8,'warning'), (0.99,'warning'), (1.0,'over')])
def test_sidebar_budget_thresholds_match_budget_center(ratio, expected):
    assert cards.pressure_tier(ratio) == expected

@pytest.mark.parametrize('amount', ['bad', float('nan'), float('inf'), -1, 0])
def test_budget_invalid_amount_does_not_call_api(monkeypatch, amount):
    from ui.tabs import budget_tab
    def unexpected(*args, **kwargs):
        pytest.fail('Invalid amount reached API')
    monkeypatch.setattr(budget_tab.api, 'save_budget', unexpected)
    status, month = budget_tab._save_budget('2026-12', '餐饮', amount)
    assert 'is-error' in status
    assert month is None


def test_new_browser_sessions_do_not_share_conversation(monkeypatch):
    import gradio as gr
    from ui.tabs import chat_tab
    monkeypatch.setattr(chat_tab.api, 'list_categories', lambda: ['餐饮'])
    monkeypatch.setattr(chat_tab.api, 'agent_chat', lambda message, session_id: {
        'intent': 'query', 'reply': '查询完成', 'table': [], 'draft': None,
    })
    with gr.Blocks():
        components = chat_tab.build_chat_tab()
    initial = components['session_state'].value
    first = chat_tab.respond('查一下', [], initial, None)
    second = chat_tab.respond('查一下', [], initial, None)
    assert first[2] != second[2]
    continued = chat_tab.respond('继续', first[0], first[2], None)
    assert continued[2] == first[2]


@pytest.mark.parametrize("category,expected_category", [("餐饮", "餐饮"), (None, "全部"), ("订阅", "订阅")])
def test_budget_alert_opens_its_own_month(monkeypatch, category, expected_category):
    import gradio as gr

    item = {
        "id": 3, "type": "budget_over", "level": "danger",
        "category": category, "data": {"month": "2028-02"},
    }
    assert "查看明细" in alerts.banner_html([item])
    assert "查看明细" not in alerts.banner_html([{**item, "type": "anomaly"}])

    def fetch(start, end, selected, page, size, show_deleted):
        assert (start, end, selected, page, size, show_deleted) == (
            "2028-02-01", "2028-02-29", expected_category, 1, 20, False,
        )
        return {"items": [], "page": 1, "pages": 1, "total": 0}, ""

    monkeypatch.setattr(records_tab, "_fetch", fetch)
    monkeypatch.setattr(records_tab.api, "list_custom_categories", lambda: ["订阅"])
    with gr.Blocks():
        handles = records_tab.build_records_tab()
    result = handles["open_filtered"](*alerts.budget_records_filter(item), 20)
    assert result[:2] == ("2028-02-01", "2028-02-29")
    assert (result[2].get("value") if isinstance(result[2], dict) else result[2]) == expected_category
    assert result[6] == 1
    assert len(result) == len(handles["open_filtered_outputs"])


def test_compare_shortcut_runs_dining_comparison(monkeypatch):
    from ui.tabs import chat_tab

    def compare(**kwargs):
        assert kwargs["category"] == "餐饮"
        assert kwargs["mode"] == "same_period"
        assert kwargs["month"] == ""
        return {"category": "餐饮", "mode": "same_period", "difference": 20}

    monkeypatch.setattr(chat_tab.api, "analysis_compare", compare)
    result = chat_tab.respond_to_compare_shortcut([], "local-session", None)
    assert result[0][0]["content"].startswith("本月餐饮比上月多花了多少？")
    assert "20.00" in result[0][-1]["content"]
    assert "value" not in result[1]


def test_ocr_normalization_preserves_aa_candidates():
    import api
    draft = {'draft_id': 'aa', 'fields': {'amount':100}, 'amount_options':[
        {'label':'本人承担 33.33 元','amount':33.33,'meaning':'三人AA，余分单独确认'}
    ]}
    normalized = api.normalize_draft(draft)
    assert normalized.get('amount_options') == draft['amount_options']
