"""语音识别接入自检：确认 Key / 协议 / 地址真的能通。

为什么需要
----------
`ASR_PROVIDER=auto` 看起来只是"填个 Key"，实际要 4 个变量配套：
`ASR_API_KEY` / `ASR_PROTOCOL` / `ASR_BASE_URL` / `ASR_MODEL`。
百炼 compatible-mode **没有** `/audio/transcriptions`，协议选错就 404，
现场表现和"Key 失效"一模一样——这个脚本把两者的区别直接打出来。

用法：
    python scripts/check_asr.py              # 用 0.5 秒静音探活（不看内容，只看通不通）
    python scripts/check_asr.py 录音.wav      # 用真实录音，顺带看转写结果

退出码：0 = 通（静音没内容也算通）；1 = 配置/鉴权/协议问题；2 = 当前是 mock 或未配置。

说明：探活用的是**静音**，模型返回空文本属正常；脚本会把「连通但没内容」和
「根本连不上」区分开，避免把 404 误判成麦克风问题。
"""
from __future__ import annotations

import io
import re
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters import asr  # noqa: E402
from app.core.config import (  # noqa: E402
    ASR_API_KEY,
    ASR_BASE_URL,
    ASR_MODEL,
    ASR_PROTOCOL,
    ASR_PROVIDER,
    has_asr_key,
)


def _silence_wav(seconds: float = 0.5, rate: int = 16000) -> bytes:
    """生成一段静音 WAV：只用于验证接口通不通，不依赖任何样本文件。"""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


def _hint(message: str) -> str:
    """把底层错误翻译成"下一步该改哪个变量"。"""
    if re.search(r"\b401\b|\b403\b", message):
        return "Key 无效或没有该模型权限：检查 ASR_API_KEY 是否属于这个账号/区域"
    if re.search(r"\b404\b", message):
        return (
            "协议或地址不对：百炼 compatible-mode 要用 /chat/completions，"
            "即 ASR_PROTOCOL=chat（或 omni）+ ASR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
    if re.search(r"\b400\b", message):
        return "请求体不被接受：先试 ASR_AUDIO_STYLE=data_url，再确认 ASR_MODEL 是否支持音频输入"
    if "Connection" in message or "timed out" in message or "超时" in message:
        return "网络不通：检查代理（本机需要放行 dashscope.aliyuncs.com）"
    if "空文本" in message:
        return "接口通了但没识别出内容（静音正常）；用真实录音再试一次"
    return "看上面的原始错误；必要时把 ASR_PROTOCOL 在 openai / chat / omni 之间换一次"


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    print(f"ASR_PROVIDER = {ASR_PROVIDER}")
    print(f"ASR_PROTOCOL = {ASR_PROTOCOL}")
    print(f"ASR_BASE_URL = {ASR_BASE_URL}")
    print(f"ASR_MODEL    = {ASR_MODEL}")
    print(f"ASR_API_KEY  = {'已配置' if has_asr_key() else '未配置'}")
    print("-" * 56)

    if ASR_PROVIDER == "mock":
        print("[FAIL] 当前是 mock（离线演示档），不会真的调用云端。")
        print("  要验证真实识别，请把 .env 改成：ASR_PROVIDER=auto 并填 ASR_API_KEY")
        return 2

    if not has_asr_key() and ASR_PROVIDER != "agent":
        print("[FAIL] 未配置 ASR_API_KEY：语音接口会返回 2003（前端提示改用文本输入）")
        print("  百炼配置：")
        print("    ASR_PROVIDER=auto")
        print("    ASR_API_KEY=sk-xxx")
        print("    ASR_PROTOCOL=chat")
        print("    ASR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1")
        print("    ASR_MODEL=qwen3-asr-flash")
        return 2

    recording = Path(argv[0]) if argv else None
    try:
        audio = recording.read_bytes() if recording else _silence_wav()
    except OSError as exc:
        print(f"[FAIL] 无法读取音频：{exc}")
        return 1
    label = str(recording) if recording else "0.5s 静音探活"

    print(f"请求中（{label}，{len(audio)} bytes）…")
    try:
        text, engine = asr.speech_to_text(audio, recording.name if recording else "probe.wav")
    except asr.AsrError as exc:
        message = str(exc)
        if recording is None and message in ("语音识别服务返回了空文本", "语音识别返回空文本"):
            print("[OK] 服务已响应，静音没有转写文本。")
            return 0
        print(f"[FAIL] 调用失败：{message}")
        print(f"  建议：{_hint(message)}")
        return 1

    print(f"[OK] 调用成功，engine={engine}")
    print(f"[OK] 转写结果：{text!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
