"""T4：统计口径 —— 消费只算 expense、退款冲减净支出、收入/软删除不计入。"""
from db import dao

UID = "demo_user"


def _insert(conn, *, amount, category="其他", occurred_at, direction="expense",
            status="completed", refund_of=None):
    rec = dao.from_slot_json({
        "amount": amount, "category": category, "occurred_at": occurred_at,
        "direction": direction, "status": status, "refund_of": refund_of,
    })
    rec["category"] = category  # 保留原始类别标签（含 收入/退款/转账 等 meta）
    return dao.add_record(conn, rec, user_id=UID, confirmed=1)


def test_summary_expense_only_with_refund_net(api, conn):
    eid = _insert(conn, amount=399, category="购物", occurred_at="2026-11-10 10:00")
    # 关联原账的退款 → 冲减净支出
    _insert(conn, amount=100, category="购物", occurred_at="2026-11-12 10:00",
            direction="refund", status="refunded", refund_of=eid)
    # 未关联原账的退款 → 不冲减（避免错减）
    _insert(conn, amount=30, category="购物", occurred_at="2026-11-13 10:00",
            direction="refund", status="refunded", refund_of=None)
    # 收入 → 不计入消费
    _insert(conn, amount=50, category="收入", occurred_at="2026-11-15 10:00", direction="income")
    # 软删除的支出 → 不计入
    did = _insert(conn, amount=20, category="餐饮", occurred_at="2026-11-18 10:00")
    assert dao.soft_delete_record(conn, did, user_id=UID)

    s = api.get("/api/v1/stats/summary", params={"month": "2026-11"}).json()["data"]
    assert s["total"] == 399          # 毛支出
    assert s["refunded"] == 100       # 已退（仅关联原账）
    assert s["net"] == 299            # 净支出 = 399 - 100
    assert s["count"] == 1            # 仅 399 这笔未删除支出


def test_by_category_refund_offset(api, conn):
    eid = _insert(conn, amount=399, category="购物", occurred_at="2026-11-10 10:00")
    _insert(conn, amount=100, category="购物", occurred_at="2026-11-12 10:00",
            direction="refund", status="refunded", refund_of=eid)

    bc = api.get("/api/v1/stats/by-category", params={"month": "2026-11"}).json()["data"]
    shop = next(i for i in bc["items"] if i["category"] == "购物")
    assert shop["total"] == 399
    assert shop["refunded"] == 100
    assert shop["net"] == 299
    assert bc["refunded"] == 100
    assert bc["net"] == 299


def test_refund_offsets_direct(api, conn):
    eid = _insert(conn, amount=399, category="购物", occurred_at="2026-11-10 10:00")
    _insert(conn, amount=100, category="购物", occurred_at="2026-11-12 10:00",
            direction="refund", refund_of=eid)
    # 原账被软删后，对应退款也不再冲减
    dao.soft_delete_record(conn, eid, user_id=UID)
    by_cat, total = dao.refund_offsets(conn, start="2026-11-01", end="2026-12-01", user_id=UID)
    assert by_cat == {}
    assert total == 0
