"""自然语言 / 小票文本 → 结构化槽位（fields）。

职责边界（对齐 docs/api.md §2.1 与《项目方案设计文档》§9）：
- 本模块只产出槽位，不写库、不统计、不拼提示文案；
- 模型优先：有 Key 且输出合法就用；无 Key / 超时 / 输出不合法时退回规则解析；
- 金额换算（「3k」「三十二块」）由代码完成，不让模型算数；
- 时间缺失一律返回 None，由路由层反问，**绝不默认今天**。

解析后端可切换（验收项「LLM 调用可切 Dify」）：
- `LLM_PROVIDER=openai` → `_openai_parse()` 调 OpenAI 兼容的 chat/completions
- `LLM_PROVIDER=dify`   → `_dify_parse()` 调 `app.adapters.dify` 包的李语琛 Dify 工作流
两条路径都收敛到同一套槽位结构与 `_normalize_llm_fields()`，路由 / DAO / 前端无需改动。
"""
from __future__ import annotations

import calendar
import datetime as dt
import logging
import math
import re
from typing import Any

from app.adapters import dify
from app.adapters.receipt import DIRECTIONS, RECORD_STATUSES
from app.core.config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    LLM_TIMEOUT,
    has_llm_key,
    parser_provider,
)
from logic.classify import classify, is_valid_category, normalize_category

FIELDS = ("amount", "category", "merchant", "occurred_at", "note")

# 降级不是静默：模型超时 / 返回体不能解析时都要留一条日志。
# 早期这里是裸 `except Exception: return None`，线上模型报错时完全无感知，
# 只能看到"结果像规则解析"，排查不到根因（见审计报告 W2）。
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 文本识别规则

_CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000}

# 带货币单位的数字：「32块」「1.5k」「20 元」
_NUM_WITH_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(k|K|千|w|W|万|块钱|块|元)")
_UNIT_FACTOR = {"k": 1000, "K": 1000, "千": 1000, "w": 10000, "W": 10000, "万": 10000}
# 中文数字 + 货币单位：「三十二块」「一百五」
_CN_WITH_UNIT = re.compile(r"([零一二三四五六七八九十百千万两]+)\s*(?:块钱|块|元)")
# 去掉日期片段后再找裸数字，避免把「11月14日」的 11 当成金额
_DATE_NOISE = re.compile(r"\d{4}\s*[年/-]\s*\d{1,2}\s*[月/-]\s*\d{1,2}\s*[日号]?|\d{1,2}\s*月\s*\d{1,2}\s*[日号]?|\d{1,2}\s*[-/]\s*\d{1,2}|\d{1,2}\s*[日号]|\d{1,2}:\d{2}")
_DAY_WORDS = {"大前天": 3, "前天": 2, "昨天": 1, "昨日": 1, "今天": 0, "今日": 0}
_DATE_FULL = re.compile(r"(\d{4})\s*[年/-]\s*(\d{1,2})\s*[月/-]\s*(\d{1,2})")
_DATE_MONTH_DAY = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?")
_DATE_SHORT = re.compile(r"(?<!\d)(\d{1,2})\s*[-/]\s*(\d{1,2})(?!\d)")
_DOTTED_DATE = re.compile(r"(?<![\d.．])([0-9]{1,2})[.．]([0-9]{1,2})(?![\d.．])")
_DOTTED_DATE_REPLY = re.compile(r"(?:日期\s*(?:是|为)?\s*|是\s*)?([0-9]{1,2})[.．]([0-9]{1,2})\s*[日号]?[。！？]?")
# 「上周五 / 本周六 / 下周一」：周几按自然周（周一~周日）计算
_DATE_WEEK = re.compile(r"(上|本|这|下)\s*(?:周|星期|礼拜)\s*([一二三四五六日天1-7])")
# 「这个月 1 号 / 上个月 15 号 / 下月 3 日」
_DATE_MONTH_DAY_LABEL = re.compile(r"(这个月|本月|当月|上个月|上月|下个月|下月)\s*(\d{1,2})\s*[日号]")
# 中文小数金额：「两块五」→ 2.5（尾数按「角」处理，可带「毛/角」）
_CN_DECIMAL = re.compile(r"([零一二三四五六七八九十百两]+)\s*(?:块钱|块|元)\s*([零一二三四五六七八九])\s*[毛角]?")
# 记账意图提示：用于区分「缺金额待澄清」与「完全非记账输入」
_EXPENSE_HINT = re.compile(r"买|花|付|交|吃|喝|坐|打|充|消费|开销|支出|付款|缴费|记一笔")
_WEEKDAY_NUM = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7,
    "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7,
}


def _cn_to_number(text: str) -> float | None:
    """中文数字转阿拉伯数字，覆盖「三十二」「一百零五」「两千」等常见口语表述。

    口语里「一百五」「两百五」「一千五」「一万二」都是省略了末尾单位的写法，
    末尾数字应落在上一级单位的十分之一（一百五 = 150，不是 105）；中间出现
    「零」则表示后续数字就是精确个位（一百零五 = 105）。
    """
    total, section, number, matched = 0, 0, 0, False
    last_unit = 0
    zero_after_unit = False
    for ch in text:
        if ch in _CN_DIGIT:
            number = _CN_DIGIT[ch]
            if number == 0:
                zero_after_unit = True
            matched = True
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            section += (number or 1) * unit
            number = 0
            last_unit = unit
            zero_after_unit = False
            matched = True
        elif ch == "万":
            section = (section + number) * 10000
            total += section
            section = 0
            number = 0
            last_unit = 10000
            zero_after_unit = False
            matched = True
        else:
            return None
    if number:
        if last_unit >= 10 and not zero_after_unit:
            # 「一百五」→ 5 × 10；「一万二」→ 2 × 1000
            section += number * (last_unit // 10)
        else:
            section += number
    return float(total + section) if matched else None


def _extract_amount(text: str) -> float | None:
    """抽取金额（元）。优先带单位，其次中文数字，最后在去掉日期后的文本里找裸数字。"""
    for number, unit in _NUM_WITH_UNIT.findall(text):
        value = float(number)
        if unit in _UNIT_FACTOR:
            value *= _UNIT_FACTOR[unit]
        return round(value, 2)

    # 「两块五」这类中文小数要先于「两块」匹配，否则 0.5 会被丢掉
    dec = _CN_DECIMAL.search(text)
    if dec:
        whole = _cn_to_number(dec.group(1))
        frac = _CN_DIGIT.get(dec.group(2))
        if whole is not None and frac is not None:
            return round(whole + frac / 10, 2)

    cn = _CN_WITH_UNIT.search(text)
    if cn:
        value = _cn_to_number(cn.group(1))
        if value:
            return round(value, 2)

    cleaned = _DATE_NOISE.sub(" ", text)
    bare = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if bare:
        return round(float(bare.group(1)), 2)
    return None


def _extract_date(text: str, today: dt.date | None = None) -> str | None:
    """抽取消费日期，返回 YYYY-MM-DD；无法识别或日期非法时返回 None（不猜）。"""
    today = today or dt.date.today()

    for word, offset in _DAY_WORDS.items():
        if word in text:
            return (today - dt.timedelta(days=offset)).isoformat()

    # 「上周五」指上周（周一~周日）的周五，不是从今天往回最近的一个周五
    week = _DATE_WEEK.search(text)
    if week:
        prefix, token = week.group(1), week.group(2)
        weekday = _WEEKDAY_NUM.get(token)
        if weekday:
            monday = today - dt.timedelta(days=today.weekday())
            if prefix == "上":
                monday -= dt.timedelta(days=7)
            elif prefix == "下":
                monday += dt.timedelta(days=7)
            try:
                return (monday + dt.timedelta(days=weekday - 1)).isoformat()
            except OverflowError:
                return None

    # 「这个月 1 号」「上个月 15 号」「下月 3 日」
    labeled = _DATE_MONTH_DAY_LABEL.search(text)
    if labeled:
        label, day_text = labeled.group(1), labeled.group(2)
        if label in ("这个月", "本月", "当月"):
            year, month = today.year, today.month
        elif label in ("上个月", "上月"):
            first = today.replace(day=1)
            prev = first - dt.timedelta(days=1)
            year, month = prev.year, prev.month
        else:
            year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        # 遇到「2 月 30 号」这类不存在的日期，收敛到当月最后一天而不是静默丢掉
        day = min(int(day_text), calendar.monthrange(year, month)[1])
        try:
            return dt.date(year, month, day).isoformat()
        except ValueError:
            return None

    for pattern, groups in ((_DATE_FULL, 3), (_DATE_MONTH_DAY, 2), (_DATE_SHORT, 2)):
        match = pattern.search(text)
        if not match:
            continue
        parts = [int(match.group(i)) for i in range(1, groups + 1)]
        if groups == 3:
            year, month, day = parts
        else:
            month, day = parts
            year = today.year
            # 记账多为补记过去的账单：所说月份晚于当前月份时按去年处理
            # （如 1 月说「11 月 5 日」→ 去年 11 月；12 月说「1 月 5 日」→ 今年 1 月）
            if month > today.month:
                year -= 1
        try:
            return dt.date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


def _month_day(match: re.Match) -> str:
    return f"{match[1]}月{match[2]}日"


def dotted_date_reply(text: str) -> tuple[bool, str | None]:
    """A bare dotted number is a date when the conversation is awaiting one."""
    match = _DOTTED_DATE_REPLY.fullmatch(text.strip())
    return (True, _extract_date(_month_day(match))) if match else (False, None)


def _expand_dotted_date(text: str) -> str:
    """Rewrite a dotted date when the sentence separately marks the amount."""
    for match in _DOTTED_DATE.finditer(text):
        before, after = text[:match.start()], text[match.end():]
        if before.rstrip().endswith(("¥", "￥")) or _NUM_WITH_UNIT.match(text, match.start()):
            continue
        if after.lstrip().startswith(("日", "号")):
            return before + f"{match[1]}月{match[2]}" + after
        if _NUM_WITH_UNIT.search(before + " " + after) or (
            not before.strip() and re.search(r"\d", after)
        ):
            return before + _month_day(match) + after
    return text


def _rule_parse(text: str) -> dict[str, Any]:
    """无 LLM 时的兜底解析：关键词分类 + 规则抽金额与日期。"""
    amount = _extract_amount(text)
    category = classify(text)
    return {
        "amount": amount,
        "category": normalize_category(category),
        "merchant": None,
        "occurred_at": _extract_date(text),
        "note": "AA 分摊" if "aa" in text.lower() else None,
    }


# ---------------------------------------------------------------- LLM 实现


def _build_messages(text: str) -> list[dict[str, str]]:
    """构造抽取 Prompt：只允许输出单笔槽位 JSON，缺字段用 null。"""
    today = dt.date.today().isoformat()
    system = (
        "你是记账助手的信息抽取器。只做一件事：把用户的一句话提取成 JSON 对象，不要解释、不要计算、不要编造。\n"
        f"今天是 {today}。相对时间（昨天/前天/上周五）请换算成具体日期。\n"
        "字段：amount(数字，元，正数)、category(餐饮/交通/购物/居住/娱乐/医疗/教育/其他)、"
        "merchant(商户名或 null)、occurred_at(YYYY-MM-DD 或 null)、note(补充说明或 null)。\n"
        "用户没说的字段一律填 null，禁止猜测；金额用阿拉伯数字，不要带单位。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": text},
    ]


def _normalize_llm_fields(payload: dict[str, Any]) -> dict[str, Any] | None:
    """把模型输出收敛到契约槽位；金额无法解析或为负则视为不合法。"""
    amount = payload.get("amount")
    if isinstance(amount, bool):
        return None
    if isinstance(amount, str):
        if amount.strip().startswith("-"):
            return None
        amount = _extract_amount(amount)
    if amount is not None:
        if isinstance(amount, bool):
            return None
        try:
            amount = round(float(amount), 2)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(amount) or amount <= 0:
            return None

    occurred_at = payload.get("occurred_at") or payload.get("date")
    if isinstance(occurred_at, str):
        if re.match(r"^\d{4}-\d{2}-\d{2}", occurred_at):
            try:
                dt.datetime.fromisoformat(occurred_at)
            except ValueError:
                occurred_at = None
            else:
                # Dify 常返回「2026-12-04 00:00:00」；当天零点统一收敛成日期，
                # 与契约（YYYY-MM-DD 或 YYYY-MM-DD HH:MM）保持一致，前端展示也干净。
                if occurred_at.endswith((" 00:00:00", "T00:00:00")):
                    occurred_at = occurred_at[:10]
        else:
            occurred_at = _extract_date(occurred_at)
    else:
        occurred_at = None

    category = payload.get("category")
    category = category if isinstance(category, str) and is_valid_category(category) else None
    if amount is None and not category and not occurred_at:
        return None

    return {
        "amount": amount,
        "category": category,
        "merchant": payload.get("merchant"),
        "occurred_at": str(occurred_at) if occurred_at else None,
        "note": payload.get("note") or payload.get("description"),
    }


def _openai_parse(text: str) -> dict[str, Any] | None:
    """调 OpenAI 兼容接口（DeepSeek / Qwen / GLM）。

    任何异常都返回 None，由 `parse_text` 降级到规则解析——外部能力不可用时，
    应用仍能记账，而不是整条链路报错。
    """
    if not has_llm_key():
        return None

    import httpx

    try:
        response = httpx.post(
            f"{LLM_BASE_URL.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_API_KEY}"},
            json={
                "model": LLM_MODEL,
                "temperature": 0,
                "messages": _build_messages(text),
            },
            timeout=LLM_TIMEOUT,
            trust_env=False,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
    except Exception:
        # 降级是有意设计（LLM 不可用不能中断记账），但必须留痕：
        # 带上异常栈，线上排查"为什么突然都走规则解析"时才有据可查。
        logger.exception("OpenAI 兼容接口解析失败，降级到规则解析")
        return None

    payload = dify.extract_json(content)
    # 多笔小票模型可能直接给数组，单笔解析取第一条
    if isinstance(payload, list):
        payload = payload[0] if payload else None
    if not isinstance(payload, dict):
        return None
    return _normalize_llm_fields(payload)


def _dify_parse(text: str) -> dict[str, Any] | None:
    """调 Dify 工作流取单笔槽位；输出是数组时取首条（验收口径）。

    工作流侧已写死多轮追问与越界拒绝 Prompt，这里只做结构归一化；
    任何异常返回 None → 上层降级规则解析，语音 / 文本链路不会整条挂掉。
    """
    try:
        payload = dify.run_workflow(text)
    except dify.DifyError as exc:
        # 与 _openai_parse 一致：降级照旧，但要能在日志里看到是哪一级、为什么降。
        logger.warning("Dify 工作流解析失败，降级到规则解析：%s", exc)
        return None

    items = dify.result_list(payload)
    if not items:
        return None
    return _normalize_llm_fields(items[0])


def _llm_parse(text: str) -> dict[str, Any] | None:
    """按 `LLM_PROVIDER` 选择解析后端，失败返回 None 交给规则兜底。"""
    if parser_provider() == "dify":
        return _dify_parse(text)
    return _openai_parse(text)


# ---------------------------------------------------------------- 对外入口


def _is_rejected(text: str) -> bool:
    """识别非记账输入（纯灌水 / 天气写诗等），避免返回 code=0 的空白草稿。

    判定保持一致口径：既没有金额、也没有命中任何类别关键词、且不含记账动词时，
    视为非记账意图。缺金额但说了「水果 / 电影 / 买杯子」的仍走 clarify。
    """
    content = (text or "").strip()
    if not content:
        return True
    if _extract_amount(content) is not None or classify(content) != "其他":
        return False
    return not _EXPENSE_HINT.search(content)


def parse_text(text: str) -> dict[str, Any]:
    """把一句话解析成槽位，记录本轮实际使用的解析引擎。"""
    if unsupported_transaction(text):
        return {**dict.fromkeys(FIELDS), "_unsupported": True, "_rejected": True, "_parser_engine": "rules"}
    normalized_text = _expand_dotted_date(text)
    result = _llm_parse(normalized_text)
    if result is None:
        result = _rule_parse(normalized_text)
        engine = "rules"
    else:
        engine = parser_provider()
    result = {**result, "_parser_engine": engine}
    if normalized_text != text:
        result["occurred_at"] = _extract_date(normalized_text)
    if _is_rejected(normalized_text):
        result["_rejected"] = True
    return result


def unsupported_transaction(text: str) -> bool:
    """The ledger currently models expenses only; never invent a debit for income."""
    return bool(re.search(r"收入|工资|薪水|奖金|存钱|存款|储蓄|退款|退回|收到.*(?:款|钱|红包)|(?<!\d)[-−]\s*\d", text))


# 方向 / 状态的中文别名 → 规范枚举。视觉模型偶尔会回中文，这里统一收敛，
# 避免下游草稿 / 落库收到非预期值。值取自 receipt.DIRECTIONS / RECORD_STATUSES。
_DIRECTION_ALIASES = {
    "expense": "expense", "支出": "expense", "消费": "expense", "花费": "expense", "付款": "expense",
    "income": "income", "收入": "income", "收到": "income", "红包": "income", "工资": "income",
    "refund": "refund", "退款": "refund", "退款成功": "refund", "已退款": "refund", "退回": "refund",
    "transfer": "transfer", "转账": "transfer", "零钱通": "transfer", "提现": "transfer", "转存": "transfer",
}
_STATUS_ALIASES = {
    "completed": "completed", "已完成": "completed", "完成": "completed", "交易完成": "completed", "已支付": "completed", "支付成功": "completed",
    "pending": "pending", "待使用": "pending", "待收货": "pending", "待发货": "pending", "处理中": "pending", "待处理": "pending", "进行中": "pending",
    "refunded": "refunded", "退款成功": "refunded", "已退款": "refunded", "退款中": "refunded",
    "cancelled": "cancelled", "已取消": "cancelled", "取消": "cancelled", "交易关闭": "cancelled", "关闭": "cancelled",
    "unknown": "unknown", "未知": "unknown",
}
_DIRECTION_META_CATEGORY = {"income": "收入", "refund": "退款", "transfer": "转账"}


def _coerce_direction(value: Any) -> str | None:
    """把模型返回的方向（可能是中文/大小写）收敛成规范枚举；非法返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    canon = _DIRECTION_ALIASES.get(text) or _DIRECTION_ALIASES.get(text.lower())
    return canon if canon in DIRECTIONS else None


def _coerce_status(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    canon = _STATUS_ALIASES.get(text) or _STATUS_ALIASES.get(text.lower())
    return canon if canon in RECORD_STATUSES else None


def normalize_many(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把模型给出的多笔原始槽位逐个归一化，丢掉不合法的条目。

    供多模态拆单（长截图 / 多商品小票 / 账单截图）复用，避免 OCR 适配层自己写一套校验。
    与单笔解析不同，这里**必须要求有金额**：识别不到金额的行（合计、优惠、找零、UI 文字）
    不是一笔交易，留着只会让前端多出几张空确认卡。

    放开四方向：expense/income/refund/transfer 都生成草稿，不再丢弃收入 / 退款行；
    direction/status/account 只在原始 item 提供时才附加，保持对旧输出的向后兼容。
    """
    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue
        fields = _normalize_llm_fields(item)
        if fields is None or not fields.get("amount"):
            continue

        direction = _coerce_direction(item.get("direction"))
        status = _coerce_status(item.get("status"))
        account = item.get("account")
        if direction:
            fields["direction"] = direction
        if status:
            fields["status"] = status
        if account:
            fields["account"] = account

        if direction and direction != "expense":
            # 非支出：保留「收入 / 退款 / 转账」类目标签，不被归一化成「其他」
            raw_cat = item.get("category")
            if isinstance(raw_cat, str) and raw_cat in _DIRECTION_META_CATEGORY.values():
                fields["category"] = raw_cat
            else:
                fields["category"] = _DIRECTION_META_CATEGORY.get(direction, "其他")
        else:
            fields["category"] = normalize_category(fields["category"])
        normalized.append(fields)
    return normalized


def parse_text_many(text: str) -> list[dict[str, Any]]:
    """解析可能含多笔的输入（长截图转出的文本 / 多行小票），返回槽位列表。

    只有 Dify 工作流具备一次返回数组的能力；其他后端与所有异常都回退到单笔解析，
    保证 OCR 链路「最坏也能量出一笔」，而不是整页识别失败。
    """
    if parser_provider() == "dify":
        try:
            payload = dify.run_workflow(text)
        except dify.DifyError:
            payload = None
        if payload is not None:
            fields_list = normalize_many(dify.result_list(payload))
            if fields_list:
                return fields_list
    return [parse_text(text)]
