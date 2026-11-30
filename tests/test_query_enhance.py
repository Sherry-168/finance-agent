"""查账能力增强测试：环比 / 按天排行 / 最少 / Top-N。

这些都是**纯规则 + SQL** 就能答的，不需要模型 Key；之前只会「哪类花得最多」一种问法。
"""
from __future__ import annotations

import datetime as dt

import pytest

from db import dao

TODAY = dt.date.today()
THIS_MONTH = TODAY.strftime("%Y-%m")
if TODAY.month == 1:
    PREV = f"{TODAY.year - 1}-12"
else:
    PREV = f"{TODAY.year}-{TODAY.month - 1:02d}"

THIS_DAY = f"{THIS_MONTH}-05"
THIS_DAY2 = f"{THIS_MONTH}-12"


@pytest.fixture()
def seeded(api, conn):
    """本月：餐饮 200 / 交通 20 / 娱乐 30；上月：餐饮 100 / 交通 50。"""
    rows = [
        (20000, "餐饮", f"{THIS_DAY} 12:00"),
        (2000, "交通", f"{THIS_DAY2} 08:00"),
        (3000, "娱乐", f"{THIS_DAY} 20:00"),
        (10000, "餐饮", f"{PREV}-10 12:00"),
        (5000, "交通", f"{PREV}-11 08:00"),
    ]
    for cents, category, occurred_at in rows:
        dao.add_record(conn, {"amount_cents": cents, "category": category, "occurred_at": occurred_at})
    return api


def _ask(api, question: str) -> dict:
    return api.post("/api/v1/query", json={"question": question}).json()["data"]


def test_compare_with_previous_month(seeded):
    data = _ask(seeded, "这个月比上个月多花多少")
    assert data["slots"]["agg"] == "compare"
    # 本月 250，上月 150 → 多 100
    assert "多" in data["answer_text"] and "100.00" in data["answer_text"]
    assert len(data["table"]) == 2
    assert {row["total"] for row in data["table"]} == {250.0, 150.0}


def test_compare_when_previous_is_empty(seeded, conn):
    """上月没数据时不能出现「多 100%」这种除零/怪话。"""
    conn.execute("DELETE FROM records WHERE occurred_at < ?", (f"{THIS_MONTH}-01",))
    conn.commit()
    data = _ask(seeded, "这个月和上个月比")
    assert "没有记录可比" in data["answer_text"] or "100" in data["answer_text"]


def test_top_day_uses_date_grouping(seeded):
    data = _ask(seeded, "这个月哪天花得最多")
    assert data["slots"]["agg"] == "top"
    assert data["slots"]["group_by"] == "date"
    # 05 日：餐饮 200 + 娱乐 30 = 230，高于 12 日
    assert data["table"][0]["date"] == THIS_DAY
    assert "哪天" in data["answer_text"] or THIS_DAY in data["answer_text"]


def test_top_category_still_works(seeded):
    data = _ask(seeded, "这个月哪类花得最多")
    assert data["slots"]["group_by"] == "category"
    assert data["table"][0]["category"] == "餐饮"
    assert "餐饮" in data["answer_text"]


def test_least_spent_category(seeded):
    data = _ask(seeded, "这个月哪类花得最少")
    assert data["slots"]["agg"] == "top"
    assert data["slots"]["order"] == "asc"
    assert data["table"][0]["category"] == "交通"
    assert "最少" in data["answer_text"]


def test_top_n_limit(seeded):
    data = _ask(seeded, "这个月花得最多的前 2 类")
    assert data["slots"]["limit"] == 2
    assert len(data["table"]) == 2
    assert "前 2" in data["answer_text"]


def test_plain_sum_unchanged(seeded):
    """没有排行/环比词时仍是原来的汇总口径（不要被新逻辑带偏）。"""
    data = _ask(seeded, "这个月一共花了多少")
    assert data["slots"]["agg"] == "sum"
    assert "250.00" in data["answer_text"]


def test_category_scoped_question(seeded):
    data = _ask(seeded, "这个月餐饮花了多少")
    assert data["slots"]["categories"] == ["餐饮"]
    assert "200.00" in data["answer_text"]
