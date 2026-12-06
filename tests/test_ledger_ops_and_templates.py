"""T13 账目动作 REST 端点 + T14 模板 CRUD / apply 测试。"""
from __future__ import annotations

import datetime as dt

import pytest

from db import dao

TODAY = dt.date.today()
NOW = TODAY.strftime("%Y-%m-%d %H:%M")
_LAST_MONTH = (TODAY.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m-%d") + " 12:00"


@pytest.fixture(autouse=True)
def _clean_templates(conn):
    conn.execute("DELETE FROM templates")
    conn.commit()


def _add(conn, **kw):
    base = {"amount_cents": 10000, "category": "餐饮", "merchant": "测试", "occurred_at": NOW}
    base.update(kw)
    return dao.add_record(conn, base)


# ---------------------------------------------------------------- 账目动作

def test_undo_then_restore(api, conn):
    rid = _add(conn, amount_cents=2500)

    r = api.post(f"/api/v1/records/{rid}/undo").json()
    assert r["data"]["deleted"] is True

    back = api.post(f"/api/v1/records/{rid}/restore").json()
    assert back["data"]["deleted"] is False
    assert dao.get_record(conn, rid, include_deleted=True)["deleted"] == 0


def test_list_deleted_filter_and_restore(api, conn):
    """GET /records?deleted=true 只列已撤销；恢复后该记录回到活动列表。"""
    active_id = _add(conn, amount_cents=1000, merchant="未撤销")
    deleted_id = _add(conn, amount_cents=2000, merchant="已撤销")
    api.post(f"/api/v1/records/{deleted_id}/undo")

    default_page = api.get("/api/v1/records").json()["data"]
    default_ids = {it["id"] for it in default_page["items"]}
    assert active_id in default_ids
    assert deleted_id not in default_ids
    assert all(it.get("deleted") is False for it in default_page["items"])

    deleted_page = api.get("/api/v1/records", params={"deleted": "true"}).json()["data"]
    deleted_ids = {it["id"] for it in deleted_page["items"]}
    assert deleted_id in deleted_ids
    assert active_id not in deleted_ids
    assert all(it.get("deleted") is True for it in deleted_page["items"])

    api.post(f"/api/v1/records/{deleted_id}/restore")
    after_deleted = api.get("/api/v1/records", params={"deleted": "true"}).json()["data"]
    assert deleted_id not in {it["id"] for it in after_deleted["items"]}
    after_active = api.get("/api/v1/records").json()["data"]
    assert deleted_id in {it["id"] for it in after_active["items"]}


def test_refund_and_aa_work_for_non_default_user(conn):
    """非默认用户（DEFAULT_USER_ID 改成 delivery_check 之类）也要能退款 / 标记 AA。

    回归：ledger_actions 内部 get_record 曾漏传 user_id，落到 DAO 默认 demo_user，
    导致自定义账号下退款/AA 报「找不到这笔消费」。
    """
    from app.services import ledger_actions as ops

    uid = "custom_user"
    rid = dao.add_record(
        conn,
        {"amount_cents": 6600, "category": "餐饮", "occurred_at": "2026-12-05"},
        user_id=uid,
    )

    refund_id = ops.create_refund(conn, rid, 20.0, user_id=uid, occurred_at="2026-12-06 10:00")
    refund = dao.get_record(conn, refund_id, user_id=uid)
    assert refund["direction"] == "refund" and refund["refund_of"] == rid

    marked = ops.mark_aa_expense(conn, rid, 33.0, user_id=uid)
    assert marked["aa_status"] == "open" and marked["aa_receivable_cents"] == 3300

    settled = ops.aa_settle(conn, rid, 33.0, user_id=uid)
    assert settled["aa_status"] == "settled"


def test_refund_links_expense(api, conn):
    rid = _add(conn, amount_cents=20000, category="购物", merchant="淘宝")
    r = api.post(f"/api/v1/records/{rid}/refund", json={"amount": 100}).json()
    assert r["data"]["direction"] == "refund"
    assert r["data"]["refund_of"] == rid
    refunds = dao.query_records(conn, direction="refund", page=1, size=10)
    assert len(refunds) == 1
    assert refunds[0]["amount_cents"] == 10000


def test_refund_cross_month_rejected(api, conn):
    rid = _add(conn, amount_cents=20000, occurred_at=_LAST_MONTH)
    resp = api.post(f"/api/v1/records/{rid}/refund", json={"amount": 100})
    assert resp.json()["code"] == 1001  # 跨月退款被拒（PARAM_ERROR → HTTP 422）


def test_mark_aa_then_settle(api, conn):
    rid = _add(conn, amount_cents=12000)  # 120 元

    mark = api.post(f"/api/v1/records/{rid}/aa", json={"my_share": 40}).json()
    assert mark["data"]["aa_receivable"] == 80.0
    assert mark["data"]["aa_status"] == "open"

    settle = api.post(f"/api/v1/records/{rid}/aa/settle", json={"amount": 80}).json()
    assert settle["data"]["aa_status"] == "settled"


def test_mark_aa_my_share_over_total_rejected(api, conn):
    rid = _add(conn, amount_cents=5000)  # 50 元
    resp = api.post(f"/api/v1/records/{rid}/aa", json={"my_share": 60})
    assert resp.json()["code"] == 1001  # 本人承担超过总额被拒


def test_undo_nonexistent_404(api):
    resp = api.post("/api/v1/records/999999/undo")
    assert resp.status_code == 404
    assert resp.json()["code"] == 1002


# ---------------------------------------------------------------- 模板

def test_template_crud(api):
    create = api.post("/api/v1/templates",
                      json={"name": "咖啡", "category": "餐饮", "amount": 25}).json()
    tid = create["data"]["id"]
    assert create["data"]["amount"] == 25.0

    lst = api.get("/api/v1/templates").json()
    assert len(lst["data"]["items"]) == 1

    upd = api.put(f"/api/v1/templates/{tid}", json={"amount": 28}).json()
    assert upd["data"]["amount"] == 28.0

    api.delete(f"/api/v1/templates/{tid}")
    assert api.get("/api/v1/templates").json()["data"]["items"] == []


def test_template_apply_builds_draft(api):
    tid = api.post("/api/v1/templates",
                   json={"name": "咖啡", "category": "餐饮", "amount": 25,
                         "merchant": "瑞幸", "note": "冰美式"}).json()["data"]["id"]
    applied = api.post(f"/api/v1/templates/{tid}/apply").json()["data"]
    fields = applied["draft"]["fields"]
    assert float(fields["amount"]) == 25.0
    assert fields["category"] == "餐饮"
    assert fields["merchant"] == "瑞幸"
    assert fields["occurred_at"].startswith(TODAY.isoformat())
    assert applied["draft"]["action"] == "confirm"


def test_template_apply_404(api):
    resp = api.post("/api/v1/templates/999999/apply")
    assert resp.status_code == 404
