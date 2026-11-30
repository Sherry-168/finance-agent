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
from app.core.response import ok
from app.routers.query import QuestionRequest, query_records
from app.services.draft import REJECT_MESSAGE, build_draft, commit_draft, missing_fields
from db import dao
from logic.classify import known_categories
from logic.money import cents_to_yuan, yuan_to_cents

router = APIRouter(prefix="/agent", tags=["agent"])

# ---------------------------------------------------------------- 意图词表
# 说明：这些词表只做"粗分流"，真正的理解仍由解析层负责；没有 Key 时也能工作，
# 有 Key 时可以在这里加一层模型分类（保留规则作为兜底）。
_OVER_REACH = ("套现", "网贷", "贷款", "借钱", "洗钱", "刷单", "代还", "信用卡套")
# 「设预算」中间常夹类别和金额（「给娱乐设 300 预算」），所以用正则而不是固定词
_BUDGET_SET_RE = re.compile(r"(?:(?:设|设置|定|改)[^，。,.]{0,10}预算|预算[^，。,.]{0,10}(?:设|定|改为|改成))")
_ALERT_HINTS = ("提醒", "预警", "超支", "快花完", "还剩多少预算", "预算还剩")
_QUERY_HINTS = (
    "多少", "几笔", "花了", "花在", "支出", "统计", "趋势", "环比", "比上个月", "比上月",
    "最多", "最少", "哪类", "哪天", "排行", "占比", "消费情况", "查一下", "查查",
)
_CATEGORY_ALIAS = {
    "吃饭": "餐饮", "餐饮": "餐饮", "外卖": "餐饮",
    "打车": "交通", "交通": "交通", "地铁": "交通",
    "购物": "购物", "网购": "购物", "买东西": "购物",
    "房租": "居住", "居住": "居住", "水电": "居住",
    "娱乐": "娱乐", "电影": "娱乐",
    "医疗": "医疗", "看病": "医疗", "买药": "医疗",
    "教育": "教育", "学习": "教育", "培训": "教育",
}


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
    if _BUDGET_SET_RE.search(text):
        return "budget"
    if any(word in text for word in _ALERT_HINTS):
        return "alert"
    if any(word in text for word in _QUERY_HINTS):
        return "query"
    return "record"


def _extract_amount_yuan(text: str) -> float | None:
    """从「给餐饮设 500 预算」里抠出 500（元）。"""
    mch = re.search(r"(\d+(?:\.\d+)?)", text.replace(",", ""))
    if not mch:
        return None
    try:
        value = float(mch.group(1))
    except ValueError:
        return None
    return value if value > 0 else None


def _extract_budget_category(text: str) -> str | None:
    """识别预算类别；没提类别就是总额预算。"""
    for alias, canonical in _CATEGORY_ALIAS.items():
        if alias in text:
            return canonical
    return None


def _budget_reply(conn: Any, message: str) -> dict[str, Any]:
    """自然语言设预算：「给餐饮设 500 预算」→ 直接写库并回执。"""
    month = dt.date.today().strftime("%Y-%m")
    category = _extract_budget_category(message)
    amount = _extract_amount_yuan(message)
    if amount is None:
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
            "intent": "record",
            "reply": draft.get("clarify_question") or "整理好了，确认一下就可以入库。",
            "draft": draft,
            "table": [],
            "record_id": None,
        }
        if payload.auto_commit and not missing_fields(draft["fields"]):
            body["record_id"] = commit_draft(
                conn, draft["fields"], raw_text=message, source="text", user_id=DEFAULT_USER_ID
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
