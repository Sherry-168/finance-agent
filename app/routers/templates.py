"""常用账目模板 CRUD：列表 / 新建 / 更新 / 删除 / 应用为草稿。

应用（apply）只生成一张确认草稿（occurred_at=今天），不直接入库，
复用现有确认卡流程，避免绕过草稿校验。
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, NOT_FOUND, PARAM_ERROR, ok
from app.services.draft import build_draft_from_fields
from db import dao
from logic.money import MAX_AMOUNT_YUAN, cents_to_yuan, yuan_to_cents

router = APIRouter(prefix="/templates", tags=["templates"])


class TemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=30, description="模板名称，如「咖啡」")
    category: str = Field(..., min_length=1)
    amount: float = Field(..., ge=0.01, le=MAX_AMOUNT_YUAN, description="金额（元）")
    merchant: str | None = None
    note: str | None = None


class TemplateUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=30)
    category: str | None = None
    amount: float | None = Field(None, ge=0.01, le=MAX_AMOUNT_YUAN)
    merchant: str | None = None
    note: str | None = None


def _to_tpl(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": t["id"],
        "name": t.get("name"),
        "category": t.get("category"),
        "merchant": t.get("merchant"),
        "note": t.get("note"),
        "amount": float(cents_to_yuan(int(t.get("amount_cents") or 0))),
        "created_at": t.get("created_at"),
    }


@router.get("", summary="常用账目模板列表")
def list_templates(conn: Any = Depends(get_db)) -> dict[str, Any]:
    return ok({"items": [_to_tpl(t) for t in dao.list_templates(conn, user_id=DEFAULT_USER_ID)]})


@router.post("", summary="新建模板")
def create_template(payload: TemplateCreate, conn: Any = Depends(get_db)) -> dict[str, Any]:
    tid = dao.add_template(
        conn, name=payload.name, category=payload.category,
        amount_cents=yuan_to_cents(payload.amount), merchant=payload.merchant,
        note=payload.note, user_id=DEFAULT_USER_ID,
    )
    return ok(_to_tpl(dao.get_template(conn, tid, user_id=DEFAULT_USER_ID)))


@router.put("/{template_id}", summary="更新模板")
def update_template(template_id: int, payload: TemplateUpdate, conn: Any = Depends(get_db)) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if payload.name is not None:
        fields["name"] = payload.name
    if payload.category is not None:
        fields["category"] = payload.category
    if payload.amount is not None:
        fields["amount_cents"] = yuan_to_cents(payload.amount)
    if payload.merchant is not None:
        fields["merchant"] = payload.merchant
    if payload.note is not None:
        fields["note"] = payload.note
    if not fields:
        raise ApiError(PARAM_ERROR, "没有需要更新的字段")
    if not dao.update_template(conn, template_id, fields, user_id=DEFAULT_USER_ID):
        raise ApiError(NOT_FOUND, "模板不存在")
    return ok(_to_tpl(dao.get_template(conn, template_id, user_id=DEFAULT_USER_ID)))


@router.delete("/{template_id}", summary="删除模板")
def delete_template(template_id: int, conn: Any = Depends(get_db)) -> dict[str, Any]:
    if not dao.delete_template(conn, template_id, user_id=DEFAULT_USER_ID):
        raise ApiError(NOT_FOUND, "模板不存在")
    return ok({"deleted": True})


@router.post("/{template_id}/apply", summary="用模板生成一张草稿（发生时间=今天，不入库）")
def apply_template(template_id: int, conn: Any = Depends(get_db)) -> dict[str, Any]:
    tpl = dao.get_template(conn, template_id, user_id=DEFAULT_USER_ID)
    if tpl is None:
        raise ApiError(NOT_FOUND, "模板不存在")
    fields = {
        "amount": float(cents_to_yuan(int(tpl["amount_cents"]))),
        "category": tpl.get("category"),
        "merchant": tpl.get("merchant") or tpl.get("name"),
        "occurred_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "note": tpl.get("note"),
        "direction": "expense",
        "status": "completed",
        "account": None,
    }
    draft = build_draft_from_fields(fields, confidence=1.0)
    draft["action"] = "confirm"
    return ok({"draft": draft, "template": _to_tpl(tpl)})
