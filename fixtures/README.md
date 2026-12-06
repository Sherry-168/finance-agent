# 示例数据与验收示例使用说明

本目录是交付物里的**示例数据**：不用自己造数据，按下面的动线点一遍就能走完记账 → 查账 → 统计 → 预算提醒 → 双月归因。

> 所有示例只写入演示 / 夹具账号，**不会改你的个人账本**。真实账本是 `data/finance.db`（容器内 `/app/data/finance.db`）。

## 一、环境准备

- 启动服务：`docker compose --profile mobile up -d --build --wait`；后端 `http://localhost:8000/api/v1`，桌面 `http://localhost:7860`，手机 `http://localhost:7861`。
- 只跑本目录的两个加载脚本时，本机装 `httpx` 即可，走 `--mode api` 不需要数据库和其他项目依赖。
- 图片 OCR：Docker 默认 `INSTALL_LOCAL_OCR=1`（RapidOCR + ONNX），**不需要云端密钥**；`GET /api/v1/records/ocr/status` 可查引擎。
- 语音：需要自己的百炼密钥。默认配置是 `qwen3-asr-flash`（chat 协议）：

  ```dotenv
  ASR_PROVIDER=auto
  ASR_PROTOCOL=chat
  ASR_AUDIO_STYLE=data_url
  ASR_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
  ASR_MODEL=qwen3-asr-flash
  ASR_API_KEY=你的密钥
  ```

  换成全模态模型时改 `ASR_MODEL=qwen3.8-omni-flash`、`ASR_PROTOCOL=omni`。没有密钥就用文本输入，或 `ASR_PROVIDER=mock` 跑离线演示。
- Excel 导入只接受 `.xlsx`，最多 100 行。

## 二、文件清单

| 文件 | 位置 | 用途 |
|---|---|---|
| `demo_bills.csv` | `fixtures/` | 60 笔演示账本（2026-10 / 2026-11），页面一键灌入，看统计与查账 |
| `receipt_coffee.png` | `fixtures/receipts/` | OCR 小票，实收 **50.00**（有小计与折扣，必须取实收） |
| `receipt_metro.png` | `fixtures/receipts/` | OCR 交通小票，**4.00** |
| `receipt_takeout_aigc_label.png` | `fixtures/receipts/` | OCR 外卖小票，**43.50** |
| `wechat_pay_detail.jpg` | `fixtures/receipts/` | 真实微信支付详情截图（15.75 / 广东金融学院），用于演示"识别不准时人工修正" |
| `wechat_bill_list.jpg` | `fixtures/receipts/` | 真实微信账单列表（4 笔，合计 48.00），演示多笔账单的边界 |
| `excel_import_30.xlsx` | `fixtures/` | 30 行 × 5 列 Excel 批量导入样本 |
| `alert_fixture.json` | `fixtures/` | 4 条预算 + 5 笔流水，触发橙 / 红提醒横幅 |
| `two_month_ledger.json` | `fixtures/` | 6 个场景的双月归因夹具（手算预期） |
| `sample_annotations.md` | `fixtures/` | 三张小票的字段标注与易错点 |
| `three_receipts.md` | `fixtures/` | 三张小票的期望识别结果表 |

配套脚本：

- `scripts/load_alert_fixture.py`：写预算 + 流水，验证橙 / 红提醒。
- `scripts/load_two_month_ledger.py`：写双月账本夹具，打印四项归因验收值。

文字记账不需要样本文件，现场手写一句即可（如「昨天打车 32 块」「午饭 25，和同事 AA」）。

## 三、各文件怎么用

### `demo_bills.csv`（一键演示账本）

- 页面「演示入口」→「一键灌入演示数据」→「查看演示账本」。
- 60 笔覆盖两个月，本月总额约 `6081.03`（总预算 4000 → 超支），分类分布正常。
- 写入独立演示账本，不进个人明细 / 统计 / 预算。

### 三张小票 PNG（真实本地 OCR）
- 「记账对话」→「＋」→「相册识别」→ 选图 → 在草稿卡上确认入库。
- 预期：咖啡 `50.00` / 云咖 CLOUD COFFEE / 餐饮；地铁 `4.00` / 深圳地铁 / 交通；外卖 `43.50` / 黄焖鸡米饭 / 餐饮。
- 识别只出草稿，**确认后才入账**；金额与商户可在卡片上改。

### 微信支付截图 / 账单列表（真实截图）

这两张是真实微信截图（已裁掉交易单号）。同一张图在两种引擎下差别很大：

| 文件 | 内容 | 本地 OCR（RapidOCR） | 视觉模型（百炼 `qwen3-vl-plus`） |
|---|---|---|---|
| `wechat_pay_detail.jpg` | 广东金融学院 `15.75`，2026-12-05 16:41，商品：农家一碗香木桶饭 | 金额误读成 `75.00`、商户未识别 | **`15.75` / 餐饮 / 广东金融学院 / 2026-12-05 16:41**，全对 |
| `wechat_bill_list.jpg` | 4 笔：`15.75`、`15.75`（12-03）、`1.50`（湘小悦总店 12-02）、`15.00`（12-02），合计 `48.00` | 报「账单识别失败」 | **拆出 4 笔**，金额 / 商户 / 日期正确；年份被猜成 2023，需改成 2026 |

用视觉模型（与语音共用一把百炼 Key）：

```dotenv
OCR_PROVIDER=api
VISION_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
VISION_MODEL=qwen3-vl-plus
VISION_API_KEY=你的百炼 Key
```

- 用法还是「＋ → 相册识别」；失败时页面会提示改用文本输入，不会静默丢数据。
- 注意：三张 AIGC 小票用**本地 OCR** 更准（整单取实收）；视觉模型会把小票按商品行拆成多笔（例如咖啡拆成 32 + 22 − 4），这种场景选本地 OCR 或手动合成一笔。

### `excel_import_30.xlsx`（Excel 批量导入）

- 「记账对话」→「＋」→「Excel 导入」→ 选文件 → 预览草稿 → 勾选入库。
- 30 行 5 列（日期 / 金额 / 类别 / 商户 / 备注）；只预览不自动入库。
- 列名支持中文别名（日期、消费日期、金额（元）、类别、商户、备注等）。

### `alert_fixture.json`（预算提醒）

```bash
# 写入正在运行的后端并读回 /alerts（现场演示用，只依赖 httpx）
python scripts/load_alert_fixture.py --mode api --verify

# 或只写本地临时库自检（不碰个人账本）
python scripts/load_alert_fixture.py --db-path /tmp/alert_demo.db --verify
```

- 4 条预算 + 5 笔流水：餐饮 `90/100` → **橙色预警**；娱乐 `130/100` → **红色超支**；交通 `32/500` 正常；总预算 `222/2000` 正常。
- 脚本按夹具里的 `expected_status` 与 `expected_alerts` 断言，不一致会返回非 0。
- 刷新页面看顶部横幅；点「✕」关闭后刷新不复活；要反复演示用「重播」或 `POST /api/v1/alerts/replay`。

### `two_month_ledger.json`（双月归因）

```bash
python scripts/load_two_month_ledger.py --case growth --verify
python scripts/load_two_month_ledger.py --mode api --case growth --verify   # 走运行中的后端
```

- 打印四项验收值：差额 `100`、次数贡献 `40`、单价贡献 `60`、商户差额和 `100`，全部一致才算 PASS。
- 夹具日期固定；页面对话卡按「当天」锚定，所以页面上看同期对比时以脚本输出或 `POST /api/v1/analysis/compare` 的 JSON 为准。

### 文字与语音

- 对话里手写：「昨天打车 32 块」→ 草稿；「打车」→ 反问金额；「帮我用信用卡套现」→ 越界拒绝。
- 语音：点麦克风现场说一句；无密钥时会提示改用文本（可设 `ASR_PROVIDER=mock` 离线演示）。

### 本轮新增功能（演示时可顺带展示）

- **消费洞察**：统计页「本月洞察」卡，看商户 / 类别排行、每日序列与上月同期对比（`GET /stats/insights?month=`）。
- **导出 Excel**：明细页「按当前筛选导出 Excel」，下载 `.xlsx`。
- **退款 / 撤销 / 恢复**：记录页登记退款（需退款金额）；撤销后行变灰，可点「恢复记录」找回。
- **AA / 垫付**：草稿阶段选分摊口径，记录页登记待收并结算。
- **模板**：对话里说一句常用账目建模板，之后一键套用（初始为空，需要先建一个）。

## 四、推荐演示动线

1. 演示入口 → 一键灌入 60 笔 → 统计与查账。
2. 记账对话 → 相册识别三张小票 → 确认入库。
3. 记账对话 → Excel 导入 30 行 → 勾选入库。
4. 记账对话 → 手写一句话看解析 / 追问 / 拒绝；再现场用麦克风演示语音。
5. `python scripts/load_alert_fixture.py --mode api --verify` → 刷新看橙 / 红横幅 → 演示重播。
6. `python scripts/load_two_month_ledger.py --mode api --case growth --verify` → 核对 `100 = 40 + 60`。
7. 统计页看「本月洞察」→ 明细页导出 Excel → 记录页演示退款 / 撤销恢复（新功能，可选）。
8. 相册识别 `wechat_pay_detail.jpg`：配了视觉模型会直接得到 `15.75 / 广东金融学院 / 2026-12-05`；没配则把误读的 `75.00` 改成 `15.75`，正好演示"识别不准也能救"。

## 五、注意事项

- 示例数据写入的是演示 / 夹具账号（`demo_user` 或 `fixture_*`），与个人账本隔离；`POST /api/v1/demo/reset` 只清演示账本。
- 所有脚本都不联网（`--mode api` 只连本机后端）；真实密钥只放 `.env`，不进仓库。
- 小票图片是随仓库分发的示例图，识别结果依赖本地 OCR 模型；换票据时准确率需自行验证。
