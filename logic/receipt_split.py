"""Evidence-based OCR amount choices. All arithmetic uses integer cents.

These are suggestions requiring an explicit user selection, never ledger writes.
Whole-image evidence is used only for a single draft to avoid cross-receipt mixing.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any

_NUMBER = r"\s*[:：]?\s*[¥￥]?\s*(-?\d+(?:\.\d+)?)"
_TOTAL = re.compile(r"(?:合计|总额|总金额|实付)" + _NUMBER)
_PERSONAL = re.compile(r"(?:本人承担|本人支付|本人实付|我的份额)" + _NUMBER)
_PEOPLE = re.compile(r"(?<![\d.\-−])(\d+)\s*人")


def _cents(value: Any) -> int | None:
    try:
        number = Decimal(str(value)) * 100
        if not number.is_finite() or number <= 0 or number != number.to_integral_value():
            return None
        return int(number)
    except (InvalidOperation, ValueError):
        return None


def _choice(cents: int, label: str, meaning: str) -> dict[str, Any]:
    return {"amount": cents / 100, "label": f"{label} {cents / 100:.2f} 元", "meaning": meaning}


def amount_options(text: str, draft_amount: Any) -> list[dict[str, Any]]:
    """Offer choices only when explicit, mutually consistent evidence exists."""
    # A personal payment is evidence for a share, never for the receipt total.
    total_text = _PERSONAL.sub(" ", text)
    totals = {_cents(value) for value in _TOTAL.findall(total_text)}
    total = _cents(draft_amount)
    if total is None or totals != {total}:
        return []
    personal = {_cents(value) for value in _PERSONAL.findall(text)}
    if len(personal) > 1 or None in personal:
        return []
    share = next(iter(personal), None)
    if share is not None and share > total:
        return []
    split = bool(re.search(r"(?<![a-z])AA(?![a-z])|平摊|均摊", text, re.I))
    counts = {int(value) for value in _PEOPLE.findall(text)} if split else set()
    if split and (len(counts) != 1 or next(iter(counts)) <= 1):
        return []
    count = next(iter(counts), None)
    lower, remainder = divmod(total, count) if count else (0, 0)
    if count and (lower <= 0 or (share is not None and share not in {lower, lower + bool(remainder)})):
        return []
    if not count and share is None:
        return []
    original = _choice(total, "保留原金额", "票据总额；是否由本人垫付请确认")
    if share is not None:
        return [original, _choice(share, "本人金额", "原文明示的本人承担或支付金额")] if share < total else []
    if remainder:
        detail = f"{count} 人平摊后余 {remainder} 分，余分归属需本人确认"
        return [original, _choice(lower, "本人承担（不含余分）", detail),
                _choice(lower + 1, "本人承担（多分摊 1 分）", detail)]
    return [original, _choice(lower, "本人承担", f"原文明示 {count} 人 AA，由代码按分计算")]
