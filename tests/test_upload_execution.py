import asyncio

import pytest

from app.adapters import asr, receipt
from app.core.response import ApiError
from app.routers import ocr, voice


def _assert_worker_thread():
    with pytest.raises(RuntimeError, match="no running event loop"):
        asyncio.get_running_loop()


def test_ocr_runs_outside_event_loop(api, monkeypatch):
    def recognize(*args):
        _assert_worker_thread()
        return "coffee", [{"amount": 20, "occurred_at": "2026-11-20"}], "test"
    monkeypatch.setattr(receipt, "recognize_with_engine", recognize)
    result = api.post("/api/v1/records/ocr", files={"file": ("a.png", b"image", "image/png")})
    assert result.json()["code"] == 0


def test_voice_and_parser_run_outside_event_loop(api, monkeypatch):
    def transcribe(*args):
        _assert_worker_thread()
        return "昨天打车20元", "test"
    original = voice.build_draft
    def draft(*args, **kwargs):
        _assert_worker_thread()
        return original(*args, **kwargs)
    monkeypatch.setattr(asr, "speech_to_text", transcribe)
    monkeypatch.setattr(voice, "build_draft", draft)
    result = api.post("/api/v1/voice", files={"file": ("a.wav", b"audio", "audio/wav")})
    assert result.json()["code"] == 0


@pytest.mark.parametrize("module,function", [(ocr, ocr.recognize_receipt), (voice, voice.create_voice_draft)])
def test_upload_reads_only_limit_plus_one(module, function, monkeypatch):
    monkeypatch.setattr(module, "max_upload_bytes", lambda: 10)
    class Upload:
        async def read(self, size=-1):
            assert size == 11, "Do not read an arbitrarily large upload into memory"
            return b"x" * size
    with pytest.raises(ApiError):
        asyncio.run(function(file=Upload()))
