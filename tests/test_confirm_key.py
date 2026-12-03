"""确认键幂等 + 账本隔离 + 迁移一致性（第三周 · 蔡适伶）。

对齐《五人分工与验收计划》§3 基础完善：
- 按账本(user_id)限定的确认键唯一约束；
- 旧库版本迁移（v1 → v2），迁移前后流水数/金额合计/预算一致；
- 同日、同商户、同金额的两笔真实消费分别入账；
- 演示账本与个人账本隔离（reset 不清个人流水）。
"""
import os
import sqlite3
import tempfile

import pytest

from db import dao


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    dao.init_db(c)  # 建表 + migrate + seed categories
    yield c
    c.close()


def _rec(amount_cents: int = 1000, merchant: str = "商户A", occurred_at: str = "2026-11-25 12:00:00") -> dict:
    return {
        "amount_cents": amount_cents,
        "category": "餐饮",
        "merchant": merchant,
        "occurred_at": occurred_at,
        "source": "text",
        "raw_text": "测试",
        "note": None,
    }


# ---------------------------------------------------------------- 确认键幂等


def test_confirm_key_idempotent(conn):
    """同键同内容重试 → 返回原 id，只入库一条（「写入成功但响应丢失」不重复入账）。"""
    first = dao.add_record(conn, _rec(), confirm_key="ck-1")
    retry = dao.add_record(conn, _rec(), confirm_key="ck-1")
    assert first == retry
    assert dao.count_records(conn) == 1


def test_confirm_key_conflict(conn):
    """同键不同内容 → 抛 ConfirmKeyConflict，且第二条不落库。"""
    dao.add_record(conn, _rec(1000), confirm_key="ck-2")
    with pytest.raises(dao.ConfirmKeyConflict):
        dao.add_record(conn, _rec(2000), confirm_key="ck-2")
    assert dao.count_records(conn) == 1


def test_same_day_merchant_amount_twice(conn):
    """同日、同商户、同金额的两笔真实消费（不同确认键）分别入账。"""
    a = dao.add_record(conn, _rec(5000, "瑞幸"), confirm_key="ck-a")
    b = dao.add_record(conn, _rec(5000, "瑞幸"), confirm_key="ck-b")
    assert a != b
    assert dao.count_records(conn) == 2


def test_no_confirm_key_not_constrained(conn):
    """不带确认键的两笔完全相同记录仍可分别入账（唯一索引仅约束非空键）。"""
    a = dao.add_record(conn, _rec(5000, "瑞幸"))
    b = dao.add_record(conn, _rec(5000, "瑞幸"))
    assert a != b
    assert dao.count_records(conn) == 2


# ---------------------------------------------------------------- 账本隔离


def test_ledger_isolation(conn):
    """个人账本与演示账本隔离：清空演示账本不影响个人流水。"""
    dao.add_record(conn, _rec(1000), user_id=dao.DEFAULT_USER)
    dao.add_record(conn, _rec(2000), user_id=dao.DEMO_LEDGER)
    dao.add_record(conn, _rec(3000), user_id=dao.DEMO_LEDGER)

    assert dao.count_records(conn, user_id=dao.DEMO_LEDGER) == 2
    assert dao.count_records(conn, user_id=dao.DEFAULT_USER) == 1

    deleted = dao.delete_all_records(conn, user_id=dao.DEMO_LEDGER)
    assert deleted == 2
    assert dao.count_records(conn, user_id=dao.DEMO_LEDGER) == 0
    # 个人流水保留
    assert dao.count_records(conn, user_id=dao.DEFAULT_USER) == 1


# ---------------------------------------------------------------- 迁移一致性


def _build_legacy_db(path: str) -> None:
    """造一个 v1 旧库（records 无 confirm_key 列）+ 灌数据。"""
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT 'demo_user',
            amount_cents INTEGER NOT NULL,
            category TEXT NOT NULL,
            merchant TEXT,
            occurred_at TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'text',
            raw_text TEXT,
            note TEXT,
            confirmed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT 'demo_user',
            category TEXT NOT NULL DEFAULT '',
            month TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            UNIQUE(user_id, category, month)
        );
        """
    )
    c.execute(
        "INSERT INTO records (amount_cents, category, occurred_at, confirmed) "
        "VALUES (1000,'餐饮','2026-11-01 12:00:00',1)"
    )
    c.execute(
        "INSERT INTO records (amount_cents, category, occurred_at, confirmed) "
        "VALUES (2000,'交通','2026-11-02 12:00:00',1)"
    )
    c.execute("INSERT INTO budgets (category, month, amount_cents) VALUES ('','2026-11',500000)")
    c.commit()
    c.close()


def test_migrate_consistency():
    """旧库迁移到 v2：流水数、金额合计、预算数一致，且 confirm_key 列补上。"""
    path = os.path.join(tempfile.gettempdir(), "finance-agent-migrate-test.db")
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass

    _build_legacy_db(path)
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row

    result = dao.migrate(c)
    assert result["migrated"] is True
    assert result["records_count"] == 2
    assert result["records_sum_cents"] == 3000
    assert result["budgets_count"] == 1

    columns = {r["name"] for r in c.execute("PRAGMA table_info(records)")}
    assert "confirm_key" in columns
    assert c.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 2
    assert c.execute("SELECT SUM(amount_cents) FROM records").fetchone()[0] == 3000

    # 幂等：已是最新版本不再重复迁移
    assert dao.migrate(c)["migrated"] is False
    c.close()

    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.unlink(path + suffix)
        except OSError:
            pass
