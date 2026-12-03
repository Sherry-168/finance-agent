"""演示数据路由：一键灌入示例账单与预算、清空演示数据。

面向评审场景：无需自造数据即可跑通「明细 / 统计 / 预算」三条主链路。
示例账单优先使用 `demo_bills.csv`（60 笔 / 2 个月，对齐方案文档 §8 与 docs/api.md），
缺失时回退到旧的 `data/sample_transactions.csv`。两者均按 utf-8-sig 读取以兼容 Excel BOM。
"""
from __future__ import annotations

import csv
import datetime as dt
import json
from typing import Any

from fastapi import APIRouter, Depends

from app.core.config import DEFAULT_USER_ID, PROJECT_ROOT
from app.core.db import get_db
from app.core.response import ApiError, NOT_FOUND, ok
from db import dao
from logic.classify import classify
from logic.money import yuan_to_cents

router = APIRouter(prefix="/demo", tags=["demo"])

SAMPLE_CSV = PROJECT_ROOT / "demo_bills.csv"
LEGACY_SAMPLE_CSV = PROJECT_ROOT / "data" / "sample_transactions.csv"

# 演示预算：刻意覆盖 normal / warning / over 三态，方便答辩展示预警效果
_DEMO_BUDGETS: list[tuple[str | None, int]] = [
    (None, 4000),
    ("餐饮", 1200),
    ("交通", 500),
    ("娱乐", 100),
]


def _read_sample_rows() -> list[dict[str, Any]]:
    """读取示例账单 CSV，返回可直接入库的记录列表（金额已转「分」）。"""
    csv_path = SAMPLE_CSV if SAMPLE_CSV.exists() else LEGACY_SAMPLE_CSV
    if not csv_path.exists():
        raise ApiError(NOT_FOUND, "示例账单缺失：demo_bills.csv / data/sample_transactions.csv")

    records: list[dict[str, Any]] = []
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row.get("date") or not row.get("amount"):
                continue
            occurred_at = f"{row['date']} {row.get('time') or '00:00'}:00"
            description = row.get("description") or ""
            merchant = row.get("merchant") or None
            records.append(
                {
                    "amount_cents": yuan_to_cents(row["amount"]),
                    "category": classify(f"{description} {merchant or ''}"),
                    "merchant": merchant,
                    "occurred_at": occurred_at,
                    "source": "demo",
                    "raw_text": description,
                    "note": None,
                }
            )
    return records


def _seed_budgets(conn, month: str) -> None:
    """Only create missing budgets; track ownership without replacing user values."""
    with conn:
        for category, amount in _DEMO_BUDGETS:
            result = conn.execute(
                """INSERT OR IGNORE INTO budgets (user_id,category,month,amount_cents)
                   VALUES (?,?,?,?)""", (DEFAULT_USER_ID, category or "", month, amount * 100),
            )
            if result.rowcount:
                conn.execute("INSERT INTO demo_budget_ownership (budget_id) VALUES (?)", (result.lastrowid,))


@router.post("/load", summary="灌入演示数据")
def load_demo(conn: Any = Depends(get_db)) -> dict[str, Any]:
    """导入示例账单并布置预算；已导入过则幂等返回，不重复堆数据。"""
    existing = [
        record
        for record in dao.query_records(conn, user_id=DEFAULT_USER_ID)
        if record["source"] == "demo"
    ]
    if existing:
        return ok(
            {
                "records": len(existing),
                "months": len({record["occurred_at"][:7] for record in existing}),
                "receipts": 0,
            }
        )

    records = _read_sample_rows()
    dao.add_records(conn, records, user_id=DEFAULT_USER_ID, confirmed=1)
    _seed_budgets(conn, dt.date.today().strftime("%Y-%m"))

    return ok(
        {
            "records": len(records),
            "months": len({record["occurred_at"][:7] for record in records}),
            "receipts": 0,  # 小票 OCR 第二周接入，此处如实返回 0
        }
    )


@router.post("/reset", summary="清空演示数据")
def reset_demo(conn: Any = Depends(get_db)) -> dict[str, Any]:
    """Remove only demo-owned data; preserve personal records, budgets and alerts."""
    with conn:
        demo_ids = {row["id"] for row in conn.execute(
            "SELECT id FROM records WHERE user_id=? AND source='demo'", (DEFAULT_USER_ID,))}
        demo_budgets = {(row["month"], row["category"]) for row in conn.execute(
            """SELECT b.month,b.category FROM budgets b JOIN demo_budget_ownership d
               ON d.budget_id=b.id WHERE b.user_id=?""", (DEFAULT_USER_ID,))}
        deleted_notifications = _clear_demo_notifications(conn, demo_ids, demo_budgets)
        deleted_records = conn.execute(
            "DELETE FROM records WHERE user_id=? AND source='demo'", (DEFAULT_USER_ID,)).rowcount
        deleted_budgets = conn.execute(
            """DELETE FROM budgets WHERE user_id=? AND id IN
               (SELECT budget_id FROM demo_budget_ownership)""", (DEFAULT_USER_ID,)).rowcount
    return ok(
        {
            "deleted_records": deleted_records,
            "deleted_budgets": deleted_budgets,
            "deleted_notifications": deleted_notifications,
        }
    )


def _clear_demo_notifications(conn, record_ids: set, budget_keys: set) -> int:
    deleted = 0
    for row in dao.list_notifications(conn, user_id=DEFAULT_USER_ID):
        try:
            data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        demo_anomaly = row["type"] == "anomaly" and data.get("record_id") in record_ids
        demo_budget = row["type"].startswith("budget_") and (data.get("month"), row["category"] or "") in budget_keys
        if demo_anomaly or demo_budget:
            deleted += conn.execute("DELETE FROM notifications WHERE id=? AND user_id=?",
                                    (row["id"], DEFAULT_USER_ID)).rowcount
    return deleted
