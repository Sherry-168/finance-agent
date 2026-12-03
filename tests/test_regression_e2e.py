"""端到端抓 Bug 回归用例。

记录本轮「全模态与提醒专项测试」发现并修复的三个真实缺陷，防止复发：

1. smoke_api.py 引用已迁移的 ui.components 模块 → 冒烟脚本一运行就 ImportError。
2. demo/reset 只清流水 / 预算，不清 notifications → 旧的「已读」提醒残留，
   重新灌入演示数据后同 key 提醒永不弹出，评审「重置重演」会翻车。
3. scan_and_notify 插入新提醒时未按业务 key 去重 → 同类多笔异常消费生成多条
   横幅 / 孤儿行，用户点「关闭」后下次轮询又冒出来。

注：本文件原放在仓库根目录（`test_regression_e2e.py`），`pytest tests` 收不到它，
且 ROOT 会被算成仓库的父目录导致冒烟脚本路径错误。归位到 `tests/` 后
`Path(__file__).parent.parent` 正好是仓库根，三处用例才能真正跑起来。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from db import dao

ROOT = Path(__file__).resolve().parent.parent
MONTH = dt.date.today().strftime("%Y-%m")
IN_MONTH = f"{MONTH}-10"


def _add(api, amount: float, category: str):
    return api.post(
        "/api/v1/records",
        json={
            "amount": amount,
            "category": category,
            "occurred_at": IN_MONTH,
            "raw_text": "回归测试",
            "source": "manual",
        },
    )


def test_smoke_script_imports_ok():
    """Bug1：冒烟脚本的 UI 模块引用必须与 v2.2 拆分后的 cards/charts 一致。"""
    # 只验证 import 阶段能过（不需要后端在线）；脚本 main 会在连接失败时抛错，
    # 这里用源码静态检查替代，避免依赖外部服务。
    script = ROOT / "scripts" / "smoke_api.py"
    source = script.read_text(encoding="utf-8")
    assert "from ui import components" not in source, "仍引用已删除的 ui.components 模块"
    assert "from ui import cards" in source or "import ui.cards" in source


def test_smoke_script_actually_imports():
    """Bug1（加强）：不仅看源码，真的把脚本当模块导入一次。"""
    import importlib.util
    import sys

    frontend_dir = str(ROOT / "frontend")
    added = frontend_dir not in sys.path
    if added:
        sys.path.insert(0, frontend_dir)
    try:
        spec = importlib.util.spec_from_file_location("smoke_api_under_test", ROOT / "scripts" / "smoke_api.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # 只执行模块级代码，不跑 main()
        assert callable(module.main)
        assert callable(module.components.format_yuan)
    finally:
        if added:
            sys.path.remove(frontend_dir)


def test_demo_reset_preserves_personal_notifications(api, conn):
    """Reset is scoped to demo data; personal alerts and read state survive."""
    api.post("/api/v1/budgets", json={"month": MONTH, "category": "娱乐", "amount": 100})
    _add(api, 200, "娱乐")
    api.get("/api/v1/alerts", params={"month": MONTH})
    before = dao.list_notifications(conn)
    assert before
    body = api.post("/api/v1/demo/reset").json()
    assert body["code"] == 0
    assert body["data"]["deleted_notifications"] == 0
    assert dao.list_notifications(conn) == before
    assert dao.count_records(conn) == 1
    assert dao.get_budget(conn, MONTH, "娱乐") == 10000


def test_demo_reset_clears_notifications(api, conn):
    """演示操作隔离个人流水、预算及提醒，并能在重置后重新加载样例。"""
    api.post("/api/v1/budgets", json={"month": MONTH, "category": "娱乐", "amount": 100})
    _add(api, 200, "娱乐")
    api.get("/api/v1/alerts", params={"month": MONTH})  # 生成超支提醒
    personal_records = dao.query_records(conn)
    personal_budgets = dao.list_budgets(conn, month=MONTH)
    personal_notifications = dao.list_notifications(conn)
    assert personal_notifications

    first_load = api.post("/api/v1/demo/load").json()["data"]
    assert first_load["records"] > 0
    assert api.post("/api/v1/demo/load").json()["data"] == first_load
    preview = api.get("/api/v1/demo/preview").json()["data"]
    assert len(preview["monthly_totals"]) == first_load["months"]
    assert len(preview["recent_records"]) == 10
    assert len(preview["budgets"]) == 4
    demo_month = preview["budget_month"]
    dao.set_budget(conn, demo_month, 1, user_id=dao.DEMO_LEDGER)
    dao.scan_and_notify(conn, month=demo_month, user_id=dao.DEMO_LEDGER)
    assert dao.count_unread_notifications(conn, user_id=dao.DEMO_LEDGER)

    body = api.post("/api/v1/demo/reset").json()
    assert body["code"] == 0
    assert body["data"]["deleted_records"] == first_load["records"]
    assert body["data"]["deleted_budgets"] == 4
    assert body["data"]["deleted_notifications"] >= 1
    assert dao.list_notifications(conn, user_id=dao.DEMO_LEDGER) == []
    assert dao.query_records(conn) == personal_records
    assert dao.list_budgets(conn, month=MONTH) == personal_budgets
    assert dao.list_notifications(conn) == personal_notifications
    assert api.get("/api/v1/demo/preview").json()["data"]["monthly_totals"] == []
    assert api.post("/api/v1/demo/load").json()["data"] == first_load


def test_same_category_anomalies_deduped(api, conn):
    """Bug3：同月同类多笔异常消费只应留一条提醒，点已读后不再复活。"""
    # 历史：两个月前两笔 20 元餐饮（历史均值 20 元）
    for d in ("2026-08-10", "2026-08-20"):
        dao.add_record(conn, {"amount_cents": 2000, "category": "餐饮", "occurred_at": d})
    # 本月两笔大额异常
    dao.add_record(conn, {"amount_cents": 20000, "category": "餐饮", "occurred_at": "2026-11-10"})
    dao.add_record(conn, {"amount_cents": 30000, "category": "餐饮", "occurred_at": "2026-11-11"})

    dao.scan_and_notify(conn, month="2026-11")
    rows = [r for r in dao.list_notifications(conn) if r["type"] == "anomaly"]
    assert len(rows) == 1, f"同类异常应去重为一条，实际 {len(rows)} 条"

    # 点已读后再扫一次，不能复活
    dao.mark_notification_read(conn, rows[0]["id"])
    dao.scan_and_notify(conn, month="2026-11")
    unread = [r for r in dao.list_notifications(conn) if r["type"] == "anomaly" and r["is_read"] == 0]
    assert unread == [], "点已读后轮询不应让同类异常提醒复活"
