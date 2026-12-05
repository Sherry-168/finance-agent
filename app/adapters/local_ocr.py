"""CPU OCR with packaged Chinese ONNX models; no API key or remote upload.

Local extraction is deliberately conservative: paid total wins over item rows,
and an unrecognised date remains missing so the user must confirm it.
"""
from __future__ import annotations

import importlib.util
import re
from functools import lru_cache
from typing import Any

_MONEY = re.compile(r"(?:[¥￥]\s*)?(\d+(?:\.\d{1,2})?)\s*(?:元|块)?\s*$")
_META = re.compile(r"订单|单号|流水|电话|手机|卡号|优惠|折扣|找零|数量|件数|税率|地址")
_PAID = re.compile(r"实付|实收|支付金额|付款金额|应付|应收|paid", re.I)
_ACTUAL_PAID = re.compile(r"实付|实收|支付金额|付款金额|paid", re.I)
_TOTAL = re.compile(r"合计|总计|总额|total", re.I)
_MERCHANT_LABEL = re.compile(r"^\s*(?:商户(?:名称)?|店铺(?:名称)?|门店(?:名称)?|收款方)\s*(?:[:：]\s*|\s+)(\S.*?)\s*$")
_SHOP_HEADER = re.compile(r"(?:门店|[分总旗舰]店|餐厅|饭店|面馆|超市|便利店|药房|药店|咖啡|商行|公司)(?:[（(][^()（）]{1,24}[）)])?$")
_NON_MERCHANT = re.compile(r"小票|凭证|收据|交易|扫码|收银|欢迎|谢谢|微信支付|支付宝|云闪付")


def is_available() -> bool:
    return all(importlib.util.find_spec(module) is not None for module in ("rapidocr", "onnxruntime"))


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR

    return RapidOCR()


def _merchant_name(lines: list[str]) -> str | None:
    labeled = {match[1] for line in lines if (match := _MERCHANT_LABEL.match(line))}
    if labeled:
        if len(labeled) != 1:
            return None
        name = labeled.pop()
        return name if 1 <= len(name) <= 80 and any(char.isalpha() for char in name) else None

    header = next((line.strip() for line in lines if line.strip()), "")
    if 3 <= len(header) <= 80 and not _NON_MERCHANT.search(header) and _SHOP_HEADER.search(header):
        return header
    return None


def parse_lines(lines: list[str]) -> list[dict[str, Any]]:
    from app.adapters.parser import _extract_date
    from logic.classify import classify

    date = next((value for line in lines if (value := _extract_date(line))), None)
    merchant = _merchant_name(lines)
    candidates = []
    for line in lines:
        if _MERCHANT_LABEL.match(line) or _META.search(line) or _extract_date(line) or re.search(r"退款|退回|收入|[-−]\s*\d", line):
            continue
        match = _MONEY.search(line)
        if not match:
            continue
        # Plain integers alone are often order IDs/quantities, not prices.
        if not any(token in line for token in (".", "元", "块", "¥", "￥")):
            if not (_PAID.search(line) or _TOTAL.search(line)):
                continue
        amount = float(match.group(1))
        if amount <= 0:
            continue
        priority = 3 if _ACTUAL_PAID.search(line) else 2 if _PAID.search(line) else 1 if _TOTAL.search(line) else 0
        candidates.append((priority, {
            "amount": amount, "category": classify(" ".join(lines) if priority else line),
            "merchant": merchant, "occurred_at": date,
            "note": line + "（本地 OCR，请核对金额）",
        }))
    if not candidates:
        return []
    best = max(priority for priority, _ in candidates)
    # One receipt total replaces item rows, avoiding duplicate charges.
    if best:
        return [item for priority, item in candidates if priority == best][:1]
    return [item for _, item in candidates]


def recognize(image: bytes) -> tuple[str, list[dict[str, Any]]]:
    if not is_available():
        raise RuntimeError("本地 OCR 未安装，请运行 pip install -r requirements-ocr.txt")
    result = _engine()(image)
    if result.boxes is None or result.txts is None or result.scores is None:
        return "", []
    detections = zip(result.boxes, result.txts, result.scores)
    rows: list[tuple[float, float, list[tuple[float, str]]]] = []
    for box, text, score in sorted(detections, key=lambda entry: min(p[1] for p in entry[0])):
        if float(score) < 0.5:
            continue
        y = sum(point[1] for point in box) / 4
        height = max(point[1] for point in box) - min(point[1] for point in box)
        x = min(point[0] for point in box)
        if rows and abs(rows[-1][0] - y) < max(rows[-1][1], height) * 0.5:
            old_y, old_height, pieces = rows[-1]
            rows = [*rows[:-1], (old_y, old_height, [*pieces, (x, text)])]
        else:
            rows = [*rows, (y, height, [(x, text)])]
    lines = [" ".join(text for _, text in sorted(pieces)) for _, _, pieces in rows]
    return "\n".join(lines), parse_lines(lines)
