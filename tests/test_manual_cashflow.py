import pytest
from db import dao


@pytest.mark.parametrize("direction,category", [("income", "工资"), ("income", "收入"), ("transfer", "还款")])
def test_manual_cashflow_preserves_direction_and_is_idempotent(api, conn, direction, category):
    payload = dict(amount=100, category=category, direction=direction,
                   occurred_at="2026-12-06", raw_text="手动录入", source="manual",
                   draft_id=f"test-manual-{category}")
    first = api.post("/api/v1/records", json=payload).json()
    assert first["code"] == 0
    second = api.post("/api/v1/records", json=payload).json()
    assert second["data"]["id"] == first["data"]["id"]
    row = dao.get_record(conn, first["data"]["id"])
    assert row["direction"] == direction
    assert row["category"] == category
    assert row["amount_cents"] == 10000
    assert dao.query_records(conn, direction="expense") == []


def test_manual_invalid_direction_is_rejected(api):
    result = api.post("/api/v1/records", json=dict(amount=10, category="退款",
        direction="invalid", occurred_at="2026-12-06", raw_text="退款")).json()
    assert result["code"] == 1001
