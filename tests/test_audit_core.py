"""Regression tests for category scope and API boundary validation."""
import datetime as dt

import pytest

from db import dao


@pytest.mark.parametrize("question", ["本月餐饮每天花多少", "本月餐饮比上个月多花多少"])
def test_query_preserves_category_scope(api, conn, question):
    today = dt.date.today()
    previous = today.replace(day=1) - dt.timedelta(days=1)
    for day in (today, previous):
        for category, amount in (("餐饮", 1200), ("交通", 9900)):
            dao.add_record(conn, {"amount_cents": amount, "category": category,
                                  "occurred_at": day.isoformat()})
    result = api.post("/api/v1/query", json={"question": question}).json()
    assert result["code"] == 0
    assert result["data"]["slots"]["categories"] == ["餐饮"]
    assert all(row["total"] == 12 for row in result["data"]["table"])


@pytest.mark.parametrize("params", [
    {"start": "bad", "end": "2026-12-03"},
    {"start": "2026-12-03", "end": "2026-12-01"},
    {"start": "2026-12-01"},
    {"start": "2026-12-01", "end": "9999-12-31"},
])
def test_stats_rejects_invalid_range(api, params):
    assert api.get("/api/v1/stats/by-category", params=params).json()["code"] == 1001


@pytest.mark.parametrize("month", ["0000-01", "9999-12"])
def test_stats_rejects_unsupported_month(api, month):
    assert api.get("/api/v1/stats/summary", params={"month": month}).json()["code"] == 1001


def test_update_cannot_corrupt_record_date(api):
    record = api.post("/api/v1/records", json={"amount": 12, "category": "餐饮",
        "occurred_at": "2026-12-03", "raw_text": "午饭12元"}).json()["data"]
    result = api.put(f"/api/v1/records/{record['id']}", json={"occurred_at": "not-a-date"})
    assert result.json()["code"] == 1001


@pytest.mark.parametrize("path", ["/api/v1/records", "/api/v1/budgets"])
def test_subcent_amount_is_parameter_error(api, path):
    payload = {"amount": 0.001, "month": "2026-12", "category": "餐饮",
               "occurred_at": "2026-12-03", "raw_text": "test"}
    assert api.post(path, json=payload).json()["code"] == 1001


def test_other_category_query_is_not_all_categories(api, conn):
    today = dt.date.today().isoformat()
    for category, amount in (("其他", 100), ("餐饮", 200)):
        dao.add_record(conn, {"amount_cents": amount, "category": category, "occurred_at": today})
    data = api.post("/api/v1/query", json={"question": "本月其他类别花了多少"}).json()["data"]
    assert data["slots"]["categories"] == ["其他"]
    assert data["table"] == [{"category": "其他", "total": 1.0, "count": 1}]


@pytest.mark.parametrize("question", ["最近0天花多少", "最近999999999999999天花多少", "最近99999999个月花多少"])
def test_invalid_relative_window_returns_parameter_error(api, question):
    assert api.post("/api/v1/query", json={"question": question}).json()["code"] == 1001


@pytest.mark.parametrize("params", [
    {"start": "bad"}, {"end": "bad"}, {"end": "9999-12-31"},
    {"start": "2026-12-03", "end": "2026-12-01"},
])
def test_record_list_rejects_invalid_range(api, params):
    assert api.get("/api/v1/records", params=params).json()["code"] == 1001


@pytest.mark.parametrize("params", [{"start": "2026-12-01"}, {"end": "2026-12-03"}])
def test_record_list_accepts_one_sided_range(api, params):
    assert api.get("/api/v1/records", params=params).json()["code"] == 0


def test_income_cannot_complete_pending_expense(api):
    session = "expense-income-regression"
    api.post("/api/v1/records/parse", json={"text": "昨天打车", "session_id": session})
    response = api.post("/api/v1/records/parse", json={"text": "今天工资到账3000元", "session_id": session}).json()
    assert response["data"]["action"] == "reject"
    assert response["data"]["fields"]["amount"] is None
    resumed = api.post("/api/v1/records/parse", json={"text": "32块", "session_id": session}).json()
    assert resumed["data"]["fields"]["category"] != "交通"
