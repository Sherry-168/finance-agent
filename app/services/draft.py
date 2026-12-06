"""草稿服务：解析 → 草稿结构 → 确认入库，供 text / ocr / voice 三条链路复用。

为什么单独抽一层
----------------
第二周新增 `/voice` 与真正的 `/records/ocr` 后，三条链路都要回答同样的问题：
「槽位齐不齐？不齐该反问哪句？缺失字段是什么？确认卡怎么渲染？」
把这段契约拼装收在一处，路由只负责取输入与落库，避免三份实现慢慢跑偏。

多轮追问（第二周补，agent 与"表单"的分界线）
--------------------------------------------
`session_id` 之前只是收下再回显，`sessions` 表也没有任何读写——所谓"多轮"其实是假的：
用户回一句「32 块」，后端只看这一句，不知道在补哪一笔。现在：

1. 草稿槽位不全时，把已抽到的槽位按 `session_id` 存进 `sessions`；
2. 同一会话的下一句输入先按「补充」处理（**不做非记账拒绝**），与上一轮合并；
3. 补齐后清空会话，避免串到下一笔；
4. 超过 `SESSION_TTL_MINUTES` 的残留上下文自动丢弃；
5. 用户说「算了 / 取消」直接清空。

结构仍对齐 docs/api.md §2.1，前端不需要改（它本来就在传同一个 `session_id`）。
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from app.adapters.parser import dotted_date_reply, parse_text
from app.core.config import DEFAULT_USER_ID
from db import dao

# 槽位齐全的最低要求：缺任一项都不能直接入库，必须先反问
REQUIRED_FIELDS = ("amount", "category", "occurred_at")

# 反问文案按「最缺的那个」优先问，与前端确认卡的渲染顺序一致
_CLARIFY = {
    "amount": "这笔大概花了多少钱？",
    "occurred_at": "这是哪天花的呀？（例如：昨天、11 月 14 日或 11.14）",
    "category": "这笔算哪个类别呢？（餐饮 / 交通 / 购物 / 居住 / 娱乐 / 医疗 / 教育 / 其他）",
}

REJECT_MESSAGE = "我只能帮你记一笔支出哦～比如「昨天打车 32 块」，换个说法试试？"

# 未完成草稿在会话里的存活时间：隔太久再回一句，多半是新的一笔，不要瞎拼
SESSION_TTL_MINUTES = 60

# 用户中途放弃这笔账的口语表达（命中即清空上下文）
_CANCEL_WORDS = ("算了", "不记了", "取消", "不用记", "先不记", "不记这笔")

CANCEL_MESSAGE = "好的，这笔先不记了～想记的时候再跟我说一句就行。"


def next_draft_id() -> str:
    """每张草稿独立生成确认键，重试时由调用方原样传回。"""
    return f"d_{uuid.uuid4().hex}"


def empty_fields() -> dict[str, Any]:
    """槽位全空的标准结构（v2 增量带方向 / 状态 / 账户，缺省为 None 即支出）。"""
    return {
        "amount": None, "category": None, "merchant": None, "occurred_at": None, "note": None,
        "direction": None, "status": None, "account": None,
    }


# 触发「不确定账单提醒」的状态 / 方向：命中则降置信度并给一句确认提示（AC-3）。
UNCERTAIN_STATUSES = {"pending", "refunded", "cancelled", "unknown"}
UNCERTAIN_DIRECTIONS = {"refund", "transfer"}
_DIRECTION_LABELS = {"expense": "支出", "income": "收入", "refund": "退款", "transfer": "转账"}
_STATUS_LABELS = {
    "pending": "待使用/待处理", "refunded": "已退款", "cancelled": "已取消", "unknown": "状态未知",
}
_DIRECTION_META_CATEGORY = {"income": "收入", "refund": "退款", "transfer": "转账"}


def notice_for_fields(fields: dict[str, Any]) -> str | None:
    """状态不确定或为退款/转账时，返回一句提醒文案；否则 None。"""
    status = fields.get("status")
    direction = fields.get("direction") or "expense"
    bits = []
    if status in UNCERTAIN_STATUSES:
        bits.append(f"这笔状态为「{_STATUS_LABELS.get(status, status)}」")
    if direction in UNCERTAIN_DIRECTIONS:
        bits.append(f"这是一笔{_DIRECTION_LABELS.get(direction, direction)}")
    return "、".join(bits) + "，请确认是否按此入账。" if bits else None


def missing_fields(fields: dict[str, Any]) -> list[str]:
    """返回缺失的必填槽位（保持 REQUIRED_FIELDS 的固定顺序）。"""
    return [key for key in REQUIRED_FIELDS if not fields.get(key)]


def build_draft_from_fields(
    fields: dict[str, Any],
    *,
    confidence: float | None = None,
    draft_id: str | None = None,
) -> dict[str, Any]:
    """把归一化后的槽位包装成契约草稿（用于多笔拆单，每笔一张确认卡）。"""
    missing = missing_fields(fields)
    clarify = _CLARIFY[missing[0]] if missing else None
    notice = notice_for_fields(fields)
    base_conf = confidence if confidence is not None else (0.62 if clarify else 0.9)
    # 不确定账单（待使用/退款/转账等）降置信度到 0.55 以下，前端据此高亮提醒确认
    if notice:
        base_conf = min(base_conf, 0.55)
    return {
        "draft_id": draft_id or next_draft_id(),
        "fields": {key: fields.get(key) for key in empty_fields()},
        "confidence": base_conf,
        "missing_fields": missing,
        "clarify_question": clarify,
        "notice": notice,
    }


def _pending_fields(conn: Any, session_id: str | None) -> dict[str, Any] | None:
    """取该会话未完成的草稿槽位；过期或结构异常一律当作没有。"""
    if conn is None or not session_id:
        return None
    context = dao.load_session(conn, session_id)
    if not context:
        return None

    updated_at = context.get("_updated_at")
    if updated_at:
        try:
            stamp = dt.datetime.strptime(str(updated_at), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            stamp = None
        if stamp is not None and dt.datetime.now() - stamp > dt.timedelta(minutes=SESSION_TTL_MINUTES):
            dao.clear_session(conn, session_id)
            return None

    fields = {key: context.get(key) for key in empty_fields()}
    return fields if missing_fields(fields) else None


def _remember(conn: Any, session_id: str | None, fields: dict[str, Any]) -> None:
    """记下未完成的草稿，供下一轮补充。"""
    if conn is None or not session_id:
        return
    dao.save_session(conn, session_id, {key: fields.get(key) for key in empty_fields()})


def _forget(conn: Any, session_id: str | None) -> None:
    if conn is not None and session_id:
        dao.clear_session(conn, session_id)


def build_draft(
    text: str,
    *,
    session_id: str | None = None,
    conn: Any = None,
) -> dict[str, Any]:
    """把一句话解析成草稿（**不入库**），并按会话完成多轮补全。

    非记账输入（灌水 / 写诗 / 套现网贷等越界请求）不会生成空白确认卡，
    而是返回 `action=reject` 与一句引导文案，由前端直接渲染成 AI 气泡。
    但如果这个会话里还有一笔"问到一半"的账，本次输入按补充处理——
    否则用户只回「昨天」两个字就会被判成灌水，多轮根本走不下去。
    """
    content = (text or "").strip()

    if any(word in content for word in _CANCEL_WORDS):
        _forget(conn, session_id)
        data = build_draft_from_fields(empty_fields(), confidence=0.0)
        data.update({"missing_fields": [], "clarify_question": CANCEL_MESSAGE, "action": "reject"})
        return data

    pending = _pending_fields(conn, session_id)
    is_date_reply, date_value = (
        dotted_date_reply(content) if pending is not None and not pending.get("occurred_at") else (False, None)
    )
    if is_date_reply:
        fields = {"occurred_at": date_value, "_parser_engine": "rules"}
    else:
        fields = parse_text(content)
    parser_engine = fields.get("_parser_engine")

    if fields.get("_unsupported"):
        _forget(conn, session_id)
        data = build_draft_from_fields(empty_fields(), confidence=0.0)
        return {
            **data,
            "missing_fields": [],
            "clarify_question": "目前只支持记录支出，收入、退款和账户转存不会记为消费。请重新输入一笔支出。",
            "action": "reject",
            "parser_engine": parser_engine,
        }

    if pending is not None:
        # 有未完成的账：新说到的字段覆盖旧值，没说的沿用上一轮（「不对，是 35 块」也走这里）
        merged = dict(pending)
        for key in empty_fields():
            value = fields.get(key)
            if not value:
                continue
            # 「其他」是分类的兜底值，不代表用户真说了类别：
            # 上一轮已确定「交通」时，不能因为这句「32 块」被分类器兜底成「其他」就覆盖掉。
            if key == "category" and value == "其他" and pending.get("category"):
                continue
            merged[key] = value
        data = build_draft_from_fields(merged, confidence=0.78)
        data["parser_engine"] = parser_engine
        if data["missing_fields"]:
            data["action"] = "clarify"
            _remember(conn, session_id, merged)
        else:
            _forget(conn, session_id)
        return data

    if fields.get("_rejected"):
        data = build_draft_from_fields(empty_fields(), confidence=0.0)
        data.update({"missing_fields": [], "clarify_question": REJECT_MESSAGE, "action": "reject"})
        return data

    data = build_draft_from_fields(fields)
    data["parser_engine"] = parser_engine
    if data["missing_fields"]:
        data["action"] = "clarify"
        _remember(conn, session_id, data["fields"])
    return data


def commit_draft(
    conn: Any,
    fields: dict[str, Any],
    *,
    raw_text: str,
    source: str = "text",
    user_id: str | None = None,
    draft_id: str | None = None,
    session_id: str | None = None,
) -> int:
    """把草稿槽位确认入库，返回记录 id。

    槽位不齐时抛 `ValueError`，由路由层转成 1001——绝不悄悄拿今天 / 其他 兜底，
    否则用户会得到一条自己没确认过的账。
    """
    missing = missing_fields(fields)
    if missing:
        raise ValueError(f"槽位不全，不能入库：{', '.join(missing)}")

    direction = fields.get("direction") or "expense"
    record = dao.from_slot_json(
        {
            "amount": fields["amount"],
            "category": fields["category"],
            "merchant": fields.get("merchant"),
            "occurred_at": fields["occurred_at"],
            "note": fields.get("note"),
            "source": source,
            "raw_text": raw_text,
            "direction": direction,
            "status": fields.get("status") or "completed",
            "account": fields.get("account"),
            "refund_of": fields.get("refund_of"),
        }
    )
    if direction == "expense":
        record["category"] = dao.resolve_record_category(conn, fields["category"], user_id=user_id or DEFAULT_USER_ID)
    else:
        # 收入 / 退款 / 转账保留「收入/退款/转账」类目标签，不走支出类目的归一化
        raw_cat = fields.get("category")
        allowed = {"income": {"收入", "工资"}, "transfer": {"转账", "还款"}, "refund": {"退款"}}
        record["category"] = raw_cat if raw_cat in allowed.get(direction, set()) else _DIRECTION_META_CATEGORY.get(direction, "其他")
    if draft_id is not None:
        record_id, created = dao.confirm_once(conn, record, user_id or DEFAULT_USER_ID, draft_id)
        if not created:
            _forget(conn, session_id)
            return record_id
    else:
        record_id = dao.add_record(conn, record, user_id=user_id or DEFAULT_USER_ID, confirmed=1)
    # 确认成功后清掉多轮上下文：否则同一 session 的下一次输入可能被并进这笔旧草稿。
    _forget(conn, session_id)
    refresh_notifications(conn, fields["occurred_at"], user_id=user_id)
    return record_id


def refresh_notifications(conn: Any, occurred_at: str | None, *, user_id: str | None = None) -> None:
    """入库后事件驱动扫一遍预算警戒 + 异常巡检（db-design.md §5 口径）。

    刻意吞掉异常：提醒是加分项，不能因为它把「记账成功」变失败。
    月份取消费发生月——补记上个月的账单应该影响上个月的预算，而不是本月。
    """
    month = (occurred_at or "")[:7]
    if len(month) != 7:
        month = dt.date.today().strftime("%Y-%m")
    try:
        dao.scan_and_notify(conn, month=month, user_id=user_id or DEFAULT_USER_ID)
    except Exception:  # noqa: BLE001 —— 提醒失败不影响记账主链路
        return
