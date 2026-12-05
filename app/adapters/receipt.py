"""账单 / 小票 / 长截图识别适配层（契约 docs/api.md §2.3）。

与李语琛的分工边界
------------------
- 多模态能力与「长截图返回 JSON 数组」的 Prompt 在 Dify / 视觉模型侧（他负责）；
- 本模块负责把图片**送去**识别、把返回的数组**收敛**成槽位（我负责），
  并对识别不出金额的情况给出可读的 2002 文案。

三种 provider
-------------
- `api`  ：OpenAI 兼容的视觉模型（`image_url` + base64），一次可返回多笔；
- `dify` ：Dify 多模态工作流，图片以 base64 data URL 送入 `DIFY_IMAGE_KEY` 变量；
- `local`：使用可选 RapidOCR CPU 模型真实识别；云端失败时也可使用本地兜底。

对外只暴露 `recognize(image, content_type) -> (raw_text, items)`，items 是未经校验的
原始槽位，归一化统一交给 `app.adapters.parser.normalize_many`。
"""
from __future__ import annotations

import base64
from contextvars import ContextVar
from typing import Any

from app.adapters import dify, local_ocr

_LAST_ENGINE: ContextVar[str | None] = ContextVar("receipt_engine", default=None)
from app.core.config import (
    DIFY_IMAGE_KEY,
    OCR_PROVIDER,
    VISION_API_KEY,
    VISION_BASE_URL,
    VISION_MODEL,
)

# direction / status 的规范取值（识别输出、归一化、落库共用同一份口径）。
DIRECTIONS = ("expense", "income", "refund", "transfer")
RECORD_STATUSES = ("completed", "pending", "refunded", "cancelled", "unknown")

# 识别不出的统一文案（前端会直接展示给用户）
_NO_RESULT = "没识别出可记账的交易，请换一张更清晰的图片，或改用文本输入"

# 离线演示用的固定样例：答辩现场没有视觉 Key 时也能把「多笔拆单 → 勾选 → 入库」走完。
# 刻意用一眼能认出的商户名，响应里还会带 `ocr_engine="mock"`，不会被当成真实识别结果。
# 包含支出 / 退款 / 待使用三种方向，便于离线演示「不确定账单提醒确认」。
_MOCK_ITEMS: list[dict[str, Any]] = [
    {
        "amount": 25.5,
        "direction": "expense",
        "category": "餐饮",
        "merchant": "MOCK_OCR 样例·瑞幸咖啡",
        "occurred_at": "2026-11-28 14:30",
        "status": "completed",
        "account": "微信",
        "note": "拿铁 ×2（离线演示数据）",
    },
    {
        "amount": 8.0,
        "direction": "expense",
        "category": "交通",
        "merchant": "MOCK_OCR 样例·地铁",
        "occurred_at": "2026-11-28 08:12",
        "status": "completed",
        "account": "支付宝",
        "note": None,
    },
    {
        "amount": 55.0,
        "direction": "refund",
        "category": "购物",
        "merchant": "MOCK_OCR 样例·淘宝某服饰店",
        "occurred_at": "2026-11-27 10:05",
        "status": "refunded",
        "account": "支付宝",
        "note": "退款成功（离线演示数据）",
    },
    {
        "amount": 39.9,
        "direction": "expense",
        "category": "餐饮",
        "merchant": "MOCK_OCR 样例·潮汕特色自选快餐",
        "occurred_at": "2026-11-28 12:20",
        "status": "pending",
        "account": "抖音",
        "note": "团购券待使用（离线演示数据）",
    },
]
_MOCK_RAW_TEXT = "MOCK_OCR：离线演示用账单文本，不代表真实识别结果"

_PROMPT = (
    "你是账单识别器，从图片中识别每一笔交易并以 JSON 返回，只输出一个 JSON 对象，不要解释。\n"
    "支持三类图片：1) 小票/收据（单店消费明细）；2) 支付记录列表（微信/支付宝账单，"
    "可能含支出、收入、转账）；3) 电商/生活服务订单列表（拼多多/美团/抖音/淘宝等，含订单状态）。\n"
    '格式：{"raw_text": "图片中识别到的文字", "items": ['
    '{"amount": 数字, "direction": "expense|income|refund|transfer", '
    '"category": 餐饮/交通/购物/居住/娱乐/医疗/教育/其他/收入/退款/转账/null, '
    '"status": "completed|pending|refunded|cancelled|unknown|null", '
    '"merchant": 商户或null, "account": 微信/支付宝/银行卡/现金/null, '
    '"occurred_at": "YYYY-MM-DD HH:MM 或 YYYY-MM-DD 或 null", "note": 备注或null}]}\n'
    "规则：\n"
    "- 一笔交易/一笔订单/一条账单流水 = 一条 item；列表里每一行都单独成条，不要合并。\n"
    "- direction 以资金流向为准：标『-』/支出/消费 → expense；标『+』/收入/收到/红包/工资 → income；"
    "标『退款成功/已退款』→ refund；『转账/零钱通/提现』等资金划转 → transfer（明确是收到的转账则记 income）。\n"
    "- 金额一律用正数阿拉伯数字、不带单位；收入/退款金额也填正数，靠 direction 区分方向。\n"
    "- status：已完成/交易完成/已支付 → completed；待使用/待收货/待发货/处理中 → pending；"
    "退款成功/已退款 → refunded；已取消/交易关闭 → cancelled；看不清 → unknown。\n"
    "- category 对 income/refund/transfer 可填 null 或『收入』『退款』『转账』；看不清填 null，禁止编造。\n"
    "- 不要把『合计』『统计』『筛选』『共支出』『本月』等页面 UI 文字当成交易。\n"
    "- 识别不到金额的行丢弃；看不清的字段填 null。"
)


class ReceiptError(RuntimeError):
    """小票识别失败（未配置 / 网络 / 云端返回异常 / 无有效条目）。"""


def engine_name() -> str:
    """当前生效的识别引擎，回显给前端做「真实 / 演示 / 不可用」提示。"""
    if OCR_PROVIDER == "mock":
        return "mock"
    if OCR_PROVIDER == "dify":
        return "dify" if dify.is_configured() else ("rapidocr" if local_ocr.is_available() else "none")
    if OCR_PROVIDER == "api":
        return "vision_api" if VISION_API_KEY.strip() else ("rapidocr" if local_ocr.is_available() else "none")
    return "rapidocr" if OCR_PROVIDER == "local" and local_ocr.is_available() else "none"


def last_engine_name() -> str:
    """Actual engine for this request, including cloud-to-local fallback."""
    return _LAST_ENGINE.get() or engine_name()


def recognize_with_engine(image: bytes, content_type: str | None = None):
    """Scope fallback metadata to one call, including concurrent requests."""
    token = _LAST_ENGINE.set(None)
    try:
        raw_text, items = recognize(image, content_type)
        return raw_text, items, last_engine_name()
    finally:
        _LAST_ENGINE.reset(token)


def is_available() -> bool:
    return engine_name() != "none"


def _data_url(image: bytes, content_type: str | None) -> str:
    """图片转 base64 data URL（两家的视觉接口都吃这个格式）。"""
    mime = content_type if content_type and content_type.startswith("image/") else "image/png"
    return f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"


def _parse_body(payload: Any) -> tuple[str, list[dict[str, Any]]]:
    """把模型 / 工作流输出收敛成 (raw_text, 原始 items)。"""
    if isinstance(payload, list):
        return "", [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return "", []

    raw_text = payload.get("raw_text") or payload.get("text") or ""
    items = payload.get("items")
    if items is None:
        # 工作流可能把数组放在别的键下，或者直接返回单笔
        nested = next((v for v in payload.values() if isinstance(v, list)), None)
        items = nested if nested is not None else [payload]
    return str(raw_text or ""), [item for item in items if isinstance(item, dict)]


def _recognize_vision(image: bytes, content_type: str | None) -> tuple[str, list[dict[str, Any]]]:
    """调视觉模型（OpenAI 兼容 chat/completions 的多模态消息格式）。"""
    import httpx

    response = httpx.post(
        f"{VISION_BASE_URL.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {VISION_API_KEY}"},
        json={
            "model": VISION_MODEL,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _PROMPT},
                        {
                            "type": "image_url",
                            "image_url": {"url": _data_url(image, content_type)},
                        },
                    ],
                }
            ],
        },
        timeout=60,
        trust_env=False,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    payload = dify.extract_json(content)
    if payload is None:
        raise ReceiptError("模型输出中没有可解析的 JSON")
    return _parse_body(payload)


def _recognize_dify(image: bytes, content_type: str | None) -> tuple[str, list[dict[str, Any]]]:
    """调 Dify 多模态工作流，图片以 data URL 写入约定变量。"""
    payload = dify.run_workflow(
        "请识别这张账单并把每一笔交易以 JSON 数组返回，"
        "每条含 amount/direction(expense|income|refund|transfer)/status/completed|pending|refunded|cancelled|unknown/"
        "category/merchant/account/occurred_at/note",
        inputs={DIFY_IMAGE_KEY: _data_url(image, content_type)},
    )
    raw_text, items = _parse_body(payload)
    if not items and isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
    return raw_text, items


def recognize(image: bytes, content_type: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    """识别小票 / 长截图，返回 (原文字, 原始槽位列表)。

    Raises:
        ReceiptError: 引擎未配置、调用失败或没有识别出任何带金额的条目。
    """
    if not image:
        raise ReceiptError("图片内容为空")

    engine = engine_name()
    _LAST_ENGINE.set(engine)
    if engine == "none":
        raise ReceiptError(
            "账单识别未启用（需设置 OCR_PROVIDER=api 与 VISION_API_KEY，"
            "或 OCR_PROVIDER=dify 与 DIFY_API_KEY；离线演示可设 OCR_PROVIDER=mock）；"
            "本地识别可安装 requirements-ocr.txt；可先用文本输入记账"
        )

    # 离线演示：不联网、不调模型，直接回固定样例，响应里 engine=mock 会如实标注
    if engine == "mock":
        return _MOCK_RAW_TEXT, [dict(item) for item in _MOCK_ITEMS]

    try:
        if engine == "rapidocr":
            raw_text, items = local_ocr.recognize(image)
        elif engine == "dify":
            raw_text, items = _recognize_dify(image, content_type)
        else:
            raw_text, items = _recognize_vision(image, content_type)
        if not items:
            raise ReceiptError(_NO_RESULT)
    except Exception as exc:  # 网络 / 超时 / 非 2xx / 返回结构异常
        if engine != "rapidocr" and local_ocr.is_available():
            try:
                raw_text, items = local_ocr.recognize(image)
                _LAST_ENGINE.set("rapidocr")
            except Exception as local_exc:
                raise ReceiptError("云端与本地识别均失败，请检查图片或改用文本输入") from local_exc
        else:
            raise ReceiptError("账单识别失败，请检查图片及识别配置，或改用文本输入") from exc

    if not items:
        raise ReceiptError(_NO_RESULT)
    return raw_text, items
