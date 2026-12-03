from concurrent.futures import ThreadPoolExecutor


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
