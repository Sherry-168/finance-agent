"""固定双月账本交接物的自洽测试（江为）。

钉住两件事：
1. JSON 账本的手算预期与数据本身一致（增长/下降/新增商户/零基期/不同天数/跨年）；
2. `load_case()` 能把账本正确灌进隔离库，供四个开发方向的算法/接口/页面共用。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
LEDGER = json.loads((FIXTURES / "two_month_ledger.json").read_text(encoding="utf-8"))


def _in(record: dict, period: dict) -> bool:
    return period["start"] <= record["occurred_at"] <= period["end"]


@pytest.mark.parametrize("case", LEDGER["cases"], ids=[c["id"] for c in LEDGER["cases"]])
def test_ledger_expected_values_are_self_consistent(case: dict):
    expected = case["expected"]
    current = [r for r in case["records"] if _in(r, case["current"])]
    base = [r for r in case["records"] if _in(r, case["base"])]

    assert len(current) == expected["current_count"]
    assert len(base) == expected["base_count"]
    assert sum(r["amount_cents"] for r in current) == expected["current_total_cents"]
    assert sum(r["amount_cents"] for r in base) == expected["base_total_cents"]

    delta = expected["current_total_cents"] - expected["base_total_cents"]
    assert delta == expected["delta_cents"]

    # 商户差额之和必须等于总差额（计划要求：两种分解观察同一差额）
    by_merchant: dict[str, int] = {}
    for record in case["records"]:
        merchant = record["merchant"]
        if _in(record, case["current"]):
            by_merchant[merchant] = by_merchant.get(merchant, 0) + record["amount_cents"]
        if _in(record, case["base"]):
            by_merchant[merchant] = by_merchant.get(merchant, 0) - record["amount_cents"]
    assert by_merchant == expected["merchant_deltas_cents"]
    assert sum(by_merchant.values()) == expected["merchant_delta_sum_cents"] == delta


def test_growth_count_and_price_contribution():
    """计划指定口径：10 笔 200 元 → 12 笔 300 元，次数 40 + 单价 60 = 100。"""
    case = next(c for c in LEDGER["cases"] if c["id"] == "growth")
    e = case["expected"]
    assert (e["base_count"], e["base_total_cents"]) == (10, 20000)
    assert (e["current_count"], e["current_total_cents"]) == (12, 30000)
    assert e["base_avg_cents"] == 2000 and e["current_avg_cents"] == 2500

    count_contribution = (e["current_count"] - e["base_count"]) * e["base_avg_cents"]
    price_contribution = e["current_count"] * (e["current_avg_cents"] - e["base_avg_cents"])
    assert count_contribution == e["count_contribution_cents"] == 4000
    assert price_contribution == e["price_contribution_cents"] == 6000
    assert count_contribution + price_contribution == e["delta_cents"] == 10000


def test_zero_base_skips_growth_rate():
    case = next(c for c in LEDGER["cases"] if c["id"] == "zero_base")
    e = case["expected"]
    assert e["base_total_cents"] == 0
    assert e["growth_rate"] is None
    assert e["count_contribution_cents"] is None and e["price_contribution_cents"] is None


def test_load_case_populates_isolated_db():
    """加载脚本把 case 灌进临时库，user_id 隔离，confirmed=1，金额单位为分。"""
    import sys

    sys.path.insert(0, str(FIXTURES.parent))
    from fixtures.load_two_month_ledger import load_case

    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE records (id INTEGER PRIMARY KEY, user_id TEXT, amount_cents INTEGER, "
        "category TEXT, merchant TEXT, occurred_at TEXT, source TEXT, confirmed INTEGER, raw_text TEXT)"
    )
    ids = load_case(conn, "growth")
    assert len(ids) == 22

    rows = conn.execute("SELECT user_id, source, confirmed, SUM(amount_cents) FROM records").fetchone()
    assert rows[0] == LEDGER["user_id"]
    assert rows[1] == "demo" and rows[2] == 1
    assert rows[3] == 50000  # 基期 20000 + 本期 30000
    conn.close()
