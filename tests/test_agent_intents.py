"""图1 新意图路由测试：改账 / 撤销 / 退款 / AA(含收款) 的多轮对话。"""
from __future__ import annotations

import datetime as dt

import pytest

from app.services import ledger_actions as ops
from db import dao

TODAY = dt.date.today()
NOW = TODAY.strftime("%Y-%m-%d %H:%M")


def _chat(api, message, session, **kw):
    return api.post(
        "/api/v1/agent/chat",
        json={"message": message, "session_id": session, **kw},
    ).json()["data"]


@pytest.fixture(autouse=True)
def _clear_pending():
    ops._PENDING.clear()  # noqa: SLF001  同进程内存待确认动作，测间必须隔离
    yield


def test_modify_then_confirm_updates_record(api, conn):
    dao.add_record(conn, {"amount_cents": 2500, "category": "餐饮", "merchant": "咖啡", "occurred_at": NOW})

    body = _chat(api, "刚才那笔咖啡改成28元", "s_mod")
    assert body["intent"] == "modify"
    assert body["pending_action"] == "modify_confirm"
    assert float(body["candidates"][0]["amount"]) == 25.0

    done = _chat(api, "确认", "s_mod")
    assert done["intent"] == "modify"
    assert done["confirmed"] == 1
    assert float(done["record"]["amount"]) == 28.0


def test_undo_soft_delete_then_restore(api, conn):
    rid = dao.add_record(conn, {"amount_cents": 2500, "category": "餐饮", "merchant": "咖啡", "occurred_at": NOW})

    gone = _chat(api, "撤销刚才那笔咖啡", "s_undo")
    assert gone["intent"] == "undo"
    assert gone["confirmed"] == 1
    assert dao.get_record(conn, rid, include_deleted=True).get("deleted") == 1

    back = _chat(api, "恢复", "s_undo")
    assert back["intent"] == "undo"
    assert dao.get_record(conn, rid, include_deleted=True).get("deleted") == 0


def test_refund_links_same_month_expense(api, conn):
    dao.add_record(conn, {"amount_cents": 20000, "category": "购物", "merchant": "淘宝", "occurred_at": NOW})

    ask = _chat(api, "退了100", "s_ref")
    assert ask["intent"] == "refund"
    assert ask["pending_action"] == "refund_confirm"

    done = _chat(api, "确认", "s_ref")
    assert done["intent"] == "refund"
    assert done["confirmed"] == 1

    refunds = dao.query_records(conn, direction="refund", page=1, size=10)
    assert len(refunds) == 1
    assert refunds[0]["amount_cents"] == 10000
    assert refunds[0]["refund_of"] is not None


def test_aa_expense_then_settle(api, conn):
    body = _chat(api, "我垫了120承担40", "s_aa")
    assert body["intent"] == "aa"
    assert body["confirmed"] == 1
    rid = body["record_id"]

    rec = dao.get_record(conn, rid)
    assert rec["aa_receivable_cents"] == 8000
    assert rec["aa_status"] == "open"

    settle = _chat(api, "收到80", "s_aa")
    assert settle["intent"] == "settle"
    assert settle["confirmed"] == 1

    after = dao.get_record(conn, rid)
    assert after["aa_status"] == "settled"
    assert after["aa_settled_cents"] == 8000


def test_refund_intent_routes_before_record(api):
    # 没有候选时也应判为 refund，而不是被当成普通记账
    body = _chat(api, "退了100", "s_route")
    assert body["intent"] == "refund"


def test_modify_no_candidate_is_graceful(api):
    body = _chat(api, "把那笔咖啡改成30", "s_empty")
    assert body["intent"] == "modify"
    assert body["candidates"] == []


def test_create_template_via_chat(api, conn):
    conn.execute("DELETE FROM templates")
    conn.commit()
    body = _chat(api, "存个模板 咖啡25 餐饮", "s_tpl")
    assert body["intent"] == "template"
    assert body["confirmed"] == 1
    items = dao.list_templates(conn, user_id="demo_user")
    assert len(items) == 1
    assert items[0]["name"] == "咖啡"
    assert items[0]["amount_cents"] == 2500
    assert items[0]["category"] == "餐饮"
