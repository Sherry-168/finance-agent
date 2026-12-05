"""《代码审计报告-后端数据库工作流测试-2026-12-05》修复项的回归测试。

覆盖：
- D1 SQLite WAL + busy_timeout（并发写不再轻易 database is locked）
- D2 budget_alerts 改单次聚合后口径不变（分类预算 / 总额预算）
- D3 `_month_range` 对非法入参抛 ValueError，而不是崩出 500
- B1 错误响应回真实 HTTP 状态码 + X-Error-Code
- B6 金额上限收紧到 1000 万元
- W1 Excel 导入支持账本自定义类别、未知类别降级「其他」并提示
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import Workbook

from db import dao
from logic.money import MAX_AMOUNT_YUAN

BASE = "/api/v1"


@pytest.fixture(autouse=True)
def _db_ready(client):
    """本文件有些用例只用到 `conn`，也要先建表（`client` 夹具负责 init_database）。"""
    return client


def _workbook(*rows) -> bytes:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


# ---------------------------------------------------------------- D1 WAL / busy_timeout


def test_connection_enables_wal_and_busy_timeout(conn):
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == dao.BUSY_TIMEOUT_MS
    assert dao.BUSY_TIMEOUT_MS >= 1000  # 至少给 1 秒排队窗口


def test_init_db_switches_a_fresh_database_to_wal():
    """新建库在 init_db 时就落成 WAL（库级持久设置，不必等第一条业务连接）。"""
    fresh = Path(_test_db_path()).with_name(f"fresh-wal-{uuid4().hex[:8]}.db")
    connection = dao.connect(str(fresh))
    try:
        assert dao.init_db(connection) is None  # 幂等建表
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        connection.close()
        for suffix in ("", "-wal", "-shm"):
            Path(f"{fresh}{suffix}").unlink(missing_ok=True)


def test_wal_allows_concurrent_reader_during_write(api, conn):
    """WAL 下读不阻塞写：写事务未提交时，另一条连接读到的仍是已提交快照。"""
    dao.add_record(conn, {"amount_cents": 100, "category": "餐饮", "occurred_at": "2026-12-01"})
    conn.commit()
    second = dao.connect(_test_db_path())
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO records (user_id, amount_cents, category, occurred_at, source, confirmed)"
            " VALUES ('demo_user', 200, '交通', '2026-12-02', 'text', 1)"
        )
        visible = second.execute("SELECT COALESCE(SUM(amount_cents), 0) AS total FROM records").fetchone()[0]
        assert visible == 100          # 读方看到的是已提交快照，不被未提交的写阻塞
        conn.rollback()
        assert (
            second.execute("SELECT COUNT(*) FROM records WHERE category = '交通'").fetchone()[0] == 0
        )
    finally:
        second.close()


def _test_db_path() -> str:
    from app.core.config import database_file

    return str(database_file())


# ---------------------------------------------------------------- D2 budget_alerts 口径


def test_budget_alerts_counts_category_and_total_without_n_plus_1(api, conn):
    dao.add_records(
        conn,
        [
            {"amount_cents": 3000, "category": "餐饮", "occurred_at": "2026-12-03"},
            {"amount_cents": 2000, "category": "交通", "occurred_at": "2026-12-04"},
            {"amount_cents": 9000, "category": "餐饮", "occurred_at": "2026-11-30"},  # 上个月不计
        ],
    )
    dao.set_budget(conn, "2026-12", 10000)                     # 总额预算
    dao.set_budget(conn, "2026-12", 3500, category="餐饮")     # 分类预算

    alerts = {row["category"]: row for row in dao.budget_alerts(conn, "2026-12")}
    assert alerts[None]["spent_cents"] == 5000          # 餐3k + 交2k，不含上月
    assert alerts["餐饮"]["spent_cents"] == 3000
    assert alerts["餐饮"]["status"] == "warning"        # 3000/3500 ≈ 85.7% ≥ 80%
    assert alerts[None]["status"] == "normal"           # 50%


def test_budget_alerts_empty_when_no_budget_set(api, conn):
    assert dao.budget_alerts(conn, "2026-12") == []


# ---------------------------------------------------------------- D3 月份校验


@pytest.mark.parametrize(
    "month, expected",
    [
        ("2026-12", ("2026-12-01", "2027-01-01")),
        ("2026-01", ("2026-01-01", "2026-02-01")),
        ("2026-11", ("2026-11-01", "2026-12-01")),
    ],
)
def test_month_range_accepts_valid_months(month, expected):
    assert dao._month_range(month) == expected


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-1", "2026", "", "abc", "0000-01", "9999-12", None])
def test_month_range_rejects_invalid_months(month):
    with pytest.raises(ValueError):
        dao._month_range(month)


# ---------------------------------------------------------------- B1 HTTP 状态码语义


def test_success_still_returns_200(api):
    response = api.get(f"{BASE}/health")
    assert response.status_code == 200
    assert response.json()["code"] == 0


def test_unknown_route_returns_404(api):
    response = api.get(f"{BASE}/no-such-endpoint")
    assert response.status_code == 404
    assert response.json()["code"] == 1002
    assert response.headers["X-Error-Code"] == "1002"


def test_wrong_method_returns_405(api):
    response = api.put(f"{BASE}/health")
    assert response.status_code == 405
    assert response.json()["code"] == 1001
    assert response.headers["X-Error-Code"] == "1001"


def test_validation_error_returns_422(api):
    response = api.post(f"{BASE}/records", json={"amount": 12})  # 缺 category / occurred_at 等
    assert response.status_code == 422
    assert response.json()["code"] == 1001
    assert response.json()["data"]["errors"]


def test_missing_record_returns_404(api):
    response = api.put(f"{BASE}/records/999999", json={"amount": 1})
    assert response.status_code == 404
    assert response.json()["code"] == 1002


def test_bad_month_returns_422(api):
    response = api.get(f"{BASE}/budgets", params={"month": "2026-13"})
    assert response.status_code == 422
    assert response.json()["code"] == 1001


# ---------------------------------------------------------------- B6 金额上限


def test_amount_above_business_cap_is_rejected(api):
    payload = {
        "amount": MAX_AMOUNT_YUAN + 1,
        "category": "餐饮",
        "occurred_at": "2026-12-05",
        "raw_text": "",
    }
    assert api.post(f"{BASE}/records", json=payload).json()["code"] == 1001
    assert (
        api.post(f"{BASE}/budgets", json={"month": "2026-12", "amount": MAX_AMOUNT_YUAN + 1}).json()["code"]
        == 1001
    )


def test_amount_at_the_cap_is_accepted(api):
    record = api.post(
        f"{BASE}/records",
        json={
            "amount": MAX_AMOUNT_YUAN,
            "category": "其他",
            "occurred_at": "2026-12-05",
            "raw_text": "",
        },
    ).json()
    assert record["code"] == 0


def test_dao_write_paths_also_reject_amounts_beyond_the_cap(api, conn):
    """解析入库 / 脚本灌数据不经过路由模型，DAO 必须自己兜住（B6 的纵深防御）。"""
    too_much = (MAX_AMOUNT_YUAN + 1) * 100
    record = {"amount_cents": too_much, "category": "餐饮", "occurred_at": "2026-12-05"}
    with pytest.raises(ValueError, match="金额超出范围"):
        dao.add_record(conn, record)
    with pytest.raises(ValueError, match="金额必须大于 0"):
        dao.add_record(conn, {**record, "amount_cents": 0})
    with pytest.raises(ValueError, match="金额超出范围"):
        dao.set_budget(conn, "2026-12", too_much)
    assert dao.count_records(conn) == 0


# ---------------------------------------------------------------- W1 Excel 自定义类别


def test_excel_import_accepts_ledger_custom_category(api, conn):
    with conn:
        conn.execute("DELETE FROM custom_categories")
    try:
        assert api.post(f"{BASE}/categories/custom", json={"name": "咖啡"}).json()["code"] == 0
        sheet = _workbook(["日期", "金额", "类别"], ["2026-12-05", 28, "咖啡"])
        result = api.post(
            f"{BASE}/records/import/excel", files={"file": ("ledger.xlsx", sheet)}
        ).json()
        assert result["code"] == 0
        draft = result["data"]["drafts"][0]
        assert draft["fields"]["category"] == "咖啡"   # 自定义类别原样保留
        assert result["data"]["warnings"] == []
    finally:
        with conn:
            conn.execute("DELETE FROM custom_categories")


def test_excel_unknown_category_falls_back_to_other_with_warning(api):
    sheet = _workbook(
        ["日期", "金额", "类别"],
        ["2026-12-05", 28, "完全没有的类别xyz"],
        ["2026-12-06", 12, "餐饮"],
    )
    result = api.post(f"{BASE}/records/import/excel", files={"file": ("ledger.xlsx", sheet)}).json()
    assert result["code"] == 0
    first, second = result["data"]["drafts"]
    assert first["fields"]["category"] == "其他"   # 不再整批拒绝
    assert second["fields"]["category"] == "餐饮"
    assert len(result["data"]["warnings"]) == 1
    assert "第 2 行" in result["data"]["warnings"][0]
