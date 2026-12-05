"""账目动作路由：撤销 / 恢复 / 退款关联 / 标记垫付 / AA 核销。

与 `records.py` 共用 `/records` 前缀，提供「对一条已有记录执行动作」的 REST 入口，
供前端按钮直接调用（对话入口走 `/agent/chat`，复用 `app.services.ledger_actions`）。
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, NOT_FOUND, PARAM_ERROR, ok
from app.routers.records import _to_item
from app.services import ledger_actions as ops
from app.services.draft import refresh_notifications
from db import dao
from logic.money import MAX_AMOUNT_YUAN

router = APIRouter(prefix="/records", tags=["records"])


class RefundRequest(BaseModel):
    amount: float = Field(..., ge=0.01, le=MAX_AMOUNT_YUAN, description="退款金额（元）")
    note: str | None = None


class AaMarkRequest(BaseModel):
    my_share: float = Field(..., ge=0, le=MAX_AMOUNT_YUAN, description="本人承担金额（元）")
    receivable: float | None = Field(None, ge=0, le=MAX_AMOUNT_YUAN, description="待收金额，默认=总额-本人承担")
    debtor: str | None = Field(None, description="欠款人备注")


class SettleRequest(BaseModel):
    amount: float = Field(..., ge=0.01, le=MAX_AMOUNT_YUAN, description="本次收到金额（元）")


def _get_or_404(conn: Any, record_id: int) -> dict[str, Any]:
    rec = dao.get_record(conn, record_id, include_deleted=True, user_id=DEFAULT_USER_ID)
    if rec is None:
        raise ApiError(NOT_FOUND, f"记录 {record_id} 不存在")
    return rec


def _item(conn: Any, record_id: int) -> dict[str, Any]:
    return _to_item(dao.get_record(conn, record_id, include_deleted=True, user_id=DEFAULT_USER_ID))


@router.post("/{record_id}/undo", summary="撤销记录（软删除，可恢复）")
def undo_record(record_id: int, conn: Any = Depends(get_db)) -> dict[str, Any]:
    rec = _get_or_404(conn, record_id)
    if not ops.undo_record(conn, record_id, DEFAULT_USER_ID):
        raise ApiError(PARAM_ERROR, "撤销失败")
    when = (rec.get("occurred_at") or "")[:10]
    if when:
        refresh_notifications(conn, when, user_id=DEFAULT_USER_ID)
    return ok(_item(conn, record_id))


@router.post("/{record_id}/restore", summary="恢复已撤销的记录")
def restore_record(record_id: int, conn: Any = Depends(get_db)) -> dict[str, Any]:
    if not ops.restore_record_op(conn, record_id, DEFAULT_USER_ID):
        raise ApiError(NOT_FOUND, "没有可恢复的记录")
    rec = _get_or_404(conn, record_id)
    when = (rec.get("occurred_at") or "")[:10]
    if when:
        refresh_notifications(conn, when, user_id=DEFAULT_USER_ID)
    return ok(_to_item(rec))


@router.post("/{record_id}/refund", summary="为该笔消费登记关联退款（限当月）")
def create_refund(record_id: int, payload: RefundRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    try:
        rid = ops.create_refund(conn, record_id, payload.amount, DEFAULT_USER_ID, note=payload.note)
    except ValueError as exc:
        raise ApiError(PARAM_ERROR, str(exc)) from exc
    refresh_notifications(conn, dt.date.today().isoformat(), user_id=DEFAULT_USER_ID)
    return ok(_item(conn, rid))


@router.post("/{record_id}/aa", summary="把一笔支出标记为 AA 垫付")
def mark_aa(record_id: int, payload: AaMarkRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    try:
        rec = ops.mark_aa_expense(
            conn, record_id, payload.my_share, DEFAULT_USER_ID,
            receivable_yuan=payload.receivable, debtor=payload.debtor,
        )
    except ValueError as exc:
        raise ApiError(PARAM_ERROR, str(exc)) from exc
    return ok(_to_item(rec))


@router.post("/{record_id}/aa/settle", summary="登记 AA 收款核销")
def settle_aa(record_id: int, payload: SettleRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    try:
        rec = ops.aa_settle(conn, record_id, payload.amount, DEFAULT_USER_ID)
    except ValueError as exc:
        raise ApiError(PARAM_ERROR, str(exc)) from exc
    return ok(_to_item(rec))
