"""账本隔离 + 幂等确认（第三周 · 蔡适伶）。

- 演示账本（demo_ledger）与个人账本（demo_user）隔离，reset 不清个人流水；
- 幂等确认采用史雅萱的 confirm_once（draft_id + payload_hash），
  同 draft 同内容重试不重复入账、不同内容抛错。
"""
import sqlite3

import pytest

from db import dao


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    dao.init_db(c)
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


# ---------------------------------------------------------------- 幂等确认（confirm_once）


def test_confirm_once_idempotent(conn):
    """同 draft_id 同内容重试 → 返回原 id 且不重复入账。"""
    rid, is_new = dao.confirm_once(conn, _rec(), user_id=dao.DEFAULT_USER, draft_id="draft-1")
    assert is_new is True

    rid2, is_new2 = dao.confirm_once(conn, _rec(), user_id=dao.DEFAULT_USER, draft_id="draft-1")
    assert rid2 == rid
    assert is_new2 is False
    assert dao.count_records(conn) == 1


def test_upgrade_legacy_sqlite_and_reopen(conn):
    """旧库没有确认凭据或提醒表，启动补建后原流水和预算仍可读。"""
    import os
    import tempfile
    from contextlib import closing, suppress

    # 用「临时根目录下的一个文件」而不是「临时子目录」：部分受限环境（开启文件
    # 沙箱的机器）只允许在临时根目录建文件，子目录里连库都打不开；清理失败
    # 也不该把一条功能用例判红——断言全部在 try 里完成。
    handle, path = tempfile.mkstemp(prefix="legacy-ledger-", suffix=".sqlite")
    os.close(handle)
    try:
        with closing(dao.connect(path)) as old:
            conn.backup(old)
            old.executescript("DROP TABLE notifications; DROP TABLE draft_confirmations;")
            original_id = dao.add_record(old, _rec(3215))
            dao.set_budget(old, "2026-11", 12345, "餐饮")

        with closing(dao.connect(path)) as upgraded:
            dao.init_db(upgraded)
            first_id, created = dao.confirm_once(upgraded, _rec(2000), dao.DEFAULT_USER, "upgrade-test")
            assert created

        with closing(dao.connect(path)) as reopened:
            dao.init_db(reopened)
            assert dao.get_record(reopened, original_id)["amount_cents"] == 3215
            assert dao.get_budget(reopened, "2026-11", "餐饮") == 12345
            assert dao.confirm_once(reopened, _rec(2000), dao.DEFAULT_USER, "upgrade-test") == (first_id, False)
            records = dao.query_records(reopened)
            assert len(records) == 2
            assert sum(row["amount_cents"] for row in records) == 5215
    finally:
        for suffix in ("", "-wal", "-shm"):
            with suppress(OSError):
                os.unlink(f"{path}{suffix}")


def test_confirm_once_conflict(conn):
    """同 draft_id 不同内容 → 抛 ValueError，且第二条不落库。"""
    dao.confirm_once(conn, _rec(1000), user_id=dao.DEFAULT_USER, draft_id="draft-2")
    with pytest.raises(ValueError):
        dao.confirm_once(conn, _rec(2000), user_id=dao.DEFAULT_USER, draft_id="draft-2")
    assert dao.count_records(conn) == 1
