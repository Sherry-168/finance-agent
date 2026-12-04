"""本地演示登录：进程内存验证码与七天会话，不接入真实短信。"""
from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Header, Query
from pydantic import BaseModel

from app.core.response import ApiError, PARAM_ERROR, ok

router = APIRouter(prefix="/auth", tags=["auth"])

PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
CODE_RE = re.compile(r"^[0-9]{6}$")
CODE_TTL_SECONDS = 300
RESEND_INTERVAL_SECONDS = 60
MAX_CODE_ATTEMPTS = 5
SESSION_TTL_SECONDS = 604800


@dataclass
class _CodeEntry:
    code: str
    expires_at: float
    attempts: int = 0


@dataclass(frozen=True)
class _Session:
    phone: str
    expires_at: float


_codes: dict[str, _CodeEntry] = {}
_last_sent_at: dict[str, float] = {}
_sessions: dict[str, _Session] = {}
_lock = threading.Lock()


class CodeRequest(BaseModel):
    phone: str


class VerifyRequest(BaseModel):
    phone: str
    code: str


class LogoutRequest(BaseModel):
    token: str


def _validated_phone(phone: str) -> str:
    if not PHONE_RE.fullmatch(phone):
        raise ApiError(PARAM_ERROR, "手机号格式不正确")
    return phone


def _masked_phone(phone: str) -> str:
    return f"{phone[:3]}****{phone[-4:]}"


def _invalid_session() -> ApiError:
    return ApiError(PARAM_ERROR, "登录状态无效或已过期")


def _token_from_header(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1]


@router.post("/code", summary="获取本地演示验证码")
def request_code(payload: CodeRequest) -> dict[str, Any]:
    phone = _validated_phone(payload.phone)
    now = time.monotonic()
    with _lock:
        last_sent_at = _last_sent_at.get(phone)
        if last_sent_at is not None and now - last_sent_at < RESEND_INTERVAL_SECONDS:
            raise ApiError(PARAM_ERROR, "验证码发送过于频繁，请稍后再试")
        code = f"{secrets.randbelow(1_000_000):06d}"
        _last_sent_at[phone] = now
        _codes[phone] = _CodeEntry(
            code=code,
            expires_at=now + CODE_TTL_SECONDS,
        )

    return ok({
        "delivery": "local_demo",
        "dev_code": code,
        "expires_in": CODE_TTL_SECONDS,
        "masked_phone": _masked_phone(phone),
    })


@router.post("/verify", summary="校验验证码并创建会话")
def verify_code(payload: VerifyRequest) -> dict[str, Any]:
    phone = _validated_phone(payload.phone)
    now = time.monotonic()
    with _lock:
        entry = _codes.get(phone)
        if entry is None:
            raise ApiError(PARAM_ERROR, "验证码不存在，请先获取验证码")
        if now >= entry.expires_at:
            del _codes[phone]
            raise ApiError(PARAM_ERROR, "验证码已过期，请重新获取")

        code_matches = bool(CODE_RE.fullmatch(payload.code)) and secrets.compare_digest(
            entry.code, payload.code
        )
        if not code_matches:
            entry.attempts += 1
            if entry.attempts >= MAX_CODE_ATTEMPTS:
                del _codes[phone]
                raise ApiError(PARAM_ERROR, "验证码错误次数过多，请重新获取")
            raise ApiError(PARAM_ERROR, "验证码错误")

        token = secrets.token_urlsafe(32)
        del _codes[phone]
        _sessions[token] = _Session(
            phone=phone,
            expires_at=now + SESSION_TTL_SECONDS,
        )

    return ok({
        "token": token,
        "masked_phone": _masked_phone(phone),
        "expires_in": SESSION_TTL_SECONDS,
    })


@router.post("/logout", summary="退出当前会话")
def logout(payload: LogoutRequest) -> dict[str, Any]:
    with _lock:
        _sessions.pop(payload.token, None)
    return ok({})


@router.get("/me", summary="恢复当前会话")
def current_session(
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    session_token = token.strip() if token else _token_from_header(authorization)
    if not session_token:
        raise _invalid_session()

    now = time.monotonic()
    with _lock:
        session = _sessions.get(session_token)
        if session is None:
            raise _invalid_session()
        if now >= session.expires_at:
            del _sessions[session_token]
            raise _invalid_session()

    return ok({"masked_phone": _masked_phone(session.phone)})
