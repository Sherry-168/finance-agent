"""Read-only, deterministic two-period spending attribution for the existing UI."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, PARAM_ERROR, ok
from db import dao
from logic.classify import is_valid_category
from logic.money import cents_to_yuan
from logic.stats import compare_periods, compare_ranges, merchant_diff

router = APIRouter(prefix="/analysis", tags=["analysis"])


class AnalysisRequest(BaseModel):
    category: str | None = None
    mode: Literal["same_period", "full_month"] = "same_period"
    month: str | None = None
    as_of: str | None = None
    session_id: str | None = None
    question: str | None = None


def _anchor(payload: AnalysisRequest) -> date:
    today = date.today()
    if payload.as_of:
        anchor = date.fromisoformat(payload.as_of)
    elif payload.month:
        start = date.fromisoformat(payload.month + "-01")
        day = today.day if payload.month == today.strftime("%Y-%m") else calendar.monthrange(start.year, start.month)[1]
        anchor = start.replace(day=day)
    else:
        anchor = today
    if payload.month and anchor.strftime("%Y-%m") != payload.month:
        raise ValueError("月份与截止日期不一致")
    if anchor.year == 1 and anchor.month == 1 or anchor.year == 9999 and anchor.month == 12:
        raise ValueError("月份超出支持的比较范围")
    return anchor


def _yuan(cents: int | None) -> float | None:
    return float(cents_to_yuan(cents)) if cents is not None else None


def _period(bounds: dict, values: dict) -> dict:
    return {
        "start": bounds["start"],
        "end": (date.fromisoformat(bounds["end"]) - timedelta(days=1)).isoformat(),
        "days": bounds["days"],
        "total": _yuan(values["total_cents"]), "count": values["count"],
        "avg": round(values["avg_cents"] / 100, 2) if values["avg_cents"] is not None else None,
    }


def _evidence(records: list[dict], label: str) -> list[dict]:
    return [{"id": row["id"], "merchant": row.get("merchant"),
             "occurred_at": row["occurred_at"], "amount": _yuan(row["amount_cents"]),
             "category": row["category"], "period": label} for row in records]


@router.post("/compare", summary="双期间消费归因与商户差额")
def compare(payload: AnalysisRequest, conn: Any = Depends(get_db)) -> dict:
    category = (payload.category or "").strip()
    category = None if category in ("", "全部") else category
    if category and not is_valid_category(category):
        raise ApiError(PARAM_ERROR, "类别必须是八个固定类别之一")
    try:
        anchor = _anchor(payload)
        ranges = compare_ranges(anchor.isoformat(), payload.mode)
    except (ValueError, OverflowError):
        raise ApiError(PARAM_ERROR, "月份或截止日期无效，或二者不一致")
    current, baseline = [dao.query_records(
        conn, start=ranges[key]["start"], end=ranges[key]["end"],
        category=category, confirmed=1, user_id=DEFAULT_USER_ID, direction="expense",
    ) for key in ("current", "base")]
    values = compare_periods(current, baseline)
    merchants = [{"merchant": row["merchant"], "current": _yuan(row["current_cents"]),
                  "baseline": _yuan(row["base_cents"]), "difference": _yuan(row["diff_cents"]),
                  "count": sum(1 for item in current if (item.get("merchant") or "").strip() == (row["merchant"] or ""))}
                 for row in merchant_diff(current, baseline)]
    note = "仅分析已确认流水；次数贡献与平均每笔金额贡献为算术分解，不代表因果关系。"
    if values["mode"] != "full":
        note += "至少一期没有消费，不计算次数和单价贡献。"
    return ok({
        "category": category or "全部", "mode": payload.mode,
        "month": anchor.strftime("%Y-%m"), "as_of": anchor.isoformat(),
        "current": _period(ranges["current"], values["current"]),
        "baseline": _period(ranges["base"], values["base"]),
        "difference": _yuan(values["diff_cents"]), "change_pct": values["change_pct"],
        "count_contribution": _yuan(values["count_contribution_cents"]),
        "price_contribution": _yuan(values["price_contribution_cents"]),
        "merchants": merchants,
        "evidence": [*_evidence(current, "本期"), *_evidence(baseline, "基期")],
        "note": note,
    })
