"""自然语言查账的「时间换算」落点（纯函数）。

约定（对齐《项目方案设计文档》§5.2 / §9）：
LLM 只负责把自然语言拆成槽位（时间表达、类别、聚合方式），
本模块负责把「上月」「近 7 天」这类相对时间换算成绝对区间，
SQL 执行与算数由 dao / stats 完成——LLM 全程不参与算术。

时间区间内部统一「左闭右开 [start, end)」：
end 为次日 / 下月 1 日零点，避免 DATETIME 含时分秒时右闭漏掉当天记录。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from logic.classify import load_keywords


@dataclass
class QuerySpec:
    """一次查账的结构化参数。start/end 为 'YYYY-MM-DD'，区间左闭右开 [start, end)。"""
    start: str
    end: str
    categories: list[str] | None = None
    agg: str = "sum"      # sum / trend / share / top / compare
    group_by: str | None = None   # None / category / date
    order: str = "desc"   # top 的排序方向：desc=最多，asc=最少
    limit: int | None = None      # 「前 3 类」这类 Top-N
    compare_start: str | None = None
    compare_end: str | None = None
    compare_expr: str | None = None


def _d(d: date) -> str:
    return d.isoformat()


def _next_month(d: date) -> date:
    if d.month == 12:
        return date(d.year + 1, 1, 1)
    return date(d.year, d.month + 1, 1)


def _shift_month(d: date, months: int) -> date:
    y, m = d.year, d.month + months
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return date(y, m, 1)


_CN_TIME_NUM = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _time_count(token: str) -> int:
    """把「一 / 两 / 3 / 十二」这类计数转成整数（只覆盖时间表达里的小数字）。"""
    token = (token or "").strip()
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if token.startswith("十"):
        return 10 + _CN_TIME_NUM.get(token[1:], 0)
    if token.endswith("十"):
        return _CN_TIME_NUM.get(token[0], 0) * 10
    if "十" in token:
        left, _, right = token.partition("十")
        return _CN_TIME_NUM.get(left, 0) * 10 + _CN_TIME_NUM.get(right, 0)
    return _CN_TIME_NUM.get(token, 0)


def _month_bounds(year: int, month: int) -> tuple[str, str]:
    start = date(year, month, 1)
    return _d(start), _d(_next_month(start))


def _resolve_explicit_month(expr: str, today: date) -> tuple[str, str] | None:
    """解析「8 月 / 2026 年 8 月 / 去年 12 月」这类显式月份。"""
    mch = re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:份)?", expr)
    if mch:
        return _month_bounds(int(mch.group(1)), int(mch.group(2)))

    mch = re.fullmatch(r"(\d{4})-(\d{1,2})", expr)
    if mch:
        return _month_bounds(int(mch.group(1)), int(mch.group(2)))

    mch = re.fullmatch(r"(去年|今年|前年)\s*(\d{1,2})\s*月(?:份)?", expr)
    if mch:
        offset = {"去年": -1, "今年": 0, "前年": -2}[mch.group(1)]
        return _month_bounds(today.year + offset, int(mch.group(2)))

    mch = re.fullmatch(r"(\d{1,2})\s*月(?:份)?", expr)
    if mch:
        month = int(mch.group(1))
        year = today.year
        # 查账多为回看：说了一个晚于当前的月份，按去年处理（1 月说「12 月」→ 去年 12 月）
        if month > today.month:
            year -= 1
        return _month_bounds(year, month)
    return None


def resolve_time_range(expr: str, today: date | None = None) -> tuple[str, str]:
    """把时间表达解析成 (start, end)，左闭右开。无法识别时兜底为「本月」。"""
    today = today or date.today()
    e = (expr or "").strip()
    y, m = today.year, today.month

    explicit = _resolve_explicit_month(e, today)
    if explicit:
        return explicit

    if e in ("今天", "今日", "today"):
        return _d(today), _d(today + timedelta(days=1))
    if e in ("昨天", "昨日", "yesterday"):
        return _d(today - timedelta(days=1)), _d(today)
    if e in ("前天",):
        return _d(today - timedelta(days=2)), _d(today - timedelta(days=1))
    if e in ("大前天",):
        return _d(today - timedelta(days=3)), _d(today - timedelta(days=2))
    if e in ("本周", "这周", "this week"):
        monday = today - timedelta(days=today.weekday())
        return _d(monday), _d(today + timedelta(days=1))
    if e in ("上周", "上上周", "last week"):
        monday = today - timedelta(days=today.weekday() + (14 if e == "上上周" else 7))
        return _d(monday), _d(monday + timedelta(days=7))
    if e in ("本月", "这个月", "this month"):
        return _month_bounds(y, m)
    if e in ("上月", "上个月", "上上个月", "上上上个月", "last month"):
        shifts = {"上上上个月": -3, "上上个月": -2}.get(e, -1)
        start = _shift_month(date(y, m, 1), shifts)
        return _d(start), _d(_shift_month(start, 1))
    if e in ("下个月", "下下个月", "下月"):
        shifts = 2 if e == "下下个月" else 1
        start = _shift_month(date(y, m, 1), shifts)
        return _d(start), _d(_shift_month(start, 1))
    if e in ("今年", "this year"):
        return _d(date(y, 1, 1)), _d(date(y + 1, 1, 1))
    if e in ("去年", "last year"):
        return _d(date(y - 1, 1, 1)), _d(date(y, 1, 1))
    if e == "前年":
        return _d(date(y - 2, 1, 1)), _d(date(y - 1, 1, 1))

    if e in ("近半个月", "最近半个月"):
        return _d(today - timedelta(days=14)), _d(today + timedelta(days=1))

    mch = re.match(r"^(?:近|最近)\s*([零一二两三四五六七八九十\d]+)\s*天$", e)
    if mch:
        n = _time_count(mch.group(1))
        if n < 1:
            raise ValueError("查询天数必须大于零")
        start = today - timedelta(days=n - 1)
        return _d(start), _d(today + timedelta(days=1))

    mch = re.match(r"^(?:近|最近)\s*([零一二两三四五六七八九十\d]+)\s*(?:周|星期)$", e)
    if mch:
        n = _time_count(mch.group(1))
        if n < 1:
            raise ValueError("查询周数必须大于零")
        return _d(today - timedelta(days=n * 7 - 1)), _d(today + timedelta(days=1))

    mch = re.match(r"^(?:近|最近)\s*([零一二两三四五六七八九十\d]+)\s*个月$", e)
    if mch:
        n = _time_count(mch.group(1))
        if n < 1:
            raise ValueError("查询月份数必须大于零")
        start = _shift_month(date(y, m, 1), -(n - 1))
        return _d(start), _d(today + timedelta(days=1))

    # 兜底：视为本月
    return _month_bounds(y, m)


# ---------------------------------------------------------------- 槽位抽取

# 口语别名 → 8 类规范名（模型不可用时由本表兜底，模型可用时也用它校验）。
# 词典以 config/categories.json 为准，避免「录入能识别、查账识别不了」两套口径。
CATEGORY_ALIASES: dict[str, str] = {}
for _category, _keywords in load_keywords().items():
    CATEGORY_ALIASES[_category] = _category
    for _keyword in _keywords:
        CATEGORY_ALIASES.setdefault(_keyword, _category)
CATEGORY_ALIASES.update(
    {
        "吃饭": "餐饮",
        "饮食": "餐饮",
        "聚餐": "餐饮",
        "出行": "交通",
        "买东西": "购物",
        "水电": "居住",
        "看病": "医疗",
        "学习": "教育",
        "培训": "教育",
    }
)

# 显式月份：优先于「去年 / 今年」等宽泛时间词，避免「去年 12 月」被算成去年整年
_EXPLICIT_MONTH_RE = re.compile(
    r"(?P<full_year>\d{4})\s*年\s*(?P<full_month>\d{1,2})\s*月(?:份)?"
    r"|(?:(?P<rel_year>去年|今年|前年)\s*)?(?P<month>\d{1,2})\s*月(?:份)?"
)

# 时间表达：按「长词优先」排列，避免「上上个月」被「上个月」抢先命中
_TIME_PATTERNS: list[tuple[str, str]] = [
    (r"上上上个月", "上上上个月"),
    (r"上上个月", "上上个月"),
    (r"下下个月|下下月", "下下个月"),
    (r"下个月|下月", "下个月"),
    (r"最近\s*(?:一|1)\s*(?:周|星期)", "近7天"),
    (r"上上周|上上个星期", "上上周"),
    (r"前年", "前年"),
    (r"上个月|上月|上一个月", "上月"),
    (r"这个月|本月|这一个月", "本月"),
    (r"上个星期|上个礼拜|上周", "上周"),
    (r"这个星期|这个礼拜|这周|本周", "本周"),
    (r"去年", "去年"),
    (r"今年", "今年"),
    (r"大前天", "大前天"),
    (r"前天", "前天"),
    (r"昨天|昨日", "昨天"),
    (r"今天|今日", "今天"),
]

_TOP_HINTS = ("最多", "哪类", "哪一类", "哪个类别", "占比", "比重", "排行", "排名")
_TREND_HINTS = ("趋势", "每天", "每日", "走势", "按天")
# 「哪天花得最多」和「哪类花得最多」都是 top，但分组维度不同——靠这两个词区分
_DAY_HINTS = ("哪天", "哪日", "哪一天", "哪几天")
# 反向：最少 / 最低
_MIN_HINTS = ("最少", "最低", "最省", "花得最少", "最小")
# 环比：出现这些词且带「比/对比/环比」才触发
_COMPARE_MARKERS = ("环比", "对比", "比上", "比去年", "跟上", "和上", "较上")
_COMPARE_BASES = (("上个月", "上月"), ("上月", "上月"), ("上周", "上周"), ("上个星期", "上周"), ("去年", "去年"))

_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _parse_limit(text: str) -> int | None:
    """解析「前 3 类 / top5 / 前三」这类 Top-N。"""
    mch = re.search(r"(?:前|top|TOP|Top)\s*(\d+|[一二三四五六七八九十])", text)
    if not mch:
        return None
    token = mch.group(1)
    value = int(token) if token.isdigit() else _CN_NUM.get(token)
    if not value:
        return None
    return max(1, min(value, 10))  # 问句里 Top-N 很少超过 10，限幅避免怪输入


def extract_slots(question: str, today: date | None = None) -> dict:
    """从自然语言问题抽取查账槽位（时间 / 类别 / 聚合方式 / 排序方向 / Top-N / 环比基准）。

    返回 {time_expr, time_inferred, start, end, categories, agg, group_by, order, limit,
    compare_expr, compare_start, compare_end}，其中区间左闭右开。
    时间识别不到时兜底「本月」，并把兜底写进 time_expr，便于前端提示用户。
    """
    today = today or date.today()
    text = question or ""
    time_expr = "本月"
    time_inferred = True

    explicit = _EXPLICIT_MONTH_RE.search(text)
    if explicit:
        if explicit.group("full_year"):
            time_expr = f"{int(explicit.group('full_year')):04d}-{int(explicit.group('full_month')):02d}"
        elif explicit.group("rel_year"):
            time_expr = f"{explicit.group('rel_year')}{int(explicit.group('month')):02d}月"
        else:
            time_expr = f"{int(explicit.group('month')):02d}月"
        time_inferred = False
    else:
        for pattern, expr in _TIME_PATTERNS:
            if re.search(pattern, text):
                time_expr = expr
                time_inferred = False
                break
        else:
            mch = re.search(r"(?:近|最近)\s*([零一二两三四五六七八九十\d]+)\s*(?:天|周|星期)", text)
            if mch:
                n = _time_count(mch.group(1))
                unit = re.search(r"(天|周|星期)", mch.group(0))
                days = n * 7 if unit and unit.group(1) in ("周", "星期") else n
                # 即使 n=0 也保留表达式，让 resolve_time_range 抛「必须大于零」，
                # 不要静默兜底成本月。
                time_expr = f"近{days}天"
                time_inferred = False
            if time_inferred and ("半个月" in text) and re.search(r"近|最近", text):
                time_expr = "近半个月"
                time_inferred = False
            if time_inferred:
                mch = re.search(r"(?:近|最近)\s*([零一二两三四五六七八九十\d]+)\s*个?月", text)
                if mch:
                    n = _time_count(mch.group(1))
                    time_expr = f"近{n}个月"
                    time_inferred = False

    categories = sorted({name for alias, name in CATEGORY_ALIASES.items() if alias in text})

    # ---- 环比：「这个月比上个月多花多少」
    compare_expr: str | None = None
    if any(marker in text for marker in _COMPARE_MARKERS):
        for alias, canonical in _COMPARE_BASES:
            if alias in text:
                compare_expr = canonical
                break

    # 环比时「主区间」是当前周期，不是被比较的那个：
    # 「这个月比上个月」里 `_TIME_PATTERNS` 会先命中「上个月」，如果不纠正，
    # 当前区间和基准区间会双双落在上月，答案变成「10 月比 10 月多 0 元」。
    if compare_expr:
        time_expr = {"上月": "本月", "上周": "本周", "去年": "今年"}.get(compare_expr, time_expr)
        time_inferred = False

    # ---- 聚合方式 + 分组维度
    order = "desc"
    group_by: str | None = None
    if any(hint in text for hint in _TREND_HINTS):
        agg, group_by = "trend", "date"
    elif compare_expr:
        agg, group_by = "compare", None
    elif any(hint in text for hint in (*_TOP_HINTS, *_DAY_HINTS, *_MIN_HINTS)):
        agg, group_by = "top", "date" if any(h in text for h in _DAY_HINTS) else "category"
        if re.search(r"商户|哪家|店家", text):
            group_by = "merchant"
    else:
        agg, group_by = "sum", None

    if agg == "top" and any(hint in text for hint in _MIN_HINTS):
        order = "asc"

    start, end = resolve_time_range(time_expr, today)
    compare_start = compare_end = None
    if compare_expr:
        compare_start, compare_end = resolve_time_range(compare_expr, today)

    return {
        "time_expr": time_expr,
        "time_inferred": time_inferred,
        "start": start,
        "end": end,
        "categories": categories,
        "agg": agg,
        "group_by": group_by,
        "order": order,
        "limit": _parse_limit(text),
        "compare_expr": compare_expr,
        "compare_start": compare_start,
        "compare_end": compare_end,
    }


def slots_from_dify(payload: dict | None, question: str, today: date | None = None) -> dict | None:
    """将已知的工作流意图映射到本地查账槽位，保留本地日期和金额口径。"""
    if not isinstance(payload, dict) or payload.get("time_range") not in (None, "same_period"):
        return None
    intent = payload.get("intent")
    if intent == "comparison":
        slots = extract_slots(question, today)
        if not slots["compare_expr"]:
            granularity = "上周" if re.search(r"周|星期", question) else "上月"
            slots = extract_slots(f"{question} 对比{granularity}", today)
        return {**slots, "agg": "compare", "group_by": None}
    if intent == "merchant_comparison":
        return {**extract_slots(question, today), "agg": "top", "group_by": "merchant"}
    if intent == "detail":
        return {**extract_slots(question, today), "agg": "sum", "group_by": None}
    return None
