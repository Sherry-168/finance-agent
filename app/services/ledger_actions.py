"""图1 对话能力的业务编排：改账 / 撤销 / 退款关联 / AA 待收。

本模块只做「匹配候选 + 落库 + 重算」，不做意图分类（那是 routers.agent 的职责），
也不写 SQL 细节（走 db.dao）。所有金额入参统一用「元」，内部换算成分。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from app.core.config import DEFAULT_USER_ID
from app.services.draft import refresh_notifications
from db import dao
from logic.money import cents_to_yuan, yuan_to_cents

# 从「刚才那笔打车改成28元」里抠出商户线索：去掉金额、动作词、指代词，剩下的当关键词
_ACTION_STRIP = [
    "改成", "改为", "修改", "更正", "换成", "换为", "更新",
    "撤销", "撤回", "删掉", "删除", "不要这笔", "取消这笔", "恢复", "还原", "找回",
    "那笔", "这笔", "那条", "这条", "刚才", "刚刚", "最近", "上一笔", "最后一笔",
    "把", "一下", "的话", "了", "的", "元", "块", "块钱", "块",
]
_AMOUNT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:元|块钱?)?")


def target_clue(text: str) -> str:
    """从改账/撤销语句中提取商户/备注线索；没有则返回空串。"""
    clue = _AMOUNT_RE.sub("", text or "")
    for word in _ACTION_STRIP:
        clue = clue.replace(word, "")
    clue = clue.strip(" ，。,.!?！？、")
    return clue


def _merchant_matches(record: dict[str, Any], clue: str) -> bool:
    if not clue:
        return True
    hay = ((record.get("merchant") or "") + " " + (record.get("note") or "")).lower()
    return clue.lower() in hay


# ---------------------------------------------------------------- 候选匹配
def recent_expenses(
    conn, user_id: str = DEFAULT_USER_ID, limit: int = 5
) -> list[dict[str, Any]]:
    """最近 N 笔未删除的支出（改账/撤销的默认候选池）。"""
    return dao.query_records(conn, confirmed=1, direction="expense", page=1, size=limit, user_id=user_id)


def find_record_candidates(
    conn, text: str, user_id: str = DEFAULT_USER_ID, limit: int = 5
) -> list[dict[str, Any]]:
    """改账 / 撤销的候选匹配：有商户线索就按线索过滤，否则给最近 N 笔。"""
    pool = dao.query_records(conn, confirmed=1, direction="expense", page=1, size=max(limit * 2, 10), user_id=user_id)
    clue = target_clue(text)
    if clue:
        matched = [r for r in pool if _merchant_matches(r, clue)]
        if matched:
            return matched[:limit]
    return pool[:limit]


def find_refund_candidates(
    conn, month: str, user_id: str = DEFAULT_USER_ID, clue: str | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    """当月可关联退款的支出（direction=expense, deleted=0），可选按商户线索过滤。"""
    start = f"{month}-01"
    end = (dt.date.fromisoformat(start).replace(day=28) + dt.timedelta(days=4)).strftime("%Y-%m-01")
    pool = dao.query_records(conn, start=start, end=end, confirmed=1, direction="expense", page=1, size=50, user_id=user_id)
    if clue:
        matched = [r for r in pool if _merchant_matches(r, clue)]
        if matched:
            return matched[:limit]
    return pool[:limit]


def recent_deleted(
    conn, user_id: str = DEFAULT_USER_ID, limit: int = 5
) -> list[dict[str, Any]]:
    """最近软删除的记录（撤销后恢复的候选池）。"""
    rows = dao.query_records(conn, include_deleted=True, page=1, size=max(limit * 2, 10), user_id=user_id)
    return [r for r in rows if r.get("deleted") == 1][:limit]


# ---------------------------------------------------------------- 改账
def modify_record(
    conn, record_id: int, updates: dict[str, Any], user_id: str = DEFAULT_USER_ID
) -> dict[str, Any]:
    """按 id 更新指定字段。updates 用「元」给 amount，其余字段直传。返回更新后的记录。"""
    fields: dict[str, Any] = {}
    if "amount" in updates and updates["amount"] is not None:
        fields["amount_cents"] = yuan_to_cents(float(updates["amount"]))
    for key in ("category", "merchant", "occurred_at", "note", "status", "account"):
        if key in updates and updates[key] is not None:
            fields[key] = updates[key]
    dao.update_record(conn, record_id, fields, user_id=user_id)
    # 改金额/月份后重扫通知，避免预算/超支提示过期
    record = dao.get_record(conn, record_id, include_deleted=True, user_id=user_id)
    refresh_notifications(conn, (record.get("occurred_at") or dt.date.today().isoformat())[:10], user_id=user_id)
    return record


# ---------------------------------------------------------------- 撤销 / 恢复
def undo_record(conn, record_id: int, user_id: str = DEFAULT_USER_ID) -> bool:
    return dao.soft_delete_record(conn, record_id, user_id=user_id)


def restore_record_op(conn, record_id: int, user_id: str = DEFAULT_USER_ID) -> bool:
    return dao.restore_record(conn, record_id, user_id=user_id)


# ---------------------------------------------------------------- 退款关联
def create_refund(
    conn,
    original_id: int,
    amount_yuan: float,
    user_id: str = DEFAULT_USER_ID,
    occurred_at: str | None = None,
    note: str | None = None,
) -> int:
    """为一笔当月支出创建关联退款记录（direction=refund, refund_of=original_id）。

    跨月关联会抛 ValueError（产品决策：退款只关联当月消费）。
    """
    original = dao.get_record(conn, original_id, include_deleted=True, user_id=user_id)
    if original is None or original.get("user_id") != user_id:
        raise ValueError("找不到这笔消费，无法关联退款")
    if original.get("direction") != "expense" or original.get("deleted"):
        raise ValueError("只能对正常消费记录关联退款")
    occurred = occurred_at or dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    if (occurred or "")[:7] != (original.get("occurred_at") or "")[:7]:
        raise ValueError("退款只能关联当月的消费，跨月请直接记一笔支出调整")
    if not 0 < amount_yuan <= 10**7:
        raise ValueError("退款金额不合理")
    refund = dao.from_slot_json({
        "amount": amount_yuan,
        "category": original.get("category") or "购物",
        "merchant": original.get("merchant"),
        "occurred_at": occurred,
        "note": note or f"退款（关联 #{original_id}）",
        "direction": "refund",
        "status": "refunded",
        "refund_of": original_id,
    })
    refund["category"] = original.get("category") or "购物"
    return dao.add_record(conn, refund, user_id=user_id, confirmed=1)


# ---------------------------------------------------------------- AA 待收
def _aa_status(total: int, settled: int) -> str:
    if settled <= 0:
        return "open"
    if settled >= total:
        return "settled"
    return "partial"


def create_aa_expense(
    conn,
    total_yuan: float,
    my_share_yuan: float,
    user_id: str = DEFAULT_USER_ID,
    receivable_yuan: float | None = None,
    debtor: str | None = None,
    merchant: str | None = None,
    note: str | None = None,
    occurred_at: str | None = None,
) -> int:
    """创建一笔带 AA 字段的支出：总额 total，本人承担 my_share，待收 receivable。"""
    total_cents = yuan_to_cents(float(total_yuan))
    my_share_cents = yuan_to_cents(float(my_share_yuan))
    if receivable_yuan is None:
        receivable_cents = max(total_cents - my_share_cents, 0)
    else:
        receivable_cents = yuan_to_cents(float(receivable_yuan))
    record = dao.from_slot_json({
        "amount": total_yuan,
        "category": "其他",
        "merchant": merchant or "AA 垫付",
        "occurred_at": occurred_at or dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "note": note,
        "direction": "expense",
        "status": "completed",
        "aa_total_cents": total_cents,
        "aa_my_share_cents": my_share_cents,
        "aa_receivable_cents": receivable_cents,
        "aa_settled_cents": 0,
        "aa_debtor": debtor,
        "aa_status": "open" if receivable_cents > 0 else "settled",
    })
    return dao.add_record(conn, record, user_id=user_id, confirmed=1)


def mark_aa_expense(
    conn,
    record_id: int,
    my_share_yuan: float,
    user_id: str = DEFAULT_USER_ID,
    *,
    receivable_yuan: float | None = None,
    debtor: str | None = None,
) -> dict[str, Any]:
    """把一笔已存在的支出标记为 AA 垫付：用记录金额当总额，本人承担 my_share。"""
    record = dao.get_record(conn, record_id, include_deleted=True, user_id=user_id)
    if record is None or record.get("user_id") != user_id:
        raise ValueError("找不到这笔记录")
    if record.get("direction") != "expense" or record.get("deleted"):
        raise ValueError("只能给正常消费记录标记垫付")
    total_cents = int(record["amount_cents"])
    my_share_cents = yuan_to_cents(float(my_share_yuan))
    if my_share_cents > total_cents:
        raise ValueError("本人承担不能超过总额")
    receivable_cents = (
        yuan_to_cents(float(receivable_yuan)) if receivable_yuan is not None else max(total_cents - my_share_cents, 0)
    )
    dao.update_record(
        conn,
        record_id,
        {
            "aa_total_cents": total_cents,
            "aa_my_share_cents": my_share_cents,
            "aa_receivable_cents": receivable_cents,
            "aa_settled_cents": 0,
            "aa_debtor": debtor,
            "aa_status": "open" if receivable_cents > 0 else "settled",
        },
        user_id=user_id,
    )
    return dao.get_record(conn, record_id, include_deleted=True, user_id=user_id)


def aa_settle(conn, record_id: int, amount_yuan: float, user_id: str = DEFAULT_USER_ID) -> dict[str, Any]:
    """对一笔 AA 记录登记收款：aa_settled 累加，更新状态 open→partial→settled。"""
    record = dao.get_record(conn, record_id, include_deleted=True, user_id=user_id)
    if record is None or record.get("user_id") != user_id:
        raise ValueError("找不到这笔 AA 记录")
    add_cents = yuan_to_cents(float(amount_yuan))
    if add_cents <= 0:
        raise ValueError("收款金额需大于 0")
    receivable = int(record.get("aa_receivable_cents") or 0)
    settled = int(record.get("aa_settled_cents") or 0)
    new_settled = min(settled + add_cents, receivable)
    dao.update_record(conn, record_id, {
        "aa_settled_cents": new_settled,
        "aa_status": _aa_status(receivable, new_settled),
    }, user_id=user_id)
    updated = dao.get_record(conn, record_id, include_deleted=True, user_id=user_id)
    return updated


def aa_receivable_balance(conn, user_id: str = DEFAULT_USER_ID) -> int:
    """所有未结清 AA 的待收余额（分）= Σ(aa_receivable - aa_settled)。"""
    rows = dao.query_records(conn, include_deleted=True, page=1, size=500, user_id=user_id)
    total = 0
    for r in rows:
        if r.get("deleted"):
            continue
        if int(r.get("aa_receivable_cents") or 0) <= 0:
            continue
        total += max(int(r.get("aa_receivable_cents") or 0) - int(r.get("aa_settled_cents") or 0), 0)
    return total


def aa_open_records(conn, user_id: str = DEFAULT_USER_ID, limit: int = 10) -> list[dict[str, Any]]:
    rows = dao.query_records(conn, include_deleted=True, page=1, size=200, user_id=user_id)
    open_rows = [
        r for r in rows
        if not r.get("deleted")
        and int(r.get("aa_receivable_cents") or 0) > int(r.get("aa_settled_cents") or 0)
    ]
    return open_rows[:limit]


# ---------------------------------------------------------------- 对话待确认动作（同进程内存，重启丢失，演示可用）
_PENDING: dict[str, dict[str, Any]] = {}


def set_pending(session_id: str | None, action: dict[str, Any]) -> None:
    _PENDING[session_id or "default"] = action


def get_pending(session_id: str | None) -> dict[str, Any] | None:
    return _PENDING.get(session_id or "default")


def clear_pending(session_id: str | None) -> None:
    _PENDING.pop(session_id or "default", None)
