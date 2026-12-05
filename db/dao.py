"""数据访问层（DAO）：封装 SQLite 读写，供后端（史雅萱）调用。

对外只暴露函数，不让调用方直接拼 SQL。
金额统一 int（分）；接口层（元）↔ 存储层（分）的换算在本层完成。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from logic.classify import normalize_category
from logic.money import MAX_AMOUNT_YUAN, yuan_to_cents

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "db" / "schema.sql"
CATEGORIES_PATH = ROOT / "config" / "categories.json"

DEFAULT_USER = "demo_user"
# 演示账本（demo/load 灌入、demo/reset 只清这个账本，与个人账本 DEFAULT_USER 隔离）
DEMO_LEDGER = "demo_ledger"

# 写冲突时的等待时间（毫秒）。SQLite 默认 0：并发写立刻抛 `database is locked`；
# 设成 5 秒后，后到的写会先排队等前一个事务提交，而不是直接失败。
BUSY_TIMEOUT_MS = 5000

# 金额上限（分），与对外接口的 `MAX_AMOUNT_YUAN` 同一个口径。
MAX_AMOUNT_CENTS = MAX_AMOUNT_YUAN * 100

# records 扩展列的合法取值（写入时统一归一化，非法值落默认）。
VALID_DIRECTIONS = {"expense", "income", "refund", "transfer"}
VALID_AA_STATUS = {"none", "open", "partial", "settled"}
VALID_RECORD_STATUS = {"completed", "pending", "refunded", "cancelled", "unknown"}

# v2 扩展列定义：key=列名，value=ALTER TABLE ADD COLUMN 后的完整列定义片段。
# 与 db/schema.sql 的 records 表保持一致；旧库缺哪列补哪列，幂等可重复。
_RECORD_COLUMN_DEFS: dict[str, str] = {
    "direction": "direction TEXT NOT NULL DEFAULT 'expense' CHECK (direction IN ('expense','income','refund','transfer'))",
    "status": "status TEXT",
    "account": "account TEXT",
    "refund_of": "refund_of INTEGER",
    "deleted": "deleted INTEGER NOT NULL DEFAULT 0",
    "aa_total_cents": "aa_total_cents INTEGER NOT NULL DEFAULT 0",
    "aa_my_share_cents": "aa_my_share_cents INTEGER NOT NULL DEFAULT 0",
    "aa_receivable_cents": "aa_receivable_cents INTEGER NOT NULL DEFAULT 0",
    "aa_settled_cents": "aa_settled_cents INTEGER NOT NULL DEFAULT 0",
    "aa_debtor": "aa_debtor TEXT",
    "aa_status": "aa_status TEXT NOT NULL DEFAULT 'none' CHECK (aa_status IN ('none','open','partial','settled'))",
}


def _sanitize_direction(value: Any) -> str:
    return value if value in VALID_DIRECTIONS else "expense"


def _sanitize_aa_status(value: Any) -> str:
    return value if value in VALID_AA_STATUS else "none"


def _sanitize_record_status(value: Any) -> str | None:
    if value is None:
        return None
    return value if value in VALID_RECORD_STATUS else None


def migrate_records_columns(conn: sqlite3.Connection) -> None:
    """幂等补齐 records 表的 v2 扩展列（旧库升级用，不丢不改历史数据）。

    SQLite 的 `ALTER TABLE ADD COLUMN` 只能加列；带 DEFAULT 的 NOT NULL / CHECK 列
    对已有行会自动填默认值，且默认值满足 CHECK，因此安全。重复执行时已存在的列跳过。
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(records)").fetchall()}
    for name, ddl in _RECORD_COLUMN_DEFS.items():
        if name in existing:
            continue
        conn.execute(f"ALTER TABLE records ADD COLUMN {ddl}")
    # 补列完成后再建引用新列的索引（IF NOT EXISTS，新库旧库都安全）。
    for ddl in (
        "CREATE INDEX IF NOT EXISTS idx_records_direction ON records(user_id, direction, occurred_at)",
        "CREATE INDEX IF NOT EXISTS idx_records_refund_of ON records(refund_of)",
        "CREATE INDEX IF NOT EXISTS idx_records_aa_status ON records(user_id, aa_status)",
    ):
        conn.execute(ddl)
    conn.commit()


def checked_amount_cents(value: Any) -> int:
    """金额（分）必须为正且不超过业务上限；所有写入路径共用这一道闸。

    路由层的 pydantic 已经拦过一遍，但 `/records/parse` → `/agent/chat` 的
    「解析后自动入库」、脚本灌数据等路径不经过路由模型；模型把「买房 999 万」
    之类的数字解析出来时，这里能把它挡在库外，而不是先写进去再让页面显示天文数字。
    """
    try:
        cents = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"无法解析金额: {value!r}") from exc
    if cents <= 0:
        raise ValueError("金额必须大于 0")
    if cents > MAX_AMOUNT_CENTS:
        raise ValueError(f"金额超出范围：单笔最多 {MAX_AMOUNT_YUAN} 元")
    return cents


def connect(db_path: str = "data/finance.db") -> sqlite3.Connection:
    """建立连接。db_path 相对项目根目录。

    `check_same_thread=False` 是 FastAPI + SQLite 的标准配置：`async def` 路由里的
    `Depends(get_db)` 由线程池创建连接、却可能在事件循环线程里使用，默认的同线程校验
    会直接抛 `SQLite objects created in a thread can only be used in that same thread`
    （第二周 `/voice` 的 auto_commit 就踩到了）。连接仍是每请求一条、用完即关，
    不存在跨请求共享，因此跨线程放行是安全的。

    并发写：默认的 `DELETE` journal 模式下写操作会锁住整个库文件，而所有路由都是
    同步 `def`（FastAPI 丢进线程池并发执行），评审现场多人同时操作或前端轮询
    `/alerts` 时很容易撞出 `database is locked`。所以这里统一开 WAL + busy_timeout：

    - `journal_mode = WAL`：读写不互斥，写只锁自己那一页，读请求不再被写阻塞；
      这是**库级持久设置**，建库时设一次就写进文件头，之后每次连接都自动是 WAL。
    - `busy_timeout = 5000`：写冲突时最多排队 5 秒再报错，把「偶发 500」变成「稍等成功」。
    - `synchronous = NORMAL`：WAL 下不必每笔都 fsync，掉电最多丢最后一个事务，
      换来的是写吞吐明显提升；记账这种场景可接受（`FULL` 会让每次写都等磁盘）。
    """
    conn = sqlite3.connect(ROOT / db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def enable_wal(conn: sqlite3.Connection) -> str:
    """显式确保库文件处于 WAL 模式，返回实际生效的 journal_mode。

    `connect()` 每条连接都会设一次；`init_database()` 建库时再调一次，
    是为了让「新建的库」在文件头里就落成 WAL，而不是等第一条业务连接才切过去。
    `:memory:` 库无法用 WAL，SQLite 会原样返回 `memory`，这里不视为错误。
    """
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA synchronous = NORMAL")
    return str(conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower()


def init_db(conn: sqlite3.Connection) -> None:
    """建表并写入分类体系。可重复调用（幂等）。"""
    # 建库时就把库级 WAL 落进文件头（见 `connect` 的并发写说明）。
    enable_wal(conn)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    # 旧库升级：补齐 records 的 v2 扩展列（新库 schema.sql 已含，此处为 no-op）。
    migrate_records_columns(conn)
    seed_categories(conn)
    conn.commit()


def seed_categories(conn: sqlite3.Connection) -> None:
    """从 config/categories.json 导入 8 类分类词典。"""
    data = json.loads(CATEGORIES_PATH.read_text(encoding="utf-8"))
    for name, kws in data.items():
        conn.execute(
            "INSERT OR REPLACE INTO categories (name, keywords) VALUES (?, ?)",
            (name, ",".join(kws)),
        )
    conn.commit()


def list_categories(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """返回分类体系（供 Prompt 注入与前端渲染）。"""
    rows = conn.execute("SELECT name, keywords FROM categories ORDER BY name").fetchall()
    return [
        {"name": r["name"], "keywords": [k for k in (r["keywords"] or "").split(",") if k]}
        for r in rows
    ]


def list_custom_categories(conn: sqlite3.Connection, *, user_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM custom_categories WHERE user_id = ? ORDER BY name", (user_id,)
    )
    return [row["name"] for row in rows]


def add_custom_category(conn: sqlite3.Connection, name: str, *, user_id: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO custom_categories (user_id, name) VALUES (?, ?) ON CONFLICT DO NOTHING",
            (user_id, name),
        )


def resolve_record_category(conn: sqlite3.Connection, name: str | None, *, user_id: str) -> str:
    name = (name or "").strip()
    category = normalize_category(name)
    if category == "其他" and name != category and name in list_custom_categories(conn, user_id=user_id):
        return name
    return category


def _now() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def from_slot_json(fields: dict[str, Any]) -> dict[str, Any]:
    """把 LLM 输出的槽位 fields 转成可入库的 records 行（草稿 confirmed=0）。

    fields 字段与《项目方案设计文档》§5.1 一致：amount(元) / category / merchant / occurred_at / note。
    金额在此做「元 → 分」换算；category 归一化到 8 类（非法落「其他」）。
    """
    return {
        "amount_cents": yuan_to_cents(fields["amount"]),
        "category": normalize_category(fields.get("category")),
        "merchant": fields.get("merchant"),
        "occurred_at": fields.get("occurred_at") or _now(),
        "source": fields.get("source", "text"),
        "raw_text": fields.get("raw_text"),
        "note": fields.get("note"),
        "confirmed": 0,
        # v2 扩展字段：方向/状态/账户/退款关联 + AA 待收（调用方传分；不传则默认支出/无待收）
        "direction": _sanitize_direction(fields.get("direction", "expense")),
        "status": _sanitize_record_status(fields.get("status")),
        "account": fields.get("account"),
        "refund_of": fields.get("refund_of"),
        "aa_total_cents": int(fields.get("aa_total_cents") or 0),
        "aa_my_share_cents": int(fields.get("aa_my_share_cents") or 0),
        "aa_receivable_cents": int(fields.get("aa_receivable_cents") or 0),
        "aa_settled_cents": int(fields.get("aa_settled_cents") or 0),
        "aa_debtor": fields.get("aa_debtor"),
        "aa_status": _sanitize_aa_status(fields.get("aa_status", "none")),
    }


def add_record(
    conn: sqlite3.Connection,
    record: dict[str, Any],
    user_id: str = DEFAULT_USER,
    confirmed: int = 1,
) -> int:
    """入库一条记录，返回自增 id。confirmed 默认 1（确认入库），草稿传 0。"""
    with conn:
        return _insert_record(conn, record, user_id, confirmed)


def _insert_record(conn: sqlite3.Connection, record: dict[str, Any], user_id: str, confirmed: int) -> int:
    cur = conn.execute(
        """INSERT INTO records
           (user_id, amount_cents, category, merchant, occurred_at, source, raw_text, note, confirmed,
            direction, status, account, refund_of, deleted,
            aa_total_cents, aa_my_share_cents, aa_receivable_cents, aa_settled_cents, aa_debtor, aa_status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            checked_amount_cents(record["amount_cents"]),
            record.get("category", "其他"),
            record.get("merchant"),
            record["occurred_at"],
            record.get("source", "text"),
            record.get("raw_text"),
            record.get("note"),
            int(confirmed),
            _sanitize_direction(record.get("direction", "expense")),
            _sanitize_record_status(record.get("status")),
            record.get("account"),
            record.get("refund_of"),
            int(record.get("deleted") or 0),
            int(record.get("aa_total_cents") or 0),
            int(record.get("aa_my_share_cents") or 0),
            int(record.get("aa_receivable_cents") or 0),
            int(record.get("aa_settled_cents") or 0),
            record.get("aa_debtor"),
            _sanitize_aa_status(record.get("aa_status", "none")),
        ),
    )
    return cur.lastrowid


def confirm_once(conn: sqlite3.Connection, record: dict[str, Any], user_id: str, draft_id: str) -> tuple[int, bool]:
    """在同一事务中写流水和确认凭据；第二个返回值表示本次是否新建。"""
    encoded = json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
    fingerprint = hashlib.sha256(encoded).hexdigest()
    with conn:
        # 先取得写锁，使并发重试在读取凭据之前等待首次提交完成。
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            """SELECT c.payload_hash, r.id FROM draft_confirmations c
               LEFT JOIN records r ON r.id = c.record_id AND r.user_id = c.user_id
               WHERE c.user_id = ? AND c.draft_id = ?""", (user_id, draft_id)
        ).fetchone()
        if previous:
            if previous["id"] is None:
                raise ValueError("这笔流水已删除，请重新生成草稿")
            if previous["payload_hash"] != fingerprint:
                raise ValueError("草稿已确认，修改请前往流水明细")
            return previous["id"], False
        record_id = _insert_record(conn, record, user_id, confirmed=1)
        conn.execute(
            "INSERT INTO draft_confirmations (user_id, draft_id, payload_hash, record_id) VALUES (?, ?, ?, ?)",
            (user_id, draft_id, fingerprint, record_id),
        )
        return record_id, True


def add_records(
    conn: sqlite3.Connection,
    records: list[dict[str, Any]],
    user_id: str = DEFAULT_USER,
    confirmed: int = 1,
) -> int:
    """批量入库，返回条数。"""
    with conn:
        for record in records:
            _insert_record(conn, record, user_id, confirmed)
    return len(records)


def update_record(
    conn: sqlite3.Connection, record_id: int, fields: dict[str, Any], *, user_id: str = DEFAULT_USER
) -> None:
    """按 id 更新指定字段（确认草稿、修正金额/类别、方向/状态/AA 等）。"""
    allowed = {
        "amount_cents", "category", "merchant", "occurred_at", "note", "confirmed",
        "direction", "status", "account", "refund_of", "deleted",
        "aa_total_cents", "aa_my_share_cents", "aa_receivable_cents", "aa_settled_cents",
        "aa_debtor", "aa_status",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "amount_cents" in updates:
        updates["amount_cents"] = checked_amount_cents(updates["amount_cents"])
    if "category" in updates:
        updates["category"] = resolve_record_category(conn, updates["category"], user_id=user_id)
    if "direction" in updates:
        updates["direction"] = _sanitize_direction(updates["direction"])
    if "status" in updates:
        updates["status"] = _sanitize_record_status(updates["status"])
    if "aa_status" in updates:
        updates["aa_status"] = _sanitize_aa_status(updates["aa_status"])
    for int_key in ("deleted", "aa_total_cents", "aa_my_share_cents", "aa_receivable_cents", "aa_settled_cents"):
        if int_key in updates and updates[int_key] is not None:
            updates[int_key] = int(updates[int_key])
    if not updates:
        return
    sets = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(f"UPDATE records SET {sets} WHERE id = ? AND user_id = ?", (*updates.values(), record_id, user_id))
    conn.commit()


def delete_record(conn: sqlite3.Connection, record_id: int, *, user_id: str = DEFAULT_USER) -> None:
    conn.execute("DELETE FROM records WHERE id = ? AND user_id = ?", (record_id, user_id))
    conn.commit()


def soft_delete_record(conn: sqlite3.Connection, record_id: int, *, user_id: str = DEFAULT_USER) -> bool:
    """软删除（撤销）：deleted=1，记录保留可恢复。返回是否命中。"""
    cur = conn.execute(
        "UPDATE records SET deleted = 1 WHERE id = ? AND user_id = ? AND deleted = 0",
        (int(record_id), user_id),
    )
    conn.commit()
    return bool(cur.rowcount)


def restore_record(conn: sqlite3.Connection, record_id: int, *, user_id: str = DEFAULT_USER) -> bool:
    """恢复软删除记录：deleted=0。返回是否命中。"""
    cur = conn.execute(
        "UPDATE records SET deleted = 0 WHERE id = ? AND user_id = ? AND deleted = 1",
        (int(record_id), user_id),
    )
    conn.commit()
    return bool(cur.rowcount)


# ---------------------------------------------------------------------------
# 常用账目模板（用户级）
# ---------------------------------------------------------------------------

def list_templates(conn: sqlite3.Connection, *, user_id: str = DEFAULT_USER) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, name, category, merchant, amount_cents, note, created_at "
        "FROM templates WHERE user_id = ? ORDER BY id",
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_template(conn: sqlite3.Connection, template_id: int, *, user_id: str = DEFAULT_USER) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, name, category, merchant, amount_cents, note FROM templates WHERE id = ? AND user_id = ?",
        (int(template_id), user_id),
    ).fetchone()
    return dict(row) if row else None


def add_template(
    conn: sqlite3.Connection,
    *,
    name: str,
    category: str,
    amount_cents: int,
    merchant: str | None = None,
    note: str | None = None,
    user_id: str = DEFAULT_USER,
) -> int:
    cur = conn.execute(
        "INSERT INTO templates (user_id, name, category, merchant, amount_cents, note) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, name, category, merchant, checked_amount_cents(amount_cents), note),
    )
    conn.commit()
    return cur.lastrowid


def update_template(
    conn: sqlite3.Connection,
    template_id: int,
    fields: dict[str, Any],
    *,
    user_id: str = DEFAULT_USER,
) -> bool:
    allowed = {"name", "category", "merchant", "amount_cents", "note"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "amount_cents" in updates:
        updates["amount_cents"] = checked_amount_cents(updates["amount_cents"])
    if not updates:
        return False
    sets = ", ".join(f"{k} = ?" for k in updates)
    cur = conn.execute(
        f"UPDATE templates SET {sets} WHERE id = ? AND user_id = ?",
        (*updates.values(), int(template_id), user_id),
    )
    conn.commit()
    return bool(cur.rowcount)


def delete_template(conn: sqlite3.Connection, template_id: int, *, user_id: str = DEFAULT_USER) -> bool:
    cur = conn.execute("DELETE FROM templates WHERE id = ? AND user_id = ?", (int(template_id), user_id))
    conn.commit()
    return bool(cur.rowcount)


def query_records(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    confirmed: int | None = None,
    page: int | None = None,
    size: int | None = None,
    user_id: str = DEFAULT_USER,
    direction: str | None = None,
    include_deleted: bool = False,
    deleted_only: bool = False,
) -> list[dict[str, Any]]:
    """按条件查询流水，时间区间左闭右开 [start, end)，按时间倒序，可选分页。

    direction=None 表示不过滤方向（明细列表要展示收入/退款等所有方向）；
    include_deleted=False 默认排除软删除记录；deleted_only=True 只返回已撤销记录。
    """
    sql = "SELECT * FROM records WHERE user_id = ?"
    args: list[Any] = [user_id]
    if deleted_only:
        sql += " AND deleted = 1"
    elif not include_deleted:
        sql += " AND deleted = 0"
    if direction:
        sql += " AND direction = ?"
        args.append(_sanitize_direction(direction))
    if start:
        sql += " AND occurred_at >= ?"
        args.append(start)
    if end:
        sql += " AND occurred_at < ?"
        args.append(end)
    if category:
        sql += " AND category = ?"
        args.append(category)
    if confirmed is not None:
        sql += " AND confirmed = ?"
        args.append(int(confirmed))
    # 同一时间戳必须用 id 兜底，否则翻页顺序取决于 SQLite 的隐式顺序，可能乱序/漏条。
    sql += " ORDER BY occurred_at DESC, id DESC"
    if page is not None and size:
        sql += " LIMIT ? OFFSET ?"
        args.extend([int(size), (int(page) - 1) * int(size)])
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def sum_by_category(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    user_id: str = DEFAULT_USER,
    direction: str = "expense",
    include_deleted: bool = False,
) -> list[dict[str, Any]]:
    """数据库层按类别汇总已确认流水（供后端直接取数）。

    默认只汇总 direction=expense 的消费支出（收入/退款/转账不计入消费）；
    退款冲减净支出在 logic/stats 层基于 refund_of 计算，此处先给出毛支出。
    """
    sql = (
        "SELECT category, SUM(amount_cents) AS total_cents, COUNT(*) AS count "
        "FROM records WHERE user_id = ? AND confirmed = 1"
    )
    args: list[Any] = [user_id]
    if not include_deleted:
        sql += " AND deleted = 0"
    if direction:
        sql += " AND direction = ?"
        args.append(_sanitize_direction(direction))
    if start:
        sql += " AND occurred_at >= ?"
        args.append(start)
    if end:
        sql += " AND occurred_at < ?"
        args.append(end)
    sql += " GROUP BY category ORDER BY total_cents DESC"
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def refund_offsets(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    user_id: str = DEFAULT_USER,
) -> tuple[dict[str, int], int]:
    """区间内「已关联原账」的退款冲减额：(按原账类别汇总, 总退款分)。

    只统计 direction='refund'、confirmed=1、deleted=0、且 refund_of 指向一条
    未删除原记录的退款；金额记到原记录的 category 上，用于算净支出。
    refund_of 为空或原记录已删的退款不计入冲减（避免错减类别）。
    """
    sql = (
        "SELECT orig.category AS category, SUM(ref.amount_cents) AS refund_cents "
        "FROM records ref "
        "JOIN records orig ON orig.id = ref.refund_of AND orig.user_id = ref.user_id "
        "WHERE ref.user_id = ? AND ref.direction = 'refund' AND ref.confirmed = 1 "
        "AND ref.deleted = 0 AND orig.deleted = 0"
    )
    args: list[Any] = [user_id]
    if start:
        sql += " AND ref.occurred_at >= ?"
        args.append(start)
    if end:
        sql += " AND ref.occurred_at < ?"
        args.append(end)
    sql += " GROUP BY orig.category"
    by_cat: dict[str, int] = {}
    total = 0
    for row in conn.execute(sql, args).fetchall():
        cents = int(row["refund_cents"] or 0)
        by_cat[row["category"] or "其他"] = cents
        total += cents
    return by_cat, total


def set_budget(
    conn: sqlite3.Connection,
    month: str,
    amount_cents: int,
    category: str | None = None,
    user_id: str = DEFAULT_USER,
) -> None:
    """设定月度预算。category=None（或空串）表示总额预算。"""
    with conn:
        _upsert_budget(conn, month, amount_cents, category, user_id)


def _upsert_budget(
    conn: sqlite3.Connection, month: str, amount_cents: int, category: str | None, user_id: str
) -> None:
    conn.execute(
        """INSERT INTO budgets (user_id, category, month, amount_cents) VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id, category, month) DO UPDATE SET amount_cents=excluded.amount_cents""",
        (user_id, category or "", month, checked_amount_cents(amount_cents)),
    )


def seed_demo_ledger(
    conn: sqlite3.Connection,
    records: list[dict[str, Any]],
    month: str,
    budgets: list[tuple[str | None, int]],
) -> None:
    """并发加载时只写入一次，流水与预算在同一事务内完成。"""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if count_records(conn, user_id=DEMO_LEDGER):
            return
        for record in records:
            _insert_record(conn, record, DEMO_LEDGER, confirmed=1)
        for category, amount_cents in budgets:
            _upsert_budget(conn, month, amount_cents, category, DEMO_LEDGER)


def reset_demo_ledger(conn: sqlite3.Connection) -> dict[str, int]:
    """在同一事务内清除演示账本，包含历史提醒。"""
    with conn:
        records = conn.execute("DELETE FROM records WHERE user_id = ?", (DEMO_LEDGER,))
        budgets = conn.execute("DELETE FROM budgets WHERE user_id = ?", (DEMO_LEDGER,))
        notifications = conn.execute("DELETE FROM notifications WHERE user_id = ?", (DEMO_LEDGER,))
        return {
            "deleted_records": records.rowcount,
            "deleted_budgets": budgets.rowcount,
            "deleted_notifications": notifications.rowcount,
        }


def get_budget(
    conn: sqlite3.Connection,
    month: str,
    category: str | None = None,
    user_id: str = DEFAULT_USER,
) -> int | None:
    """查询月度预算上限（分），未设置返回 None。"""
    row = conn.execute(
        "SELECT amount_cents FROM budgets WHERE user_id = ? AND month = ? AND category = ?",
        (user_id, month, category or ""),
    ).fetchone()
    return row["amount_cents"] if row else None


def budget_alerts(
    conn: sqlite3.Connection,
    month: str,
    user_id: str = DEFAULT_USER,
) -> list[dict[str, Any]]:
    """返回该月各预算的已用 / 上限 / 占比 / 状态（对齐 /budgets/alerts）。

    已用金额一次 `GROUP BY category` 聚合取回，再在 Python 里匹配预算行：
    之前是「每条预算各查一次 records」，预算一多就是 N+1（每条预算一次全表扫描）。
    """
    from logic.budget import check_budget

    rows = conn.execute(
        "SELECT category, amount_cents FROM budgets WHERE user_id = ? AND month = ?",
        (user_id, month),
    ).fetchall()
    start, end = _month_range(month)
    # 口径与 sum_by_category 一致：只算已确认支出；总额 = 各分类之和。
    spent_by_category = {
        row["category"]: int(row["total_cents"] or 0)
        for row in sum_by_category(conn, start, end, user_id=user_id)
    }
    spent_total = sum(spent_by_category.values())

    alerts = []
    for r in rows:
        limit = r["amount_cents"]
        spent = spent_by_category.get(r["category"], 0) if r["category"] else spent_total
        info = check_budget(limit, spent)
        alerts.append({"category": r["category"] or None, "limit_cents": limit, "spent_cents": spent, **info})
    return alerts


_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _month_range(month: str) -> tuple[str, str]:
    """'YYYY-MM' → ('YYYY-MM-01', '下月-01')，左闭右开。

    这里加一道入参校验：路由层（`_check_month`）已经拦过一次，但 DAO 是公开函数，
    脚本 / 未来的新调用方可能绕过路由直接传 `'2026-13'` 或 `'whatever'`。
    不校验的话 `month.split("-")` 会抛 `ValueError: not enough values to unpack`
    或算出 `2026-13-01` 这种非法日期，最终变成一次莫名其妙的 500。
    """
    match = _MONTH_RE.fullmatch(month or "")
    if match is None:
        raise ValueError(f"月份格式应为 YYYY-MM: {month!r}")
    y, m = int(match.group(1)), int(match.group(2))
    if y == 0 or (y == 9999 and m == 12):
        raise ValueError(f"月份超出支持的日期范围: {month!r}")
    end = f"{y + 1}-01-01" if m == 12 else f"{y}-{m + 1:02d}-01"
    return f"{month}-01", end


def get_record(
    conn: sqlite3.Connection,
    record_id: int,
    user_id: str = DEFAULT_USER,
    include_deleted: bool = False,
) -> dict[str, Any] | None:
    """按 id 取单条流水，不存在返回 None（供 PUT/DELETE/恢复校验存在性）。"""
    sql = "SELECT * FROM records WHERE id = ? AND user_id = ?"
    args: list[Any] = [int(record_id), user_id]
    if not include_deleted:
        sql += " AND deleted = 0"
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def list_budgets(
    conn: sqlite3.Connection,
    month: str,
    user_id: str = DEFAULT_USER,
) -> list[dict[str, Any]]:
    """返回该月全部预算（category 空串表示总额预算，调用方自行转 None）。"""
    rows = conn.execute(
        "SELECT id, category, month, amount_cents FROM budgets "
        "WHERE user_id = ? AND month = ? ORDER BY category = '' DESC, id",
        (user_id, month),
    ).fetchall()
    return [dict(r) for r in rows]


def get_budget_row(
    conn: sqlite3.Connection,
    month: str,
    category: str | None = None,
    user_id: str = DEFAULT_USER,
) -> dict[str, Any] | None:
    """取单条预算（含 id），未设置返回 None。"""
    row = conn.execute(
        "SELECT id, category, month, amount_cents FROM budgets "
        "WHERE user_id = ? AND month = ? AND category = ?",
        (user_id, month, category or ""),
    ).fetchone()
    return dict(row) if row else None


def delete_all_records(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> int:
    """清空该用户全部流水，返回删除条数（演示数据重置用）。"""
    total = count_records(conn, user_id=user_id)
    conn.execute("DELETE FROM records WHERE user_id = ?", (user_id,))
    conn.commit()
    return total


def delete_all_budgets(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> int:
    """清空该用户全部预算，返回删除条数（演示数据重置用）。"""
    total = int(
        conn.execute("SELECT COUNT(*) AS n FROM budgets WHERE user_id = ?", (user_id,))
        .fetchone()["n"]
    )
    conn.execute("DELETE FROM budgets WHERE user_id = ?", (user_id,))
    conn.commit()
    return total


def count_records(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    confirmed: int | None = None,
    user_id: str = DEFAULT_USER,
    direction: str | None = None,
    include_deleted: bool = False,
    deleted_only: bool = False,
) -> int:
    """统计符合筛选条件的条数，口径与 query_records 完全一致（供分页 total/pages）。"""
    sql = "SELECT COUNT(*) AS total FROM records WHERE user_id = ?"
    args: list[Any] = [user_id]
    if deleted_only:
        sql += " AND deleted = 1"
    elif not include_deleted:
        sql += " AND deleted = 0"
    if direction:
        sql += " AND direction = ?"
        args.append(_sanitize_direction(direction))
    if start:
        sql += " AND occurred_at >= ?"
        args.append(start)
    if end:
        sql += " AND occurred_at < ?"
        args.append(end)
    if category:
        sql += " AND category = ?"
        args.append(category)
    if confirmed is not None:
        sql += " AND confirmed = ?"
        args.append(int(confirmed))
    return int(conn.execute(sql, args).fetchone()["total"])


# ---------------------------------------------------------------------------
# 主动提醒（notifications）—— 第二周新增
# ---------------------------------------------------------------------------


def insert_notifications(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
    user_id: str = DEFAULT_USER,
) -> int:
    """批量写入通知，返回写入条数。item 需含 type/level/title/message。"""
    n = 0
    for it in items:
        conn.execute(
            """INSERT INTO notifications
               (user_id, type, category, level, title, message, data)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id,
                it["type"],
                it.get("category"),
                it["level"],
                it["title"],
                it["message"],
                json.dumps(it["data"], ensure_ascii=False) if it.get("data") else None,
            ),
        )
        n += 1
    conn.commit()
    return n


def list_notifications(
    conn: sqlite3.Connection,
    unread_only: bool = False,
    user_id: str = DEFAULT_USER,
) -> list[dict[str, Any]]:
    """查询通知，按时间倒序。unread_only=True 只返回未读。"""
    sql = "SELECT * FROM notifications WHERE user_id = ?"
    args: list[Any] = [user_id]
    if unread_only:
        sql += " AND is_read = 0"
    sql += " ORDER BY created_at DESC, id DESC"
    rows = conn.execute(sql, args).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["data"] = json.loads(r["data"]) if r["data"] else None
        result.append(item)
    return result


def mark_notification_read(
    conn: sqlite3.Connection,
    notification_id: int,
    user_id: str = DEFAULT_USER,
) -> None:
    """把单条通知标记为已读。"""
    conn.execute(
        "UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?",
        (int(notification_id), user_id),
    )
    conn.commit()


def count_unread_notifications(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> int:
    """未读通知数（前端横幅角标用）。"""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM notifications WHERE user_id = ? AND is_read = 0",
        (user_id,),
    ).fetchone()
    return int(row["n"])


def mark_all_unread(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> int:
    """把已读提醒重置为未读，返回被重置的条数。

    只服务于「答辩现场反复演示横幅」这一个场景：用户点过「✕」后 `is_read=1` 会一直保留
    （这是正确行为），但要再演一次就得有个一键还原的出口，否则只能清库重灌。
    """
    cur = conn.execute(
        "UPDATE notifications SET is_read = 0 WHERE user_id = ? AND is_read = 1",
        (user_id,),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def clear_notifications(conn: sqlite3.Connection, user_id: str = DEFAULT_USER) -> int:
    """清空该用户全部通知（演示数据重置用），返回删除条数。"""
    total = int(
        conn.execute("SELECT COUNT(*) AS n FROM notifications WHERE user_id = ?", (user_id,))
        .fetchone()["n"]
    )
    conn.execute("DELETE FROM notifications WHERE user_id = ?", (user_id,))
    conn.commit()
    return total


# ---------------------------------------------------------------------------
# 会话上下文（多轮追问）—— 第二周补
# ---------------------------------------------------------------------------
# sessions 表第一周就建好了，但一直没有读写函数，`session_id` 只是收下再回显，
# 「多轮追问」实际是假的：用户回一句「32 块」，后端不知道在补哪一笔。
# 这里把「未完成的草稿槽位」按会话存起来，解析层再合并，多轮才真的成立。


def save_session(
    conn: sqlite3.Connection,
    session_id: str,
    context: dict[str, Any],
) -> None:
    """保存会话里待补全的草稿槽位（同 session 覆盖写）。"""
    conn.execute(
        """INSERT INTO sessions (session_id, context, updated_at)
           VALUES (?, ?, datetime('now', 'localtime'))
           ON CONFLICT(session_id) DO UPDATE SET
             context = excluded.context,
             updated_at = excluded.updated_at""",
        (session_id, json.dumps(context, ensure_ascii=False)),
    )
    conn.commit()


def load_session(conn: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
    """读取会话上下文；返回的 dict 额外带 `_updated_at`，供上层判断是否过期。"""
    row = conn.execute(
        "SELECT context, updated_at FROM sessions WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        context = json.loads(row["context"] or "{}")
    except ValueError:
        return None
    if not isinstance(context, dict):
        return None
    context["_updated_at"] = row["updated_at"]
    return context


def clear_session(conn: sqlite3.Connection, session_id: str) -> None:
    """清空会话上下文（草稿补齐并入库、或用户说「算了」时调用）。"""
    conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    conn.commit()


# ---------------------------------------------------------------------------
# 本地演示登录（验证码 / 会话）—— 第三周补
# ---------------------------------------------------------------------------
# 为什么落库而不是放进程内存：`uvicorn --workers > 1` 时验证码存在 worker A、
# 校验请求打到 worker B 就必然失败；进程重启也会把登录态清空。这里把两张表当共享
# 存储用（单机 SQLite 已开 WAL，写不互斥），多 worker / 重启后行为一致。
# 安全口径：只存 SHA-256 摘要，不存明文验证码与明文 token。

# `consume_auth_code` 的返回结果：路由据此映射提示文案，SQL 细节不出 DAO。
AUTH_CODE_OK = "ok"
AUTH_CODE_MISSING = "missing"
AUTH_CODE_EXPIRED = "expired"
AUTH_CODE_LOCKED = "locked"
AUTH_CODE_MISMATCH = "mismatch"


def digest_secret(secret: str, *, salt: str = "") -> str:
    """把验证码 / token 转成不可逆摘要（验证码带手机号当盐，避免彩虹表）。"""
    return hashlib.sha256(f"{salt}:{secret}".encode("utf-8")).hexdigest()


def get_auth_code(conn: sqlite3.Connection, phone: str) -> dict[str, Any] | None:
    """取该手机号当前有效的验证码记录（含 sent_at，供重发限流判断）。"""
    row = conn.execute(
        "SELECT phone, code_hash, expires_at, attempts, sent_at FROM auth_codes WHERE phone = ?",
        (phone,),
    ).fetchone()
    return dict(row) if row else None


def save_auth_code(
    conn: sqlite3.Connection,
    phone: str,
    code_hash: str,
    expires_at: float,
    sent_at: float,
) -> None:
    """写入 / 覆盖该手机号的验证码；重新获取时错误次数归零。"""
    with conn:
        conn.execute(
            """INSERT INTO auth_codes (phone, code_hash, expires_at, attempts, sent_at)
               VALUES (?, ?, ?, 0, ?)
               ON CONFLICT(phone) DO UPDATE SET
                 code_hash = excluded.code_hash,
                 expires_at = excluded.expires_at,
                 attempts = 0,
                 sent_at = excluded.sent_at""",
            (phone, code_hash, float(expires_at), float(sent_at)),
        )


def consume_auth_code(
    conn: sqlite3.Connection,
    phone: str,
    code_hash: str,
    *,
    now: float,
    max_attempts: int,
) -> str:
    """原子校验验证码：成功即删除；错误累加次数，达到上限直接作废。

    整个「读 → 比 → 增/删」放在一个 `BEGIN IMMEDIATE` 事务里，避免并发下
    同一份验证码被多个请求同时判对（也避免错误次数被并发读写成 1）。
    返回值见 AUTH_CODE_* 常量。
    """
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT code_hash, expires_at, attempts FROM auth_codes WHERE phone = ?",
            (phone,),
        ).fetchone()
        if row is None:
            return AUTH_CODE_MISSING
        if float(row["expires_at"]) <= now:
            conn.execute("DELETE FROM auth_codes WHERE phone = ?", (phone,))
            return AUTH_CODE_EXPIRED
        if not hmac.compare_digest(str(row["code_hash"]), str(code_hash)):
            attempts = int(row["attempts"]) + 1
            if attempts >= max_attempts:
                conn.execute("DELETE FROM auth_codes WHERE phone = ?", (phone,))
                return AUTH_CODE_LOCKED
            conn.execute("UPDATE auth_codes SET attempts = ? WHERE phone = ?", (attempts, phone))
            return AUTH_CODE_MISMATCH
        conn.execute("DELETE FROM auth_codes WHERE phone = ?", (phone,))
        return AUTH_CODE_OK


def save_auth_session(
    conn: sqlite3.Connection,
    token_hash: str,
    phone: str,
    expires_at: float,
    created_at: float,
) -> None:
    """建立登录会话（token 只存摘要）。"""
    with conn:
        conn.execute(
            """INSERT INTO auth_sessions (token_hash, phone, expires_at, created_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(token_hash) DO UPDATE SET
                 phone = excluded.phone,
                 expires_at = excluded.expires_at,
                 created_at = excluded.created_at""",
            (token_hash, phone, float(expires_at), float(created_at)),
        )


def get_auth_session(conn: sqlite3.Connection, token_hash: str) -> dict[str, Any] | None:
    """按 token 摘要取会话；不存在返回 None（过期判断与清理由调用方负责）。"""
    row = conn.execute(
        "SELECT token_hash, phone, expires_at, created_at FROM auth_sessions WHERE token_hash = ?",
        (token_hash,),
    ).fetchone()
    return dict(row) if row else None


def delete_auth_session(conn: sqlite3.Connection, token_hash: str) -> None:
    """退出登录 / 会话过期时删除。"""
    with conn:
        conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))


def purge_expired_auth(conn: sqlite3.Connection, now: float) -> int:
    """清理过期的验证码与会话，返回删除行数（每次发码时顺手跑一次）。"""
    with conn:
        codes = conn.execute("DELETE FROM auth_codes WHERE expires_at <= ?", (float(now),))
        sessions = conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (float(now),))
    return int(codes.rowcount or 0) + int(sessions.rowcount or 0)


def scan_and_notify(
    conn: sqlite3.Connection,
    month: str | None = None,
    user_id: str = DEFAULT_USER,
) -> dict[str, int]:
    """事件驱动入口：扫描本月预算警戒 + 异常消费，生成通知并落库。

    返回 {'budget': n, 'anomaly': m, 'total': n+m, 'inserted': i, 'updated': u}。
    由后端在「确认入库后」与「前端拉取 /alerts 时」调用。

    去重口径（第二周补，避免「关掉又冒出来」）
    ----------------------------------------
    提醒的业务主键是 `(type, category, month)`：
    - 同一个月里同一类提醒只保留一行：**生成时就按主键归并**（同类多笔异常只留最严重的一笔），
      重复扫描**原地刷新**文案与数字，`is_read` 保持不变——用户点过「关闭」就不该在下次轮询时又弹回来；
    - 历史上已被旧版本写进库的同 key 冗余行会被收敛成一行，避免「关一漏一」的孤儿行；
    - 条件已经不再成立的未读提醒（比如把超支那笔删了）会被清掉，避免挂着一堆僵尸横幅；
    - 已读历史一律保留；换月后 month 变化，新月份的提醒会重新出现并被算作未读。
    """
    import datetime as dt
    import json as _json

    from logic.anomaly import detect_anomalies
    from logic.notify import build_anomaly_notifications, build_budget_notifications

    month = month or dt.date.today().strftime("%Y-%m")
    start, end = _month_range(month)

    # 1) 预算警戒
    budget_items = build_budget_notifications(budget_alerts(conn, month=month, user_id=user_id))

    # 2) 异常巡检：本月记录 vs 近 90 天历史（历史不含本月，避免本月大额抬高均值）
    history_start = (dt.date.fromisoformat(start) - dt.timedelta(days=90)).isoformat()
    current = query_records(conn, start=start, end=end, confirmed=1, user_id=user_id)
    history = query_records(conn, start=history_start, end=start, confirmed=1, user_id=user_id)
    anomaly_items = build_anomaly_notifications(detect_anomalies(current, history))

    items = budget_items + anomaly_items
    # month 写进 data：既是去重键的一部分，也让前端知道这条提醒属于哪个月
    for item in items:
        item.setdefault("data", {})
        item["data"]["month"] = month

    def _key(kind: str, category: Any, data: Any) -> tuple[str, Any, Any]:
        """提醒的业务主键：类型 + 分类 + 月份。"""
        parsed = data
        if isinstance(data, str):
            try:
                parsed = _json.loads(data)
            except ValueError:
                parsed = {}
        month_of_row = parsed.get("month") if isinstance(parsed, dict) else None
        return (kind, category, month_of_row)

    # 同类多笔归并：同月同类只留一条（如本月餐饮两笔异常都要报）。
    # 归并时保留金额更大的那笔——横幅要显示最严重的一笔，而不是随机一条；
    # 不归并会生成多行同 key 提醒：关掉一条后其余仍是未读，且 existing 只能保留
    # 最后一行，先前那些行变成永远刷新不到的孤儿行。
    merged: dict[tuple[str, Any, Any], dict[str, Any]] = {}
    for item in items:
        key = _key(item["type"], item.get("category"), item.get("data"))
        previous = merged.get(key)
        if previous is None:
            merged[key] = item
            continue
        prev_amount = int((previous.get("data") or {}).get("amount_cents") or 0)
        next_amount = int((item.get("data") or {}).get("amount_cents") or 0)
        if next_amount >= prev_amount:
            merged[key] = item
    items = list(merged.values())

    # 收敛库内历史遗留的同 key 冗余行（旧版本留下的孤儿行）：只保留 id 最大的一条，
    # 否则用户点「关闭」只能关掉其中一条，其余会在下次轮询继续冒出来。
    by_key: dict[tuple[str, Any, Any], list[dict[str, Any]]] = {}
    for row in list_notifications(conn, user_id=user_id):
        by_key.setdefault(_key(row["type"], row["category"], row["data"]), []).append(row)
    for group in by_key.values():
        if len(group) <= 1:
            continue
        newest = max(group, key=lambda r: r["id"])
        for stale in group:
            if stale["id"] != newest["id"]:
                conn.execute(
                    "DELETE FROM notifications WHERE id = ? AND user_id = ?",
                    (stale["id"], user_id),
                )
    conn.commit()

    existing = {
        _key(row["type"], row["category"], row["data"]): row
        for row in list_notifications(conn, user_id=user_id)
    }
    keep = {_key(item["type"], item.get("category"), item.get("data")) for item in items}

    # 清掉「条件已消失」的未读提醒（已读历史保留）。
    # 本月直接按本次扫描结果清理；历史月份不能重新扫描（会破坏跨月保留的契约），
    # 但需要按业务条件复核一次：删掉/改小那笔记录后，旧超支提醒不能永远挂着。
    def _still_valid(row: dict[str, Any]) -> bool:
        parsed = row.get("data")
        if isinstance(parsed, str):
            try:
                parsed = _json.loads(parsed)
            except ValueError:
                parsed = {}
        data = parsed if isinstance(parsed, dict) else {}
        row_month = data.get("month")
        if not row_month:
            return True
        if str(row.get("type", "")).startswith("budget"):
            for alert in budget_alerts(conn, month=row_month, user_id=user_id):
                if (alert["category"] or None) == (row.get("category") or None) and alert["status"] in (
                    "warning",
                    "over",
                ):
                    return True
            return False
        if row.get("type") == "anomaly":
            record_id = data.get("record_id")
            if record_id is None:
                return True
            exists = conn.execute(
                "SELECT 1 FROM records WHERE id = ? AND user_id = ? AND confirmed = 1",
                (int(record_id), user_id),
            ).fetchone()
            return exists is not None
        return True

    for row in list_notifications(conn, unread_only=True, user_id=user_id):
        key = _key(row["type"], row["category"], row["data"])
        if key in keep:
            continue
        if key[2] == month or not _still_valid(row):
            conn.execute(
                "DELETE FROM notifications WHERE id = ? AND user_id = ?",
                (row["id"], user_id),
            )
    conn.commit()

    inserted, updated = [], 0
    for item in items:
        row = existing.get(_key(item["type"], item.get("category"), item.get("data")))
        if row is None:
            inserted.append(item)
            continue
        # 原地刷新内容但保留 is_read / created_at：数字保持最新，「已关闭」不被重置
        conn.execute(
            "UPDATE notifications SET level = ?, title = ?, message = ?, data = ? WHERE id = ?",
            (
                item["level"],
                item["title"],
                item["message"],
                _json.dumps(item["data"], ensure_ascii=False) if item.get("data") else None,
                row["id"],
            ),
        )
        updated += 1
    conn.commit()

    n = insert_notifications(conn, inserted, user_id=user_id)
    # 计数口径：budget / anomaly / total 均为**归并后最终提醒条数**（n + m = total 自洽）；
    # 原始检测到的异常笔数另给 detected_anomalies，便于排查「多笔被并成一条」是否符合预期。
    budget_count = sum(1 for item in items if str(item["type"]).startswith("budget"))
    return {
        "budget": budget_count,
        "anomaly": len(items) - budget_count,
        "total": len(items),
        "inserted": n,
        "updated": updated,
        "detected_anomalies": len(anomaly_items),
    }
