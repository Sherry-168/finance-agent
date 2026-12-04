"""多轮追问测试：`session_id` 必须真的承载上下文，而不是收下再回显。

这是「agent」和「表单」的分界线：用户只回一句「昨天」，后端要知道在补哪一笔账。
前端本来就在传同一个 session_id，所以这些用例覆盖的是真实交互路径。
"""
from __future__ import annotations

import datetime as dt

import pytest

from db import dao


def _parse(api, text, session="s_demo"):
    return api.post(
        "/api/v1/records/parse",
        json={"text": text, "session_id": session},
    ).json()["data"]


def test_three_turn_clarify(api):
    """打车 → 32 块 → 昨天：三轮拼成一笔完整草稿。"""
    first = _parse(api, "打车")
    assert first["missing_fields"] == ["amount", "occurred_at"]
    assert first["clarify_question"] and "多少钱" in first["clarify_question"]

    second = _parse(api, "32 块")
    # 第二句只有金额：类别沿用上一轮的「交通」，日期仍缺
    assert second["fields"]["amount"] == 32.0
    assert second["fields"]["category"] == "交通"
    assert second["missing_fields"] == ["occurred_at"]

    third = _parse(api, "昨天")
    assert third["missing_fields"] == [] and third["clarify_question"] is None
    assert third["fields"]["amount"] == 32.0
    assert third["fields"]["category"] == "交通"
    assert third["fields"]["occurred_at"] == (dt.date.today() - dt.timedelta(days=1)).isoformat()


def test_agent_accepts_dotted_date_as_a_followup(api):
    def chat(message):
        res = api.post("/api/v1/agent/chat", json={"message": message, "session_id": "dotted-date"})
        return res.json()["data"]["draft"]

    first = chat("午饭 32 元")
    assert first["missing_fields"] == ["occurred_at"]
    invalid = chat("2.30")
    assert invalid["missing_fields"] == ["occurred_at"]
    assert invalid["fields"]["amount"] == 32
    complete = chat("11.24")
    assert complete["missing_fields"] == []
    assert complete["fields"]["occurred_at"].endswith("-11-24")
    assert complete["fields"]["amount"] == 32


def test_inline_dotted_date_and_decimal_amount_are_distinct(api):
    with_date = _parse(api, "11.24 买咖啡 18.50 元", session="inline-dotted-date")
    assert with_date["fields"]["occurred_at"].endswith("-11-24")
    assert with_date["fields"]["amount"] == 18.5

    decimal = _parse(api, "昨天买咖啡 11.24 元", session="decimal-price")
    assert decimal["fields"]["amount"] == 11.24
    assert decimal["fields"]["occurred_at"] == (dt.date.today() - dt.timedelta(days=1)).isoformat()


def test_supplement_is_not_rejected(api):
    """「昨天」单独看是"没有记账意图"的，但在待补全的会话里必须被接受。"""
    first = _parse(api, "打车")
    assert first["action"] == "clarify"

    second = _parse(api, "昨天")
    assert second.get("action") != "reject"
    assert "occurred_at" not in second["missing_fields"] or second["fields"]["occurred_at"]


def test_correction_overrides_pending_amount(api):
    """「不对，是 35 块」应覆盖上一轮的金额，而不是新增一笔。"""
    _parse(api, "打车")
    fixed = _parse(api, "不对，是 35 块")
    assert fixed["fields"]["amount"] == 35.0
    assert fixed["fields"]["category"] == "交通"


def test_session_is_cleared_after_completion(api):
    """补齐后清空会话，下一句不会被拼进上一笔。"""
    _parse(api, "打车")
    _parse(api, "32 块")
    complete = _parse(api, "昨天")
    assert complete["missing_fields"] == []

    fresh = _parse(api, "午饭 20 块")
    assert fresh["fields"]["amount"] == 20.0
    # 新的一笔不该继承上一笔的日期（日期来自「昨天」）
    assert fresh["missing_fields"] == ["occurred_at"] or fresh["fields"]["occurred_at"] != (
        dt.date.today() - dt.timedelta(days=1)
    ).isoformat()


def test_sessions_are_isolated(api):
    """不同会话互不串味。"""
    _parse(api, "打车", session="s_a")
    other = api.post(
        "/api/v1/records/parse",
        json={"text": "32 块", "session_id": "s_b"},
    ).json()["data"]
    # s_b 没有上下文，只有金额，类别不该是 s_a 的「交通」
    assert other["fields"]["category"] == "其他"
    assert other["fields"]["amount"] == 32.0


def test_cancel_clears_context(api):
    """「算了」清空这笔，回到无上下文状态。"""
    _parse(api, "打车")
    cancelled = _parse(api, "算了不记了")
    assert cancelled["action"] == "reject"
    assert "先不记" in cancelled["clarify_question"]

    later = _parse(api, "32 块")
    assert later["fields"]["category"] == "其他", "取消后不该还记着「交通」"


def test_stale_session_is_ignored(api, conn, monkeypatch):
    """超过 TTL 的残留上下文不能再参与合并（否则隔天回一句会被拼进旧账）。"""
    _parse(api, "打车")
    old = (dt.datetime.now() - dt.timedelta(minutes=120)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (old, "s_demo"))
    conn.commit()

    later = _parse(api, "32 块")
    assert later["fields"]["category"] == "其他"
    assert dao.load_session(conn, "s_demo") is None or "交通" not in str(
        dao.load_session(conn, "s_demo")
    )


def test_no_session_id_keeps_old_behavior(api):
    """不带 session_id 的老调用方行为不变：单句解析，不留上下文。"""
    body = api.post("/api/v1/records/parse", json={"text": "打车"}).json()["data"]
    assert body["missing_fields"] == ["amount", "occurred_at"]

    again = api.post("/api/v1/records/parse", json={"text": "32 块"}).json()["data"]
    assert again["fields"]["category"] == "其他"


def test_voice_shares_same_context(api, monkeypatch):
    """语音和文本共用同一个会话：语音说金额、文本补日期也能拼上。"""
    _parse(api, "打车")

    monkeypatch.setattr(
        "app.routers.voice.asr.speech_to_text",
        lambda audio, name=None: ("32 块", "mock"),
    )
    voice = api.post(
        "/api/v1/voice",
        files={"file": ("a.wav", b"RIFF", "audio/wav")},
        data={"session_id": "s_demo"},
    ).json()["data"]
    assert voice["fields"]["amount"] == 32.0
    assert voice["fields"]["category"] == "交通"
    assert voice["missing_fields"] == ["occurred_at"]
