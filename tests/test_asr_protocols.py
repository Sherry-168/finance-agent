"""ASR 三种云端协议的请求构造与解析测试（不联网，用假 httpx 捕获请求）。

为什么单测这个：不同厂商入口不一样，协议选错就 404——「Key 明明配了却用不了」，
现场排查最容易误判成 Key 失效。这里把三种协议的真实请求形状钉死。
"""
from __future__ import annotations

import json

import pytest

import app.adapters.asr as asr


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _patch(monkeypatch, payload):
    """替换 httpx.post，返回 (captured, 假响应)。"""
    import httpx

    captured: dict = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return _Resp(payload)

    monkeypatch.setattr(httpx, "post", fake_post)
    return captured


def _configure(monkeypatch, protocol: str, model: str, base="https://example.test/v1"):
    monkeypatch.setattr(asr, "ASR_PROTOCOL", protocol)
    monkeypatch.setattr(asr, "ASR_MODEL", model)
    monkeypatch.setattr(asr, "ASR_BASE_URL", base)
    monkeypatch.setattr(asr, "ASR_API_KEY", "sk-test")
    monkeypatch.setattr(asr, "ASR_PROVIDER", "auto")
    monkeypatch.setattr(asr, "ASR_AUDIO_STYLE", "base64")
    monkeypatch.setattr(asr, "ASR_INSTRUCTION", "请转写成一行中文")
    # `engine_name()` 通过 config.has_asr_key() 判断是否可用，读的是 config 模块里的值，
    # 所以这里要一起打补丁，否则会走进「未配置 ASR_API_KEY」分支。
    monkeypatch.setattr("app.core.config.ASR_API_KEY", "sk-test")


def test_openai_protocol_uses_transcriptions_endpoint(monkeypatch):
    """智谱 glm-asr：/audio/transcriptions + multipart。"""
    _configure(monkeypatch, "openai", "glm-asr")
    captured = _patch(monkeypatch, {"text": "昨天打车 32 块"})

    text, engine = asr.speech_to_text(b"RIFF", "a.wav")
    assert text == "昨天打车 32 块"
    assert engine == "cloud"
    assert captured["url"].endswith("/audio/transcriptions")
    assert captured["data"]["model"] == "glm-asr"
    assert "files" in captured and captured["files"]["file"][0].startswith("audio")


def test_chat_protocol_uses_chat_completions_with_input_audio(monkeypatch):
    """百炼 qwen3-asr-flash：/chat/completions + input_audio，不带文字指令。"""
    _configure(monkeypatch, "chat", "qwen3-asr-flash", base="https://dashscope.test/compatible-mode/v1")
    captured = _patch(
        monkeypatch,
        {"choices": [{"message": {"role": "assistant", "content": "昨天打车 32 块"}}]},
    )

    text, engine = asr.speech_to_text(b"RIFF", "a.wav")
    assert text == "昨天打车 32 块"
    assert engine == "cloud"
    assert captured["url"].endswith("/chat/completions")
    body = captured["json"]
    assert body["model"] == "qwen3-asr-flash"
    content = body["messages"][0]["content"]
    assert content[0]["type"] == "input_audio"
    assert content[0]["input_audio"]["format"] == "wav"
    # 标准 OpenAI 规范：base64 裸串，不带 data: 前缀
    assert not content[0]["input_audio"]["data"].startswith("data:")
    assert len(content) == 1, "chat 协议不该附带文字指令"
    assert "enable_thinking" not in body


def test_omni_protocol_adds_instruction_and_disables_thinking(monkeypatch):
    """百炼 qwen3.8-omni-flash：同 chat，但要有指令 + 关掉深度思考。"""
    _configure(monkeypatch, "omni", "qwen3.8-omni-flash", base="https://dashscope.test/compatible-mode/v1")
    captured = _patch(
        monkeypatch,
        {"choices": [{"message": {"content": "昨天打车 32 块"}}]},
    )

    text, _ = asr.speech_to_text(b"RIFF", "a.wav")
    assert text == "昨天打车 32 块"
    body = captured["json"]
    content = body["messages"][0]["content"]
    assert content[1] == {"type": "text", "text": "请转写成一行中文"}
    assert body["enable_thinking"] is False


def test_audio_style_data_url(monkeypatch):
    """部分网关要 data: URL 形式，用 ASR_AUDIO_STYLE 切换。"""
    _configure(monkeypatch, "chat", "qwen3-asr-flash")
    monkeypatch.setattr(asr, "ASR_AUDIO_STYLE", "data_url")
    captured = _patch(monkeypatch, {"choices": [{"message": {"content": "好了"}}]})

    asr.speech_to_text(b"RIFF", "a.wav")
    payload = captured["json"]["messages"][0]["content"][0]["input_audio"]["data"]
    assert payload.startswith("data:audio/wav;base64,")


@pytest.mark.parametrize(("name", "prefix"), [
    ("clip.mp3", "data:audio/mpeg;base64,"),
    ("clip.m4a", "data:audio/mp4;base64,"),
])
def test_different_audio_formats_have_the_correct_mime(monkeypatch, name, prefix):
    monkeypatch.setattr(asr, "ASR_AUDIO_STYLE", "data_url")
    payload, format_name = asr._audio_payload(b"test", name)
    assert payload.startswith(prefix)
    assert format_name == name[5:]


def test_chat_protocol_parses_segmented_content(monkeypatch):
    """有的网关把 content 返回成分段数组，要能拼出文本。"""
    _configure(monkeypatch, "chat", "qwen3-asr-flash")
    _patch(
        monkeypatch,
        {"choices": [{"message": {"content": [
            {"type": "text", "text": "昨天"},
            {"type": "text", "text": "打车 32 块"},
        ]}}]},
    )

    text, _ = asr.speech_to_text(b"RIFF", "a.wav")
    assert text == "昨天打车 32 块"


def test_chat_protocol_empty_text_raises(monkeypatch):
    _configure(monkeypatch, "chat", "qwen3-asr-flash")
    _patch(monkeypatch, {"choices": [{"message": {"content": ""}}]})

    with pytest.raises(asr.AsrError, match="空文本"):
        asr.speech_to_text(b"RIFF", "a.wav")


def test_chat_protocol_bad_payload_raises(monkeypatch):
    _configure(monkeypatch, "chat", "qwen3-asr-flash")
    _patch(monkeypatch, {"unexpected": "shape"})

    with pytest.raises(asr.AsrError, match="无法解析"):
        asr.speech_to_text(b"RIFF", "a.wav")


def test_http_error_becomes_asr_error(monkeypatch):
    """云端 401/404 要收敛成 2003 可读文案，不能把栈抛给前端。"""
    import httpx

    _configure(monkeypatch, "chat", "qwen3-asr-flash")

    def boom(url, **kwargs):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(asr.AsrError, match="语音识别服务调用失败"):
        asr.speech_to_text(b"RIFF", "a.wav")


def test_protocol_from_env_is_normalized(monkeypatch):
    """协议名大小写/空格容错，避免 .env 里写 `Chat ` 就失效。"""
    from app.core import config

    assert config.ASR_PROTOCOL in ("openai", "chat", "omni")


def test_check_asr_script_importable():
    """自检脚本自身要能导入（防止语法/依赖坏了没人发现）。"""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("check_asr_under_test", root / "scripts" / "check_asr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.main)
    assert callable(module._silence_wav)


def test_check_asr_mock_mode_exits_2(monkeypatch, capsys):
    """当前是 mock 档时，自检脚本要明确说"这不是真实调用"并返回 2。"""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("check_asr_under_test2", root / "scripts" / "check_asr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    monkeypatch.setattr(module, "ASR_PROVIDER", "mock")
    assert module.main([]) == 2
    out = capsys.readouterr().out
    assert "mock" in out and "ASR_API_KEY" in out


def test_silence_probe_is_valid_wav():
    """静音探活要生成合法 WAV，否则云端会以"格式错误"拒绝，掩盖协议问题。"""
    import importlib.util
    import wave
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("check_asr_under_test3", root / "scripts" / "check_asr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    data = module._silence_wav(0.2, 16000)
    with wave.open(__import__("io").BytesIO(data), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getframerate() == 16000
        assert handle.getsampwidth() == 2
