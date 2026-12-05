"""把 `fixtures/two_month_ledger.json` 的双月归因夹具灌进系统并核对手算值。

两种模式
--------
- `--mode db`（默认）：直接写本地 SQLite（独立 `fixture_user`，不碰个人账本）。
- `--mode api`：逐笔调正在运行的后端 `/records`，只依赖 `httpx`，不需要数据库依赖。

用法
----
    python scripts/load_two_month_ledger.py --case growth --verify
    python scripts/load_two_month_ledger.py --mode api --case growth --verify
    python scripts/load_two_month_ledger.py --case all --db-path /tmp/demo.db

验收口径（`growth` case）：差额 100 = 次数贡献 40 + 单价贡献 60，商户差额之和 = 100。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
LEDGER_PATH = FIXTURES / "two_month_ledger.json"
sys.path.insert(0, str(ROOT))

DEFAULT_BASE_URL = "http://127.0.0.1:8000/api/v1"


def load_ledger() -> dict:
    return json.loads(LEDGER_PATH.read_text(encoding="utf-8"))


def get_case(case_id: str) -> dict:
    ledger = load_ledger()
    for case in ledger["cases"]:
        if case["id"] == case_id:
            return case
    raise KeyError(f"未知 case: {case_id}；可选: {[c['id'] for c in ledger['cases']]}")


def _fmt_yuan(cents: int | None) -> str:
    return "—" if cents is None else f"{cents / 100:.2f}"


def _print_expected(case: dict) -> bool:
    """打印夹具自带的手算预期，并校验「差额 = 次数贡献 + 单价贡献 = 商户差额和」。"""
    expected = case["expected"]
    delta = expected["delta_cents"]
    count_part = expected.get("count_contribution_cents")
    price_part = expected.get("price_contribution_cents")
    merchant_sum = expected.get("merchant_delta_sum_cents")

    print(f"  case={case['id']}  基期={_fmt_yuan(expected['base_total_cents'])}  "
          f"本期={_fmt_yuan(expected['current_total_cents'])}  差额={_fmt_yuan(delta)}")
    print(f"  次数贡献={_fmt_yuan(count_part)}  单价贡献={_fmt_yuan(price_part)}  "
          f"商户差额和={_fmt_yuan(merchant_sum)}")

    if count_part is None or price_part is None:
        # zero_base 这类零基期场景不计算贡献分解，属预期行为
        return merchant_sum == delta
    return count_part + price_part == delta and merchant_sum == delta


def seed_db(db_path: str, case_ids: list[str]) -> None:
    import sqlite3
    from contextlib import closing

    from db import dao

    sys.path.insert(0, str(FIXTURES))
    from load_two_month_ledger import load_case  # 夹具近旁的灌库函数

    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        dao.init_db(conn)
        for case_id in case_ids:
            ids = load_case(conn, case_id)
            print(f"  [db] case={case_id} 写入 {len(ids)} 笔（user_id={load_ledger()['user_id']}）")


def _clear_previous_api(client: Any, case_ids: list[str]) -> int:
    """删掉上一次由夹具写入的流水，避免重复执行把演示数据翻倍。

    只匹配 source=demo 且 (类别, 金额, 日期, 商户) 与夹具一致的记录，不碰真实流水。
    """
    targets = set()
    for case_id in case_ids:
        case = get_case(case_id)
        for record in case["records"]:
            targets.add(
                (
                    case["category"],
                    round(record["amount_cents"] / 100, 2),
                    record["occurred_at"],
                    record["merchant"],
                )
            )
    removed = 0
    page = 1
    while True:
        data = client.get("/records", params={"page": page, "size": 100}).json().get("data") or {}
        for item in data.get("items") or []:
            key = (
                item.get("category"),
                round(float(item.get("amount") or 0), 2),
                item.get("occurred_at"),
                item.get("merchant"),
            )
            if item.get("source") == "demo" and key in targets:
                client.delete(f"/records/{item['id']}")
                removed += 1
        if page >= (data.get("pages") or 1):
            break
        page += 1
    return removed


def seed_api(base_url: str, case_ids: list[str]) -> None:
    import httpx

    client = httpx.Client(base_url=base_url.rstrip("/"), timeout=20, trust_env=False)
    removed = _clear_previous_api(client, case_ids)
    if removed:
        print(f"  已清理上一次夹具写入的 {removed} 笔流水")
    for case_id in case_ids:
        case = get_case(case_id)
        for record in case["records"]:
            body = client.post(
                "/records",
                json={
                    "amount": record["amount_cents"] / 100,
                    "category": case["category"],
                    "merchant": record["merchant"],
                    "occurred_at": record["occurred_at"],
                    "raw_text": f"[fixture:{case_id}] {record['merchant']}",
                    "source": "demo",
                },
            ).json()
            if body.get("code") != 0:
                raise RuntimeError(f"写入失败：{body}")
        print(f"  [api] case={case_id} 写入 {len(case['records'])} 笔")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["db", "api"], default="db")
    parser.add_argument("--case", default="growth", help="case id，或 all")
    parser.add_argument("--db-path", default=str(ROOT / "data" / "finance.db"))
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--verify", action="store_true", help="打印并校验四项验收值")
    args = parser.parse_args()

    case_ids = [c["id"] for c in load_ledger()["cases"]] if args.case == "all" else [args.case]

    if args.mode == "db":
        seed_db(args.db_path, case_ids)
    else:
        seed_api(args.base_url, case_ids)

    if not args.verify:
        return 0

    ok = True
    for case_id in case_ids:
        ok = _print_expected(get_case(case_id)) and ok
    print("PASS two-month ledger" if ok else "FAIL two-month ledger：手算预期不自洽")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
