# 自动化测试与评测报告（江为 · 五人分工新阶段）

> 日期：2026-12-01　·　分支：`main` @ `aae0f0e`（合并远程主线后）　·　Python 3.13 + FastAPI + SQLite

## 一、结论摘要

| 项目 | 结果 | 条件 |
|---|---|---|
| 离线回归（pytest） | **206 passed**（1 warning） | 零外部密钥、隔离临时库，不碰 `data/finance.db` |
| 固定双月账本自洽 | **9 passed** | 6 个 case：增长/下降/新增商户/零基期/不同天数/跨年 |
| ASR 真实样本 | 6/6 字符准确率 100%（CER=0） | 真实云端 `qwen3.8-omni-flash`，笔记本麦克风 × 安静/风扇 |
| OCR 三笔小票 | 3/3 金额精确匹配、整笔无需修改 | local / Dify 多模态，单笔小票 |
| 真实服务实测（本轮） | **未执行** | 本轮为交接阶段；联调后补，见 §四 |

## 二、离线回归（可重复）

```bash
pytest tests -q
```

- **样本数**：206 项用例，26 个测试文件
- **运行条件**：`tests/conftest.py` 在导入 `app.*` 前把 `DB_PATH` 指向系统临时库的唯一文件，并清空全部密钥类环境变量（`ASR_API_KEY` / `LLM_API_KEY` / `DIFY_API_KEY` / `VISION_API_KEY`），保证「零外部密钥、不联网、不写脏本地库」。
- **结果**：206 passed；唯一 warning 来自 starlette TestClient 的 anyio 别名弃用，与业务无关。

新增用例：
- `tests/test_two_month_ledger.py`（9 项）：固定账本的手算预期自洽 + 加载脚本隔离性。

## 三、评测样本（带口径）

见 `fixtures/sample_annotations.md`：

- **语音**：6 条（笔记本麦克风 × 安静/风扇），真实云端引擎，金额精确匹配率 100%、整笔无需修改率 100%。
- **OCR**：3 张小票，金额精确匹配率 100%、整笔无需修改率 100%；期望字段见 `fixtures/three_receipts.md`。
- 两项指标分开统计；样本量、设备、真实/模拟引擎随结果一起报告，mock 或小样本不冒充真实准确率。

## 四、依赖与待补（诚实边界）

按《五人分工与验收计划》§5 的交接顺序，江为先交付**三笔小票 + 固定双月账本**供四个方向共用，
联调后再提交「统计函数 / HTTP 接口 / 页面」三层对比结果。截至本报告：

- **已交付**：`fixtures/three_receipts.md`、`fixtures/two_month_ledger.json`、`fixtures/load_two_month_ledger.py`、`fixtures/sample_annotations.md`、手算预期测试（206 passed 中的 9 项）。
- **待四人落地**：蔡适伶的双期间归因函数、史雅萱的分析接口、李语琛的分析意图、林丹苗的对比页。全仓检索确认这些实现尚未合入（`logic/stats.py` 只有旧的 `month_over_month`），因此**三层对比测试与真实服务实测暂无法执行**，未伪造结果。
- **待补命令**（依赖就绪后）：
  ```bash
  # 统计函数层：对 fixtures/two_month_ledger.json 每个 case 比对贡献分解
  pytest tests/test_analysis_attribution.py -q        # 待蔡适伶实现后补
  # HTTP 接口层：POST /analysis/compare 返回与手算一致
  pytest tests/test_analysis_api.py -q                # 待史雅萱实现后补
  # 页面层：浏览器主链路（上传→纠错→确认→重试→查账→预算变化）
  pytest tests/test_browser_flow.py -q                # 待林丹苗提供稳定按钮名后补
  ```
- **真实服务实测**：需在 `docker compose up --build` 后按 README 复现两条验收场景（小票纠错幂等、消费分析可核对），由未参与部署的队友执行；本轮未做，不写“已通过”。

## 五、失败样例

当前离线回归无失败。联调阶段若出现失败，按 `fixtures/two_month_ledger.json` 的 case id 记录：
预期值（手算）vs 实际值（统计函数/接口/页面）vs 差异，三列并排，便于定位是哪一层算错。
