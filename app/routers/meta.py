"""固定类别字典与账本自定义类别。"""
from __future__ import annotations

from typing import Any
import unicodedata

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import DEFAULT_USER_ID
from app.core.db import get_db
from app.core.response import ApiError, PARAM_ERROR, ok
from db import dao
from logic.classify import known_categories

router = APIRouter(tags=["meta"])


@router.get("/categories", summary="8 类类别枚举")
def categories() -> dict[str, Any]:
    """返回固定 8 类，顺序与词典文件一致。"""
    return ok({"items": known_categories()})


class CustomCategoryRequest(BaseModel):
    name: str


@router.get("/categories/custom", summary="查询账本自定义类别")
def custom_categories(conn: Any = Depends(get_db)) -> dict[str, Any]:
    return ok({"items": dao.list_custom_categories(conn, user_id=DEFAULT_USER_ID)})


@router.post("/categories/custom", summary="新建账本自定义类别")
def create_custom_category(payload: CustomCategoryRequest, conn: Any = Depends(get_db)) -> dict[str, Any]:
    name = payload.name.strip()
    if not 1 <= len(name) <= 20 or any(unicodedata.category(char).startswith("C") for char in name):
        raise ApiError(PARAM_ERROR, "请输入 1–20 个可见字符作为类别名称")
    if name in {*known_categories(), "全部", "自定义类别", "总预算", "总额", "总额（不限类别）"}:
        raise ApiError(PARAM_ERROR, "该名称已用于默认类别或筛选，请换一个")
    dao.add_custom_category(conn, name, user_id=DEFAULT_USER_ID)
    return ok({"name": name, "items": dao.list_custom_categories(conn, user_id=DEFAULT_USER_ID)})
