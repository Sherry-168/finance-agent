"""统计逻辑（纯函数）：按类别汇总、按日汇总、时间过滤、环比。

输入：records 字典列表，字段与 records 表一致（occurred_at / amount_cents / category）。
金额统一为 int（分）。
对应接口：/stats/summary、/stats/by-category、/stats/trend。
"""
from __future__ import annotations

from collections import defaultdict


def filter_by_period(records: list[dict], start: str | None = None, end: str | None = None) -> list[dict]:
    """按时间区间 [start, end) 过滤。ISO 字符串比较即时间比较。"""
    result = []
    for r in records:
        t = r["occurred_at"]
        if start and t < start:
            continue
        if end and t >= end:
            continue
        result.append(r)
    return result


def total_expense(records: list[dict]) -> int:
    """总支出（分）。"""
    return sum(int(r["amount_cents"]) for r in records)


def summary(records: list[dict]) -> dict:
    """月度概览：总额（分）、笔数、日均（分，按**活跃天数**计）。

    注意与 `/stats/summary` 的口径差异：本函数是纯函数，拿不到「今天是几号」，
    所以只能用有消费的天数做分母；HTTP 接口的 `daily_avg` 用的是「当月已过天数」。
    两者服务于不同场景（这里给离线分析复用，接口给前端展示），不要互相套用。
    """
    total = total_expense(records)
    cnt = len(records)
    days = len({r["occurred_at"][:10] for r in records}) or 1
    return {"total_cents": total, "count": cnt, "daily_avg_cents": round(total / days)}


def by_category(records: list[dict]) -> list[dict]:
    """按类别汇总，按金额降序。"""
    agg: dict[str, dict] = defaultdict(lambda: {"total_cents": 0, "count": 0})
    for r in records:
        cat = r.get("category") or "其他"
        agg[cat]["total_cents"] += int(r["amount_cents"])
        agg[cat]["count"] += 1
    result = [{"category": k, **v} for k, v in agg.items()]
    result.sort(key=lambda x: -x["total_cents"])
    return result


def category_share(records: list[dict]) -> list[dict]:
    """分类占比（百分比，保留两位小数）。"""
    total = total_expense(records)
    if total == 0:
        return []
    return [
        {
            "category": item["category"],
            "total_cents": item["total_cents"],
            "share": round(item["total_cents"] / total * 100, 2),
        }
        for item in by_category(records)
    ]


def trend(records: list[dict], granularity: str = "day") -> list[dict]:
    """按 day / month 汇总支出趋势，按时间升序。"""
    key_len = 10 if granularity == "day" else 7
    agg: dict[str, int] = defaultdict(int)
    for r in records:
        agg[r["occurred_at"][:key_len]] += int(r["amount_cents"])
    return [{"period": k, "total_cents": v} for k, v in sorted(agg.items())]


def month_over_month(current: list[dict], previous: list[dict]) -> dict:
    """环比：本月 vs 上月。change_pct 为百分比，上月为 0 时返回 None。"""
    cur = total_expense(current)
    prev = total_expense(previous)
    if prev == 0:
        return {"current_cents": cur, "previous_cents": prev, "change_pct": None}
    return {
        "current_cents": cur,
        "previous_cents": prev,
        "change_pct": round((cur - prev) / prev * 100, 2),
    }


def top_category(records: list[dict], n: int = 3) -> list[dict]:
    """支出最多的前 n 个分类。"""
    return by_category(records)[:n]


# ---------------------------------------------------------------------------
# 双期间消费差异分析（第三周：归因分解 + 商户汇总）
# ---------------------------------------------------------------------------

# 未知商户在汇总里的占位键（merchant 为 None / 空时归入这一组）
UNKNOWN_MERCHANT = "（未填商户）"


def _prev_month(year: int, month: int) -> tuple[int, int]:
    """返回上个月 (year, month)。"""
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _days_in_month(year: int, month: int) -> int:
    """返回该月天数。"""
    import calendar

    return calendar.monthrange(year, month)[1]


def compare_ranges(as_of: str | None = None, mode: str = "same_period") -> dict:
    """解析双期间比较的两段日期，返回实际起止日期与天数。

    as_of: 'YYYY-MM-DD'，默认今天（用于确定「本月截至哪一天」）。
    mode:
      - 'same_period'（默认）：本期 = 本月 1 日 ~ as_of；基期 = 上月同期。
        上月较短时两边取相同可用天数（例：as_of=03-31，2 月只有 28 天，
        则两边各取 28 天，本期实际为 03-01 ~ 03-28）。
      - 'full_month'：本期 = 本月整月；基期 = 上月整月。

    返回（区间均为左闭右开 [start, end)）：
    {
      "current": {"start", "end", "days"},
      "base":    {"start", "end", "days"},
      "mode": "same_period" | "full_month",
    }
    """
    import datetime as dt

    if as_of is None:
        as_of = dt.date.today().isoformat()
    d = dt.date.fromisoformat(as_of)
    y, m = d.year, d.month

    if mode == "full_month":
        cur_start = dt.date(y, m, 1)
        cur_end = dt.date(y, m, _days_in_month(y, m)) + dt.timedelta(days=1)
        py, pm = _prev_month(y, m)
        base_start = dt.date(py, pm, 1)
        base_end = dt.date(py, pm, _days_in_month(py, pm)) + dt.timedelta(days=1)
    else:  # same_period
        py, pm = _prev_month(y, m)
        # 上月较短时两边取相同可用天数：以 min(as_of.day, 上月天数) 为截止日
        end_day = min(d.day, _days_in_month(py, pm))
        cur_start = dt.date(y, m, 1)
        cur_end = dt.date(y, m, end_day) + dt.timedelta(days=1)
        base_start = dt.date(py, pm, 1)
        base_end = dt.date(py, pm, end_day) + dt.timedelta(days=1)

    return {
        "current": {
            "start": cur_start.isoformat(),
            "end": cur_end.isoformat(),
            "days": (cur_end - cur_start).days,
        },
        "base": {
            "start": base_start.isoformat(),
            "end": base_end.isoformat(),
            "days": (base_end - base_start).days,
        },
        "mode": mode,
    }


def compare_periods(current: list[dict], base: list[dict]) -> dict:
    """双期间消费差异 + 归因分解（次数贡献 / 单价贡献）。

    current / base：本期 / 基期的已确认流水列表（字段与 records 一致）。
    金额用「分」int；均价用 float 保留精度；贡献结果 round 到分，尾差归入单价贡献。

    算法口径（对齐《五人分工与验收计划》§3）：
    - 两期均有消费：
        次数贡献 = (本期笔数 - 基期笔数) × 基期平均单价
        单价贡献 = 本期笔数 × (本期平均单价 - 基期平均单价)
        两者之和恒等于总差额（尾差统一归入单价贡献）。
    - 某一期无消费：不做分解，直接以 diff 表示「新增 / 减少」的实际金额。
    - 基期金额为零：change_pct = None。

    返回：
    {
      "current": {"total_cents", "count", "avg_cents"},
      "base":    {"total_cents", "count", "avg_cents"},
      "diff_cents": int,
      "change_pct": float | None,
      "mode": "full" | "new_only" | "removed_only",
      "count_contribution_cents": int | None,   # 仅 full
      "price_contribution_cents": int | None,   # 仅 full
    }
    """
    cur_total = total_expense(current)
    base_total = total_expense(base)
    cur_count = len(current)
    base_count = len(base)
    diff = cur_total - base_total

    result: dict = {
        "current": {
            "total_cents": cur_total,
            "count": cur_count,
            "avg_cents": round(cur_total / cur_count, 4) if cur_count else None,
        },
        "base": {
            "total_cents": base_total,
            "count": base_count,
            "avg_cents": round(base_total / base_count, 4) if base_count else None,
        },
        "diff_cents": diff,
        "change_pct": round(diff / base_total * 100, 2) if base_total > 0 else None,
    }

    if cur_count == 0 or base_count == 0:
        result["mode"] = "new_only" if base_count == 0 else "removed_only"
        result["count_contribution_cents"] = None
        result["price_contribution_cents"] = None
        return result

    # 两期均有消费：归因分解，尾差归入单价贡献（后一项）
    base_avg = base_total / base_count
    count_contrib_cents = round((cur_count - base_count) * base_avg)
    price_contrib_cents = diff - count_contrib_cents

    result["mode"] = "full"
    result["count_contribution_cents"] = count_contrib_cents
    result["price_contribution_cents"] = price_contrib_cents
    return result


def merchant_diff(current: list[dict], base: list[dict]) -> list[dict]:
    """按商户汇总两期差额；未知商户（merchant 为空）单独一组，各组差额之和 = 总差额。

    返回 list[dict]，按 diff_cents 降序：
    [{"merchant": str | None, "current_cents": int, "base_cents": int, "diff_cents": int}]
    merchant 为 None 表示「未知商户」组。
    """
    def _aggregate(records: list[dict]) -> dict[str, int]:
        agg: dict[str, int] = defaultdict(int)
        for r in records:
            merchant = (r.get("merchant") or "").strip() or UNKNOWN_MERCHANT
            agg[merchant] += int(r["amount_cents"])
        return agg

    cur_agg = _aggregate(current)
    base_agg = _aggregate(base)
    merchants = set(cur_agg) | set(base_agg)

    result = []
    for name in merchants:
        c = cur_agg.get(name, 0)
        b = base_agg.get(name, 0)
        result.append(
            {
                "merchant": None if name == UNKNOWN_MERCHANT else name,
                "current_cents": c,
                "base_cents": b,
                "diff_cents": c - b,
            }
        )
    result.sort(key=lambda x: (-x["diff_cents"], str(x["merchant"])))
    return result
