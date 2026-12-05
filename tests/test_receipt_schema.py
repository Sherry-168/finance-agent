"""T2：识别层 prompt / schema 升级的单元测试。

断言：
- _parse_body 会把 direction / status / account 原样透传，不丢字段；
- _PROMPT 明确支持小票 / 支付记录 / 电商订单三类图，并要求 direction/status；
- 离线 mock 样例覆盖退款与待使用方向，便于离线演示不确定账单提醒。
"""
from app.adapters import receipt


def test_parse_body_passes_through_direction_status_account():
    payload = {
        "raw_text": "微信账单",
        "items": [
            {
                "amount": 22.76,
                "direction": "expense",
                "status": "completed",
                "category": "餐饮",
                "merchant": "某某餐厅",
                "account": "零钱",
                "occurred_at": "2026-11-20 19:26",
                "note": None,
            },
            {
                "amount": 55.0,
                "direction": "refund",
                "status": "refunded",
                "category": "购物",
                "merchant": "淘宝某店",
                "account": "支付宝",
                "occurred_at": "2026-11-19 10:00",
                "note": "退款成功",
            },
        ],
    }
    raw_text, items = receipt._parse_body(payload)
    assert raw_text == "微信账单"
    assert len(items) == 2
    assert items[0]["direction"] == "expense"
    assert items[0]["status"] == "completed"
    assert items[0]["account"] == "零钱"
    assert items[1]["direction"] == "refund"
    assert items[1]["status"] == "refunded"
    # 不应丢失任何原始字段
    assert items[0]["amount"] == 22.76
    assert items[0]["occurred_at"] == "2026-11-20 19:26"


def test_parse_body_accepts_top_level_list():
    # Dify / 某些工作流可能直接返回数组，_parse_body 也要透传新字段
    payload = [{"amount": 39.9, "direction": "expense", "status": "pending", "note": "待使用"}]
    _, items = receipt._parse_body(payload)
    assert items[0]["direction"] == "expense"
    assert items[0]["status"] == "pending"


def test_prompt_supports_three_image_types_and_new_fields():
    p = receipt._PROMPT
    assert "小票" in p
    assert "支付记录" in p
    assert "电商" in p or "订单列表" in p
    # 新 schema 字段必须出现在 prompt 里
    assert "direction" in p
    assert "status" in p
    assert "account" in p
    # 不再只自称「小票识别器」
    assert "账单识别器" in p


def test_mock_items_cover_refund_and_pending_for_offline_demo():
    directions = {item.get("direction") for item in receipt._MOCK_ITEMS}
    statuses = {item.get("status") for item in receipt._MOCK_ITEMS}
    assert "refund" in directions
    assert "pending" in statuses
    # 所有 mock 条目都带方向，保证离线演示也走新口径
    assert all(item.get("direction") for item in receipt._MOCK_ITEMS)
