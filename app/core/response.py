"""统一响应包装与业务错误码（唯一来源：docs/api.md §1）。

约定
----
- 成功：HTTP 200 + `code=0`。
- 失败：**HTTP 状态码与业务码并存**。
  - 业务码（`code`）仍是前端唯一解包依据，前端不用同时判断 HTTP 码；
  - HTTP 状态码同时反映错误类别（参数错误 422、资源不存在 404、未登录 401、
    上游 LLM/ASR 失败 502），负载均衡、APM、网关的重试/熔断/告警才认得出错误；
  - 响应头额外带 `X-Error-Code: <业务码>`，给只会看头的基础设施（探活、日志采集）
    一个不解析 body 的观测口。

为什么改
--------
早期所有错误一律 `HTTP 200`，导致 404 与正常请求在监控里没有区别，也破坏了
HTTP 语义（详见《代码审计报告-后端数据库工作流测试-2026-12-05.md》B1）。
"""
from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

SUCCESS_CODE = 0
PARAM_ERROR = 1001
NOT_FOUND = 1002
UNAUTHORIZED = 1003
LLM_ERROR = 2001
OCR_ERROR = 2002
ASR_ERROR = 2003

ERROR_MESSAGES: dict[int, str] = {
    SUCCESS_CODE: "ok",
    PARAM_ERROR: "参数错误",
    NOT_FOUND: "资源不存在",
    UNAUTHORIZED: "登录状态无效或已过期",
    LLM_ERROR: "LLM 调用失败",
    OCR_ERROR: "OCR 识别失败",
    ASR_ERROR: "语音识别失败",
}

# 业务码 → HTTP 状态码。前端仍按 code 解包，这里只负责"让 HTTP 说实话"。
#   1001 参数错误        → 422 Unprocessable Entity
#   1002 资源不存在      → 404 Not Found
#   1003 未登录/会话过期 → 401 Unauthorized
#   2001 上游模型失败    → 502 Bad Gateway（是上游不可用，不是调用方错）
#   2002/2003 识别失败   → 422（多半是上传内容不被识别，属于请求内容问题）
ERROR_HTTP_STATUS: dict[int, int] = {
    SUCCESS_CODE: 200,
    PARAM_ERROR: 422,
    NOT_FOUND: 404,
    UNAUTHORIZED: 401,
    LLM_ERROR: 502,
    OCR_ERROR: 422,
    ASR_ERROR: 422,
}

ERROR_CODE_HEADER = "X-Error-Code"


def ok(data: Any = None, message: str = "ok") -> dict[str, Any]:
    """成功响应体。"""
    return {"code": SUCCESS_CODE, "message": message, "data": data}


class ApiError(Exception):
    """业务异常。路由/服务层抛出后由全局处理器转成统一包装，不再漏出裸 500。"""

    def __init__(self, code: int = PARAM_ERROR, message: str | None = None, data: Any = None):
        self.code = code
        self.message = message or ERROR_MESSAGES.get(code, "请求失败")
        self.data = data
        super().__init__(self.message)


def http_status_for(code: int) -> int:
    """业务码对应的 HTTP 状态码；未登记的业务码按 400 处理（比 200 更容易被发现）。"""
    return ERROR_HTTP_STATUS.get(code, 400)


def fail(
    code: int = PARAM_ERROR,
    message: str | None = None,
    data: Any = None,
    *,
    status_code: int | None = None,
) -> JSONResponse:
    """失败响应体：body 仍为 `{code, message, data}`，HTTP 状态码按业务码映射。

    `status_code` 仅在需要"保真"上游状态（如 405 Method Not Allowed）时显式传入，
    其余场景走 `ERROR_HTTP_STATUS` 的统一映射，避免各处理器各写一套。
    """
    return JSONResponse(
        status_code=status_code if status_code is not None else http_status_for(code),
        content={
            "code": code,
            "message": message or ERROR_MESSAGES.get(code, "请求失败"),
            "data": data,
        },
        headers={ERROR_CODE_HEADER: str(code)},
    )
