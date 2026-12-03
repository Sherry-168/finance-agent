"""双期间消费差异分析 + 归因分解 + 商户汇总（第三周 · 蔡适伶）。

对齐《五人分工与验收计划》§3 算法口径与验收样例。
"""
from logic.stats import compare_periods, compare_ranges, merchant_diff, total_expense


def _rec(amount_cents: int, merchant: str | None = "商户A", day: str = "01") -> dict:
    """造一条已确认流水（字段与 records 一致，amount 用「分」）。"""
    return {
        "id": abs(hash((amount_cents, merchant, day))) % 100000,
        "amount_cents": amount_cents,
        "category": "餐饮",
        "merchant": merchant,
        "occurred_at": f"2026-11-{day}",
    }


# ---------------------------------------------------------------- 归因分解


def test_acceptance_100_40_60():
    """验收样例：基期 10 笔共 200 元，本期 12 笔共 300 元
    → 总增 100 元、次数贡献 40 元、单价贡献 60 元。"""
    base = [_rec(2000) for _ in range(10)]        # 10 笔 × 20 元 = 200 元
    current = [_rec(2500) for _ in range(12)]      # 12 笔 × 25 元 = 300 元
    r = compare_periods(current, base)

    assert r["mode"] == "full"
    assert r["diff_cents"] == 10000               # +100 元
    assert r["count_contribution_cents"] == 4000   # +40 元
    assert r["price_contribution_cents"] == 6000   # +60 元
    # 两种贡献之和 == 总差额
    assert r["count_contribution_cents"] + r["price_contribution_cents"] == r["diff_cents"]
    # 增长率 = 100/200 = 50%
    assert r["change_pct"] == 50.0


def test_decomposition_reversal():
    """本期笔数减少、金额下降时，贡献可均为负，但恒等于总差额。"""
    base = [_rec(2500) for _ in range(12)]        # 12 笔 × 25 元
    current = [_rec(2000) for _ in range(10)]      # 10 笔 × 20 元
    r = compare_periods(current, base)
    assert r["diff_cents"] == -10000
    assert r["count_contribution_cents"] + r["price_contribution_cents"] == r["diff_cents"]


def test_rounding_tail_goes_to_price():
    """均价除不尽时，尾差归入单价贡献，两者之和仍精确等于总差额。"""
    base = [_rec(3333), _rec(3333), _rec(3334)]    # 3 笔 = 100 元
    current = [_rec(4000) for _ in range(5)]        # 5 笔 = 200 元
    r = compare_periods(current, base)
    assert r["diff_cents"] == 10000
    assert r["count_contribution_cents"] + r["price_contribution_cents"] == r["diff_cents"]


def test_new_only_no_base():
    """基期无消费：跳过分解，diff 即新增实际金额，不算增长率。"""
    r = compare_periods([_rec(2000) for _ in range(5)], [])
    assert r["mode"] == "new_only"
    assert r["diff_cents"] == 10000
    assert r["count_contribution_cents"] is None
    assert r["price_contribution_cents"] is None
    assert r["change_pct"] is None


def test_removed_only_no_current():
    """本期无消费：diff 为负的基期金额。"""
    r = compare_periods([], [_rec(2000) for _ in range(5)])
    assert r["mode"] == "removed_only"
    assert r["diff_cents"] == -10000
    assert r["count_contribution_cents"] is None
    assert r["price_contribution_cents"] is None


# ---------------------------------------------------------------- 商户汇总


def test_merchant_diff_sums_to_total():
    """商户差额之和恒等于总差额（含未知商户组）。"""
    base = [_rec(5000, "A"), _rec(5000, "A"), _rec(5000, "B"), _rec(5000, "B")]  # A=100,B=100
    current = [
        _rec(5000, "A"), _rec(5000, "A"), _rec(5000, "A"),   # A=150
        _rec(5000, "B"),                                       # B=50
        _rec(5000, None),                                      # 未知=50
    ]
    total_diff = total_expense(current) - total_expense(base)
    items = merchant_diff(current, base)

    assert sum(i["diff_cents"] for i in items) == total_diff
    by_merchant = {i["merchant"]: i["diff_cents"] for i in items}
    assert by_merchant["A"] == 5000    # 150-100
    assert by_merchant["B"] == -5000   # 50-100
    assert by_merchant[None] == 5000   # 未知商户单独一组


def test_merchant_diff_new_and_gone():
    """只在一期出现的商户 / 未知商户都能正确归组。"""
    base = [_rec(3000, "已消失"), _rec(2000, None)]
    current = [_rec(4000, "新商户"), _rec(1000, None)]
    items = merchant_diff(current, base)
    assert sum(i["diff_cents"] for i in items) == total_expense(current) - total_expense(base)
    by_merchant = {i["merchant"]: i for i in items}
    assert by_merchant["新商户"]["diff_cents"] == 4000
    assert by_merchant["已消失"]["diff_cents"] == -3000
    assert by_merchant[None]["diff_cents"] == -1000  # 1000 - 2000


# ---------------------------------------------------------------- 日期解析


def test_compare_ranges_same_period():
    r = compare_ranges("2026-11-25", "same_period")
    assert r["current"]["start"] == "2026-11-01"
    assert r["current"]["end"] == "2026-11-26"
    assert r["base"]["start"] == "2026-10-01"
    assert r["base"]["end"] == "2026-10-26"
    assert r["current"]["days"] == 25
    assert r["base"]["days"] == 25


def test_compare_ranges_short_prev_month():
    """as_of=03-31，2 月只有 28 天：两边各取 28 天，返回实际日期（左闭右开 end 为次日）。"""
    r = compare_ranges("2026-03-31", "same_period")
    assert r["current"]["start"] == "2026-03-01"
    assert r["current"]["end"] == "2026-03-29"
    assert r["base"]["start"] == "2026-02-01"
    assert r["base"]["end"] == "2026-03-01"
    assert r["current"]["days"] == 28
    assert r["base"]["days"] == 28


def test_compare_ranges_full_month_cross_year():
    r = compare_ranges("2026-01-15", "full_month")
    assert r["current"]["start"] == "2026-01-01"
    assert r["current"]["end"] == "2026-02-01"
    assert r["base"]["start"] == "2025-12-01"
    assert r["base"]["end"] == "2026-01-01"
    assert r["current"]["days"] == 31
    assert r["base"]["days"] == 31


def test_compare_ranges_same_period_cross_year():
    r = compare_ranges("2026-01-15", "same_period")
    assert r["current"]["start"] == "2026-01-01"
    assert r["current"]["end"] == "2026-01-16"
    assert r["base"]["start"] == "2025-12-01"
    assert r["base"]["end"] == "2025-12-16"
