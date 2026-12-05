"""语音转文字（ASR）适配层（第二周新增）。

硬约束（《第二周防翻车指南》第 1 条）
------------------------------------
**禁止在镜像里跑本地语音模型**——那会把镜像撑到几个 GB，评审机器拉不动。
所以这里只有云端 / 离线两类选项，没有 whisper / funasr：

- `auto`（默认）：配了 Key 就走云端，按 `ASR_PROTOCOL` 选协议：
  * `openai` → POST `/audio/transcriptions`（智谱 `glm-asr`、OpenAI 原生）
  * `chat`   → POST `/chat/completions` + `input_audio`（阿里云百炼 `qwen3-asr-flash`）
  * `omni`   → 同 chat，另加文字指令并关掉深度思考（`qwen3.8-omni-flash` 这类全模态模型）
  没配 Key 就抛 `AsrError`，明确告诉前端「语音不可用，请用文本框」，绝不伪造转写结果。
- `agent`：调用李语琛交付的 `speech_to_text(audio_path)`（`app/asr.py` 或根 `agent.py`）。
- `mock`：离线演示用，不联网直接返回 `ASR_MOCK_TEXT`，响应里 `asr_engine="mock"`
  会如实标注，答辩时不会被当成真实识别结果。

协议差异为什么重要：百炼 compatible-mode **没有** `/audio/transcriptions`，
拿智谱那套去调会 404；反过来 chat 协议在智谱上也不通。选错就是"Key 明明配了却用不了"。

降级原则：任何异常都收敛成 `AsrError`，由路由转成 2003 + 可读文案，
前端据此提示「改用文本输入」，文本记账闭环永远可用。
"""
from __future__ import annotations

import base64
import importlib
import os
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import (
    ASR_API_KEY,
    ASR_AUDIO_STYLE,
    ASR_BASE_URL,
    ASR_INSTRUCTION,
    ASR_LANGUAGE,
    ASR_MODEL,
    ASR_MOCK_TEXT,
    ASR_PROTOCOL,
    ASR_PROVIDER,
    ASR_TIMEOUT,
    has_asr_key,
)

# 微信 / 手机录音常见后缀；ASR 云端只认后缀判断容器格式，没有后缀会被拒
DEFAULT_SUFFIX = ".wav"
_ALLOWED_SUFFIX = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".webm", ".amr", ".flac"}
_AUDIO_MIME_TYPES = {"mp3": "audio/mpeg", "m4a": "audio/mp4"}


class AsrError(RuntimeError):
    """语音识别失败（未配置 / 网络 / 云端返回异常 / 空结果）。"""


def engine_name() -> str:
    """当前生效的转写引擎名，回显给前端做「真实 / 演示」提示。"""
    if ASR_PROVIDER == "mock":
        return "mock"
    if ASR_PROVIDER == "agent":
        return "agent"
    return "cloud" if has_asr_key() else "none"


# 李语琛交付的 ASR 函数可能落在两处：`app/asr.py`（他后续提交的版本）或仓库根 `agent.py`
# （更早的版本）。按顺序找，谁有 speech_to_text 用谁，避免「他交了但后端没接上」。
_AGENT_MODULES = ("app.asr", "agent")


def _load_agent_module() -> tuple[Any, str]:
    """找到带 `speech_to_text` 的模块，返回 (模块, 模块名)。

    分清三种「不可用」：模块不存在 / 模块的第三方依赖没装 / 函数没交付——
    混成一句「找不到」会把真正原因藏起来，联调时最容易被误导。
    """
    missing_deps: list[str] = []
    for name in _AGENT_MODULES:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name and exc.name != name.split(".")[0]:
                missing_deps.append(exc.name)
            continue
        except ImportError:
            continue
        if callable(getattr(module, "speech_to_text", None)):
            return module, name

    if missing_deps:
        raise AsrError(
            "李语琛的 ASR 模块（app/asr.py 或 agent.py 的 speech_to_text）依赖缺失："
            f"{', '.join(sorted(set(missing_deps)))}"
            "（在 requirements 里安装后再试；或先用 ASR_PROVIDER=mock 演示）"
        )
    raise AsrError(
        "没有找到可用的 speech_to_text：app/asr.py 与 agent.py 都不含该函数，"
        "或模块导入失败（需李语琛按约定交付：入参音频文件路径，返回识别文本）"
    )


def _agent_ready() -> bool:
    """`agent` 模式下，李语琛的 `speech_to_text` 是否真的可用。

    只有模块能导入、且函数名字对得上才算就绪——否则 `/voice/status` 会告诉前端
    「可用」，用户录完音才在提交时收到 2003，体验很差。
    """
    try:
        _load_agent_module()
    except AsrError:
        return False
    return True


def is_available() -> bool:
    """语音链路是否可用（mock 也算可用，前端据此决定是否禁用录音按钮）。"""
    engine = engine_name()
    if engine == "agent":
        return _agent_ready()
    return engine != "none"


def _safe_suffix(filename: str | None) -> str:
    """从上传文件名里取后缀，非法后缀回落到 .wav。"""
    suffix = Path(filename or "").suffix.lower()
    return suffix if suffix in _ALLOWED_SUFFIX else DEFAULT_SUFFIX


def _audio_payload(audio: bytes, filename: str | None) -> tuple[str, str]:
    """返回 (base64 或 data URL, 容器格式)，供 chat / omni 协议使用。"""
    suffix = _safe_suffix(filename)
    fmt = suffix.lstrip(".")
    encoded = base64.b64encode(audio).decode("ascii")
    if ASR_AUDIO_STYLE == "data_url":
        mime_type = _AUDIO_MIME_TYPES.get(fmt, f"audio/{fmt}")
        return f"data:{mime_type};base64,{encoded}", fmt
    return encoded, fmt


def _content_to_text(content: Any) -> str:
    """把 chat/completions 的 message.content 收敛成纯文本（可能是 str 或分段数组）。"""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") in ("text", "output_text")
        ]
        return "".join(parts).strip()
    return ""


def _transcribe_openai(audio: bytes, filename: str | None) -> str:
    """协议 openai：`/audio/transcriptions`（智谱 glm-asr、OpenAI 原生）。"""
    import httpx

    response = httpx.post(
        f"{ASR_BASE_URL.rstrip('/')}/audio/transcriptions",
        headers={"Authorization": f"Bearer {ASR_API_KEY}"},
        data={
            "model": ASR_MODEL,
            "language": ASR_LANGUAGE,
            "response_format": "json",
        },
        files={"file": (f"audio{_safe_suffix(filename)}", audio, "application/octet-stream")},
        timeout=ASR_TIMEOUT,
        trust_env=False,
    )
    response.raise_for_status()
    body: Any = response.json()
    # 兼容三种常见返回：{"text": ...} / {"result": ...} / {"data": {"text": ...}}
    if isinstance(body, dict):
        for key in ("text", "result", "transcript"):
            if isinstance(body.get(key), str):
                return body[key].strip()
        inner = body.get("data")
        if isinstance(inner, dict) and isinstance(inner.get("text"), str):
            return inner["text"].strip()
    raise AsrError("语音识别服务返回格式无法解析")


def _transcribe_chat(audio: bytes, filename: str | None) -> str:
    """协议 chat / omni：`/chat/completions` + `input_audio`（阿里云百炼）。

    百炼 compatible-mode **没有** `/audio/transcriptions`，音频要作为多模态消息的一部分
    塞进 `content`，模型直接用 ASR / 全模态模型（`qwen3-asr-flash` / `qwen3.8-omni-flash`）。
    """
    import httpx

    data, fmt = _audio_payload(audio, filename)
    content: list[dict[str, Any]] = [
        {"type": "input_audio", "input_audio": {"data": data, "format": fmt}}
    ]
    body: dict[str, Any] = {
        "model": ASR_MODEL,
        "temperature": 0,
        "messages": [{"role": "user", "content": content}],
    }
    if ASR_PROTOCOL == "omni":
        # 全模态模型要一句文字指令才肯老实转写；并显式关掉深度思考，避免返回推理过程
        content.append({"type": "text", "text": ASR_INSTRUCTION})
        body["enable_thinking"] = False

    response = httpx.post(
        f"{ASR_BASE_URL.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {ASR_API_KEY}"},
        json=body,
        timeout=ASR_TIMEOUT,
        trust_env=False,
    )
    response.raise_for_status()
    payload: Any = response.json()
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AsrError("语音识别服务返回格式无法解析") from exc

    text = _content_to_text(message.get("content"))
    if not text:
        raise AsrError("语音识别服务返回了空文本")
    return text


def _transcribe_cloud(audio: bytes, filename: str | None) -> str:
    """按 `ASR_PROTOCOL` 分派到对应协议实现（选错协议 → 404，是配置问题不是代码问题）。"""
    if ASR_PROTOCOL in ("chat", "omni"):
        return _transcribe_chat(audio, filename)
    if ASR_PROTOCOL == "openai":
        return _transcribe_openai(audio, filename)
    raise AsrError("ASR_PROTOCOL 无效，请选择 chat、omni 或 openai")


def _transcribe_agent(audio: bytes, filename: str | None) -> str:
    """调用李语琛交付的 `speech_to_text(audio_path)`。

    约定：函数接收一个音频**文件路径**，返回识别文本（`app/asr.py` 的实现失败时会返回
    `{"error": "..."}`，这里一并接住并转成可读的 2003 文案）。

    注意：他当前版本用的是 DashScope `Transcription.async_call(file_urls=[...])`，
    该接口要求音频可被**公网 URL** 访问；本地文件路径会被云端拒绝。真实线上演示建议用
    `ASR_PROVIDER=auto` + `ASR_API_KEY`（云端 OpenAI 兼容转写，直接吃本地音频），
    `agent` 模式留给「音频已托管到公网」的场景。
    """
    module, module_name = _load_agent_module()
    func = getattr(module, "speech_to_text")

    suffix = _safe_suffix(filename)
    handle, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(audio)
        result = func(path)
    except Exception as exc:  # noqa: BLE001 —— 统一收敛成 AsrError 给路由转 2003
        raise AsrError(f"调用 {module_name}.speech_to_text 失败：{exc}") from exc
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    # 兼容三种返回：纯文本 / {"text": ...} / {"error": ...}
    if isinstance(result, dict):
        if result.get("error"):
            raise AsrError(f"语音识别失败：{result['error']}")
        result = result.get("text") or result.get("result") or ""
    if not isinstance(result, str) or not result.strip():
        raise AsrError(f"{module_name}.speech_to_text 没有返回文本")
    return result.strip()


def speech_to_text(audio: bytes, filename: str | None = None) -> tuple[str, str]:
    """音频字节 → (转写文本, 引擎名)。

    Raises:
        AsrError: 未配置云端服务、网络失败、云端返回异常或空文本。
    """
    if not audio:
        raise AsrError("音频内容为空")

    engine = engine_name()
    if engine == "mock":
        text = (ASR_MOCK_TEXT or "").strip()
        if not text:
            raise AsrError("ASR_MOCK_TEXT 为空，无法进行离线演示")
        return text, "mock"

    if engine == "agent":
        return _transcribe_agent(audio, filename), "agent"

    if engine == "none":
        raise AsrError(
            "未配置语音识别服务（ASR_API_KEY），语音输入暂不可用；"
            "请改用文本输入，或设置 ASR_PROVIDER=mock 做离线演示"
        )

    try:
        text = _transcribe_cloud(audio, filename)
    except AsrError:
        raise
    except Exception as exc:  # 网络 / 超时 / 非 2xx
        raise AsrError(f"语音识别服务调用失败：{exc}") from exc

    if not text:
        # 静音 / 噪声太大的典型表现，给一句能指导用户的中文
        raise AsrError("没听清，请靠近麦克风再说一遍，或改用文本输入")
    return text, "cloud"
