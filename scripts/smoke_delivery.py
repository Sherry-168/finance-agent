"""Exercise a fresh deployment through HTTP; never run against a personal ledger.

CI starts a new database with DEFAULT_USER_ID=delivery_check. This script refuses
other ledgers, and seed refuses existing records. Verify runs after recreation.
"""
from __future__ import annotations

import argparse
from datetime import date
from io import BytesIO

import httpx
from openpyxl import Workbook


def run(base_url: str, phase: str) -> None:
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=60, trust_env=False) as client:
        def request(method, path, **kwargs):
            response = client.request(method, path, **kwargs)
            response.raise_for_status()
            body = response.json()
            assert body["code"] == 0, (path, body.get("code"))
            return body["data"]

        # This marker is provisioned inside the CI container, not by a public API.
        import os
        assert os.environ.get("DEFAULT_USER_ID") == "delivery_check", "Use a dedicated delivery_check deployment"
        month = date.today().strftime("%Y-%m")
        today = date.today().isoformat()
        request("GET", "/health")
        if phase == "seed":
            assert request("GET", "/records")["total"] == 0, "Refusing a nonempty ledger"
            assert len(request("GET", "/categories")["items"]) == 8
            draft = request("POST", "/agent/chat", json={"message": "今天打车花了32元", "session_id": "delivery-check"})
            assert draft["intent"] == "record", draft
            fields = draft["draft"]["fields"]
            assert fields["amount"] == 32 and fields["category"] == "交通"
            assert request("GET", "/records")["total"] == 0
            payload = {**fields, "draft_id": draft["draft"]["draft_id"], "raw_text": "今天打车花了32元"}
            first = request("POST", "/records", json=payload)
            assert request("POST", "/records", json=payload)["id"] == first["id"]
            request("POST", "/categories/custom", json={"name": "订阅"})
            request("POST", "/budgets", json={"month": month, "category": "交通", "amount": 30})
            request("POST", "/budgets", json={"month": month, "category": "订阅", "amount": 20})
            book = Workbook()
            book.active.append(["日期", "金额", "类别", "商户"])
            book.active.append([today, 12.5, "订阅", "交付自检"])
            stream = BytesIO()
            book.save(stream)
            book.close()
            imported = request("POST", "/records/import/excel",
                               files={"file": ("check.xlsx", stream.getvalue(),
                                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
            assert request("GET", "/records")["total"] == 1
            item = imported["drafts"][0]
            assert item["fields"]["category"] == "订阅"
            request("POST", "/records", json={**item["fields"], "draft_id": item["draft_id"], "raw_text": "交付自检"})
            request("POST", "/demo/load")
            assert request("GET", "/demo/preview")["monthly_totals"]
            request("POST", "/demo/reset")
        records = request("GET", "/records")
        assert records["total"] == 2
        assert sum(row["amount"] for row in records["items"]) == 44.5
        summary = request("GET", "/stats/summary", params={"month": month})
        assert summary["total"] == 44.5, summary
        answer = request("POST", "/query", json={"question": "这个月交通花了多少？", "session_id": "delivery-query"})
        assert "32" in answer["answer_text"], answer
        budget = request("GET", "/budgets/alerts", params={"month": month})["items"]
        assert any(row["category"] == "交通" and row["status"] == "over" for row in budget)
        alerts = request("GET", "/alerts", params={"month": month})["items"]
        assert any(row["type"] == "budget_over" for row in alerts)
        assert "订阅" in request("GET", "/categories/custom")["items"]
        print(f"PASS delivery {phase}: text, confirmation, retry, Excel, query, statistics, budgets, alerts, demo isolation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--phase", choices=("seed", "verify"), default="seed")
    args = parser.parse_args()
    run(args.base_url, args.phase)
