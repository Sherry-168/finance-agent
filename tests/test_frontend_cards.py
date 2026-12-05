"""T5：前端确认卡 / 多笔卡 / 明细列表渲染方向、状态与不确定提醒（TR-5.1）。

纯函数断言，不启动服务：draft_card / ocr_drafts_card 返回的 HTML 必须包含
direction / status / notice 文案；明细列表 _rows 必须带方向标签列。
"""
import os
import sys

_FRONTEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
if _FRONTEND not in sys.path:
    sys.path.insert(0, _FRONTEND)

from ui import cards  # noqa: E402
from ui.cards import draft_card, ocr_drafts_card, direction_badge, status_chip  # noqa: E402


def test_direction_badge_labels():
    assert "退款" in direction_badge("refund")
    assert "收入" in direction_badge("income")
    assert "支出" in direction_badge(None)  # 缺省支出


def test_draft_card_renders_direction_status_account_notice():
    draft = {
        "fields": {
            "amount": 39.9, "category": "餐饮", "merchant": "快餐",
            "occurred_at": "2026-11-21 12:00", "direction": "expense",
            "status": "pending", "account": "抖音",
        },
        "confidence": 0.55, "missing_fields": [],
        "notice": "这笔状态为「待使用/待处理」，请确认是否按此入账。",
    }
    html = draft_card(draft)
    assert "支出" in html                       # 方向
    assert "待使用" in html                     # 状态 chip
    assert "账户" in html and "抖音" in html    # 账户
    assert "fa-notice" in html                  # 提醒横幅 class
    assert "请确认是否按此入账" in html          # 提醒文案
    # completed 的支出不应出现「状态」行
    normal = draft_card({"fields": {"amount": 10, "category": "餐饮",
                                    "occurred_at": "2026-11-01", "direction": "expense",
                                    "status": "completed"}, "confidence": 0.9, "missing_fields": []})
    assert "待使用" not in normal


def test_ocr_drafts_card_renders_direction_and_confirmation_hint():
    drafts = [
        {"fields": {"amount": 25.5, "category": "餐饮", "merchant": "瑞幸",
                    "occurred_at": "2026-11-28 14:30", "direction": "expense",
                    "status": "completed"}, "confidence": 0.9, "missing_fields": []},
        {"fields": {"amount": 55, "category": "购物", "merchant": "淘宝",
                    "occurred_at": "2026-11-27 10:05", "direction": "refund",
                    "status": "refunded"}, "confidence": 0.55, "missing_fields": [],
         "notice": "这是一笔退款，请确认是否按此入账。"},
    ]
    html = ocr_drafts_card(drafts)
    assert "账单草稿" in html       # 标题不再只写「小票」
    assert "退款" in html           # 方向 badge
    assert "已退款" in html         # 状态 chip
    assert "需确认" in html         # 不确定标记
    assert "逐笔核对" in html       # 顶部提醒


def test_records_list_row_includes_direction_tag():
    """明细列表 _rows 必须为每条记录渲染方向标签列。"""
    from ui.tabs import records_tab  # 延迟导入，避免收集期加载 gradio 失败影响其他用例

    rows = records_tab._rows([{
        "id": 1, "amount": 50, "category": "购物", "merchant": "淘宝",
        "occurred_at": "2026-11-01 10:00", "note": "", "source": "ocr",
        "confirmed": 1, "direction": "refund",
    }])
    assert len(rows) == 1
    assert any("退款" in str(cell) for cell in rows[0])  # 方向标签在某一列
