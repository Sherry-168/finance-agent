"""Dify 接入自检：确认 Key / 地址 / 开始节点变量名**真的**能跑通。

为什么需要它
------------
`LLM_PROVIDER=dify` 这条分支此前只有单元测试里的假响应，从没对真工作流发过请求；
「Dify 已接入」在答辩时很难自证。这个脚本给一次可复现的判定：

    python scripts/check_dify.py                  # 用默认例句
    python scripts/check_dify.py "瑞幸咖啡25块"    # 指定文本

退出码：0 = 调通且能解析；1 = 调通了但解析不出槽位；2 = 未配置（不联网，只打指引）。

它同时会打印「生效后端」——注意：设了 `LLM_PROVIDER=dify` 却没配 Key 时，
后端会自动回退 openai/规则解析（避免现场整链挂掉），所以不能只看 `LLM_PROVIDER` 就以为在用 Dify。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters import dify  # noqa: E402
from app.adapters.parser import parse_text  # noqa: E402
from app.core.config import DIFY_BASE_URL, DIFY_INPUT_KEY, LLM_PROVIDER, has_dify, parser_provider  # noqa: E402


def _guide() -> None:
    print("✗ 未配置 DIFY_API_KEY（不联网，只给指引）")
    print("  1) Dify 控制台 → 打开记账工作流 → 「API 访问」→ 创建密钥（app- 开头）")
    print("  2) 写进项目根目录 .env：")
    print("       LLM_PROVIDER=dify")
    print("       DIFY_API_KEY=app-xxxxxxxx")
    print(f"       DIFY_BASE_URL={DIFY_BASE_URL}")
    print(f"       DIFY_INPUT_KEY={DIFY_INPUT_KEY}   # 必须等于工作流「开始节点」的输入变量名")
    print("  3) 重新运行本脚本；容器内则 docker compose up -d 让 compose 注入 .env")
    print("  提示：没配 Key 时后端会自动回退 openai/规则解析，不会启动失败，但也演示不出 Dify。")


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    text = argv[0] if argv else "昨天打车 32 块"

    print(f"LLM_PROVIDER = {LLM_PROVIDER}")
    print(f"生效解析后端 = {parser_provider()}   （dify 表示真的会走工作流）")
    print(f"DIFY_BASE_URL = {DIFY_BASE_URL}")
    print(f"DIFY_INPUT_KEY = {DIFY_INPUT_KEY}")
    print(f"测试文本 = {text!r}")
    print("-" * 56)

    if not has_dify():
        _guide()
        return 2

    started = time.time()
    try:
        payload = dify.run_workflow(text)
    except dify.DifyError as exc:
        print(f"✗ 调用失败：{exc}")
        print("  对照检查：Key 是否过期 / 应用类型是否为「工作流 Workflow」（Chatflow 不支持 /workflows/run）")
        print(f"          / 工作流开始节点的变量名是否为 {DIFY_INPUT_KEY!r} / 网络或代理是否可达 {DIFY_BASE_URL}")
        return 1

    elapsed = time.time() - started
    print(f"✓ 工作流返回（{elapsed:.1f}s）：{json.dumps(payload, ensure_ascii=False)[:400]}")

    items = dify.result_list(payload)
    print(f"✓ 归一化后笔数：{len(items)}")
    if not items:
        print("✗ 返回里没有可用的槽位对象（检查工作流输出是否为 JSON 对象/数组）")
        return 1

    fields = parse_text(text)
    print(f"✓ 走 parse_text 的最终槽位：{json.dumps(fields, ensure_ascii=False)}")
    if fields.get("_parser_engine") != "dify":
        print("✗ 应用未使用 Dify 解析结果，本轮已回退规则或切换到其他引擎")
        return 1
    if not fields.get("amount"):
        print("! 槽位里没有金额——工作流输出字段名可能不是 amount（允许 amount/date/description 别名）")
        return 1
        return 1
    print("✓ Dify 接入可用")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
