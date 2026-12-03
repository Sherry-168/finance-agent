# 第三周数据层交接说明（蔡适伶 → 史雅萱 / 江为）

> 对应《五人分工与验收计划》§3「蔡适伶｜数据库、统计与归因算法」。
> 本文件是数据层交付物的使用说明，正式口径以 `docs/db-design.md` 为准。

---

## 一、交付清单

| 文件 | 内容 |
|---|---|
| `logic/stats.py` | 新增 `compare_ranges` / `compare_periods` / `merchant_diff`（双期间归因） |
| `db/schema.sql` | `records` 新增 `confirm_key` 列；确认键唯一索引（部分索引） |
| `db/dao.py` | `DEMO_LEDGER` 常量、`ConfirmKeyConflict` 异常、`migrate()` 迁移、`add_record(confirm_key=...)` 幂等 |
| `tests/test_compare.py` | 双期间归因 + 商户汇总 + 日期解析测试 |
| `tests/test_confirm_key.py` | 确认键幂等 + 账本隔离 + 迁移一致性测试 |

---

## 二、给史雅萱（后端）

### 1. 计算函数签名与字段单位

```python
from logic.stats import compare_ranges, compare_periods, merchant_diff

# ① 日期区间解析（返回左闭右开区间，含实际日期与天数）
ranges = compare_ranges(as_of="2026-11-25", mode="same_period")   # 或 "full_month"
# -> {
#      "current": {"start": "2026-11-01", "end": "2026-11-26", "days": 25},
#      "base":    {"start": "2026-10-01", "end": "2026-10-26", "days": 25},
#      "mode": "same_period",
#    }

# ② 归因分解（current/base 已经是「账本内 + 类别筛选 + confirmed=1」的流水列表）
result = compare_periods(current_records, base_records)
# -> {
#      "current": {"total_cents": 30000, "count": 12, "avg_cents": 2500.0},
#      "base":    {"total_cents": 20000, "count": 10, "avg_cents": 2000.0},
#      "diff_cents": 10000,              # 本期 − 基期（分）
#      "change_pct": 50.0,               # 基期为 0 时是 None
#      "mode": "full",                   # full / new_only / removed_only
#      "count_contribution_cents": 4000, # 次数贡献（分），new_only/removed_only 时是 None
#      "price_contribution_cents": 6000, # 单价贡献（分）
#    }

# ③ 商户汇总（未知商户单独一组，各组 diff 之和 = 总差额）
items = merchant_diff(current_records, base_records)
# -> [{"merchant": "瑞幸", "current_cents": ..., "base_cents": ..., "diff_cents": ...}, ...]
#    merchant 为 None 表示「未填商户」组
```

**单位约定**：所有 `*_cents` 字段是「分」（int）；`avg_cents` 是「分/笔」（float，已 round 到 4 位）。
对外返回「元」时整体 ÷100（用 `logic.money.cents_to_yuan`）。前端不换算。

### 2. 分析接口建议流程（只读）

```
1. 入参校验：月份/日期、类别、比较口径（same_period | full_month）
2. ranges = compare_ranges(as_of, mode)
3. cur = query_records(ranges.current, category, confirmed=1, user_id=账本)
   base = query_records(ranges.base, category, confirmed=1, user_id=账本)
4. summary = compare_periods(cur, base)      # 两期差额 + 归因
5. merchants = merchant_diff(cur, base)       # 商户证据
6. 转元返回：{ ranges, summary, merchants }（明细接口复用同一套 start/end/category 筛选）
```

### 3. 确认键幂等（POST /records）

- 前端发起入库时生成一个 `confirm_key`（uuid），**重试时复用同一键**。
- 请求体透传 `confirm_key`，后端调 `dao.add_record(..., confirm_key=key)`：
  - 正常 → 返回新 id；
  - 同键同内容重试 → 返回**原 id**（`catch ConfirmKeyConflict` 之外的正常路径，函数已内部处理）；
  - 同键不同内容 → 抛 `dao.ConfirmKeyConflict`，后端捕获返回冲突（建议复用 1001 或新增错误码）。

### 4. 演示账本隔离

`app/routers/demo.py` 里把 `user_id` 从 `DEFAULT_USER_ID` 换成 `dao.DEMO_LEDGER`，共 3 处：

1. `_seed_budgets(...)` → `dao.set_budget(..., user_id=dao.DEMO_LEDGER)`
2. `load_demo(...)` → `dao.query_records(..., user_id=dao.DEMO_LEDGER)` 与 `dao.add_records(..., user_id=dao.DEMO_LEDGER)`
3. `reset_demo(...)` → `dao.delete_all_records / delete_all_budgets / clear_notifications(..., user_id=dao.DEMO_LEDGER)`

这样 `demo/reset` 只清演示账本，个人流水、预算、提醒保留（对应验收场景「清空演示账本后，个人流水仍然保留」）。

---

## 三、给江为（测试）

### 1. 可手算的归因期望值

**验收样例**：基期 10 笔共 200 元，本期 12 笔共 300 元。

| 量 | 手算 | 期望 |
|---|---|---|
| 基期均价 | 200 ÷ 10 | 20 元 |
| 本期均价 | 300 ÷ 12 | 25 元 |
| 总差额 | 300 − 200 | **+100 元** |
| 次数贡献 | (12 − 10) × 20 | **+40 元** |
| 单价贡献 | 12 × (25 − 20) | **+60 元** |

验证点：`次数贡献 + 单价贡献 = 总差额`（40 + 60 = 100）。

### 2. 商户差额可手算样例

两期按商户分组求和，`本期 − 基期`，各组之和 = 总差额：

```
基期：瑞幸 3×20=60，地铁 4×5=20          → 合计 80
本期：瑞幸 4×25=100，地铁 2×5=10，未知 20  → 合计 130
总差额 = 130 − 80 = 50

商户差额：瑞幸 +40，地铁 −10，未知 +20
校验：40 + (−10) + 20 = 50 ✓（未知商户单列一组）
```

### 3. 建议覆盖的边界（配合你的固定日期双月账本）

| 场景 | 期望 |
|---|---|
| 增长 | 次数、单价贡献均为正，之和 = 差额 |
| 下降 | 贡献可为负，之和仍 = 差额 |
| 新增商户 | 基期无该商户，`merchant_diff` 里 base=0，diff=本期金额 |
| 零基期 | `mode=new_only`，`change_pct=None`，跳过归因 |
| 月份天数不同 | `compare_ranges` 两边取相同天数（如 3/31 → 各 28 天） |
| 跨年 | 1 月对比去年 12 月，区间正确 |

### 4. 确认键幂等测试点

- 同一 `confirm_key` 连发两次同内容 → 返回同一个流水 id，只入库一条；
- 同一 `confirm_key` 发不同内容 → 返回冲突；
- 同日、同商户、同金额的两笔（不同 `confirm_key` 或不带键）→ 分别入账（两条流水）。
