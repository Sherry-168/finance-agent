"""2026-12 修复批次回归用例。

覆盖本轮集中修复的用户可见问题：时间词 / 类别别名 / 中文金额简写 /
统一对话意图 / 预算类别与月份校验 / 设预算后提醒 / 删除历史记录清理旧提醒 /
同一时间戳的分页稳定性 / `/alerts` 的月份过滤。
"""
from __future__ import annotations

import datetime as dt

import pytest

from app.adapters.parser import parse_text
from db import dao
from logic.query_parser import extract_slots

TODAY = dt.date(2026, 12, 4)
THIS_MONTH = dt.date.today().strftime("%Y-%m")
IN_MONTH = f"{THIS_MONTH}-05"


@pytest.mark.parametrize(
    ("question", "time_expr", "start", "end"),
    [
        ("上上个月花了多少", "上上个月", "2026-10-01", "2026-11-01"),
        ("上上上个月花了多少", "上上上个月", "2026-09-01", "2026-10-01"),
        ("下个月花了多少", "下个月", "2027-01-01", "2027-02-01"),
        ("8月花了多少", "08月", "2026-08-01", "2026-09-01"),
        ("2026年8月花了多少", "2026-08", "2026-08-01", "2026-09-01"),
        ("去年12月花了多少", "去年12月", "2025-12-01", "2026-01-01"),
        ("近一周花了多少", "近7天", "2026-11-28", "2026-12-05"),
        ("最近两周花了多少", "近14天", "2026-11-21", "2026-12-05"),
        ("最近一个月花了多少", "近1个月", "2026-12-01", "2026-12-05"),
    ],
)
def test_query_time_expressions(question, time_expr, start, end):
    slots = extract_slots(question, TODAY)
    assert slots["time_expr"] == time_expr
    assert (slots["start"], slots["end"]) == (start, end)
    assert slots["time_inferred"] is False


def test_query_time_falls_back_to_current_month_with_flag():
    slots = extract_slots("花了多少", TODAY)
    assert slots["time_expr"] == "本月"
    assert slots["time_inferred"] is True
    assert (slots["start"], slots["end"]) == ("2026-12-01", "2027-01-01")


@pytest.mark.parametrize(
    ("word", "category"),
    [("咖啡", "餐饮"), ("奶茶", "餐饮"), ("滴滴", "交通"), ("淘宝", "购物"),
     ("医院", "医疗"), ("书", "教育")],
)
def test_query_category_aliases_come_from_config(word, category):
    assert extract_slots(f"这个月{word}花了多少", TODAY)["categories"] == [category]


@pytest.mark.parametrize(
    ("text", "amount"),
    [("一百五块", 150.0), ("两百五块", 250.0), ("一千五块", 1500.0),
     ("一万二块", 12000.0), ("一百零五块", 105.0)],
)
def test_chinese_amount_shorthand(text, amount):
    assert parse_text(text)["amount"] == amount


def test_chi_fan_maps_to_food_category():
    fields = parse_text("昨天吃饭32块")
    assert fields["category"] == "餐饮"
    assert fields["amount"] == 32.0


@pytest.mark.parametrize(
    "message",
    ["帮我看看最近消费", "看看账单", "查账", "钱花哪了", "这个月账单", "这周消费"],
)
def test_agent_routes_browsing_questions_to_query(api, message):
    body = api.post(
        "/api/v1/agent/chat", json={"message": message, "session_id": "reg_query"}
    ).json()["data"]
    assert body["intent"] == "query"


def test_agent_keeps_amount_sentence_as_record(api):
    body = api.post(
        "/api/v1/agent/chat",
        json={"message": "昨天消费32块", "session_id": "reg_record"},
    ).json()["data"]
    assert body["intent"] == "record"
    assert body["draft"]["fields"]["amount"] == 32.0


def test_agent_budget_category_uses_earliest_mention(api):
    body = api.post(
        "/api/v1/agent/chat",
        json={"message": "给打车和吃饭设500预算", "session_id": "reg_budget"},
    ).json()["data"]
    assert body["intent"] == "budget"
    assert body["slots"]["category"] == "交通"


def test_agent_rejects_out_of_range_budget_month(api, conn):
    body = api.post(
        "/api/v1/agent/chat",
        json={"message": "9999年12月设500预算", "session_id": "reg_bad_month"},
    ).json()["data"]
    assert body["intent"] == "budget"
    assert "范围" in body["reply"]
    assert dao.list_budgets(conn, month="9999-12") == []


def test_setting_budget_immediately_creates_alert(api, conn):
    dao.add_record(
        conn,
        {"amount_cents": 12000, "category": "餐饮", "occurred_at": IN_MONTH},
    )
    budget = api.post(
        "/api/v1/agent/chat",
        json={"message": "给餐饮设100预算", "session_id": "reg_set_budget"},
    ).json()["data"]
    assert budget["intent"] == "budget"

    alerts = api.post(
        "/api/v1/agent/chat",
        json={"message": "有什么要提醒我的吗", "session_id": "reg_alert"},
    ).json()["data"]
    assert alerts["intent"] == "alert"
    assert any(item["type"] == "budget_over" for item in alerts["alerts"])


def test_setting_budget_via_http_immediately_creates_alert(api, conn):
    dao.add_record(
        conn,
        {"amount_cents": 12000, "category": "餐饮", "occurred_at": IN_MONTH},
    )
    body = api.post(
        "/api/v1/budgets",
        json={"month": THIS_MONTH, "category": "餐饮", "amount": 100},
    ).json()
    assert body["code"] == 0

    alerts = api.get("/api/v1/alerts", params={"refresh": False}).json()["data"]["items"]
    assert any(item["type"] == "budget_over" for item in alerts)


def test_editing_record_downwards_clears_stale_alert(api, conn):
    dao.set_budget(conn, month="2026-10", amount_cents=10000, category="餐饮")
    record_id = dao.add_record(
        conn,
        {"amount_cents": 15000, "category": "餐饮", "occurred_at": "2026-10-15"},
    )
    dao.scan_and_notify(conn, month="2026-10")
    assert any(
        item["type"] == "budget_over"
        for item in dao.list_notifications(conn, unread_only=True)
    )

    body = api.put(f"/api/v1/records/{record_id}", json={"amount": 50}).json()
    assert body["code"] == 0
    assert not any(
        item["type"] == "budget_over"
        for item in dao.list_notifications(conn, unread_only=True)
    )


def test_delete_record_clears_stale_history_alert(api, conn):
    month = "2026-10"
    dao.set_budget(conn, month=month, amount_cents=10000, category="餐饮")
    record_id = dao.add_record(
        conn,
        {"amount_cents": 15000, "category": "餐饮", "occurred_at": f"{month}-15"},
    )
    dao.scan_and_notify(conn, month=month)
    assert dao.list_notifications(conn, unread_only=True)

    assert api.delete(f"/api/v1/records/{record_id}").json()["code"] == 0
    assert dao.list_notifications(conn, unread_only=True) == []


def test_same_timestamp_pagination_is_stable(api, conn):
    saved = [
        dao.add_record(
            conn,
            {
                "amount_cents": 1000 + index,
                "category": "餐饮",
                "occurred_at": "2026-10-10 12:00",
            },
        )
        for index in range(5)
    ]

    pages = []
    for page in (1, 2, 3):
        body = api.get(
            "/api/v1/records",
            params={"start": "2026-10-10", "end": "2026-10-10", "page": page, "size": 2},
        ).json()["data"]
        pages.extend(item["id"] for item in body["items"])

    assert pages == sorted(saved, reverse=True)
    assert len(set(pages)) == 5


def test_alerts_filter_month_only_filters_returned_items(api, conn):
    dao.insert_notifications(
        conn,
        [
            {
                "type": "anomaly",
                "category": "餐饮",
                "level": "danger",
                "title": "十月的提醒",
                "message": "m",
                "data": {"month": "2026-10", "record_id": 1},
            },
            {
                "type": "anomaly",
                "category": "交通",
                "level": "danger",
                "title": "十一月的提醒",
                "message": "m",
                "data": {"month": "2026-11", "record_id": 2},
            },
        ],
    )
    body = api.get(
        "/api/v1/alerts", params={"filter_month": "2026-10", "refresh": False}
    ).json()
    assert [item["title"] for item in body["data"]["items"]] == ["十月的提醒"]

    bad = api.get(
        "/api/v1/alerts", params={"filter_month": "2026-13", "refresh": False}
    ).json()
    assert bad["code"] == 1001
