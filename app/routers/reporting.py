"""Read-only reporting for confirmed expenses."""
from collections import Counter
from datetime import date, timedelta

from fastapi import APIRouter, Depends

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, PARAM_ERROR, ok
from app.routers.records import _exclusive_end, _to_item
from app.routers.stats import _check_month, _month_bounds
from db import dao

router = APIRouter(tags=["reporting"])


def rows(conn, start, end, category=None):
    return dao.query_records(conn, start=start, end=end, category=category,
                             user_id=DEFAULT_USER_ID, confirmed=1)


@router.get("/records/export")
def export_records(start: str | None = None, end: str | None = None,
                   category: str | None = None, conn=Depends(get_db)):
    end = _exclusive_end(end)
    if start:
        try:
            start = date.fromisoformat(start).isoformat()
        except ValueError as exc:
            raise ApiError(PARAM_ERROR, "开始日期格式应为 YYYY-MM-DD") from exc
    if start and end and start >= end:
        raise ApiError(PARAM_ERROR, "开始日期不能晚于结束日期")
    category = dao.resolve_record_category(conn, category, user_id=DEFAULT_USER_ID) if category else None
    return ok({"items": [_to_item(row) for row in rows(conn, start, end, category)]})


@router.get("/stats/insights")
def insights(month: str, conn=Depends(get_db)):
    month = _check_month(month)
    start, end = _month_bounds(month)
    first, stop = date.fromisoformat(start), date.fromisoformat(end)
    today = date.today()
    elapsed = max(0, (min(stop, today + timedelta(days=1)) - first).days)
    previous = first - timedelta(days=1) if first > date.min else None
    comparison_days = min(elapsed, previous.day) if previous else 0
    current = rows(conn, start, end)
    baseline = rows(conn, previous.replace(day=1).isoformat(),
                    (previous.replace(day=1) + timedelta(days=comparison_days)).isoformat()) if comparison_days else []
    merchants, categories, daily = Counter(), Counter(), Counter()
    for row in current:
        amount = row["amount_cents"]
        merchants[(row["merchant"] or "").strip()] += amount
        categories[row["category"]] += amount
        daily[row["occurred_at"][:10]] += amount
    end_comparison = (first + timedelta(days=comparison_days)).isoformat()
    comparable = [row for row in current if row["occurred_at"][:10] < end_comparison]
    return ok({
        "items": [_to_item(row) for row in current],
        "baseline_items": [_to_item(row) for row in baseline],
        "elapsed_end": (first + timedelta(days=elapsed)).isoformat(),
        "elapsed": elapsed, "comparison_days": comparison_days,
        "comparison_end": end_comparison,
        "baseline_cents": sum(row["amount_cents"] for row in baseline),
        "comparison_cents": sum(row["amount_cents"] for row in comparable),
        "merchants": merchants.most_common(), "categories": categories.most_common(),
        "daily": sorted(daily.items()), "total_cents": sum(daily.values()),
    })
