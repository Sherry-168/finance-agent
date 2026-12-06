"""记账路由：解析草稿、确认入库、明细增删改查。

分层（详见 docs/backend-api-review.md 与 docs/api.md）：
- 解析走 `app.adapters.parser`（LLM / Dify 优先、规则兜底），路由不接触 Prompt；
- 草稿结构（反问文案 / 缺失字段 / 草稿 id）统一由 `app.services.draft` 拼装，
  与 `/voice`、`/records/ocr` 共用同一套实现，避免三份逻辑跑偏；
- 落库走 `db.dao`（金额在 DAO 内「元 ↔ 分」换算），路由不裸写 SQL；
- 对外金额一律「元」浮点，`confirmed` 区分草稿(0)/已确认(1)。
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, NOT_FOUND, PARAM_ERROR, ok
from app.services.draft import build_draft, commit_draft, refresh_notifications
from db import dao
from logic.money import MAX_AMOUNT_YUAN, cents_to_yuan, yuan_to_cents

router = APIRouter(prefix="/records", tags=["records"])


# ---------------------------------------------------------------- 入参模型


class ParseRequest(BaseModel):
    """记账解析入参。"""

    text: str = Field(..., min_length=1, description="用户原始输入，如「昨天打车32块」")
    session_id: str | None = Field(None, description="澄清反问的会话上下文标识")


class RecordCreateRequest(BaseModel):
    """确认入库入参（金额单位：元）。"""

    amount: float = Field(..., ge=0.01, le=MAX_AMOUNT_YUAN, allow_inf_nan=False, description="金额（元），统一记正数支出")
    category: str = Field(..., description="默认类别或已保存的自定义类别")
    occurred_at: str = Field(..., description="消费时间，YYYY-MM-DD 或 YYYY-MM-DD HH:MM")
    raw_text: str = Field(..., description="用户原始输入 / OCR 原文，用于溯源")
    merchant: str | None = None
    direction: Literal["expense", "income", "transfer", "refund"] | None = None
    note: str | None = None
    draft_id: str | None = Field(None, min_length=1, description="确认键，同一张草稿重试时原样传回")
    session_id: str | None = Field(None, description="多轮会话 id；确认成功后清掉该会话的待补全草稿")
    source: Literal["text", "ocr", "voice", "manual", "demo"] = Field(
        "text", description="录入来源，落库时写入 records.source"
    )

    @field_validator("occurred_at")
    @classmethod
    def validate_date(cls, value: str) -> str:
        return _validated_timestamp(value)


class RecordUpdateRequest(BaseModel):
    """修正记录入参：只传需要改的字段，全部可选。"""

    amount: float | None = Field(None, ge=0.01, le=MAX_AMOUNT_YUAN, allow_inf_nan=False, description="金额（元）")
    category: str | None = None
    merchant: str | None = None
    occurred_at: str | None = None
    note: str | None = None

    @field_validator("occurred_at")
    @classmethod
    def validate_date(cls, value: str | None) -> str | None:
        return _validated_timestamp(value) if value is not None else None


# ---------------------------------------------------------------- 内部工具


def _validated_timestamp(value: str) -> str:
    """Normalize local timestamps so SQL text comparisons use one format."""
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        raise ValueError("消费时间请使用本地日期时间，不带时区")
    return parsed.date().isoformat() if len(value) == 10 else parsed.isoformat(sep=" ")


def _to_item(row: dict[str, Any]) -> dict[str, Any]:
    """DB 行 → 契约明细对象（金额分 → 元）。增量返回 v2 扩展字段，旧客户端可忽略。"""
    return {
        "id": row["id"],
        "amount": float(cents_to_yuan(row["amount_cents"])),
        "category": row["category"],
        "merchant": row["merchant"],
        "occurred_at": row["occurred_at"],
        "note": row["note"],
        "source": row["source"],
        "confirmed": row["confirmed"],
        "created_at": row["created_at"],
        # v2 扩展字段（迁移后行一定存在，用 .get 兜底旧库未迁移的极端情况）
        "direction": row.get("direction", "expense"),
        "status": row.get("status"),
        "account": row.get("account"),
        "refund_of": row.get("refund_of"),
        "deleted": bool(row.get("deleted", 0)),
        "aa_status": row.get("aa_status", "none"),
        "aa_total": float(cents_to_yuan(row.get("aa_total_cents", 0))),
        "aa_my_share": float(cents_to_yuan(row.get("aa_my_share_cents", 0))),
        "aa_receivable": float(cents_to_yuan(row.get("aa_receivable_cents", 0))),
        "aa_settled": float(cents_to_yuan(row.get("aa_settled_cents", 0))),
        "aa_debtor": row.get("aa_debtor"),
    }


def _exclusive_end(end: str | None) -> str | None:
    """契约为「含首尾」，DAO 为左闭右开：日期型 end 顺延一天。"""
    if not end:
        return None
    try:
        day = dt.date.fromisoformat(end)
        return (day + dt.timedelta(days=1)).isoformat()
    except (ValueError, OverflowError):
        raise ApiError(PARAM_ERROR, "结束日期无效或超出支持的日期范围")


# ---------------------------------------------------------------- 解析


@router.post("/parse", summary="自然语言解析为草稿（不入库）")
def parse_record(payload: ParseRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """把一句话解析成草稿，绝不入库；槽位不全时以 clarify_question 反问。

    带同一个 `session_id` 连续提问即是多轮补全：第二句「昨天」会被并到上一笔账上，
    而不是被当成新的一句话（详见 app/services/draft.py 顶部说明）。
    """
    return ok(build_draft(payload.text, session_id=payload.session_id, conn=conn))


# ---------------------------------------------------------------- 入库


@router.post("", summary="确认入库（可带修正值）")
def create_record(payload: RecordCreateRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """确认后写入 records 表，返回自增 id 与最新未读提醒数。"""
    try:
        record_id = commit_draft(
            conn,
            {
                "amount": payload.amount,
                "category": payload.category,
                "merchant": payload.merchant,
                "occurred_at": payload.occurred_at,
                "note": payload.note,
                "direction": payload.direction,
            },
            raw_text=payload.raw_text,
            draft_id=payload.draft_id,
            session_id=payload.session_id,
            source=payload.source,
            user_id=DEFAULT_USER_ID,
        )
    except ValueError as exc:  # 槽位不合法（如金额被改成 0）统一走 1001
        raise ApiError(PARAM_ERROR, str(exc))

    # 入库后已自动扫过预算 / 异常（commit_draft 内部），这里把未读数一并回给前端，
    # 聊天页确认后即可直接点亮顶部横幅，不必再等下一次轮询。
    return ok(
        {
            "id": record_id,
            "confirmed": 1,
            "unread_alerts": dao.count_unread_notifications(conn, user_id=DEFAULT_USER_ID),
        }
    )


# ---------------------------------------------------------------- 明细查询


@router.get("", summary="明细列表（分页）")
def list_records(
    start: str | None = Query(None, description="开始日期 YYYY-MM-DD，含首"),
    end: str | None = Query(None, description="结束日期 YYYY-MM-DD，含尾"),
    category: str | None = Query(None, description="类别，省略表示全部"),
    page: int = Query(1, ge=1, description="页码，默认 1"),
    size: int = Query(10, ge=1, le=100, description="每页条数，默认 10"),
    deleted: bool = Query(False, description="只看已撤销（软删除）记录"),
    conn: Any = Depends(get_db),
) -> dict[str, Any]:
    """按时间/类别筛选分页返回明细，时间倒序。deleted=true 时只返回已撤销记录。"""
    end_exclusive = _exclusive_end(end)
    if start:
        try:
            start = dt.date.fromisoformat(start).isoformat()
        except ValueError:
            raise ApiError(PARAM_ERROR, "开始日期格式应为 YYYY-MM-DD")
        if end_exclusive and start >= end_exclusive:
            raise ApiError(PARAM_ERROR, "开始日期不能晚于结束日期")
    category = dao.resolve_record_category(conn, category, user_id=DEFAULT_USER_ID) if category else None

    total = dao.count_records(
        conn, start=start, end=end_exclusive, category=category,
        user_id=DEFAULT_USER_ID, deleted_only=deleted,
    )
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)

    rows = dao.query_records(
        conn,
        start=start,
        end=end_exclusive,
        category=category,
        page=page,
        size=size,
        user_id=DEFAULT_USER_ID,
        deleted_only=deleted,
    )

    return ok(
        {
            "items": [_to_item(row) for row in rows],
            "total": total,
            "page": page,
            "size": size,
            "pages": pages,
        }
    )


# ---------------------------------------------------------------- 修正 / 删除


@router.put("/{record_id}", summary="修正记录")
def update_record(
    record_id: int, payload: RecordUpdateRequest, conn: Any = Depends(get_db)
) -> dict[str, Any]:
    """按需更新字段；金额由「元」换算为「分」后写入。"""
    before = dao.get_record(conn, record_id, user_id=DEFAULT_USER_ID)
    if before is None:
        raise ApiError(NOT_FOUND, f"记录 {record_id} 不存在")

    updates: dict[str, Any] = {}
    if payload.amount is not None:
        updates["amount_cents"] = yuan_to_cents(payload.amount)
    if payload.category is not None:
        updates["category"] = payload.category
    if payload.merchant is not None:
        updates["merchant"] = payload.merchant
    if payload.occurred_at is not None:
        updates["occurred_at"] = payload.occurred_at
    if payload.note is not None:
        updates["note"] = payload.note

    if not updates:
        raise ApiError(PARAM_ERROR, "没有需要更新的字段")

    dao.update_record(conn, record_id, updates, user_id=DEFAULT_USER_ID)
    # 改金额 / 改月份后立刻重扫相关月份，旧超支提醒不能等下一次轮询才消失。
    refresh_notifications(conn, before["occurred_at"], user_id=DEFAULT_USER_ID)
    if payload.occurred_at and payload.occurred_at[:7] != before["occurred_at"][:7]:
        refresh_notifications(conn, payload.occurred_at, user_id=DEFAULT_USER_ID)
    return ok(_to_item(dao.get_record(conn, record_id, user_id=DEFAULT_USER_ID)))


@router.delete("/{record_id}", summary="删除记录")
def delete_record(record_id: int, conn: Any = Depends(get_db)) -> dict[str, Any]:
    """物理删除一条记录；不存在返回 1002，便于前端提示。"""
    record = dao.get_record(conn, record_id, user_id=DEFAULT_USER_ID)
    if record is None:
        raise ApiError(NOT_FOUND, f"记录 {record_id} 不存在")
    dao.delete_record(conn, record_id, user_id=DEFAULT_USER_ID)
    # 删除后该月预算可能不再超支，立即重扫并清掉已经失效的未读提醒。
    refresh_notifications(conn, record["occurred_at"], user_id=DEFAULT_USER_ID)
    return ok({"deleted": True})
