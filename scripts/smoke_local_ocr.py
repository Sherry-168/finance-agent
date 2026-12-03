"""Run real CPU OCR -> draft -> confirmed record on an isolated temporary DB.

Usage: python scripts/smoke_local_ocr.py output/ocr/receipt.png
Expected fixture: a receipt with paid amount 20 on 2026-11-20.
Install requirements-ocr.txt first. No model calls are mocked.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile


def main() -> None:
    image = Path(sys.argv[1]).read_bytes()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    with tempfile.TemporaryDirectory(prefix="finance-ocr-") as temp:
        os.environ["DB_PATH"] = str(Path(temp) / "finance.db")
        os.environ["OCR_PROVIDER"] = "local"
        for name in ("LLM_API_KEY", "DIFY_API_KEY", "ASR_API_KEY", "VISION_API_KEY"):
            os.environ[name] = ""
        from fastapi.testclient import TestClient
        from app.main import app

        with TestClient(app) as client:
            response = client.post(
                "/api/v1/records/ocr", files={"file": ("receipt.png", image, "image/png")}
            ).json()
            assert response["code"] == 0, response
            data = response["data"]
            assert data["ocr_engine"] == "rapidocr", data
            assert len(data["drafts"]) == 1, data
            draft = data["drafts"][0]
            assert draft["fields"]["amount"] == 20, draft
            assert draft["fields"]["occurred_at"] == "2026-11-20", draft
            assert client.get("/api/v1/records").json()["data"]["total"] == 0
            saved = client.post("/api/v1/records", json={
                **draft["fields"], "draft_id": draft["draft_id"], "source": "ocr",
                "raw_text": data["raw_text"],
            }).json()
            assert saved["code"] == 0, saved
            assert client.get("/api/v1/records").json()["data"]["total"] == 1
            output = root / "output" / "ocr" / "api-result.json"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(response, ensure_ascii=False, indent=2), encoding="utf-8")
            print("PASS: real OCR -> draft (no write) -> confirmation -> one record")


if __name__ == "__main__":
    main()
