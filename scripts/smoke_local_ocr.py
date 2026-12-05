"""Run real CPU OCR -> draft -> confirmed record on an isolated temporary DB.

Usage: python scripts/smoke_local_ocr.py output/ocr/receipt.png
Optional --amount, --date and --merchant verify known fields for a specific receipt.
Install requirements-ocr.txt first. No model calls are mocked.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
from pathlib import Path
import sys
import tempfile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--amount", type=float)
    parser.add_argument("--date")
    parser.add_argument("--merchant")
    args = parser.parse_args()
    image = args.receipt.read_bytes()
    content_type = mimetypes.guess_type(args.receipt.name)[0]
    if not content_type or not content_type.startswith("image/"):
        parser.error("请选择带图片扩展名的文件，如 .png 或 .jpg")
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
                "/api/v1/records/ocr", files={"file": (args.receipt.name, image, content_type)}
            ).json()
            assert response["code"] == 0, response
            data = response["data"]
            assert data["ocr_engine"] == "rapidocr", data
            assert len(data["drafts"]) == 1, data
            draft = data["drafts"][0]
            for field, expected in (
                ("amount", args.amount), ("occurred_at", args.date), ("merchant", args.merchant)
            ):
                if expected is not None:
                    assert draft["fields"][field] == expected, draft
            if draft["missing_fields"]:
                parser.exit(1, f"已生成草稿，尚缺字段：{', '.join(draft['missing_fields'])}\n")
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
