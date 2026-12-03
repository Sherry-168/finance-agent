import pytest

from db import dao


def test_analysis_real_totals_attribution_and_evidence(api, conn):
    for month, count, cents in (("2026-10", 10, 2000), ("2026-11", 12, 2500)):
        for _ in range(count):
            dao.add_record(conn, {"amount_cents": cents, "category": "餐饮",
                "merchant": "食堂", "occurred_at": month + "-02"})
    dao.add_record(conn, {"amount_cents": 99999, "category": "交通", "occurred_at": "2026-11-02"})
    dao.add_record(conn, {"amount_cents": 99999, "category": "餐饮", "occurred_at": "2026-11-02"}, confirmed=0)
    dao.add_record(conn, {"amount_cents": 99999, "category": "餐饮", "occurred_at": "2026-11-02"}, user_id="another_user")
    body = api.post("/api/v1/analysis/compare", json={"category": "餐饮", "as_of": "2026-11-15"}).json()
    assert body["code"] == 0
    data = body["data"]
    assert data["current"]["total"] == 300
    assert data["baseline"]["total"] == 200
    assert data["difference"] == 100
    assert data["count_contribution"] == 40
    assert data["price_contribution"] == 60
    assert sum(row["difference"] for row in data["merchants"]) == 100
    assert len(data["evidence"]) == 22
    assert {row["period"] for row in data["evidence"]} == {"本期", "基期"}
    assert data["current"]["end"] == "2026-11-15"


@pytest.mark.parametrize("payload", [
    {"category": "bogus"}, {"mode": "bogus"}, {"as_of": "2026-02-30"},
    {"month": "0000-01"}, {"month": "9999-12"},
    {"month": "2026-10", "as_of": "2026-11-02"},
])
def test_analysis_validation(api, payload):
    assert api.post("/api/v1/analysis/compare", json=payload).json()["code"] == 1001


@pytest.mark.parametrize("mode,expected", [("same_period", "2026-03-28"), ("full_month", "2026-03-31")])
def test_analysis_short_previous_month_and_empty(api, mode, expected):
    result = api.post("/api/v1/analysis/compare", json={"as_of": "2026-03-31", "mode": mode}).json()
    assert result["code"] == 0
    data = result["data"]
    assert data["current"]["end"] == expected
    assert data["baseline"]["end"] == "2026-02-28"
    assert data["difference"] == 0 and data["count_contribution"] is None
    assert data["evidence"] == []
