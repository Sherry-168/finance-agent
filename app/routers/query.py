"""自然语言查账。

链路：`logic.query_parser.extract_slots` 抽槽位（时间 / 类别 / 聚合方式）
→ `resolve_time_range` 换算绝对区间 → `dao` 取真实流水 → 后端模板拼 `answer_text`。
模型全程不参与算数，答案只来自已确认记录，草稿不计入。
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, PARAM_ERROR, ok
from db import dao
from logic.classify import known_categories
from logic.money import cents_to_yuan
from logic.query_parser import extract_slots

router = APIRouter(tags=["query"])


class QuestionRequest(BaseModel):
    """查账入参。"""

    question: str = Field(..., min_length=1, description="自然语言问题，如「我上个月吃饭花了多少？」")
    session_id: str | None = None


def _money(cents: int) -> str:
    return f"¥{float(cents_to_yuan(cents)):,.2f}"


def _money_yuan(value: float) -> str:
    """已经是「元」的数值直接格式化，避免反复换算引入误差。"""
    return f"¥{float(value):,.2f}"


def _period_label(start: str, end_inclusive: str) -> str:
    """把闭区间转成口语化时间标签：整月 → 「10 月」，单日 → 日期，其余 → 区间。"""
    start_day = date.fromisoformat(start)
    end_day = date.fromisoformat(end_inclusive)
    next_year, next_month = (start_day.year + 1, 1) if start_day.month == 12 else (
        start_day.year,
        start_day.month + 1,
    )
    is_full_month = start_day.day == 1 and end_day + timedelta(days=1) == date(next_year, next_month, 1)
    if is_full_month:
        prefix = "" if start_day.year == date.today().year else f"{start_day.year} 年 "
        return f"{prefix}{start_day.month} 月"
    if start_day == end_day:
        return start_day.isoformat()
    return f"{start} 至 {end_inclusive}"


_EMPTY_LABEL = {"category": "未分类", "merchant": "未填写商户", "date": "未填写日期"}


def _group_by_category(records: list[dict], dimension: str = "category") -> list[dict]:
    """按类别汇总（分 → 元），默认按金额降序。

    排序使用整数分（`_cents`），不拿元浮点比较；`_cents` 只供内部排序，
    返回给接口前由 `_strip_internal` 移除。
    """
    buckets: dict[str, dict[str, int]] = {}
    for record in records:
        label = record.get(dimension) or _EMPTY_LABEL.get(dimension, "未填写")
        bucket = buckets.setdefault(label, {"total_cents": 0, "count": 0})
        bucket["total_cents"] += int(record["amount_cents"])
        bucket["count"] += 1
    rows = [
        {
            dimension: name,
            "total": float(cents_to_yuan(v["total_cents"])),
            "count": v["count"],
            "_cents": v["total_cents"],
        }
        for name, v in buckets.items()
    ]
    rows.sort(key=lambda row: row["_cents"], reverse=True)
    return rows


def _group_by_day(records: list[dict]) -> list[dict]:
    """按天汇总（分 → 元），按日期升序（折线图需要连续时间轴）。"""
    buckets: dict[str, dict[str, int]] = {}
    for record in records:
        day = record["occurred_at"][:10]
        bucket = buckets.setdefault(day, {"total_cents": 0, "count": 0})
        bucket["total_cents"] += int(record["amount_cents"])
        bucket["count"] += 1
    return [
        {
            "date": day,
            "total": float(cents_to_yuan(v["total_cents"])),
            "count": v["count"],
            "_cents": v["total_cents"],
        }
        for day, v in sorted(buckets.items())
    ]


def _strip_internal(rows: list[dict]) -> list[dict]:
    """移除内部排序键，保证对外 table 结构不变。"""
    for row in rows:
        row.pop("_cents", None)
    return rows


def _sum_cents(records: list[dict]) -> int:
    return sum(int(record["amount_cents"]) for record in records)


def _empty_slots(slots: dict) -> dict[str, Any]:
    return {
        "time_range": [slots["start"], slots["end"]],
        "categories": slots["categories"],
        "agg": slots["agg"],
        "group_by": slots["group_by"],
    }


@router.post("/query", summary="自然语言查账")
def query_records(payload: QuestionRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """返回槽位、回答文案与明细表；数字全部由数据库聚合得出。"""
    try:
        slots = extract_slots(payload.question)
    except (ValueError, OverflowError):
        raise ApiError(PARAM_ERROR, "查询时间范围无效，请输入有效的天数或月份")
    start, end_exclusive = slots["start"], slots["end"]
    # 内部左闭右开，对外契约 time_range 为闭区间
    end_inclusive = (date.fromisoformat(end_exclusive) - timedelta(days=1)).isoformat()
    slots_out = _empty_slots(slots)
    slots_out["time_range"] = [start, end_inclusive]

    categories = slots["categories"]
    label = _period_label(start, end_inclusive)
    # 「近 7 天」这类相对区间直接沿用用户口语，比打印两个日期更自然
    relative = re.match(r"近(\d+)(天|个月)", slots.get("time_expr") or "")
    if relative:
        label = f"最近 {relative.group(1)} {relative.group(2)}"

    # ---------------- 环比：本月 vs 上月（或本周 vs 上周 / 今年 vs 去年）
    if slots["agg"] == "compare" and slots.get("compare_start") and slots.get("compare_end"):
        current = dao.query_records(
            conn, start=start, end=end_exclusive, confirmed=1, user_id=DEFAULT_USER_ID, direction="expense"
        )
        base_start, base_end_exclusive = slots["compare_start"], slots["compare_end"]
        base = dao.query_records(
            conn, start=base_start, end=base_end_exclusive, confirmed=1, user_id=DEFAULT_USER_ID, direction="expense"
        )
        if categories:
            current = [row for row in current if row["category"] in categories]
            base = [row for row in base if row["category"] in categories]
        base_label = _period_label(
            base_start,
            (date.fromisoformat(base_end_exclusive) - timedelta(days=1)).isoformat(),
        )
        cur_cents, base_cents = _sum_cents(current), _sum_cents(base)
        delta = cur_cents - base_cents
        trend_word = "多" if delta >= 0 else "少"
        if base_cents:
            pct = f"（{delta / base_cents * 100:+.0f}%）"
        else:
            pct = ""
        if not current and not base:
            answer = f"{label}和{base_label}都没有已确认的消费记录。"
        elif not base:
            answer = f"{base_label}没有记录可比；{label}共支出 {_money(cur_cents)}，{len(current)} 笔。"
        else:
            answer = (
                f"{label}共支出 {_money(cur_cents)}，比{base_label}"
                f"{trend_word} {_money(abs(delta))}{pct}；"
                f"{base_label}为 {_money(base_cents)}（{len(base)} 笔）。"
            )
        return ok(
            {
                "slots": slots_out,
                "answer_text": answer,
                "table": [
                    {"period": label, "total": float(cents_to_yuan(cur_cents)), "count": len(current)},
                    {"period": base_label, "total": float(cents_to_yuan(base_cents)), "count": len(base)},
                ],
            }
        )

    # ---------------- 趋势：按天汇总
    if slots["agg"] == "trend":
        records = dao.query_records(
            conn, start=start, end=end_exclusive, confirmed=1, user_id=DEFAULT_USER_ID, direction="expense"
        )
        if categories:
            records = [row for row in records if row["category"] in categories]
        if not records:
            return ok(
                {
                    "slots": slots_out,
                    "answer_text": f"{label}，没有已确认的消费记录。",
                    "table": [],
                }
            )
        table = _group_by_day(records)
        peak = max(table, key=lambda row: row["_cents"])
        total_cents = _sum_cents(records)
        answer = (
            f"{label}，共支出 {_money(total_cents)}，共 {len(records)} 笔；"
            f"最高的一天是 {peak['date']}（{_money_yuan(peak['total'])}）。"
        )
        return ok({"slots": slots_out, "answer_text": answer, "table": _strip_internal(table)})

    # ---------------- 其余：先取区间内真实流水（一次查询后在内存里按类别过滤）
    records = dao.query_records(
        conn, start=start, end=end_exclusive, confirmed=1, user_id=DEFAULT_USER_ID, direction="expense"
    )
    if categories:
        records = [row for row in records if row["category"] in categories]

    if not records:
        return ok(
            {
                "slots": slots_out,
                "answer_text": f"{label}，没有找到已确认的消费记录，先记几笔再问我吧。",
                "table": [],
            }
        )

    total_cents = _sum_cents(records)

    # ---------------- 排行：哪类/哪天花得最多（或最少），支持 Top-N
    if slots["agg"] == "top":
        dimension = slots["group_by"] or "category"
        rows_all = _group_by_day(records) if dimension == "date" else _group_by_category(records, dimension)
        ascending = slots.get("order") == "asc"
        rows_all.sort(key=lambda row: row["_cents"], reverse=not ascending)
        limit = slots.get("limit")
        rows = rows_all[:limit] if limit else rows_all

        total_yuan = float(cents_to_yuan(total_cents))
        def name_of(row):
            return row[dimension]

        item_word = {"date": "一天", "category": "类别", "merchant": "商户"}.get(dimension, "项")

        if ascending:
            head = f"{label}，花得最少的{item_word}是「{name_of(rows[0])}」，共 {_money_yuan(rows[0]['total'])}"
        else:
            head = f"{label}，花得最多的{item_word}是「{name_of(rows[0])}」，共 {_money_yuan(rows[0]['total'])}"

        if limit and len(rows) > 1 and not ascending:
            listing = "、".join(
                f"{name_of(row)} {_money_yuan(row['total'])}" for row in rows
            )
            answer = f"{label}，花得最多的前 {len(rows)} 个{item_word}：{listing}。"
        else:
            share = rows[0]["total"] / total_yuan if total_yuan else 0.0
            answer = f"{head}（{share * 100:.0f}%），{rows[0]['count']} 笔。"

        slots_out["order"] = "asc" if ascending else "desc"
        slots_out["group_by"] = dimension
        if limit:
            slots_out["limit"] = limit
        return ok({"slots": slots_out, "answer_text": answer, "table": _strip_internal(rows)})

    rows = _group_by_category(records)

    # ---------------- 汇总：指定类别或全部
    if categories:
        category_text = "、".join(f"「{name}」" for name in known_categories() if name in categories)
        answer = (
            f"{label}，{category_text}共支出 {_money(total_cents)}，共 {len(records)} 笔。"
        )
    else:
        answer = f"{label}，共支出 {_money(total_cents)}，共 {len(records)} 笔。"
        if len(rows) > 1:
            top = rows[0]
            answer += (
                f"其中「{top['category']}」花得最多，"
                f"{_money_yuan(top['total'])}。"
            )

    return ok({"slots": slots_out, "answer_text": answer, "table": _strip_internal(rows)})
