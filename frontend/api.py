"""统一 API 请求层。

职责（《前端注意事项》第 2 条）：
- 统一拼接 Base URL，统一解包 {"code", "message", "data"}；
- code != 0 时抛 ApiError，页面层只负责把 message 显示成提示气泡；
- 网络异常、超时、非 JSON 响应也收敛成 ApiError，页面层无需区分。
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from config import API_BASE_URL, API_TIMEOUT, ERROR_MESSAGES, MOCK_FALLBACK, SUCCESS_CODE

DRAFT_FIELDS = ("amount", "category", "merchant", "occurred_at", "note")
MISSING_REQUIRED = ("amount", "category", "occurred_at")


class ApiError(Exception):
    """接口异常。code 为业务错误码；为 None 表示网络层失败（后端未启动 / 超时等）。"""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code

    @property
    def is_network_error(self) -> bool:
        return self.code is None


def should_fallback(exc: "ApiError") -> bool:
    """是否降级到本地 Mock 演示。

    三种情况降级（MOCK_FALLBACK 开启时）：
    - 网络层失败（后端未启动 / 超时）；
    - 1002 资源不存在（后端在线但该接口尚未实现）；
    - 1001 且 message 含 Method Not Allowed（GET/PUT/DELETE 与已实现的 POST 同路径
      时，后端把 405 包装成 1001，同样属于"接口未就绪"）。
    其他业务错误（参数错误、LLM 失败等）照常报错，不掩盖真实问题。
    """
    if not MOCK_FALLBACK:
        return False
    if exc.is_network_error or exc.code == 1002:
        return True
    return exc.code == 1001 and "method not allowed" in exc.message.lower()


# ---------------------------------------------------------------- 底层请求


def _friendly_message(code: int, server_message: str) -> str:
    base = ERROR_MESSAGES.get(code, "请求失败，请稍后重试")
    detail = (server_message or "").strip()
    if not detail or detail in ("ok", "success"):
        return base
    return f"{base}（{detail}）"


def request(
    method: str,
    path: str,
    *,
    params: dict | None = None,
    json_body: dict | None = None,
    files: dict | None = None,
    headers: dict | None = None,
    timeout: float | None = None,
) -> Any:
    """发起请求并返回统一包装里的 data；失败抛 ApiError。

    失败判定只看 body 里的 `code`：后端自 2026-12-05 起会把错误映射成 4xx/5xx
    （参数 422、不存在 404、未登录 401），但 body 仍是 `{code, message, data}`，
    这里无需同时判断 HTTP 码，各页面也不用改。
    """
    url = f"{API_BASE_URL}{path}"
    try:
        response = httpx.request(
            method,
            url,
            params=params,
            json=json_body,
            files=files,
            headers=headers,
            timeout=timeout or API_TIMEOUT,
            follow_redirects=True,
            # 后端在本地 / 内网，禁用系统代理，避免代理软件劫持 127.0.0.1 请求
            trust_env=False,
        )
    except httpx.TimeoutException as exc:
        raise ApiError("后端响应超时，请稍后重试") from exc
    except httpx.HTTPError as exc:
        raise ApiError("无法连接后端服务，请确认后端已启动") from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise ApiError(f"接口返回格式异常（HTTP {response.status_code}）") from exc

    # 兜底：未套统一包装的裸数据也允许渲染，避免后端临时实现直接崩页面
    if not isinstance(payload, dict) or "code" not in payload:
        if response.status_code >= 400:
            raise ApiError(f"接口异常（HTTP {response.status_code}）")
        return payload

    code = payload.get("code")
    if code != SUCCESS_CODE:
        raise ApiError(_friendly_message(code, payload.get("message", "")), code)
    return payload.get("data")


# ---------------------------------------------------------------- 数据结构归一化


def _first(mapping: dict, *keys: str, default=None):
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return default


def normalize_draft(data: dict | None) -> dict:
    """把后端草稿归一化为确认卡需要的结构。

    兼容两种形态：
    - 完整版（api.md v1.1 提议稿）：{draft_id, fields, confidence, missing_fields, clarify_question}
    - 简版（api.md v1.0 现状）：{amount, category, occurred_at}
    """
    data = data or {}
    raw_fields = data.get("fields")
    if isinstance(raw_fields, dict):
        fields = {key: raw_fields.get(key) for key in DRAFT_FIELDS}
    else:
        fields = {key: data.get(key) for key in DRAFT_FIELDS}

    missing = data.get("missing_fields")
    if not isinstance(missing, list):
        missing = [key for key in MISSING_REQUIRED if fields.get(key) in (None, "")]

    return {
        "draft_id": data.get("draft_id"),
        "fields": fields,
        "confidence": data.get("confidence"),
        "parser_engine": data.get("parser_engine"),
        "missing_fields": missing,
        "clarify_question": (data.get("clarify_question") or None),
        "amount_options": [dict(option) for option in (data.get("amount_options") or []) if isinstance(option, dict)],
    }


def _first_number(mapping: dict, *keys: str, default=None):
    """取第一个合法数值；前端只做展示，不做任何单位换算或算数。"""
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
    return default


def normalize_analysis(data: dict | None) -> dict:
    """归一化消费差异分析结果。

    后端契约（待史雅萱落地）：金额一律为「元」，差额与两种贡献由统计层算好，
    前端只负责展示。兼容 current/baseline 与 period_a/period_b 两种命名，
    避免在契约微调时把页面打回占位态。
    """
    data = data or {}
    current = data.get("current") or data.get("current_period") or data.get("period_a") or {}
    baseline = data.get("baseline") or data.get("base_period") or data.get("period_b") or {}
    if not isinstance(current, dict):
        current = {}
    if not isinstance(baseline, dict):
        baseline = {}

    def period(source: dict) -> dict:
        return {
            "start": source.get("start") or source.get("start_date") or "",
            "end": source.get("end") or source.get("end_date") or "",
            "total": _first_number(source, "total", "amount", "spent"),
            "count": _first_number(source, "count", "transactions"),
            "avg": _first_number(source, "avg", "average", "avg_price"),
        }

    merchants = []
    for row in data.get("merchants") or data.get("merchant_contributions") or []:
        if not isinstance(row, dict):
            continue
        merchants.append(
            {
                "merchant": row.get("merchant") or row.get("name") or "未知商户",
                "current": _first_number(row, "current", "current_amount", "this_period"),
                "baseline": _first_number(row, "baseline", "base_amount", "last_period"),
                "difference": _first_number(row, "difference", "delta", "diff"),
                "count": _first_number(row, "count", "transactions"),
            }
        )

    evidence = []
    for row in data.get("evidence") or data.get("records") or []:
        if not isinstance(row, dict):
            continue
        evidence.append(
            {
                "id": row.get("id") or row.get("record_id"),
                "merchant": row.get("merchant") or "未知商户",
                "occurred_at": row.get("occurred_at") or row.get("date") or "",
                "amount": _first_number(row, "amount"),
                "category": row.get("category"),
                "period": row.get("period") or row.get("period_label") or "",
            }
        )

    return {
        "category": data.get("category") or "全部",
        "mode": data.get("mode") or "same_period",
        "month": data.get("month") or "",
        "as_of": data.get("as_of") or "",
        "current": period(current),
        "baseline": period(baseline),
        "difference": _first_number(data, "difference", "delta", "diff", "total_diff"),
        "count_contribution": _first_number(data, "count_contribution", "count_effect"),
        "price_contribution": _first_number(data, "price_contribution", "price_effect"),
        "merchants": merchants,
        "evidence": evidence,
        "note": data.get("note") or data.get("message") or "",
    }


def normalize_agent(data: dict | None) -> dict:
    """归一化统一 Agent 响应，未知意图一律按只展示 reply 处理。"""
    data = data or {}
    draft = data.get("draft")
    return {
        "intent": data.get("intent") or "unknown",
        "reply": data.get("reply") or "",
        "draft": normalize_draft(draft) if isinstance(draft, dict) else None,
        "table": data.get("table") or [],
        "slots": data.get("slots") or {},
        "alerts": data.get("alerts") or [],
        "record_id": data.get("record_id"),
        "analysis": normalize_analysis(data.get("analysis")) if data.get("analysis") else None,
        "session_id": data.get("session_id"),
    }


def normalize_records_page(data: Any, page: int, size: int) -> dict:
    """归一化分页结果；后端返回裸列表时也兜住。"""
    if isinstance(data, list):
        return {"items": data, "total": len(data), "page": page, "size": size, "pages": 1}

    data = data or {}
    items = _first(data, "items", "records", default=[]) or []
    total = _first(data, "total", "count", default=len(items))
    return {
        "items": items,
        "total": total,
        "page": _first(data, "page", default=page),
        "size": _first(data, "size", "page_size", default=size),
        "pages": _first(data, "pages", "total_pages", default=1),
    }


# ---------------------------------------------------------------- 业务接口


def health() -> Any:
    """GET /health —— 前后端连通性检查。"""
    return request("GET", "/health", timeout=5)


def parse_record(text: str, session_id: str) -> dict:
    """POST /records/parse —— 自然语言解析为草稿（不入库）。"""
    data = request(
        "POST",
        "/records/parse",
        json_body={"text": text, "session_id": session_id},
    )
    return normalize_draft(data)


def voice_status(timeout: float | None = None) -> dict:
    """GET /voice/status —— ASR 可用性与上传限制。"""
    return request("GET", "/voice/status", timeout=timeout) or {}


def voice_transcribe(file_path: str) -> dict:
    """POST /voice —— 上传录音，返回转写草稿。

    约定：multipart/form-data 字段名 file。新版 /voice 直接返回完整草稿
    （transcript / fields / confidence / missing_fields / clarify_question /
    action / asr_engine），原样透传，不改写文案、不自行计算；
    旧版只返回 text（或 transcript）时补空 fields，保持确认卡可渲染。
    """
    with open(file_path, "rb") as stream:
        data = request(
            "POST",
            "/voice",
            files={"file": (os.path.basename(file_path), stream, "audio/*")},
        ) or {}
    if not isinstance(data, dict):
        return {}
    if "fields" in data:
        return data
    legacy = dict(data)
    legacy["fields"] = {}
    return legacy


def ocr_receipt(file_path: str) -> dict:
    """POST /records/ocr —— 上传小票，返回可勾选的多笔草稿。"""
    with open(file_path, "rb") as stream:
        data = request(
            "POST",
            "/records/ocr",
            files={"file": (os.path.basename(file_path), stream, "image/*")},
        ) or {}
    drafts = data.get("drafts") or []
    return {
        "drafts": [normalize_draft(draft) for draft in drafts],
        "ocr_engine": data.get("ocr_engine"),
        "raw_text": data.get("raw_text") or "",
    }


def create_record(payload: dict) -> dict:
    """POST /records —— 确认入库。"""
    return request("POST", "/records", json_body=payload) or {}


def list_templates() -> list[dict]:
    """GET /templates —— 常用账目模板列表。失败（后端未启动等）返回空列表。"""
    try:
        data = request("GET", "/templates") or {}
    except ApiError:
        return []
    items = data.get("items") if isinstance(data, dict) else data
    return items if isinstance(items, list) else []


def create_template(*, name: str, category: str, amount: float, merchant: str | None = None, note: str | None = None) -> dict:
    """POST /templates —— 新建模板。"""
    return request("POST", "/templates", json_body={
        "name": name, "category": category, "amount": amount,
        "merchant": merchant, "note": note,
    }) or {}


def delete_template(template_id: int) -> dict:
    """DELETE /templates/{id} —— 删除模板。"""
    return request("DELETE", f"/templates/{template_id}") or {}


def apply_template(template_id: int) -> dict:
    """POST /templates/{id}/apply —— 用模板生成一张确认草稿（发生时间=今天）。"""
    return request("POST", f"/templates/{template_id}/apply") or {}


def preview_excel(file_path: str) -> dict:
    with open(file_path, "rb") as stream:
        data = request(
            "POST", "/records/import/excel",
            files={"file": (os.path.basename(file_path), stream)},
        ) or {}
    return {
        "drafts": [normalize_draft(draft) for draft in data.get("drafts") or []],
        "raw_text": data.get("raw_text") or "Excel 导入",
        "ocr_engine": "excel",
    }


def agent_chat(message: str, session_id: str, auto_commit: bool = False) -> dict:
    """POST /agent/chat —— 统一对话入口。

    后端判意图，前端只按 intent 渲染。接口未就绪（1002 / 网络失败）时由页面层
    自行退回旧接口，避免把「后端在线但接口未实现」伪装成业务错误。
    """
    data = request(
        "POST",
        "/agent/chat",
        json_body={
            "message": message,
            "session_id": session_id,
            "auto_commit": bool(auto_commit),
        },
    )
    return normalize_agent(data)


def analysis_compare(
    *,
    category: str | None = None,
    mode: str = "same_period",
    month: str = "",
    as_of: str = "",
    session_id: str = "",
    question: str = "",
) -> dict:
    """POST /analysis/compare —— 只读双期间消费差异分析。

    接口契约由史雅萱在 api.md 统一；前端约定的最小入参如下：
    - category：类别名或 null（全部）；
    - mode：same_period（本月截至今日 vs 上月同期）/ full_month（完整自然月）；
    - month / as_of：固定日期账本用，缺省由后端按当天计算；
    - session_id / question：供 Agent 追问沿用上次条件。
    """
    payload = {
        "category": category or None,
        "mode": mode,
        "month": month or None,
        "as_of": as_of or None,
        "session_id": session_id or None,
        "question": question or None,
    }
    return normalize_analysis(request("POST", "/analysis/compare", json_body=payload))


def list_records(
    *,
    start: str | None = None,
    end: str | None = None,
    category: str | None = None,
    page: int = 1,
    size: int = 10,
    deleted: bool = False,
    timeout: float | None = None,
) -> dict:
    """GET /records —— 分页明细。deleted=true 只看已撤销记录。"""
    params = {"page": page, "size": size}
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    if category:
        params["category"] = category
    if deleted:
        params["deleted"] = "true"
    return normalize_records_page(request("GET", "/records", params=params, timeout=timeout), page, size)


def undo_record(record_id: int, timeout: float | None = None) -> dict:
    """POST /records/{id}/undo —— 撤销记录（软删除，可恢复）。"""
    return request("POST", f"/records/{record_id}/undo", timeout=timeout) or {}


def restore_record(record_id: int, timeout: float | None = None) -> dict:
    """POST /records/{id}/restore —— 恢复已撤销的记录。"""
    return request("POST", f"/records/{record_id}/restore", timeout=timeout) or {}


def update_record(record_id: int, payload: dict) -> dict:
    """PUT /records/{id} —— 修正记录。"""
    return request("PUT", f"/records/{record_id}", json_body=payload) or {}


def delete_record(record_id: int) -> dict:
    """DELETE /records/{id} —— 删除记录。"""
    return request("DELETE", f"/records/{record_id}") or {}


def query(question: str, session_id: str) -> dict:
    """POST /query —— 自然语言查账（前端只渲染 answer_text / table）。"""
    data = request(
        "POST", "/query", json_body={"question": question, "session_id": session_id}
    )
    data = data or {}
    return {
        "slots": data.get("slots") or {},
        "answer_text": data.get("answer_text") or "",
        "table": data.get("table") or [],
    }


def stats_summary(month: str, timeout: float | None = None) -> dict:
    """GET /stats/summary —— 月度总额、笔数、日均。"""
    return request("GET", "/stats/summary", params={"month": month}, timeout=timeout) or {}


def stats_by_category(
    *, month: str | None = None, start: str | None = None, end: str | None = None
) -> dict:
    """GET /stats/by-category —— 类别占比。"""
    params = {}
    if month:
        params["month"] = month
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    data = request("GET", "/stats/by-category", params=params) or {}
    return {"items": _first(data, "items", "list", default=[]) or []}


def stats_trend(days: int = 30, timeout: float | None = None) -> dict:
    """GET /stats/trend —— 每日趋势。"""
    data = request("GET", "/stats/trend", params={"days": days}, timeout=timeout) or {}
    return {"items": _first(data, "items", "list", default=[]) or []}


def list_budgets(month: str) -> dict:
    """GET /budgets —— 当月预算列表。"""
    data = request("GET", "/budgets", params={"month": month}) or {}
    return {"items": _first(data, "items", "budgets", default=[]) or []}


def save_budget(month: str, category: str | None, amount: float) -> dict:
    """POST /budgets —— 设定月度预算（category 为 None 表示总预算）。"""
    return (
        request(
            "POST",
            "/budgets",
            json_body={"month": month, "category": category, "amount": amount},
        )
        or {}
    )


def budget_alerts(month: str, timeout: float | None = None) -> dict:
    """GET /budgets/alerts —— 各预算使用率与状态。"""
    data = request("GET", "/budgets/alerts", params={"month": month}, timeout=timeout) or {}
    return {"items": _first(data, "items", "alerts", default=[]) or []}


def alerts_list(month: str, unread_only: bool = True, timeout: float | None = None) -> dict:
    """GET /alerts —— 提醒列表（unread_only=true 时只返回未读）。"""
    return (
        request(
            "GET",
            "/alerts",
            params={"month": month, "unread_only": unread_only},
            timeout=timeout,
        )
        or {}
    )


def alert_read(alert_id: int) -> dict:
    """POST /alerts/{id}/read —— 单条标记已读。"""
    return request("POST", f"/alerts/{alert_id}/read") or {}


def alert_read_all() -> dict:
    """POST /alerts/read-all —— 全部标记已读。"""
    return request("POST", "/alerts/read-all") or {}


def replay_alerts() -> dict:
    """POST /alerts/replay —— 演示专用：已读提醒重置为未读，让顶部横幅重现。"""
    return request("POST", "/alerts/replay") or {}


def list_categories() -> list[str]:
    """GET /categories —— 固定 8 类枚举。"""
    data = request("GET", "/categories") or {}
    items = data if isinstance(data, list) else (_first(data, "items", default=[]) or [])
    return [str(item) for item in items]


def list_custom_categories() -> list[str]:
    return (request("GET", "/categories/custom") or {}).get("items", [])


def create_custom_category(name: str) -> dict:
    return request("POST", "/categories/custom", json_body={"name": name}) or {}


def demo_load() -> dict:
    """POST /demo/load —— 一键灌入演示数据。"""
    return request("POST", "/demo/load") or {}


def demo_reset() -> dict:
    """POST /demo/reset —— 清空演示数据。"""
    return request("POST", "/demo/reset") or {}


def demo_preview() -> dict:
    return request("GET", "/demo/preview") or {}


# ---------------------------------------------------------------- 本地演示登录


def auth_code(phone: str) -> dict:
    """POST /auth/code —— 生成并直接返回本地演示验证码。"""
    return request("POST", "/auth/code", json_body={"phone": phone}) or {}


def auth_verify(phone: str, code: str) -> dict:
    """POST /auth/verify —— 校验本地演示验证码并建立会话。"""
    return request("POST", "/auth/verify", json_body={"phone": phone, "code": code}) or {}


def auth_me(token: str) -> dict:
    """GET /auth/me —— 校验浏览器保存的会话令牌。

    token 只放 `Authorization: Bearer` 头，不再拼 `?token=`：URL 会进 access log、
    浏览器历史与 Referer 头，属于凭证泄漏（后端也已不再接受 query 传 token）。
    """
    return request(
        "GET", "/auth/me", headers={"Authorization": f"Bearer {token}"}
    ) or {}


def auth_logout(token: str) -> None:
    request("POST", "/auth/logout", json_body={"token": token})
