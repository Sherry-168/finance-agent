"""数据层迁移 + 软删除回归测试（Task 1 / AC-13、TR-1.1、TR-1.2）。"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import uuid

from db import dao

# v2 之前的旧 records 表结构（不含任何扩展列），用于模拟「历史库升级」。
_OLD_RECORDS_SCHEMA = """
CREATE TABLE records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL DEFAULT 'demo_user',
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    category    TEXT    NOT NULL,
    merchant    TEXT,
    occurred_at TEXT    NOT NULL,
    source      TEXT    NOT NULL DEFAULT 'text',
    raw_text    TEXT,
    note        TEXT,
    confirmed   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


def _tmp_db(prefix: str) -> str:
    db_file = os.path.join(tempfile.gettempdir(), f"{prefix}-{uuid.uuid4().hex[:8]}.db")
    _cleanup(db_file)
    return db_file


def _cleanup(db_file: str) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            os.unlink(db_file + suffix)
        except OSError:
            pass


def _make_old_db(prefix: str = "old-schema") -> str:
    db_file = _tmp_db(prefix)
    conn = sqlite3.connect(db_file)
    conn.executescript(_OLD_RECORDS_SCHEMA)
    conn.execute(
        "INSERT INTO records (user_id, amount_cents, category, merchant, occurred_at, source, confirmed)"
        " VALUES (?, ?, ?, ?, ?, ?, 1)",
        ("demo_user", 3200, "交通", "打车", "2026-12-01", "text"),
    )
    conn.commit()
    conn.close()
    return db_file


def test_migration_adds_columns_and_preserves_old_data():
    db_file = _make_old_db()
    try:
        conn = dao.connect(db_file)
        cols_before = {row[1] for row in conn.execute("PRAGMA table_info(records)").fetchall()}
        assert "direction" not in cols_before
        assert "deleted" not in cols_before
        assert "aa_status" not in cols_before

        # 幂等：连续执行两次都不应报错，且结果一致
        dao.migrate_records_columns(conn)
        dao.migrate_records_columns(conn)

        cols_after = {row[1] for row in conn.execute("PRAGMA table_info(records)").fetchall()}
        for name in dao._RECORD_COLUMN_DEFS:
            assert name in cols_after, f"迁移后缺少列: {name}"

        row = conn.execute(
            "SELECT amount_cents, category, merchant, direction, deleted, aa_status "
            "FROM records WHERE id = 1"
        ).fetchone()
        assert row[0] == 3200  # 原值不变
        assert row[1] == "交通"
        assert row[2] == "打车"
        assert row[3] == "expense"  # 默认方向
        assert row[4] == 0  # 默认未删除
        assert row[5] == "none"  # 默认非 AA
        conn.close()
    finally:
        _cleanup(db_file)


def test_init_db_migrates_existing_old_database():
    """init_db 真实启动路径：旧库自动迁移，templates 表也会被创建。"""
    db_file = _make_old_db("old-schema-init")
    try:
        conn = dao.connect(db_file)
        dao.init_db(conn)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(records)").fetchall()}
        assert "direction" in cols
        assert "aa_status" in cols
        assert "deleted" in cols
        tpl = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='templates'"
        ).fetchone()
        assert tpl is not None  # 旧库没有 templates，init_db 补建
        conn.close()
    finally:
        _cleanup(db_file)


def test_soft_delete_and_restore():
    db_file = _tmp_db("soft-del")
    try:
        conn = dao.connect(db_file)
        dao.init_db(conn)
        rid = dao.add_record(
            conn,
            {"amount_cents": 3200, "category": "交通", "merchant": "打车", "occurred_at": "2026-12-01"},
            confirmed=True,
        )

        # 软删除前：可见
        assert dao.get_record(conn, rid) is not None
        assert dao.count_records(conn) == 1

        # 软删除
        assert dao.soft_delete_record(conn, rid) is True
        assert dao.get_record(conn, rid) is None  # 默认查询不含
        assert len(dao.query_records(conn)) == 0
        assert dao.count_records(conn) == 0
        # include_deleted=True 仍可见
        assert dao.get_record(conn, rid, include_deleted=True) is not None
        # 幂等：重复软删返回 False
        assert dao.soft_delete_record(conn, rid) is False

        # 恢复
        assert dao.restore_record(conn, rid) is True
        assert dao.get_record(conn, rid) is not None
        assert dao.count_records(conn) == 1
        conn.close()
    finally:
        _cleanup(db_file)
