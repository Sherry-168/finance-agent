"""Convert an Excel ledger to editable expense drafts."""
from datetime import date, datetime, time
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, File, UploadFile
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from xml.etree.ElementTree import ParseError

from app.core.config import DEFAULT_USER_ID, max_upload_bytes
from app.core.db import get_db
from app.core.response import ApiError, PARAM_ERROR, ok
from app.routers.records import RecordCreateRequest
from app.services.draft import build_draft_from_fields
from db import dao
from logic.classify import known_categories

router = APIRouter(prefix="/records", tags=["import"])

_HEADERS = {
    "occurred_at": {"日期", "消费日期", "消费时间", "时间", "date", "occurred_at"},
    "amount": {"金额", "金额（元）", "金额(元)", "金额（¥）", "金额(¥)", "支出金额", "amount"},
    "category": {"类别", "分类", "category"},
    "merchant": {"商户", "店铺", "merchant"},
    "note": {"备注", "说明", "note", "description"},
}
_MAX_ROWS = 100
_MAX_COLUMNS = 64
_MAX_EXPANDED_BYTES = 24 * 1024 * 1024


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _timestamp(value) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time.min else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return _text(value).replace("/", "-")


def _read_drafts(content: bytes, categories: set[str]) -> tuple[list[dict], list[str]]:
    """解析第一张工作表，返回 (草稿列表, 提示信息列表)。

    `categories` 是「固定 8 类 + 本账本自定义类别」，由调用方从库里取。
    工作表里出现账本没有的类别时**不整批拒绝**：落「其他」并在 warnings 里点名
    （早期只认 8 类，用户在「类别管理」新建的类别会导致整份文件导入失败）。
    """
    warnings: list[str] = []
    with ZipFile(BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > _MAX_EXPANDED_BYTES:
            raise ValueError("工作簿体积过大，请拆分文件后重新上传")
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    try:
        if not workbook.worksheets:
            raise ValueError("工作簿中没有工作表")
        sheet = workbook.worksheets[0]
        if (sheet.max_column or 0) > _MAX_COLUMNS:
            raise ValueError(f"第一张工作表最多支持 {_MAX_COLUMNS} 列")
        rows = sheet.iter_rows(max_col=_MAX_COLUMNS, max_row=_MAX_ROWS + 2)
        headers = [_text(cell.value).casefold().replace(" ", "") for cell in next(rows, ())]
        indices = {}
        for index, header in enumerate(headers):
            for field, aliases in _HEADERS.items():
                if header in aliases:
                    if field in indices:
                        raise ValueError(f"第一行有重复的「{header}」列")
                    indices[field] = index
        if not {"occurred_at", "amount"}.issubset(indices):
            raise ValueError("第一行须包含「日期」和「金额」，可选「类别」「商户」「备注」")

        if (sheet.max_row or 0) > _MAX_ROWS + 1:
            raise ValueError(f"每次最多导入 {_MAX_ROWS} 行，请拆分后重新上传")
        drafts = []
        for line, row in enumerate(rows, start=2):
            if not any(cell.value is not None and _text(cell.value) for cell in row):
                continue
            if line > _MAX_ROWS + 1:
                raise ValueError(f"每次最多导入 {_MAX_ROWS} 行")
            if any(row[index].data_type in ("f", "e") for index in indices.values()):
                raise ValueError(f"第 {line} 行含公式或单元格错误，请先在 Excel 中转成数值")
            values = {field: row[index].value for field, index in indices.items()}
            category = _text(values.get("category")) or "其他"
            if category not in categories:
                warnings.append(f"第 {line} 行的类别「{category}」不在账本类别中，已按「其他」导入")
                category = "其他"
            amount = values["amount"]
            if isinstance(amount, bool):
                raise ValueError(f"第 {line} 行的金额必须是正数")
            try:
                record = RecordCreateRequest(
                    amount=amount, occurred_at=_timestamp(values["occurred_at"]), category=category,
                    merchant=_text(values.get("merchant")) or None, note=_text(values.get("note")) or None,
                    raw_text="", source="manual",
                )
            except ValidationError as exc:
                raise ValueError(f"第 {line} 行的日期或金额无效，请检查后重新上传") from exc
            drafts.append(build_draft_from_fields(record.model_dump(), confidence=1.0))
        if not drafts:
            raise ValueError("第一张工作表没有可导入的流水")
        return drafts, warnings
    finally:
        workbook.close()


@router.post("/import/excel", summary="预览 Excel 流水")
async def preview_excel(file: UploadFile = File(...), conn: Any = Depends(get_db)) -> dict:
    filename = Path((file.filename or "").replace("\\", "/")).name
    if not filename.lower().endswith(".xlsx"):
        raise ApiError(PARAM_ERROR, "请选择 .xlsx 格式的 Excel 文件")
    limit = max_upload_bytes()
    data = await file.read(limit + 1)
    if not data or len(data) > limit:
        raise ApiError(PARAM_ERROR, "文件为空或超过上传大小限制")
    # 自定义类别来自「类别管理」，必须与固定 8 类一起参与校验（见 _read_drafts）
    categories = set(known_categories()) | set(
        dao.list_custom_categories(conn, user_id=DEFAULT_USER_ID)
    )
    try:
        drafts, warnings = await run_in_threadpool(_read_drafts, data, categories)
    except (BadZipFile, DefusedXmlException, InvalidFileException, KeyError, OSError, ParseError) as exc:
        raise ApiError(PARAM_ERROR, "无法读取这份 Excel 文件，请用 Excel 另存为 .xlsx 后重试") from exc
    except ValueError as exc:
        raise ApiError(PARAM_ERROR, str(exc)) from exc
    return ok(
        {
            "drafts": drafts,
            "raw_text": f"Excel 导入：{filename}",
            "warnings": warnings,
        }
    )
