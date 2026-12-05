from app.adapters import parser, receipt

def test_chinese_thousands_not_truncated():
    assert parser._extract_amount('昨天交房租两千三百元') == 2300

def test_iso_date_not_misread_as_amount():
    assert parser._extract_amount('2026-11-20 买咖啡') is None

def test_nonfinite_model_amount_is_rejected():
    for amount in (float('nan'), float('inf'), True):
        assert parser._normalize_llm_fields({'amount': amount}) is None

def test_negative_model_amount_string_is_rejected():
    assert parser._normalize_llm_fields({'amount': '-25元'}) is None

def test_invalid_model_date_requires_clarification():
    assert parser._normalize_llm_fields({'amount': 20, 'date': '2026-02-30'})['occurred_at'] is None

def test_local_receipt_paid_total_avoids_double_counting():
    from app.adapters.local_ocr import parse_lines
    items = parse_lines(['瑞幸咖啡', '2026-11-20', '拿铁 25.00', '合计 25.00', '优惠 5.00', '实付 20.00'])
    assert len(items) == 1 and items[0]['amount'] == 20
    assert items[0]['occurred_at'] == '2026-11-20'
    assert items[0]['merchant'] == '瑞幸咖啡'

def test_local_receipt_multiple_items_without_total():
    from app.adapters.local_ocr import parse_lines
    items = parse_lines(['2026-11-20', '咖啡 25.50', '地铁 8.00'])
    assert [item['amount'] for item in items] == [25.5, 8]

def test_local_receipt_uses_merchant_from_text_and_leaves_ambiguity_blank():
    from app.adapters.local_ocr import parse_lines

    for name in ("朝阳面馆", "杏花便利店"):
        items = parse_lines(["支付凭证", f"商户名称：{name}", "实付 18.00"])
        assert items[0]["merchant"] == name
    assert parse_lines(["交易凭证", "拿铁 18.00"])[0]["merchant"] is None
    assert parse_lines(["商户：甲店", "商户：乙店", "实付 18.00"])[0]["merchant"] is None


def test_local_receipt_order_id_is_not_money():
    from app.adapters.local_ocr import parse_lines
    assert parse_lines(['订单号 202611200123', '联系电话 12345678900']) == []

def test_malformed_dify_response_is_recoverable(monkeypatch):
    from app.adapters import dify
    class Response:
        def raise_for_status(self): pass
        def json(self): return []
    monkeypatch.setattr(dify, 'is_configured', lambda: True)
    monkeypatch.setattr('httpx.post', lambda *a, **k: Response())
    import pytest
    with pytest.raises(dify.DifyError):
        dify.run_workflow('昨天打车 32 块')

def test_local_fallback_reports_actual_engine(monkeypatch):
    from app.adapters import local_ocr
    monkeypatch.setattr(receipt, 'OCR_PROVIDER', 'api')
    monkeypatch.setattr(receipt, 'VISION_API_KEY', 'test')
    monkeypatch.setattr(local_ocr, 'is_available', lambda: True)
    monkeypatch.setattr(local_ocr, 'recognize', lambda image: ('咖啡20元', [{'amount': 20}]))
    def fail(*args): raise RuntimeError('unavailable')
    monkeypatch.setattr(receipt, '_recognize_vision', fail)
    assert receipt.recognize(b'image')[1] == [{'amount': 20}]
    assert receipt.last_engine_name() == 'rapidocr'

def test_local_actual_paid_precedes_amount_due():
    from app.adapters.local_ocr import parse_lines
    assert parse_lines(['应付 25.00', '实付 20.00'])[0]['amount'] == 20

def test_local_refund_is_not_expense():
    from app.adapters.local_ocr import parse_lines
    assert parse_lines(['退款 -25.00', '咖啡 -20.00']) == []

def test_income_saving_and_refund_are_not_expenses():
    for text in ('今天工资收入5000元', '今天存钱500元', '昨天收到退款20元'):
        fields = parser.parse_text(text)
        assert fields.get('_unsupported') is True
        assert fields['amount'] is None
