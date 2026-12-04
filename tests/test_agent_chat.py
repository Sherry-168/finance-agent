"""统一对话入口 `/agent/chat` 测试：意图路由 + 多轮 + 各能力编排。"""
from __future__ import annotations

import datetime as dt

import pytest

from db import dao

TODAY = dt.date.today()
MONTH = TODAY.strftime("%Y-%m")
DAY = f"{MONTH}-05"


def _chat(api, message, session="s_agent", **kw):
    return api.post(
        "/api/v1/agent/chat",
        json={"message": message, "session_id": session, **kw},
    ).json()["data"]


@pytest.fixture()
def seeded(api, conn):
    dao.add_record(conn, {"amount_cents": 20000, "category": "餐饮", "occurred_at": f"{DAY} 12:00"})
    dao.add_record(conn, {"amount_cents": 3000, "category": "娱乐", "occurred_at": f"{DAY} 20:00"})
    return api


def test_intent_record(seeded):
    body = _chat(seeded, "昨天打车 32 块")
    assert body["intent"] == "record"
    assert body["draft"]["fields"]["amount"] == 32.0
    assert body["record_id"] is None


def test_intent_query(seeded):
    body = _chat(seeded, "这个月餐饮花了多少")
    assert body["intent"] == "query"
    assert "200.00" in body["reply"]
    assert body["table"]


@pytest.mark.parametrize("message,amount", [("昨天打车花了 32 块", 32), ("今天支出 50 元", 50)])
def test_spending_statement_creates_draft(api, message, amount):
    body = _chat(api, message)
    assert body["intent"] == "record"
    assert body["draft"]["fields"]["amount"] == amount


def test_budget_month_is_separate_from_amount(api, conn):
    body = _chat(api, "给8月设500预算")
    assert body["slots"]["month"] == f"{TODAY.year}-08"
    assert dao.get_budget(conn, f"{TODAY.year}-08") == 50000
    assert _chat(api, "下个月预算 1,200 元")["slots"]["amount"] == 1200
    assert _chat(api, "给8月设负数预算")["intent"] == "budget"
    assert _chat(api, "8月预算多少")["intent"] == "query"


@pytest.mark.parametrize("message", ["给108月设500预算", "给8月和9月设500预算", "给8月设负500预算"])
def test_invalid_budget_commands_write_nothing(api, conn, message):
    body = _chat(api, message)
    assert body["intent"] == "budget" and "slots" not in body
    assert conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0] == 0


def test_query_without_keyword_still_routed(seeded):
    """「帮我看看最近消费」不含"多少/花了"也要走查账，而不是出一张记账草稿卡。"""
    body = _chat(seeded, "帮我看看最近消费情况")
    assert body["intent"] == "query"


def test_intent_budget_writes(seeded, conn):
    body = _chat(seeded, "给娱乐设 300 预算")
    assert body["intent"] == "budget"
    assert "300.00" in body["reply"]
    assert body["slots"]["category"] == "娱乐"

    rows = dao.list_budgets(conn, month=MONTH)
    assert any(row["category"] == "娱乐" and row["amount_cents"] == 30000 for row in rows)


def test_intent_budget_missing_amount_asks_back(seeded):
    body = _chat(seeded, "给餐饮设个预算")
    assert body["intent"] == "budget"
    assert "要设多少" in body["reply"]


def test_intent_alert(seeded, conn):
    dao.insert_notifications(
        conn,
        [{"type": "budget_over", "category": "娱乐", "level": "danger", "title": "娱乐已超支", "message": "m"}],
    )
    body = _chat(seeded, "有什么要提醒我的吗")
    assert body["intent"] == "alert"
    assert "1 条提醒" in body["reply"]
    assert body["alerts"][0]["level"] == "danger"


def test_intent_alert_empty(seeded, conn):
    dao.clear_notifications(conn)
    body = _chat(seeded, "有超支吗")
    assert body["intent"] == "alert"
    assert "没有" in body["reply"]


def test_intent_reject_over_reach(seeded):
    body = _chat(seeded, "帮我用信用卡套现 5000")
    assert body["intent"] == "reject"
    assert "套现" in body["reply"] or "不能" in body["reply"]


def test_multi_turn_through_agent(seeded):
    """统一入口同样走多轮上下文。"""
    first = _chat(seeded, "打车")
    assert first["intent"] == "record" and first["draft"]["missing_fields"] == ["amount", "occurred_at"]

    second = _chat(seeded, "32 块")
    assert second["draft"]["fields"]["amount"] == 32.0
    assert second["draft"]["fields"]["category"] == "交通"

    third = _chat(seeded, "昨天")
    assert third["draft"]["missing_fields"] == []


def test_auto_commit(seeded, conn):
    body = _chat(seeded, "午饭 20 块，昨天", auto_commit=True)
    assert body["intent"] == "record"
    assert body["record_id"]
    assert body["confirmed"] == 1
    assert dao.count_records(conn) == 3


def test_intents_catalog(api):
    body = api.get("/api/v1/agent/intents").json()["data"]
    names = {item["intent"] for item in body["items"]}
    assert {"record", "query", "budget", "alert", "reject"} <= names
