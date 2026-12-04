"""Dify 查账输出 → 本地槽位的归一化测试，以及商户维度排行。

李语琛的查账工作流输出：
  intent     ∈ comparison / merchant_comparison / detail / unknown
  time_range = "same_period"（同期对比）

原则：只取意图与时间口径，金额一律 SQL 算；不认识的意图交给规则兜底。
"""
from __future__ import annotations

import datetime as dt

import pytest

from logic.query_parser import extract_slots, slots_from_dify

TODAY = dt.date(2026, 11, 20)  # 固定日期，避免跨月跑挂


# ---------------------------------------------------------------- 意图映射


def test_comparison_maps_to_compare_with_month_base():
    """「这个月比上个月」→ comparison + same_period → 本月 vs 上月。"""
    slots = slots_from_dify({"intent": "comparison", "time_range": "same_period"}, "这个月比上个月多花多少", TODAY)
    assert slots["agg"] == "compare"
    assert slots["compare_expr"] == "上月"
    assert slots["start"] == "2026-11-01"
    assert slots["compare_start"] == "2026-10-01"


def test_comparison_week_granularity_from_question():
    """same_period 粒度不足：靠原句里的「上周」补出周维度。"""
    slots = slots_from_dify({"intent": "comparison", "time_range": "same_period"}, "这周比上周省了吗", TODAY)
    assert slots["compare_expr"] == "上周"
    assert slots["start"] == "2026-11-16"      # 本周一
    assert slots["compare_start"] == "2026-11-09"  # 上周一


def test_comparison_defaults_to_last_month():
    """原句没说比什么，默认上月（而不是静默算成 0）。"""
    slots = slots_from_dify({"intent": "comparison", "time_range": "same_period"}, "帮我对比一下", TODAY)
    assert slots["compare_expr"] == "上月"


def test_unknown_intent_falls_back():
    assert slots_from_dify({"intent": "unknown"}, "随便问问", TODAY) is None
    assert slots_from_dify({}, "随便问问", TODAY) is None
    assert slots_from_dify(None, "随便问问", TODAY) is None


def test_merchant_comparison_maps_to_merchant_ranking():
    slots = slots_from_dify({"intent": "merchant_comparison"}, "哪家店花得多", TODAY)
    assert slots["agg"] == "top"
    assert slots["group_by"] == "merchant"


def test_detail_maps_to_sum():
    slots = slots_from_dify({"intent": "detail"}, "看看上个月的明细", TODAY)
    assert slots["agg"] == "sum"
    assert slots["start"] == "2026-10-01"


def test_unsupported_time_range_falls_back():
    """他将来加了新枚举（比如 full_month），不认识就交回规则兜底，而不是猜。"""
    assert slots_from_dify({"intent": "comparison", "time_range": "full_month"}, "对比一下", TODAY) is None


# ---------------------------------------------------------------- 商户维度排行


def _ask(api, question):
    return api.post("/api/v1/query", json={"question": question}).json()["data"]


def test_merchant_ranking_end_to_end(api, conn):
    """「哪个商户花得最多」走规则也能按商户聚合。"""
    from db import dao

    # 接口内部用的是真实 today，数据必须落在真实本月（不能用固定 TODAY 造数据）
    month = dt.date.today().strftime("%Y-%m")
    dao.add_record(conn, {"amount_cents": 30000, "category": "餐饮", "merchant": "海底捞", "occurred_at": f"{month}-05 12:00"})
    dao.add_record(conn, {"amount_cents": 10000, "category": "餐饮", "merchant": "瑞幸", "occurred_at": f"{month}-06 12:00"})
    dao.add_record(conn, {"amount_cents": 5000, "category": "交通", "occurred_at": f"{month}-07 08:00"})

    data = _ask(api, "这个月哪个商户花得最多")
    assert data["slots"]["group_by"] == "merchant"
    assert data["table"][0]["merchant"] == "海底捞"
    assert "商户" in data["answer_text"]


def test_merchant_ranking_handles_missing_merchant(api, conn):
    """没填商户的记录归到「未填写商户」，不能因为 None 崩掉。"""
    from db import dao

    # 接口内部用的是真实 today，数据必须落在真实本月（不能用固定 TODAY 造数据）
    month = dt.date.today().strftime("%Y-%m")
    dao.add_record(conn, {"amount_cents": 9900, "category": "其他", "occurred_at": f"{month}-08 12:00"})

    data = _ask(api, "这个月哪个商户花得最多")
    assert data["table"][0]["merchant"] == "未填写商户"
