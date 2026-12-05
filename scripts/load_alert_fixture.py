"""把 `fixtures/alert_fixture.json` 灌进系统，验证橙 / 红提醒横幅。

两种模式
--------
- `--mode db`（默认）：直接写本地 SQLite，用独立 `fixture_alert` 用户，**不碰个人账本**。
- `--mode api`：调正在运行的后端，适合现场演示（只依赖 `httpx`，不需要数据库依赖）。

用法
----
    python scripts/load_alert_fixture.py                      # 本地库写入并自检
    python scripts/load_alert_fixture.py --mode api --verify  # 写给正在跑的后端并读回 /alerts
    python scripts/load_alert_fixture.py --db-path /tmp/demo.db

验收口径来自夹具自身：`budgets[].expected_status` 与 `expected_alerts[]`
（餐饮 90/100 → warning 橙；娱乐 130/100 → over 红）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "alert_fixture.json"
sys.path.insert(0, str(ROOT))

DEFAULT_BASE_URL = "http://127.0.0.1:8000/api/v1"
DEMO_USER = "fixture_alert"


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _records(fixture: dict) -> list[dict]:
    """把「第几天」落到当前月，保证任何时候跑都能触发当月预算。"""
    today = date.today()
    rows = []
    for item in fixture["records"]:
        day = min(int(item["day"]), 28)
        raw_text = item.get("raw_text") or item.get("note") or "alert fixture"
        rows.append(
            {
                "amount": float(item["amount"]),
                "category": item["category"],
                "merchant": item.get("merchant"),
                "raw_text": raw_text,
                "occurred_at": today.replace(day=day).isoformat(),
            }
        )
    return rows


# ---------------------------------------------------------------- db 模式


def seed_db(db_path: str, fixture: dict) -> dict:
    import sqlite3
    from contextlib import closing

    from db import dao
    from logic.money import yuan_to_cents

    month = date.today().strftime("%Y-%m")
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        dao.init_db(conn)
        # 幂等：先清掉该夹具用户的旧数据，避免重复执行导致金额累加（90 变 180）
        dao.delete_all_records(conn, user_id=DEMO_USER)
        dao.delete_all_budgets(conn, user_id=DEMO_USER)
        dao.clear_notifications(conn, user_id=DEMO_USER)
        for budget in fixture["budgets"]:
            dao.set_budget(
                conn,
                month=month,
                amount_cents=yuan_to_cents(budget["amount"]),
                category=budget["category"],
                user_id=DEMO_USER,
            )
        for record in _records(fixture):
            dao.add_record(
                conn,
                {
                    "amount_cents": yuan_to_cents(record["amount"]),
                    "category": record["category"],
                    "merchant": record["merchant"],
                    "occurred_at": record["occurred_at"],
                    "source": "demo",
                    "raw_text": record["raw_text"],
                },
                user_id=DEMO_USER,
            )
        scan = dao.scan_and_notify(conn, month=month, user_id=DEMO_USER)
        alerts = [
            {"type": row["type"], "category": row["category"], "level": row["level"]}
            for row in dao.list_notifications(conn, unread_only=True, user_id=DEMO_USER)
        ]
        statuses = {row["category"]: row["status"] for row in dao.budget_alerts(conn, month, DEMO_USER)}
        return {"scan": scan, "alerts": alerts, "statuses": statuses}


# ---------------------------------------------------------------- api 模式


def _clear_previous_api(client: Any, fixture: dict) -> int:
    """删掉上一次由本夹具写入的流水，保证重复执行不累加。

    只删「source=demo 且 金额/类别/日期 与夹具完全一致」的记录，不会碰用户的真实流水。
    `/demo/reset` 清的是独立演示账本，管不到 `/records` 写入的个人账本，所以不能靠它。
    """
    targets = {
        (record["category"], round(record["amount"], 2), record["occurred_at"])
        for record in _records(fixture)
    }
    removed = 0
    page = 1
    while True:
        data = client.get("/records", params={"page": page, "size": 100}).json().get("data") or {}
        for item in data.get("items") or []:
            key = (item.get("category"), round(float(item.get("amount") or 0), 2), item.get("occurred_at"))
            if item.get("source") == "demo" and key in targets:
                client.delete(f"/records/{item['id']}")
                removed += 1
        if page >= (data.get("pages") or 1):
            break
        page += 1
    return removed


def seed_api(base_url: str, fixture: dict) -> dict:
    import httpx

    client = httpx.Client(base_url=base_url.rstrip("/"), timeout=20, trust_env=False)
    month = date.today().strftime("%Y-%m")
    removed = _clear_previous_api(client, fixture)
    if removed:
        print(f"  已清理上一次夹具写入的 {removed} 笔流水")
    for budget in fixture["budgets"]:
        body = client.post(
            "/budgets",
            json={"month": month, "category": budget["category"], "amount": budget["amount"]},
        ).json()
        if body.get("code") != 0:
            raise RuntimeError(f"写入预算失败：{body}")
    for record in _records(fixture):
        body = client.post(
            "/records",
            json={
                "amount": record["amount"],
                "category": record["category"],
                "merchant": record["merchant"],
                "occurred_at": record["occurred_at"],
                "raw_text": record["raw_text"],
                "source": "demo",
            },
        ).json()
        if body.get("code") != 0:
            raise RuntimeError(f"写入流水失败：{body}")
    data = client.get("/alerts", params={"month": month}).json().get("data") or {}
    alerts = [
        {"type": item.get("type"), "category": item.get("category"), "level": item.get("level")}
        for item in (data.get("items") or [])
    ]
    return {"alerts": alerts, "month": month}


# ---------------------------------------------------------------- 验收


def _verify(fixture: dict, result: dict) -> bool:
    expected = {
        (item["type"], item["category"], item["level"]) for item in fixture.get("expected_alerts", [])
    }
    actual = {(item["type"], item["category"], item["level"]) for item in result["alerts"]}
    statuses = result.get("statuses") or {}
    expected_status = {
        budget["category"]: budget["expected_status"]
        for budget in fixture["budgets"]
        if budget.get("expected_status")
    }

    if statuses:
        print(f"  预算状态：{statuses}")
    print(f"  实际提醒：{sorted(actual)}")
    ok = expected <= actual
    # expected_status 只有 db 模式能直接读库；api 模式以 /alerts 为准，不参与断言
    if expected_status and statuses:
        ok = ok and all(statuses.get(category) == status for category, status in expected_status.items())
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["db", "api"], default="db")
    parser.add_argument("--db-path", default=str(ROOT / "data" / "finance.db"))
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--verify", action="store_true", help="写入后读回并对照夹具的 expected_* 断言")
    args = parser.parse_args()

    fixture = load_fixture()
    if args.mode == "db":
        result = seed_db(args.db_path, fixture)
        print(f"[ok] 已写入 {args.db_path}（user_id={DEMO_USER}，月份={date.today():%Y-%m}）")
    else:
        result = seed_api(args.base_url, fixture)
        print(f"[ok] 已写入后端 {args.base_url}")

    if not args.verify:
        return 0
    ok = _verify(fixture, result)
    print("PASS alert fixture" if ok else "FAIL alert fixture：实际提醒与 expected_alerts 不一致")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
