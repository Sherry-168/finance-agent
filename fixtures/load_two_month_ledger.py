"""把固定双月账本灌进 SQLite（江为交接物，四个开发方向共用）。

用途
----
蔡适伶的归因算法、史雅萱的分析接口、李语琛的分析意图、林丹苗的对比页，
都使用 `two_month_ledger.json` 这一份固定数据，保证手算预期一致。

用法
----
    # 1) 作为模块使用（测试里）：
    from load_two_month_ledger import load_case
    ids = load_case(conn, "growth")       # 返回插入的 record id 列表

    # 2) 命令行灌进指定库（默认 data/finance.db，建议用临时库）：
    python load_two_month_ledger.py --db /tmp/fixture.db --case growth

注意
----
- 金额单位是「分」，occurred_at 为固定日期；confirmed=1、source='demo'。
- user_id 用 `fixture_user`，与演示数据隔离，不污染个人流水。
- 重复加载同一 case 会先清掉该 user 的旧 fixture 数据（幂等）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from db import dao

ROOT = Path(__file__).resolve().parents[1]  # 仓库根（本文件在 fixtures/ 下）
LEDGER_PATH = Path(__file__).resolve().parent / "two_month_ledger.json"


def load_ledger() -> dict:
    return json.loads(LEDGER_PATH.read_text(encoding="utf-8"))


def get_case(case_id: str) -> dict:
    for case in load_ledger()["cases"]:
        if case["id"] == case_id:
            return case
    raise KeyError(f"未知 case: {case_id}；可选: {[c['id'] for c in load_ledger()['cases']]}")


def load_case(conn: sqlite3.Connection, case_id: str, *, user_id: str | None = None) -> list[int]:
    """把一个 case 的流水写入 conn，返回插入的 record id。"""
    case = get_case(case_id)
    uid = user_id or load_ledger()["user_id"]
    conn.execute("DELETE FROM records WHERE user_id = ?", (uid,))
    ids: list[int] = []
    for rec in case["records"]:
        cur = conn.execute(
            "INSERT INTO records (user_id, amount_cents, category, merchant, occurred_at, source, confirmed, raw_text) "
            "VALUES (?, ?, ?, ?, ?, 'demo', 1, ?)",
            (uid, rec["amount_cents"], case["category"], rec["merchant"], rec["occurred_at"],
             f"[fixture:{case_id}] {rec['merchant']} {rec['amount_cents'] / 100:.2f}"),
        )
        ids.append(cur.lastrowid)
    conn.commit()
    return ids


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(ROOT / "data" / "finance.db"), help="目标 SQLite 路径")
    ap.add_argument("--case", default="all", help="case id，或 all 加载全部（逐个覆盖）")
    args = ap.parse_args()

    cases = [c["id"] for c in load_ledger()["cases"]] if args.case == "all" else [args.case]
    with closing(sqlite3.connect(args.db)) as conn:
        dao.init_db(conn)
        for cid in cases:
            user_id = f"{load_ledger()['user_id']}_{cid}" if args.case == "all" else None
            ids = load_case(conn, cid, user_id=user_id)
            print(f"[ok] case={cid} 插入 {len(ids)} 笔")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
