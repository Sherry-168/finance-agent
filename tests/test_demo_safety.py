import datetime as dt

from db import dao


def test_demo_reset_preserves_manual_records_budgets_and_notifications(api, conn):
    month = dt.date.today().strftime("%Y-%m")
    saved = api.post("/api/v1/records", json={"amount": 35, "category": "餐饮",
        "occurred_at": month + "-01", "raw_text": "用户流水", "source": "manual"}).json()["data"]["id"]
    api.post("/api/v1/budgets", json={"month": month, "amount": 32})
    api.get("/api/v1/alerts", params={"month": month})
    original_notifications = dao.list_notifications(conn)
    assert original_notifications
    loaded = api.post("/api/v1/demo/load").json()
    assert loaded["code"] == 0 and loaded["data"]["records"] > 0
    assert dao.get_budget(conn, month) == 3200
    assert dao.count_records(conn) == 1
    assert dao.count_records(conn, user_id=dao.DEMO_LEDGER) == loaded["data"]["records"]
    reset = api.post("/api/v1/demo/reset").json()
    assert reset["code"] == 0
    assert dao.get_record(conn, saved) is not None
    assert dao.count_records(conn) == 1
    assert dao.get_budget(conn, month) == 3200
    assert dao.list_notifications(conn) == original_notifications
    assert reset["data"]["deleted_budgets"] == 4
    assert api.post("/api/v1/demo/reset").json()["data"]["deleted_records"] == 0


def test_personal_budget_saved_after_demo_load_survives_reset(api, conn):
    month = dt.date.today().strftime("%Y-%m")
    api.post("/api/v1/demo/load")
    api.post("/api/v1/budgets", json={"month": month, "category": "娱乐", "amount": 100})
    api.post("/api/v1/demo/reset")
    assert dao.get_budget(conn, month, "娱乐") == 10000
    assert len(dao.list_budgets(conn, month)) == 1


def test_demo_reset_clears_only_demo_anomaly(api, conn):
    api.post("/api/v1/demo/load")
    demo_id = next(row["id"] for row in dao.query_records(conn, user_id=dao.DEMO_LEDGER) if row["source"] == "demo")
    conn.execute("INSERT INTO notifications (user_id,type,level,title,message,data) VALUES (?,?,?,?,?,?)",
                 (dao.DEMO_LEDGER, "anomaly", "danger", "demo", "demo", '{"record_id":' + str(demo_id) + '}'))
    conn.commit()
    assert api.post("/api/v1/demo/reset").json()["data"]["deleted_notifications"] == 1
    assert dao.list_notifications(conn) == []
