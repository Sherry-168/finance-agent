"""登录模块（/auth）自动化测试。

审计报告 T2 指出：`app/routers/auth.py` 的限流、错误锁定、过期、token 校验
没有自动化覆盖，这次补齐。同时锁定第三周的三条修复口径：

1. 验证码与会话**落库**（B4）：多 worker / 重启后仍能校验，只存摘要不存明文；
2. `/auth/me` **只认 Authorization 头**，`?token=` 一律拒绝（B3）；
3. 登录态无效统一 `1003` + HTTP 401，参数错误统一 `1001` + HTTP 422（B1）。
"""
from __future__ import annotations

import time

import pytest

BASE = "/api/v1/auth"
PHONE = "13800138000"


def _request_code(api, phone: str = PHONE):
    return api.post(f"{BASE}/code", json={"phone": phone})


def _login(api, phone: str = PHONE) -> str:
    code = _request_code(api, phone).json()["data"]["dev_code"]
    return api.post(f"{BASE}/verify", json={"phone": phone, "code": code}).json()["data"]["token"]


def _expire(conn, table: str, key_column: str, key: str) -> None:
    with conn:
        conn.execute(
            f"UPDATE {table} SET expires_at = ? WHERE {key_column} = ?",  # noqa: S608 —— 表名由用例固定
            (time.time() - 1, key),
        )


# ---------------------------------------------------------------- 获取验证码


@pytest.mark.parametrize("phone", ["", "1380013800", "138001380000", "23800138000", "abcdefghijk"])
def test_code_rejects_invalid_phone(api, phone):
    response = _request_code(api, phone)
    assert response.status_code == 422
    assert response.json()["code"] == 1001
    assert response.headers["X-Error-Code"] == "1001"


def test_code_returns_demo_code_and_masked_phone(api):
    data = _request_code(api).json()["data"]
    assert data["delivery"] == "local_demo"
    assert len(data["dev_code"]) == 6 and data["dev_code"].isdigit()
    assert data["masked_phone"] == "138****8000"
    assert data["expires_in"] == 300


def test_code_is_rate_limited_within_60_seconds(api):
    assert _request_code(api).json()["code"] == 0
    second = _request_code(api)
    assert second.json()["code"] == 1001
    assert "频繁" in second.json()["message"]


def test_code_can_be_resent_after_the_interval(api, conn):
    assert _request_code(api).json()["code"] == 0
    with conn:
        conn.execute(
            "UPDATE auth_codes SET sent_at = ? WHERE phone = ?", (time.time() - 61, PHONE)
        )
    assert _request_code(api).json()["code"] == 0


def test_dev_code_can_be_disabled_in_production(api, monkeypatch):
    """AUTH_DEV_CODE=0 时验证码不再回传给客户端（B3）。"""
    monkeypatch.setattr("app.routers.auth.AUTH_DEV_CODE", False)
    data = _request_code(api).json()["data"]
    assert "dev_code" not in data
    assert data["delivery"] == "external"


def test_code_is_stored_hashed_not_plaintext(api, conn):
    code = _request_code(api).json()["data"]["dev_code"]
    row = conn.execute("SELECT code_hash FROM auth_codes WHERE phone = ?", (PHONE,)).fetchone()
    assert row is not None
    assert row["code_hash"] != code
    assert len(row["code_hash"]) == 64  # sha256 hex


# ---------------------------------------------------------------- 校验验证码


def test_verify_creates_session_and_me_returns_masked_phone(api):
    data = _request_code(api).json()["data"]
    verified = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": data["dev_code"]}).json()
    assert verified["code"] == 0
    token = verified["data"]["token"]
    assert len(token) >= 32
    me = api.get(f"{BASE}/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["data"]["masked_phone"] == "138****8000"


def test_verify_without_requesting_a_code(api):
    result = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": "123456"}).json()
    assert result["code"] == 1001
    assert "不存在" in result["message"]


def test_wrong_code_counts_attempts_and_locks_after_five(api):
    _request_code(api)
    for expected in (1, 2, 3, 4):
        result = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": "000000"}).json()
        assert result["code"] == 1001
        assert result["message"] == "验证码错误"
    locked = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": "000000"}).json()
    assert "次数过多" in locked["message"]
    # 验证码已作废，即使拿到正确的码也必须重新获取
    again = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": "111111"}).json()
    assert "不存在" in again["message"]


def test_malformed_code_also_counts_as_attempt(api):
    _request_code(api)
    for _ in range(5):
        result = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": "abc"}).json()
        assert result["code"] == 1001
    assert "次数过多" in result["message"]


def test_expired_code_is_rejected(api, conn):
    data = _request_code(api).json()["data"]
    _expire(conn, "auth_codes", "phone", PHONE)
    result = api.post(f"{BASE}/verify", json={"phone": PHONE, "code": data["dev_code"]}).json()
    assert result["code"] == 1001
    assert "过期" in result["message"]


def test_code_is_single_use(api):
    data = _request_code(api).json()["data"]
    payload = {"phone": PHONE, "code": data["dev_code"]}
    assert api.post(f"{BASE}/verify", json=payload).json()["code"] == 0
    assert api.post(f"{BASE}/verify", json=payload).json()["code"] == 1001


# ---------------------------------------------------------------- 会话


def test_me_rejects_missing_or_malformed_token(api):
    for headers in ({}, {"Authorization": "Bearer not-a-real-token"}, {"Authorization": "Basic xxx"}):
        response = api.get(f"{BASE}/me", headers=headers)
        assert response.status_code == 401
        assert response.json()["code"] == 1003
        assert response.headers["X-Error-Code"] == "1003"


def test_query_token_is_no_longer_accepted(api):
    token = _login(api)
    response = api.get(f"{BASE}/me", params={"token": token})
    assert response.status_code == 401
    assert response.json()["code"] == 1003


def test_expired_session_is_rejected(api, conn):
    token = _login(api)
    _expire(conn, "auth_sessions", "token_hash", _hash_token(token))
    response = api.get(f"{BASE}/me", headers={"Authorization": f"Bearer {token}"})
    assert response.json()["code"] == 1003


def test_logout_is_idempotent(api):
    token = _login(api)
    assert api.post(f"{BASE}/logout", json={"token": token}).json()["code"] == 0
    assert api.post(f"{BASE}/logout", json={"token": token}).json()["code"] == 0
    assert api.get(f"{BASE}/me", headers={"Authorization": f"Bearer {token}"}).json()["code"] == 1003


def test_session_survives_a_fresh_connection(api, conn):
    """会话落库而非进程内存：另一条连接（模拟另一个 worker）也查得到（B4）。"""
    token = _login(api)
    row = conn.execute("SELECT phone FROM auth_sessions WHERE token_hash = ?", (_hash_token(token),)).fetchone()
    assert row is not None and row["phone"] == PHONE


def _hash_token(token: str) -> str:
    from db import dao

    return dao.digest_secret(token)


# ---------------------------------------------------------------- 强制鉴权中间件


def test_auth_required_blocks_business_routes_without_token(api, monkeypatch):
    monkeypatch.setattr("app.main.AUTH_REQUIRED", True)
    response = api.get("/api/v1/records")
    assert response.status_code == 401
    assert response.json()["code"] == 1003
    # 白名单：健康检查与登录入口不受影响，否则连登录都进不去
    assert api.get("/api/v1/health").json()["code"] == 0
    assert _request_code(api).json()["code"] == 0


def test_auth_required_allows_requests_with_a_valid_token(api, monkeypatch):
    token = _login(api)
    monkeypatch.setattr("app.main.AUTH_REQUIRED", True)
    response = api.get("/api/v1/records", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["code"] == 0


def test_auth_required_401_still_carries_cors_header(api, monkeypatch):
    """中间件顺序：CORS 必须在最外层，否则浏览器只会看到 CORS 错误而不是 401。"""
    monkeypatch.setattr("app.main.AUTH_REQUIRED", True)
    response = api.get("/api/v1/records", headers={"Origin": "http://localhost:7860"})
    assert response.status_code == 401
    allowed = response.headers.get("access-control-allow-origin")
    assert allowed in ("*", "http://localhost:7860")
