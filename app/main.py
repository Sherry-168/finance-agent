"""FastAPI 应用装配：生命周期建库 + CORS + 可选鉴权 + 全局异常处理 + 路由注册。

启动：
    uvicorn app.main:app --host 0.0.0.0 --port 8000
根目录 `main.py` 是兼容入口（`uvicorn main:app` 与 `python main.py` 同样可用）。

异常处理只覆盖契约已定义的错误码（1001 参数错误 / 1002 资源不存在 / 1003 未登录 /
2001 LLM / 2002 OCR / 2003 ASR），未预期的 500 仍由框架兜底，
避免自造契约外的错误码（详见 docs/api.md §1）。

HTTP 状态码自 2026-12-05 起不再一律 200：`fail()` 按业务码映射 4xx/5xx，
并附带 `X-Error-Code` 响应头（见 app/core/response.py）。
"""
from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import API_PREFIX, APP_TITLE, AUTH_REQUIRED, CORS_ORIGINS
from app.core.db import get_connection, init_database
from app.core.response import ApiError, NOT_FOUND, PARAM_ERROR, fail
from app.routers import (
    analysis,
    agent,
    alerts,
    auth,
    budgets,
    demo,
    health,
    ledger_import,
    ledger_ops,
    meta,
    ocr,
    query,
    records,
    stats,
    templates,
    voice,
)
from app.routers.auth import resolve_session
from app.routers import reporting


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """启动时建表（幂等），否则首次请求会因 `no such table` 直接 500。"""
    init_database()
    yield


app = FastAPI(
    title=APP_TITLE,
    description="个人记账与消费分析 AI 助手 · 后端接口",
    version="1.2",
    lifespan=lifespan,
)

@app.exception_handler(RequestValidationError)
async def handle_validation_error(_: Request, exc: RequestValidationError):
    """把 FastAPI 默认的裸 422 收敛为 `{code: 1001}` 统一包装（HTTP 仍为 422）。"""
    details = [
        {"field": ".".join(str(part) for part in err["loc"][1:]) or "body", "message": err["msg"]}
        for err in exc.errors()
    ]
    return fail(PARAM_ERROR, "参数错误", {"errors": details})


@app.exception_handler(ApiError)
async def handle_api_error(_: Request, exc: ApiError):
    """业务异常同样走统一包装，前端只需按 code 判断；HTTP 码按业务码映射。"""
    return fail(exc.code, exc.message, exc.data)


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(_: Request, exc: StarletteHTTPException):
    """404 落 1002，其余（405 等）落 1001；HTTP 状态码保留框架的真实语义。

    早期这里统一回 200，导致「路由不存在」和「请求成功」在监控里无法区分；
    现在 404 就是 404、405 就是 405，同时 body 仍是统一包装，前端无需改解包逻辑。
    """
    if exc.status_code == 404:
        return fail(NOT_FOUND, "资源不存在", status_code=404)
    return fail(PARAM_ERROR, str(exc.detail), status_code=exc.status_code)


# ---------------------------------------------------------------- 鉴权（可选）
# `AUTH_REQUIRED=0`（默认）：演示模式，业务接口不校验登录态；
# `AUTH_REQUIRED=1`：除白名单外的 /api/v1 接口都要求 `Authorization: Bearer <token>`，
# 未登录回 401 + 1003。登录本身仍是单用户演示（业务数据仍记在 DEFAULT_USER_ID 下），
# 详情见 app/routers/auth.py 文件头。
_AUTH_PUBLIC_PATHS = frozenset(
    {
        f"{API_PREFIX}/health",
        f"{API_PREFIX}/auth/code",
        f"{API_PREFIX}/auth/verify",
        f"{API_PREFIX}/auth/me",  # 自身校验 token，中间件不必重复查库
    }
)


@app.middleware("http")
async def enforce_authorization(request: Request, call_next):
    """AUTH_REQUIRED 打开时强制登录；关闭时零开销直接放行。"""
    if not AUTH_REQUIRED:
        return await call_next(request)
    path = request.url.path
    # 预检请求不带 Authorization，拦下来会让浏览器直接跨域失败
    if (
        request.method == "OPTIONS"
        or not path.startswith(API_PREFIX)
        or path in _AUTH_PUBLIC_PATHS
    ):
        return await call_next(request)
    try:
        with get_connection() as conn:
            resolve_session(conn, request.headers.get("authorization"))
    except ApiError as exc:  # 无效 / 过期 token
        return fail(exc.code, exc.message)
    except sqlite3.Error:  # 库不可用时交给框架按 500 处理，不伪装成"未登录"
        raise
    return await call_next(request)


# ---------------------------------------------------------------- 跨域（CORS）
# 注意（中间件顺序）：Starlette 里「最后 add_middleware 的在最外层」，所以 CORS 放在
# 鉴权中间件之后注册——否则鉴权中间件直接返回的 401 不会带跨域头，浏览器只会报 CORS 错。
# 前端现在是 Gradio 服务端调用，理论上不触发浏览器同源策略；但答辩时经常有人
# 直接用浏览器 / 前端调试工具打 8000 端口，没有 CORS 会被拦在预检请求上。
# 默认 `CORS_ORIGINS=*` 方便评审机器直连；生产必须换成具体域名（逗号分隔）：
#     CORS_ORIGINS=https://bookkeeping.example.com
# 注意：星号通配与 Cookie 凭证互斥，全部放开时自动关闭 credentials。
_allow_all = "*" in CORS_ORIGINS
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or ["*"],
    allow_credentials=not _allow_all,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=600,
)


# ---------------------------------------------------------------- 路由注册
# 契约：Base URL = /api/v1（docs/api.md §1）
app.include_router(health.router, prefix=API_PREFIX)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(records.router, prefix=API_PREFIX)
app.include_router(reporting.router, prefix=API_PREFIX)
app.include_router(agent.router, prefix=API_PREFIX)
app.include_router(query.router, prefix=API_PREFIX)
app.include_router(analysis.router, prefix=API_PREFIX)
app.include_router(stats.router, prefix=API_PREFIX)
app.include_router(budgets.router, prefix=API_PREFIX)
app.include_router(meta.router, prefix=API_PREFIX)
app.include_router(alerts.router, prefix=API_PREFIX)
app.include_router(voice.router, prefix=API_PREFIX)
app.include_router(demo.router, prefix=API_PREFIX)
app.include_router(ocr.router, prefix=API_PREFIX)
app.include_router(ledger_import.router, prefix=API_PREFIX)
app.include_router(ledger_ops.router, prefix=API_PREFIX)
app.include_router(templates.router, prefix=API_PREFIX)

# 根路径健康检查：本地 curl 与容器探活的便捷别名，与 /api/v1/health 等价
app.include_router(health.router, include_in_schema=False)
