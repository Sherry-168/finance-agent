from datetime import date
from io import BytesIO

from openpyxl import Workbook

from db import dao


def _workbook(*rows):
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_excel_preview_and_confirmation_use_existing_draft_keys(api, conn):
    sheet = _workbook(
        ["日期", "金额", "类别", "商户", "备注"],
        [date(2026, 11, 24), 18.25, "餐饮", "样例商户", "午餐"],
        ["2026-11-25", 6, None, None, None],
    )
    result = api.post("/api/v1/records/import/excel", files={"file": ("example.xlsx", sheet)}).json()
    assert result["code"] == 0
    first, second = result["data"]["drafts"]
    assert first["fields"] == {
        "amount": 18.25, "category": "餐饮", "merchant": "样例商户",
        "occurred_at": "2026-11-24", "note": "午餐",
        "direction": None, "status": None, "account": None,
    }
    assert second["fields"]["category"] == "其他"
    assert dao.count_records(conn) == 0

    payload = {**first["fields"], "draft_id": first["draft_id"],
               "raw_text": result["data"]["raw_text"], "source": "manual"}
    saved = api.post("/api/v1/records", json=payload).json()
    repeated = api.post("/api/v1/records", json=payload).json()
    assert saved["code"] == repeated["code"] == 0
    assert saved["data"]["id"] == repeated["data"]["id"]
    assert dao.count_records(conn) == 1


def test_excel_rejects_invalid_rows_before_creating_drafts(api, conn):
    sheet = _workbook(["日期", "金额"], ["2026-11-24", 18], ["2026-11-25", "=10+5"])
    result = api.post("/api/v1/records/import/excel", files={"file": ("invalid.xlsx", sheet)}).json()
    assert result["code"] == 1001
    assert "第 3 行" in result["message"]
    assert dao.count_records(conn) == 0
