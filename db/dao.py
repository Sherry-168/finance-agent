"""数据访问层（DAO）：封装 SQLite 读写，供后端（史雅萱）调用。

对外只暴露函数，不让调用方直接拼 SQL。
金额统一 int（分）；接口层（元）↔ 存储层（分）的换算在本层完成。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from logic.classify import normalize_category
from logic.money import yuan_to_cents

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "db" / "schema.sql"
CATEGORIES_PATH = ROOT / "config" / "categories.json"

DEFAULT_USER = "demo_user"
# 演示账本（demo/load 灌入、demo/reset 只清这个账本，与个人账本 DEFAULT_USER 隔离）
DEMO_LEDGER = "demo_ledger"


def connect(db_path: str = "data/finance.db") -> sqlite3.Connection:
    """建立连接。db_path 相对项目根目录。

    `check_same_thread=False` 是 FastAPI + SQLite 的标准配置：`async def` 路由里的
    `Depends(get_db)` 由线程池创建连接、却可能在事件循环线程里使用，默认的同线程校验
    会直接抛 `SQLite objects created in a thread can only be used in that same thread`
    （第二周 `/voice` 的 auto_commit 就踩到了）。连接仍是每请求一条、用完即关，
    不存在跨请求共享，因此跨线程放行是安全的。
    """
    conn = sqlite3.connect(ROOT / db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """建表并写入分类体系。可重复调用（幂等）。"""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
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
           (user_id, amount_cents, category, merchant, occurred_at, source, raw_text, note, confirmed)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            int(record["amount_cents"]),
            record.get("category", "其他"),
            record.get("merchant"),
            record["occurred_at"],
            record.get("source", "text"),
            record.get("raw_text"),
            record.get("note"),
            int(confirmed),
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
    """按 id 更新指定字段（确认草稿、修正金额/类别等）。"""
    allowed = {"amount_cents", "category", "merchant", "occurred_at", "note", "confirmed"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "category" in updates:
        updates["category"] = resolve_record_category(conn, updates["category"], user_id=user_id)
    if not updates:
        return
    sets = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(f"UPDATE records SET {sets} WHERE id = ? AND user_id = ?", (*updates.values(), record_id, user_id))
    conn.commit()


def delete_record(conn: sqlite3.Connection, record_id: int, *, user_id: str = DEFAULT_USER) -> None:
    conn.execute("DELETE FROM records WHERE id = ? AND user_id = ?", (record_id, user_id))
    conn.commit()


def query_records(
    conn: sqlite3.Connection,
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    confirmed: int | None = None,
    page: int | None = None,
    size: int | None = None,
    user_id: str = DEFAULT_USER,
) -> list[dict[str, Any]]:
    """按条件查询流水，时间区间左闭右开 [start, end)，按时间倒序，可选分页。"""
    sql = "SELECT * FROM records WHERE user_id = ?"
    args: list[Any] = [user_id]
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
) -> list[dict[str, Any]]:
    """数据库层按类别汇总已确认支出（供后端直接取数）。"""
    sql = (
        "SELECT category, SUM(amount_cents) AS total_cents, COUNT(*) AS count "
        "FROM records WHERE user_id = ? AND confirmed = 1"
    )
    args: list[Any] = [user_id]
    if start:
        sql += " AND occurred_at >= ?"
        args.append(start)
    if end:
        sql += " AND occurred_at < ?"
        args.append(end)
    sql += " GROUP BY category ORDER BY total_cents DESC"
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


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
        (user_id, category or "", month, int(amount_cents)),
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
    """返回该月各预算的已用 / 上限 / 占比 / 状态（对齐 /budgets/alerts）。"""
    from logic.budget import check_budget
    from logic.stats import total_expense

    rows = conn.execute(
        "SELECT category, amount_cents FROM budgets WHERE user_id = ? AND month = ?",
        (user_id, month),
    ).fetchall()
    start, end = _month_range(month)
    alerts = []
    for r in rows:
        limit = r["amount_cents"]
        if r["category"]:
            spent = total_expense(
                query_records(conn, start, end, category=r["category"], confirmed=1, user_id=user_id)
            )
        else:
            spent = total_expense(query_records(conn, start, end, confirmed=1, user_id=user_id))
        info = check_budget(limit, spent)
        alerts.append({"category": r["category"] or None, "limit_cents": limit, "spent_cents": spent, **info})
    return alerts


def _month_range(month: str) -> tuple[str, str]:
    """'YYYY-MM' → ('YYYY-MM-01', '下月-01')，左闭右开。"""
    y, m = (int(x) for x in month.split("-"))
    if m == 12:
        end = f"{y + 1}-01-01"
    else:
        end = f"{y}-{m + 1:02d}-01"
    return f"{month}-01", end


def get_record(
    conn: sqlite3.Connection,
    record_id: int,
    user_id: str = DEFAULT_USER,
) -> dict[str, Any] | None:
    """按 id 取单条流水，不存在返回 None（供 PUT/DELETE 校验存在性）。"""
    row = conn.execute(
        "SELECT * FROM records WHERE id = ? AND user_id = ?",
        (int(record_id), user_id),
    ).fetchone()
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
) -> int:
    """统计符合筛选条件的条数，口径与 query_records 完全一致（供分页 total/pages）。"""
    sql = "SELECT COUNT(*) AS total FROM records WHERE user_id = ?"
    args: list[Any] = [user_id]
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
