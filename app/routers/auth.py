"""本地演示登录：验证码 + 七天会话，不接入真实短信。

定位（重要）
-----------
这是**演示用登录**，不是生产级账号体系：
- 验证码默认直接回给前端（`AUTH_DEV_CODE=1`），部署到公网必须关掉；
- 通过后只证明「本次会话有效」，业务接口仍按单用户 `DEFAULT_USER_ID` 记账；
- 需要「未登录不可调用」时把 `AUTH_REQUIRED=1` 打开，`app/main.py` 的中间件会拦住
  除白名单外的所有 `/api/v1` 接口（见 `app/main.py` 的 `enforce_authorization`）。

存储
----
验证码与会话都落 SQLite（`auth_codes` / `auth_sessions`），只存 SHA-256 摘要：
- 多 worker 部署时验证码不会「存在 A、校验打到 B」而失效；
- 进程重启后登录态仍在（7 天内有效）；
- 库文件被看到也拿不到明文验证码与明文 token。
"""
from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel

from app.core.config import AUTH_DEV_CODE
from app.core.db import get_db
from app.core.response import ApiError, PARAM_ERROR, UNAUTHORIZED, ok
from db import dao

router = APIRouter(prefix="/auth", tags=["auth"])

PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
CODE_RE = re.compile(r"^[0-9]{6}$")
CODE_TTL_SECONDS = 300
RESEND_INTERVAL_SECONDS = 60
MAX_CODE_ATTEMPTS = 5
SESSION_TTL_SECONDS = 604800


@dataclass(frozen=True)
class _Session:
    phone: str
    expires_at: float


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
    """登录态无效统一按 401 + 1003 返回（见 docs/api.md §1）。"""
    return ApiError(UNAUTHORIZED, "登录状态无效或已过期")


def _token_from_header(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1]


def resolve_session(conn: Any, authorization: str | None) -> _Session:
    """校验 `Authorization: Bearer <token>`，返回会话；无效抛 401。

    `/auth/me` 与鉴权中间件共用这一个入口，避免两边各写一套过期判断而跑偏。
    不再接受 URL query 传 token：URL 会进 access log、浏览器历史与 Referer 头。
    """
    token = _token_from_header(authorization)
    if not token:
        raise _invalid_session()
    row = dao.get_auth_session(conn, dao.digest_secret(token))
    if row is None:
        raise _invalid_session()
    now = time.time()
    if float(row["expires_at"]) <= now:
        dao.delete_auth_session(conn, dao.digest_secret(token))
        raise _invalid_session()
    return _Session(phone=str(row["phone"]), expires_at=float(row["expires_at"]))


@router.post("/code", summary="获取本地演示验证码")
def request_code(payload: CodeRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """生成 6 位验证码；60 秒内同一手机号只能取一次。

    `dev_code` 只在 `AUTH_DEV_CODE=1`（默认的演示模式）时返回；
    关闭后响应里不再有验证码，需要由外部短信通道投递（本仓库未集成短信）。
    """
    phone = _validated_phone(payload.phone)
    now = time.time()
    existing = dao.get_auth_code(conn, phone)
    if existing is not None and now - float(existing["sent_at"]) < RESEND_INTERVAL_SECONDS:
        raise ApiError(PARAM_ERROR, "验证码发送过于频繁，请稍后再试")

    code = f"{secrets.randbelow(1_000_000):06d}"
    dao.save_auth_code(
        conn,
        phone,
        dao.digest_secret(code, salt=phone),
        now + CODE_TTL_SECONDS,
        now,
    )
    # 顺手清理过期行，避免两张表无限长
    dao.purge_expired_auth(conn, now)

    body: dict[str, Any] = {
        # local_demo=验证码随响应返回；external=需外部短信通道投递（本仓库未集成）
        "delivery": "local_demo" if AUTH_DEV_CODE else "external",
        "expires_in": CODE_TTL_SECONDS,
        "masked_phone": _masked_phone(phone),
    }
    if AUTH_DEV_CODE:
        body["dev_code"] = code
    return ok(body)


@router.post("/verify", summary="校验验证码并创建会话")
def verify_code(payload: VerifyRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """校验并消费验证码；错误累计 5 次即作废该验证码。"""
    phone = _validated_phone(payload.phone)
    now = time.time()
    # 格式不对也按「错误」累计次数，避免用畸形输入无限试错
    given = payload.code if CODE_RE.fullmatch(payload.code) else ""
    result = dao.consume_auth_code(
        conn,
        phone,
        dao.digest_secret(given, salt=phone),
        now=now,
        max_attempts=MAX_CODE_ATTEMPTS,
    )
    if result != dao.AUTH_CODE_OK:
        raise ApiError(PARAM_ERROR, _verify_message(result))

    token = secrets.token_urlsafe(32)
    dao.save_auth_session(
        conn,
        dao.digest_secret(token),
        phone,
        now + SESSION_TTL_SECONDS,
        now,
    )
    return ok(
        {
            "token": token,
            "masked_phone": _masked_phone(phone),
            "expires_in": SESSION_TTL_SECONDS,
        }
    )


def _verify_message(result: str) -> str:
    if result == dao.AUTH_CODE_EXPIRED:
        return "验证码已过期，请重新获取"
    if result == dao.AUTH_CODE_LOCKED:
        return "验证码错误次数过多，请重新获取"
    if result == dao.AUTH_CODE_MISSING:
        return "验证码不存在，请先获取验证码"
    return "验证码错误"


@router.post("/logout", summary="退出当前会话")
def logout(payload: LogoutRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """删除会话；token 无效时同样返回成功（幂等，不泄露 token 是否存在）。"""
    dao.delete_auth_session(conn, dao.digest_secret(payload.token))
    return ok({})


@router.get("/me", summary="恢复当前会话")
def current_session(
    authorization: str | None = Header(default=None),
    conn: Any = Depends(get_db),
) -> dict[str, Any]:
    """只认 `Authorization: Bearer <token>`，不再接受 `?token=`（见 `resolve_session`）。"""
    session = resolve_session(conn, authorization)
    return ok({"masked_phone": _masked_phone(session.phone)})
