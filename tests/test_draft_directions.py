"""T3：归一化放开四方向 + 草稿不确定提醒 + commit 写入新字段。"""
from app.adapters.parser import normalize_many
from app.services import draft
from db import dao


def test_normalize_many_keeps_all_directions_and_fields():
    items = [
        {"amount": 22.76, "direction": "expense", "status": "completed",
         "category": "餐饮", "merchant": "某某餐厅", "account": "零钱", "occurred_at": "2026-11-20 19:26"},
        {"amount": 22.76, "direction": "income", "status": "completed",
         "merchant": "微信红包", "occurred_at": "2026-11-18 20:32"},
        {"amount": 55.0, "direction": "refund", "status": "refunded",
         "merchant": "淘宝某店", "occurred_at": "2026-11-19 10:00"},
        {"amount": 39.9, "direction": "expense", "status": "pending",
         "merchant": "快餐", "occurred_at": "2026-11-21 12:00"},
    ]
    out = normalize_many(items)
    assert len(out) == 4
    by_dir = {f["direction"]: f for f in out if f.get("direction") != "expense"}
    assert by_dir["income"]["category"] == "收入"
    assert by_dir["refund"]["category"] == "退款"
    assert by_dir["refund"]["status"] == "refunded"
    # 支出行的 account 透传
    assert out[0]["account"] == "零钱"
    # pending 行保留 status，方向仍是支出
    pending = next(f for f in out if f.get("status") == "pending")
    assert pending["direction"] == "expense"


def test_normalize_many_coerces_chinese_aliases():
    out = normalize_many([{"amount": 10, "direction": "退款", "status": "待使用", "occurred_at": "2026-11-01"}])
    assert out[0]["direction"] == "refund"
    assert out[0]["status"] == "pending"


def test_normalize_many_backward_compat_without_direction():
    # 旧输出不带 direction：不附加新键，category 走原归一化口径
    out = normalize_many([{"amount": 5}])
    assert "direction" not in out[0]
    assert "status" not in out[0]
    assert out[0]["category"] == "其他"


def test_uncertain_draft_gets_notice_and_low_confidence():
    pending = draft.build_draft_from_fields({
        "amount": 39.9, "category": "餐饮", "occurred_at": "2026-11-21",
        "direction": "expense", "status": "pending", "account": "抖音",
    })
    assert pending["notice"]
    assert pending["confidence"] < 0.7
    assert pending["fields"]["status"] == "pending"
    assert pending["fields"]["account"] == "抖音"

    refund = draft.build_draft_from_fields({
        "amount": 55, "category": "购物", "occurred_at": "2026-11-19",
        "direction": "refund", "status": "refunded",
    })
    assert refund["notice"]
    assert refund["confidence"] < 0.7
    assert "退款" in refund["notice"]

    normal = draft.build_draft_from_fields({
        "amount": 25.5, "category": "餐饮", "occurred_at": "2026-11-20",
        "direction": "expense", "status": "completed",
    })
    assert normal["notice"] is None
    assert normal["confidence"] == 0.9


def test_commit_draft_persists_direction_status_account(api, conn):
    fields = {
        "amount": 22.76, "category": "餐饮", "merchant": "微信红包", "occurred_at": "2026-11-18 20:32",
        "direction": "income", "status": "completed", "account": "零钱", "note": "收到红包",
    }
    rid = draft.commit_draft(conn, fields, raw_text="收到红包22.76", source="ocr")
    rec = dao.get_record(conn, rid)
    assert rec["direction"] == "income"
    assert rec["category"] == "收入"
    assert rec["status"] == "completed"
    assert rec["account"] == "零钱"
    assert rec["amount_cents"] == 2276
