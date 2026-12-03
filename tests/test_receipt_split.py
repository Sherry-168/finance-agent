from app.adapters import receipt
from logic.receipt_split import amount_options


def test_aa_exact_cents():
    options = amount_options("合计 56.00 元，2人AA", 56)
    assert [item["amount"] for item in options] == [56, 28]


def test_remainder_is_explicit_not_silently_rounded():
    options = amount_options("合计 100.00 元，3人AA", 100)
    assert [item["amount"] for item in options] == [100, 33.33, 33.34]
    assert all("余" in item["meaning"] for item in options[1:])


def test_personal_amount_must_be_explicit():
    options = amount_options("合计 56 元，本人承担 20 元", 56)
    assert [item["amount"] for item in options] == [56, 20]


def test_personal_payment_is_not_a_conflicting_receipt_total():
    options = amount_options("合计100，本人实付30", 100)
    assert [item["amount"] for item in options] == [100, 30]
    assert amount_options("本人实付30，2人AA", 30) == []


def test_ambiguous_or_invalid_evidence_has_no_candidates():
    for text in (
        "合计 56 元，0人AA", "合计 56 元，2人AA，3人AA",
        "合计 56 元，总额 60 元，2人AA", "合计 56 元，本人承担 80 元",
        "合计 56 元，2人就餐", "2人AA", "合计 56 元，本人承担 -20 元",
        "合计 56 元，0人AA，本人承担20元", "合计 56 元，2人AA，本人承担20元",
    ):
        assert amount_options(text, 56) == [], text
    assert amount_options("合计 56 元，2人AA", 50) == []


def test_ocr_api_exposes_candidates_without_changing_draft(api, monkeypatch):
    monkeypatch.setattr(receipt, "recognize", lambda *args: (
        "合计 100.00 元，3人AA", [{"amount": 100, "occurred_at": "2026-11-20"}]
    ))
    body = api.post("/api/v1/records/ocr", files={"file": ("receipt.png", b"test", "image/png")}).json()
    draft = body["data"]["drafts"][0]
    assert draft["fields"]["amount"] == 100
    assert [item["amount"] for item in draft["amount_options"]] == [100, 33.33, 33.34]
    assert api.get("/api/v1/records").json()["data"]["total"] == 0


def test_multi_receipt_does_not_assign_global_total_to_each_item(api, monkeypatch):
    monkeypatch.setattr(receipt, "recognize", lambda *args: (
        "合计 56 元，2人AA", [{"amount": 56}, {"amount": 10}]
    ))
    body = api.post("/api/v1/records/ocr", files={"file": ("receipt.png", b"test", "image/png")}).json()
    assert all("amount_options" not in draft for draft in body["data"]["drafts"])

def test_non_numeric_amounts_never_make_candidates():
    for value in (None, True, 'invalid', float('nan'), float('inf'), -1, 0, 56.001):
        assert amount_options('合计 56 元，2人AA', value) == []
