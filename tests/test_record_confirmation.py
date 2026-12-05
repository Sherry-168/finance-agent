from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.fixture
def custom_category_api(api, conn):
    with conn:
        conn.execute("DELETE FROM custom_categories")
    yield api
    with conn:
        conn.execute("DELETE FROM custom_categories")


def test_custom_category_creation_and_record_filter(custom_category_api):
    api = custom_category_api
    base = "/api/v1"
    category = "宠物用品"
    defaults = api.get(base + "/categories").json()["data"]["items"]
    assert len(defaults) == 8
    for invalid in (" ", defaults[0], "全部"):
        assert api.post(base + "/categories/custom", json={"name": invalid}).json()["code"] == 1001

    for name in (f" {category} ", category):
        created = api.post(base + "/categories/custom", json={"name": name}).json()
        assert created["data"] == {"name": category, "items": [category]}
    assert api.get(base + "/categories/custom").json()["data"]["items"] == [category]

    payload = {"amount": 12, "category": defaults[0], "occurred_at": "2026-01-01", "raw_text": ""}
    first = api.post(base + "/records", json=payload).json()["data"]["id"]
    record_url = f"{base}/records/{first}"
    assert api.put(record_url, json={"category": category}).json()["data"]["category"] == category
    second = api.post(base + "/records", json={**payload, "category": category}).json()["data"]["id"]
    api.post(base + "/records", json=payload)
    results = api.get(base + "/records", params={"category": category}).json()["data"]["items"]
    assert {row["id"] for row in results} == {first, second}
    assert api.get(base + "/categories").json()["data"]["items"] == defaults


def test_custom_category_budget_counts_only_matching_expenses(custom_category_api):
    api = custom_category_api
    base = "/api/v1"
    category = "订阅"
    budget = {"month": "2026-03", "category": category, "amount": 100}
    assert api.post(base + "/budgets", json=budget).json()["code"] == 1001
    assert api.post(base + "/categories/custom", json={"name": category}).json()["code"] == 0
    assert api.post(base + "/budgets", json=budget).json()["data"]["category"] == category

    for label, amount in ((category, 120), ("餐饮", 50)):
        payload = {"category": label, "amount": amount, "occurred_at": "2026-03-21", "raw_text": ""}
        assert api.post(base + "/records", json=payload).json()["code"] == 0

    item, = api.get(base + "/budgets/alerts", params={"month": "2026-03"}).json()["data"]["items"]
    assert (item["category"], item["used"], item["status"]) == (category, 120, "over")


def test_logout_revokes_the_login_session(api):
    """token 只走 Authorization 头：URL query 传 token 会被拒绝（审计 B3）。"""
    base = "/api/v1/auth"
    phone = "13900000123"
    code = api.post(base + "/code", json={"phone": phone}).json()["data"]["dev_code"]
    token = api.post(base + "/verify", json={"phone": phone, "code": code}).json()["data"]["token"]
    auth = {"Authorization": f"Bearer {token}"}
    assert api.get(base + "/me", headers=auth).json()["code"] == 0
    # 老用法（?token=）必须失效：URL 会进 access log / 浏览器历史 / Referer
    assert api.get(base + "/me", params={"token": token}).json()["code"] == 1003
    assert api.post(base + "/logout", json={"token": token}).json()["code"] == 0
    assert api.get(base + "/me", headers=auth).json()["code"] == 1003


def test_concurrent_confirmation_and_late_retry(api):
    url = "/api/v1/records"
    draft = api.post(url + "/parse", json={"text": "昨天午饭25元"}).json()["data"]
    payload = dict(draft["fields"], draft_id=draft["draft_id"], raw_text="昨天午饭25元",
                   amount=20, occurred_at="2026-11-29")

    def confirm():
        response = api.post(url, json=payload).json()
        assert response["code"] == 0
        return response["data"]["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(confirm) for _ in range(4)]
        record_ids = {future.result() for future in futures}
    assert len(record_ids) == 1
    summary = api.get("/api/v1/stats/summary", params={"month": "2026-11"}).json()["data"]
    assert summary["total"] == 20
    assert api.post(url, json=dict(payload, amount=30)).json()["code"] == 1001
    record_id = record_ids.pop()
    assert api.post(url, json=dict(payload, draft_id="another")).json()["data"]["id"] != record_id
    assert api.delete(f"{url}/{record_id}").json()["code"] == 0
    assert api.post(url, json=payload).json()["code"] == 1001
