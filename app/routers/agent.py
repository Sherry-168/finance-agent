"""统一对话入口 `/agent/chat`：由后端判断"这句话要干什么"。

为什么要有
----------
之前意图路由在前端：`chat_tab.py` 里一张 `_QUERY_KEYWORDS` 词表，命中就当查账，否则
一律当记账。于是「帮我看看最近消费」这种不含关键词的句子会被当成记账，返回一张
要你填金额的草稿卡——这不是 agent 该有的行为。

本接口把判断收回后端，返回统一结构，前端只负责渲染：

    {intent, reply, draft?, table?, slots?, alerts?, record_id?}

`intent` 取值：`record`（记账）/ `query`（查账）/ `budget`（设预算）/ `alert`（看提醒）/
`reject`（越界或跑题）。旧接口 `/records/parse`、`/query` 完全保留，前端可渐进切换。

边界：本模块只做"路由 + 编排"，解析仍走 `services.draft`，算账仍走 `routers.query`，
不在这里写 SQL、也不让模型参与算数。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, ok
from app.routers.budgets import _check_month
from app.routers.query import QuestionRequest, query_records
from app.services.draft import (
    REJECT_MESSAGE,
    build_draft,
    commit_draft,
    missing_fields,
    refresh_notifications,
)
from db import dao
from logic.classify import known_categories
from logic.money import MAX_AMOUNT_YUAN, cents_to_yuan, yuan_to_cents
from logic.query_parser import CATEGORY_ALIASES

router = APIRouter(prefix="/agent", tags=["agent"])

# ---------------------------------------------------------------- 意图词表
# 说明：这些词表只做"粗分流"，真正的理解仍由解析层负责；没有 Key 时也能工作，
# 有 Key 时可以在这里加一层模型分类（保留规则作为兜底）。
_OVER_REACH = ("套现", "网贷", "贷款", "借钱", "洗钱", "刷单", "代还", "信用卡套")
# 「设预算」中间常夹类别和金额（「给娱乐设 300 预算」），所以用正则而不是固定词
_BUDGET_SET_RE = re.compile(r"(?:(?:设|定|改)[^，。]{0,40}预算|预算\s*(?:设|定|改))")
_BUDGET_SHORT_RE = re.compile(r"预算\s*[-+]?\d[\d,.]*\s*(?:元|块钱?)?\s*[。！!]?$")
_BUDGET_MONTH_RE = re.compile(r"(?<!\d)(?:(\d{4})\s*年\s*)?(\d+)\s*月|下个月|下月|上个月|上月|这个月|本月")
_ALERT_HINTS = ("提醒", "预警", "超支", "快花完", "还剩多少预算", "预算还剩")
# 强查账词：命中即可判定为查账，即使句子里带金额
_QUERY_HINTS = (
    "多少", "几笔", "花在哪", "统计", "趋势", "环比", "比上个月", "比上月",
    "最多", "最少", "哪类", "哪天", "排行", "占比", "消费情况", "消费明细",
    "查一下", "查查", "查账", "账单", "钱花哪", "花哪",
)
# 弱查账词：单独出现且句子里带金额时仍按记账处理（「昨天消费 32 块」不是查账）
_QUERY_WEAK_HINTS = ("消费", "支出", "开销", "支出情况")
# 「最近 7 天 / 近 3 个月」里的数字是时间，不是金额
_RELATIVE_RANGE_RE = re.compile(r"(?:最近|近)\s*[零一二两三四五六七八九十\d]+\s*(?:天|周|星期|个月)")
_HAS_CURRENCY_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:元|块钱?|万|k|K)")


def _looks_like_spending_with_amount(text: str) -> bool:
    """区分「昨天消费 32 块」与「这周消费 / 最近 7 天消费」。

    弱查账词本身有歧义：带金额时是记账陈述；只带相对时间范围时不带金额，走查账。
    """
    if _HAS_CURRENCY_RE.search(text):
        return True
    if not re.search(r"\d", text):
        return False
    return not _RELATIVE_RANGE_RE.search(text)


class AgentRequest(BaseModel):
    """对话入参。`session_id` 与 /records/parse 共用同一套多轮上下文。"""

    message: str = Field(..., min_length=1, description="用户这一句")
    session_id: str | None = Field(None, description="多轮追问的会话标识")
    auto_commit: bool = Field(False, description="记账槽位齐全时是否直接入库（默认只出草稿）")


def _detect_intent(message: str) -> str:
    """粗分流：越界 → 预算 → 提醒 → 查账 → 记账。顺序即优先级。"""
    text = message or ""
    if any(word in text for word in _OVER_REACH):
        return "reject"
    if _BUDGET_SET_RE.search(text) or _BUDGET_SHORT_RE.search(text):
        return "budget"
    if any(word in text for word in _ALERT_HINTS):
        return "alert"
    if any(word in text for word in _QUERY_HINTS):
        return "query"
    if any(word in text for word in _QUERY_WEAK_HINTS):
        # 「这周消费」是查账；「昨天消费 32 块」是记账，别因为一个「消费」就抢走记账草稿
        return "record" if _looks_like_spending_with_amount(text) else "query"
    return "record"


def _extract_amount_yuan(text: str) -> float | None:
    """从「给餐饮设 500 预算」里抠出 500（元）。"""
    amounts = re.findall(r"(?:[-+]|负\s*)?\d+(?:\.\d+)?", text.replace(",", ""))
    if len(amounts) != 1:
        return None
    try:
        value = float(amounts[0])
    except ValueError:
        return None
    return value if value > 0 else None


def _extract_budget_category(text: str) -> str | None:
    """识别预算类别；没提类别就是总额预算。

    多个类别同时出现时按文本里最先出现的为准（「给打车和吃饭设 500」→ 交通），
    不能按词典顺序返回，否则同一句话会随词典顺序变化而静默设错类别。
    """
    best: tuple[int, int, str] | None = None
    for alias, canonical in CATEGORY_ALIASES.items():
        position = text.find(alias)
        if position < 0:
            continue
        candidate = (position, -len(alias), canonical)
        if best is None or candidate < best:
            best = candidate
    return best[2] if best else None


def _budget_reply(conn: Any, message: str) -> dict[str, Any]:
    """自然语言设预算：「给餐饮设 500 预算」→ 直接写库并回执。"""
    today = dt.date.today()
    month = today.strftime("%Y-%m")
    month_matches = list(_BUDGET_MONTH_RE.finditer(message))
    if len(month_matches) > 1:
        return {"intent": "budget", "reply": "请一次指定一个预算月份。", "draft": None, "table": []}
    if month_matches:
        month_match = month_matches[0]
        year, number = month_match.groups()
        if number:
            try:
                month = dt.date(int(year or today.year), int(number), 1).strftime("%Y-%m")
            except ValueError:
                return {"intent": "budget", "reply": "请提供有效的预算月份。", "draft": None, "table": []}
        elif month_match[0].startswith("下"):
            month = (today.replace(day=28) + dt.timedelta(days=4)).strftime("%Y-%m")
        elif month_match[0].startswith("上"):
            month = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    try:
        month = _check_month(month)
    except ApiError as exc:
        return {"intent": "budget", "reply": exc.message, "draft": None, "table": []}
    category = _extract_budget_category(message)
    amount = _extract_amount_yuan(_BUDGET_MONTH_RE.sub("", message))
    if amount is None or not 0.01 <= amount <= MAX_AMOUNT_YUAN:
        return {
            "intent": "budget",
            "reply": "要设多少呢？比如「给餐饮设 500 预算」或「这个月总预算 3000」。",
            "draft": None,
            "table": [],
        }

    dao.set_budget(
        conn,
        month=month,
        amount_cents=yuan_to_cents(amount),
        category=category,
        user_id=DEFAULT_USER_ID,
    )
    # 设完预算立刻重扫该月：已有支出可能当场就超支，不能等下一次 /alerts 轮询才出现
    refresh_notifications(conn, f"{month}-01", user_id=DEFAULT_USER_ID)
    name = category or "总预算"
    return {
        "intent": "budget",
        "reply": f"好，{month} 的{name}设成 ¥{amount:,.2f} 了。",
        "draft": None,
        "table": [],
        "slots": {"month": month, "category": category, "amount": amount},
    }


def _alert_reply(conn: Any) -> dict[str, Any]:
    """把当前未读提醒摘成一句话，附带结构化列表。"""
    items = dao.list_notifications(conn, unread_only=True, user_id=DEFAULT_USER_ID)
    if not items:
        return {
            "intent": "alert",
            "reply": "目前没有需要提醒你的，预算都还稳。",
            "draft": None,
            "table": [],
            "alerts": [],
        }
    titles = "；".join(item["title"] for item in items[:3])
    more = f"（还有 {len(items) - 3} 条）" if len(items) > 3 else ""
    return {
        "intent": "alert",
        "reply": f"有 {len(items)} 条提醒：{titles}{more}。",
        "draft": None,
        "table": [],
        "alerts": [
            {
                "id": item["id"],
                "type": item["type"],
                "level": item["level"],
                "title": item["title"],
                "message": item["message"],
            }
            for item in items
        ],
    }


def _query_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    """查账复用 /query 的同一套逻辑，避免两处口径分叉。"""
    payload = QuestionRequest(question=message, session_id=session_id)
    data = query_records(payload, conn)["data"]
    return {
        "intent": "query",
        "reply": data.get("answer_text") or "",
        "draft": None,
        "table": data.get("table") or [],
        "slots": data.get("slots") or {},
    }


@router.post("/chat", summary="统一对话入口（记账 / 查账 / 预算 / 提醒）")
def agent_chat(payload: AgentRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """一句话进来，先判意图，再路由到对应能力；返回统一的 `reply` + 结构化数据。"""
    message = payload.message.strip()
    intent = _detect_intent(message)

    if intent == "reject":
        return ok(
            {
                "intent": "reject",
                "reply": (
                    "借贷套现这类我不能帮你处理哦～记账、查账、设预算、看超支提醒都可以找我。"
                    if any(word in message for word in _OVER_REACH)
                    else REJECT_MESSAGE
                ),
                "draft": None,
                "table": [],
                "session_id": payload.session_id,
            }
        )

    if intent == "budget":
        body = _budget_reply(conn, message)

    elif intent == "alert":
        body = _alert_reply(conn)

    elif intent == "query":
        body = _query_reply(conn, message, payload.session_id)

    else:
        draft = build_draft(message, session_id=payload.session_id, conn=conn)
        body = {
            "intent": "reject" if draft.get("action") == "reject" else "record",
            "reply": draft.get("clarify_question") or "整理好了，确认一下就可以入库。",
            "draft": draft,
            "table": [],
            "record_id": None,
        }
        if payload.auto_commit and body["intent"] == "record" and not missing_fields(draft["fields"]):
            body["record_id"] = commit_draft(
                conn,
                draft["fields"],
                raw_text=message,
                source="text",
                user_id=DEFAULT_USER_ID,
                session_id=payload.session_id,
            )
            body["reply"] = "已经帮你记上了。"
            body["confirmed"] = 1

    body.setdefault("session_id", payload.session_id)
    return ok(body)


@router.get("/intents", summary="支持的能力清单（前端可据此渲染引导语）")
def list_intents() -> dict[str, Any]:
    """把"能干什么"暴露成数据，前端不必再硬编码词表。"""
    return ok(
        {
            "items": [
                {"intent": "record", "desc": "记一笔：「昨天打车 32 块」", "needs_session": True},
                {"intent": "query", "desc": "查账：「这个月餐饮花了多少」「比上个月多花多少」", "needs_session": False},
                {"intent": "budget", "desc": "设预算：「给餐饮设 500 预算」", "needs_session": False},
                {"intent": "alert", "desc": "看提醒：「有什么要提醒我的」", "needs_session": False},
                {"intent": "reject", "desc": "越界请求会被拒绝并引导回记账场景", "needs_session": False},
            ],
            "categories": known_categories(),
            "money_unit": "元",
            "note": "金额一律由后端以「元」返回；占比为 0~1 小数。",
        }
    )
