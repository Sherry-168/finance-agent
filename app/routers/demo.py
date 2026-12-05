"""演示数据路由：一键灌入示例账单与预算、清空演示数据。

面向评审场景：无需自造数据即可跑通「明细 / 统计 / 预算」三条主链路。
示例账单优先使用 `demo_bills.csv`（60 笔 / 2 个月，对齐方案文档 §8 与 docs/api.md），
缺失时回退到旧的 `data/sample_transactions.csv`。两者均按 utf-8-sig 读取以兼容 Excel BOM。
"""
from __future__ import annotations

import csv
from typing import Any

from fastapi import APIRouter, Depends

from app.core.config import PROJECT_ROOT
from app.core.db import get_db
from app.core.response import ApiError, NOT_FOUND, ok
from db import dao
from logic.budget import remind_text
from logic.classify import classify
from logic.money import cents_to_yuan, yuan_to_cents

router = APIRouter(prefix="/demo", tags=["demo"])

SAMPLE_CSV = PROJECT_ROOT / "fixtures" / "demo_bills.csv"
LEGACY_SAMPLE_CSV = PROJECT_ROOT / "data" / "sample_transactions.csv"

# 演示预算：刻意覆盖 normal / warning / over 三态，方便答辩展示预警效果
_DEMO_BUDGETS = [
    (None, 400_000),
    ("餐饮", 120_000),
    ("交通", 50_000),
    ("娱乐", 10_000),
]


def _read_sample_rows() -> list[dict[str, Any]]:
    """读取示例账单 CSV，返回可直接入库的记录列表（金额已转「分」）。"""
    csv_path = SAMPLE_CSV if SAMPLE_CSV.exists() else LEGACY_SAMPLE_CSV
    if not csv_path.exists():
        raise ApiError(NOT_FOUND, "示例账单缺失：fixtures/demo_bills.csv / data/sample_transactions.csv")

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


@router.post("/load", summary="灌入演示数据")
def load_demo(conn: Any = Depends(get_db)) -> dict[str, Any]:
    """导入示例账单并布置预算；已导入过则幂等返回，不重复堆数据。"""
    if not dao.count_records(conn, user_id=dao.DEMO_LEDGER):
        records = _read_sample_rows()
        if not records:
            raise ApiError(NOT_FOUND, "示例账单为空")
        month = max(row["occurred_at"][:7] for row in records)
        dao.seed_demo_ledger(conn, records, month, _DEMO_BUDGETS)
    records = dao.query_records(conn, user_id=dao.DEMO_LEDGER)

    return ok(
        {
            "records": len(records),
            "months": len({record["occurred_at"][:7] for record in records}),
            "receipts": 0,  # 小票 OCR 第二周接入，此处如实返回 0
        }
    )


@router.post("/reset", summary="清空演示数据")
def reset_demo(conn: Any = Depends(get_db)) -> dict[str, Any]:
    return ok(dao.reset_demo_ledger(conn))


@router.get("/preview", summary="查看演示账本")
def preview_demo(conn: Any = Depends(get_db)) -> dict[str, Any]:
    """在演示入口集中展示分月统计、近期流水和样例预算。"""
    records = dao.query_records(conn, user_id=dao.DEMO_LEDGER, confirmed=1)
    totals: dict[str, int] = {}
    for row in records:
        month = row["occurred_at"][:7]
        totals[month] = totals.get(month, 0) + row["amount_cents"]
    budget_month = max(totals, default=None)
    budgets = dao.budget_alerts(conn, budget_month, user_id=dao.DEMO_LEDGER) if budget_month else []
    return ok({
        "monthly_totals": [
            {"month": month, "total": float(cents_to_yuan(total))}
            for month, total in sorted(totals.items(), reverse=True)
        ],
        "recent_records": [
            {"date": row["occurred_at"][:10], "category": row["category"], "merchant": row["merchant"],
             "amount": float(cents_to_yuan(row["amount_cents"]))}
            for row in records[:10]
        ],
        "budget_month": budget_month,
        "budgets": [
            {"category": row["category"], "status": row["status"], "used_ratio": row["used_ratio"],
             "spent": float(cents_to_yuan(row["spent_cents"])), "limit": float(cents_to_yuan(row["limit_cents"])),
             "remaining": float(cents_to_yuan(row["remaining_cents"])),
             "reminder": remind_text(row["category"], row)}
            for row in budgets
        ],
    })
