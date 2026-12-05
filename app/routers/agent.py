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
from app.services import ledger_actions as ops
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

# --- 图1 新增意图：撤销 / 改账 / 退款 / AA(含收款) / 模板。优先级高于查账与记账 ---
_UNDO_RE = re.compile(r"撤销|撤回|删掉|删除掉|不要这笔|取消这笔|恢复|还原|找回这笔|找回刚才")
_MODIFY_RE = re.compile(r"改(?:成|为)|修改|更正|换(?:成|为)|更新(?:一下)?")
_REFUND_RE = re.compile(r"退款|退了|退回|退还|退钱|退回到账|报销到账")
_SETTLE_HINTS = ("收到", "收了", "收回", "回款", "到账")
_AA_RE = re.compile(
    r"垫了|垫付|我垫|AA|aa|分摊|平摊|一人一半|各出(?:一半)?|我承担|承担|待收|我出\s*\d"
)
_TEMPLATE_RE = re.compile(r"模板|常用账目|一键记|常用记账")
# 改账字段抽取：金额/类别/商户/备注/日期 的「改成 X」
_MODIFY_FIELD_RES = {
    "amount": re.compile(r"(?:金额|钱|价格)\s*(?:改成|改为|是|为)?\s*(\d+(?:\.\d+)?)"),
    "category": re.compile(r"(?:类别|分类)\s*(?:改成|改为|是|为)?\s*([^\s，。,.]+)"),
    "merchant": re.compile(r"(?:商户|商家|店名)\s*(?:改成|改为|是|为)?\s*([^\s，。,.]+)"),
    "note": re.compile(r"(?:备注|说明|标签)\s*(?:改成|改为|是|为)?\s*([^，。,.]+)"),
}
_CONFIRM_RE = re.compile(r"确认|好的|对的?|是的?|行|ok|嗯|保存", re.IGNORECASE)
_CANCEL_RE = re.compile(r"^\s*(取消|算了|不弄了|不用了|别改了|不退了)")
_AUTO_UNDO_HINTS = ("刚才", "刚刚", "最近", "上一笔", "最后一笔", "那笔")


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
    """粗分流：越界 → 撤销 → 改账 → 退款 → 收款 → AA → 模板 → 预算 → 提醒 → 查账 → 记账。

    顺序即优先级：动作类意图（改/撤/退/AA）必须在查账/记账之前判定，否则「退了100」
    会被当成一笔普通记账。
    """
    text = message or ""
    if any(word in text for word in _OVER_REACH):
        return "reject"
    if _UNDO_RE.search(text):
        return "undo"
    if _MODIFY_RE.search(text):
        return "modify"
    if _REFUND_RE.search(text):
        return "refund"
    if any(hint in text for hint in _SETTLE_HINTS) and re.search(r"\d", text):
        return "settle"
    if _AA_RE.search(text):
        return "aa"
    if _TEMPLATE_RE.search(text):
        return "template"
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


# ---------------------------------------------------------------- 图1 新意图：候选匹配 + 槽位抽取 + 回复编排


def _amount_of(d: dict[str, Any]) -> float:
    if d.get("amount") is not None:
        return float(d["amount"])
    return cents_to_yuan(int(d.get("amount_cents") or 0))


def _brief(d: dict[str, Any]) -> str:
    merchant = d.get("merchant") or "（无商户）"
    when = (d.get("occurred_at") or "")[:16]
    return f"#{d.get('id')} {merchant} ¥{_amount_of(d)} {when}"


def _brief_dict(r: Any) -> dict[str, Any]:
    rcv = int(r["aa_receivable_cents"] or 0) if isinstance(r, dict) else 0
    return {
        "id": r.get("id"),
        "amount": cents_to_yuan(int(r.get("amount_cents") or 0)),
        "category": r.get("category"),
        "merchant": r.get("merchant"),
        "occurred_at": r.get("occurred_at"),
        "direction": r.get("direction") or "expense",
        "note": r.get("note"),
        "aa_receivable": cents_to_yuan(rcv) if rcv else None,
        "aa_settled": cents_to_yuan(int(r.get("aa_settled_cents") or 0)) if rcv else None,
        "deleted": bool(r.get("deleted")),
    }


def _extract_modify_updates(text: str) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for field, rx in _MODIFY_FIELD_RES.items():
        m = rx.search(text)
        if m:
            updates[field] = m.group(1).strip()
    if "amount" not in updates:
        amt = _extract_amount_yuan(text)
        if amt is not None:
            updates["amount"] = amt
    return updates


def _parse_selection(text: str) -> int | None:
    m = re.search(r"第\s*(\d+)\s*笔", text or "")
    if m:
        return int(m.group(1))
    if re.fullmatch(r"\s*\d+\s*", text or ""):
        return int(text.strip())
    return None


def _diff_text(before: dict[str, Any], updates: dict[str, Any]) -> str:
    bits = []
    if "amount" in updates:
        bits.append(f"金额 ¥{before.get('amount')} → ¥{updates['amount']}")
    if "category" in updates:
        bits.append(f"类别 → {updates['category']}")
    if "merchant" in updates:
        bits.append(f"商户 → {updates['merchant']}")
    if "note" in updates:
        bits.append(f"备注 → {updates['note']}")
    return "打算改成：" + "、".join(bits) + "。" if bits else ""


def _extract_aa_slots(text: str) -> dict[str, Any]:
    """我垫了120承担40待收80 / 我垫120我出40 / AA 120一人一半。"""
    m_total = re.search(r"(?:垫(?:了|付)?|总额|一共|总计|花了|共)\s*(\d+(?:\.\d+)?)", text)
    m_share = re.search(r"(?:承担|我出|我付|本人承担|自己出)\s*(\d+(?:\.\d+)?)", text)
    m_recv = re.search(r"待收\s*(\d+(?:\.\d+)?)", text)
    total = float(m_total.group(1)) if m_total else None
    my_share = float(m_share.group(1)) if m_share else None
    receivable = float(m_recv.group(1)) if m_recv else None
    if total is None:
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))]
        if nums:
            total = nums[0]
    if my_share is None and total is not None and re.search(r"一人一半|平摊|各出一半|AA|aa", text):
        my_share = round(total / 2, 2)
    if receivable is None and total is not None and my_share is not None:
        receivable = round(total - my_share, 2)
    debtor_m = re.search(r"([^\s，。,.]{1,8}?)(?:欠|还我|转给我)", text)
    debtor = debtor_m.group(1).strip() if debtor_m else None
    return {"total": total, "my_share": my_share, "receivable": receivable, "debtor": debtor}


def modify_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    updates = _extract_modify_updates(message)
    candidates = [_brief_dict(r) for r in ops.find_record_candidates(conn, message, DEFAULT_USER_ID)]
    if not candidates:
        return {"intent": "modify", "reply": "没找到可以改的消费记录，先记一笔或换个说法试试。",
                "candidates": [], "updates": updates}
    if len(candidates) == 1:
        ops.set_pending(session_id, {"action": "modify_confirm", "record_id": candidates[0]["id"], "updates": updates})
        diff = _diff_text(candidates[0], updates) or "你想改哪个字段？（金额/类别/商户/备注）"
        return {"intent": "modify", "reply": f"找到这一笔：{_brief(candidates[0])}。{diff}回复「确认」保存。",
                "candidates": candidates, "updates": updates, "pending_action": "modify_confirm"}
    ops.set_pending(session_id, {"action": "modify_select", "candidates": [c["id"] for c in candidates], "updates": updates})
    listing = "\n".join(f"{i + 1}. {_brief(c)}" for i, c in enumerate(candidates))
    return {"intent": "modify", "reply": f"找到 {len(candidates)} 笔，回复序号选一笔（如「第2笔」）：\n{listing}",
            "candidates": candidates, "updates": updates, "pending_action": "modify_select"}


def undo_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    restore_mode = bool(re.search(r"恢复|还原|找回", message))
    pool = ops.recent_deleted(conn, DEFAULT_USER_ID) if restore_mode else ops.find_record_candidates(conn, message, DEFAULT_USER_ID)
    candidates = [_brief_dict(r) for r in pool]
    if not candidates:
        return {"intent": "undo", "reply": "没有已撤销的记录可恢复。" if restore_mode else "没有可撤销的消费记录。",
                "candidates": []}
    if len(candidates) == 1:
        rid = candidates[0]["id"]
        if restore_mode:
            ok_flag = ops.restore_record_op(conn, rid, DEFAULT_USER_ID)
            reply = "已恢复，重新计入明细与统计。" if ok_flag else "恢复失败，可能已经恢复过了。"
        else:
            ok_flag = ops.undo_record(conn, rid, DEFAULT_USER_ID)
            reply = "已撤销这笔（同一会话内回复『恢复』可以找回来）。" if ok_flag else "撤销失败。"
            when = (candidates[0].get("occurred_at") or "")[:10]
            if when:
                refresh_notifications(conn, when, user_id=DEFAULT_USER_ID)
        return {"intent": "undo", "reply": reply, "candidates": [candidates[0]], "record_id": rid, "confirmed": 1}
    ops.set_pending(session_id, {"action": "undo_select", "candidates": [c["id"] for c in candidates], "restore": restore_mode})
    listing = "\n".join(f"{i + 1}. {_brief(c)}" for i, c in enumerate(candidates))
    return {"intent": "undo", "reply": f"找到 {len(candidates)} 笔，回复序号选一笔：\n{listing}",
            "candidates": candidates, "pending_action": "undo_select"}


def refund_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    amount = _extract_amount_yuan(message)
    month = dt.date.today().strftime("%Y-%m")
    clue = ops.target_clue(message)
    candidates = [_brief_dict(r) for r in ops.find_refund_candidates(conn, month, DEFAULT_USER_ID, clue=clue)]
    if amount is None:
        return {"intent": "refund", "reply": "要退多少呢？比如「退了100」或「淘宝那笔退了100」。", "candidates": candidates}
    if not candidates:
        return {"intent": "refund", "reply": f"{month} 还没有可关联退款的消费记录。", "candidates": []}
    if len(candidates) == 1:
        ops.set_pending(session_id, {"action": "refund_confirm", "record_id": candidates[0]["id"], "amount": amount})
        return {"intent": "refund",
                "reply": f"找到原消费：{_brief(candidates[0])}。将登记退款 ¥{amount}（仅可关联当月消费）。回复「确认」保存。",
                "candidates": candidates, "pending_action": "refund_confirm"}
    ops.set_pending(session_id, {"action": "refund_select", "candidates": [c["id"] for c in candidates], "amount": amount})
    listing = "\n".join(f"{i + 1}. {_brief(c)}" for i, c in enumerate(candidates))
    return {"intent": "refund", "reply": f"找到 {len(candidates)} 笔当月消费，回复序号选要退的原账：\n{listing}",
            "candidates": candidates, "pending_action": "refund_select"}


def aa_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    slots = _extract_aa_slots(message)
    if not slots["total"] or slots["my_share"] is None:
        return {"intent": "aa",
                "reply": "可以这样说：「我垫了120承担40」（总额120，我承担40，待收80）或「AA 120一人一半」。",
                "candidates": [], "slots": slots}
    receivable = slots["receivable"] if slots["receivable"] is not None else round(slots["total"] - slots["my_share"], 2)
    rid = ops.create_aa_expense(
        conn, slots["total"], slots["my_share"], DEFAULT_USER_ID,
        receivable_yuan=receivable, debtor=slots["debtor"],
        merchant="AA 垫付", note=message, occurred_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
    )
    balance = ops.aa_receivable_balance(conn, DEFAULT_USER_ID)
    return {"intent": "aa",
            "reply": f"已记一笔 AA 垫付：总额 ¥{slots['total']}，你承担 ¥{slots['my_share']}，待收 ¥{receivable}。当前累计待收 ¥{cents_to_yuan(balance)}。收到钱时说「收到{receivable:g}」即可核销。",
            "record_id": rid, "confirmed": 1, "slots": slots}


def settle_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    amount = _extract_amount_yuan(message)
    if amount is None:
        return {"intent": "settle", "reply": "收到多少？比如「收到80」。", "candidates": []}
    open_rows = ops.aa_open_records(conn, DEFAULT_USER_ID)
    candidates = [_brief_dict(r) for r in open_rows]
    if not candidates:
        return {"intent": "settle", "reply": "目前没有待收的 AA 款项。", "candidates": []}
    if len(candidates) == 1:
        updated = ops.aa_settle(conn, candidates[0]["id"], amount, DEFAULT_USER_ID)
        bal = ops.aa_receivable_balance(conn, DEFAULT_USER_ID)
        status = "已结清" if updated.get("aa_status") == "settled" else "部分核销"
        return {"intent": "settle",
                "reply": f"已核销收款 ¥{amount}（{status}）。当前累计待收 ¥{cents_to_yuan(bal)}。",
                "record_id": candidates[0]["id"], "confirmed": 1}
    ops.set_pending(session_id, {"action": "settle_select", "candidates": [c["id"] for c in candidates], "amount": amount})
    listing = "\n".join(f"{i + 1}. {_brief(c)} 待收¥{c.get('aa_receivable')}" for i, c in enumerate(candidates))
    return {"intent": "settle", "reply": f"有多笔待收，回复序号核销哪一笔：\n{listing}",
            "candidates": candidates, "pending_action": "settle_select"}


def _parse_template_create(text: str) -> dict[str, Any] | None:
    """「存个模板 咖啡25 餐饮」/「保存模板 地铁4 交通」→ {name, amount, category}。"""
    if not re.search(r"(存|保存|新建|添加|记(?:个|一)?|收藏).{0,4}模板", text):
        return None
    amount = _extract_amount_yuan(text)
    if amount is None:
        return None
    category = next((c for c in known_categories() if c in text), None) or "其他"
    s = text
    s = re.sub(r"(存|保存|新建|添加|记个|记一个|收藏).{0,4}模板", " ", s)
    s = re.sub(r"\d+(?:\.\d+)?", " ", s)
    s = s.replace(category, " ")
    s = re.sub(r"[，。,.!?！？、\s]+", " ", s).strip()
    name = (s.split(" ")[0] if s else "常用账目")[:20]
    return {"name": name, "amount": amount, "category": category}


def template_reply(conn: Any, message: str, session_id: str | None) -> dict[str, Any]:
    created = _parse_template_create(message)
    if created:
        tid = dao.add_template(
            conn, name=created["name"], category=created["category"],
            amount_cents=yuan_to_cents(created["amount"]), user_id=DEFAULT_USER_ID,
        )
        return {
            "intent": "template", "confirmed": 1, "template_id": tid,
            "reply": (f"已存模板「{created['name']}」¥{created['amount']}（{created['category']}）。"
                      "在输入框上方的「常用模板」下拉里选中它，点「用模板记一笔」即可快速生成草稿。"),
        }

    items = dao.list_templates(conn, user_id=DEFAULT_USER_ID)
    templates = [{"id": t["id"], "name": t.get("name"), "category": t.get("category"),
                  "amount": cents_to_yuan(int(t.get("amount_cents") or 0))} for t in items]
    if items:
        reply = "已有这些模板，在输入框上方「常用模板」下拉选中后点「用模板记一笔」即可。也可以说「存个模板 咖啡25 餐饮」新增。"
    else:
        reply = "还没有模板。说「存个模板 咖啡25 餐饮」就能存一条，之后在输入框上方的「常用模板」下拉里快速记账。"
    return {"intent": "template", "reply": reply, "templates": templates}


def _execute_pending(conn: Any, session_id: str | None, pending: dict[str, Any]) -> dict[str, Any] | None:
    action = pending["action"]
    if action == "modify_confirm":
        rec = ops.modify_record(conn, pending["record_id"], pending.get("updates") or {}, DEFAULT_USER_ID)
        ops.clear_pending(session_id)
        return {"intent": "modify", "reply": "已帮你改好了，统计也同步更新了。",
                "record_id": rec["id"], "record": _brief_dict(rec), "confirmed": 1}
    if action == "refund_confirm":
        try:
            rid = ops.create_refund(conn, pending["record_id"], pending["amount"], DEFAULT_USER_ID)
        except ValueError as exc:
            ops.clear_pending(session_id)
            return {"intent": "refund", "reply": str(exc), "candidates": []}
        ops.clear_pending(session_id)
        refresh_notifications(conn, dt.date.today().strftime("%Y-%m-%d"), user_id=DEFAULT_USER_ID)
        return {"intent": "refund", "reply": f"已登记退款 ¥{pending['amount']}，已关联原消费，净支出会相应减少。",
                "record_id": rid, "confirmed": 1}
    return None


def _handle_pending_reply(conn: Any, message: str, session_id: str | None, pending: dict[str, Any]) -> dict[str, Any] | None:
    """用户对一个待确认动作的回复：确认 / 选序号 / 取消；不匹配则返回 None 走正常意图。"""
    action = pending.get("action")
    if _CANCEL_RE.search(message):
        ops.clear_pending(session_id)
        return {"intent": pending.get("intent") or "record", "reply": "好，已取消这次操作。", "candidates": []}
    if action in ("modify_confirm", "refund_confirm"):
        if _CONFIRM_RE.search(message):
            return _execute_pending(conn, session_id, pending)
        if action == "modify_confirm":
            updates = _extract_modify_updates(message)
            if updates:
                pending["updates"].update(updates)
                ops.set_pending(session_id, pending)
                rec = dao.get_record(conn, pending["record_id"], include_deleted=True)
                return {"intent": "modify",
                        "reply": f"已更新修改内容。{_diff_text(_brief_dict(rec), pending['updates'])}回复「确认」保存。",
                        "updates": pending["updates"]}
        return None
    if action in ("modify_select", "refund_select", "undo_select", "settle_select"):
        idx = _parse_selection(message)
        if idx is None:
            return None
        ids = pending.get("candidates") or []
        if not (1 <= idx <= len(ids)):
            return {"intent": pending.get("intent") or "record", "reply": f"序号超出范围，共 {len(ids)} 笔。", "candidates": []}
        chosen_id = ids[idx - 1]
        if action == "modify_select":
            rec = dao.get_record(conn, chosen_id, include_deleted=True)
            ops.set_pending(session_id, {"action": "modify_confirm", "record_id": chosen_id, "updates": pending.get("updates") or {}})
            b = _brief_dict(rec)
            return {"intent": "modify",
                    "reply": f"已选：{_brief(b)}。{_diff_text(b, pending.get('updates') or {}) or '你想改哪个字段？'}回复「确认」保存。",
                    "candidates": [b], "pending_action": "modify_confirm"}
        if action == "refund_select":
            rec = dao.get_record(conn, chosen_id, include_deleted=True)
            ops.set_pending(session_id, {"action": "refund_confirm", "record_id": chosen_id, "amount": pending["amount"]})
            b = _brief_dict(rec)
            return {"intent": "refund",
                    "reply": f"已选原账：{_brief(b)}。将登记退款 ¥{pending['amount']}。回复「确认」保存。",
                    "candidates": [b], "pending_action": "refund_confirm"}
        if action == "undo_select":
            if pending.get("restore"):
                ops.restore_record_op(conn, chosen_id, DEFAULT_USER_ID)
                reply = "已恢复，重新计入明细与统计。"
            else:
                ops.undo_record(conn, chosen_id, DEFAULT_USER_ID)
                reply = "已撤销这笔（同会话回复『恢复』可找回）。"
            ops.clear_pending(session_id)
            return {"intent": "undo", "reply": reply, "record_id": chosen_id, "confirmed": 1}
        if action == "settle_select":
            ops.aa_settle(conn, chosen_id, pending["amount"], DEFAULT_USER_ID)
            bal = ops.aa_receivable_balance(conn, DEFAULT_USER_ID)
            ops.clear_pending(session_id)
            return {"intent": "settle", "reply": f"已核销收款 ¥{pending['amount']}。当前累计待收 ¥{cents_to_yuan(bal)}。",
                    "record_id": chosen_id, "confirmed": 1}
    return None


@router.post("/chat", summary="统一对话入口（记账 / 查账 / 预算 / 提醒）")
def agent_chat(payload: AgentRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """一句话进来，先判意图，再路由到对应能力；返回统一的 `reply` + 结构化数据。"""
    message = payload.message.strip()
    sid = payload.session_id

    pending = ops.get_pending(sid)
    if pending:
        handled = _handle_pending_reply(conn, message, sid, pending)
        if handled is not None:
            handled.setdefault("session_id", sid)
            return ok(handled)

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

    if intent == "modify":
        body = modify_reply(conn, message, sid)

    elif intent == "undo":
        body = undo_reply(conn, message, sid)

    elif intent == "refund":
        body = refund_reply(conn, message, sid)

    elif intent == "settle":
        body = settle_reply(conn, message, sid)

    elif intent == "aa":
        body = aa_reply(conn, message, sid)

    elif intent == "template":
        body = template_reply(conn, message, sid)

    elif intent == "budget":
        body = _budget_reply(conn, message)

    elif intent == "alert":
        body = _alert_reply(conn)

    elif intent == "query":
        body = _query_reply(conn, message, sid)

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
