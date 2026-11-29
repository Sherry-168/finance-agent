"""本地假 Dify 工作流：没有 Key 时也能验证「前端 → 后端 → Dify 适配层」这条通路。

为什么需要它
------------
「Dify 已接入」有两种情况经常被混为一谈：
  1. 工作流在云端能跑（李语琛的 `agent.py` 手动执行能拿到 JSON）；
  2. **我们的服务**在运行时真的把请求打到了工作流（需要 `DIFY_API_KEY` + `LLM_PROVIDER=dify`）。
第 2 条才是「接上了」。没 Key 时，用这个假服务可以证明后端那条通路本身是完整的，
剩下的只是「填一个 Key」——而不是代码没写。

用法
----
    # 终端 1：起假工作流（默认 8199）
    python scripts/mock_dify.py --port 8199

    # 终端 2：让后端指向它
    set LLM_PROVIDER=dify
    set DIFY_API_KEY=app-mock
    set DIFY_BASE_URL=http://127.0.0.1:8199/v1
    python scripts/check_dify.py "昨天打车 32 块"

返回结构与真 Dify 完全一致：`{"data": {"status": "succeeded", "outputs": {"result": "<JSON 文本>"}}}`，
所以能顺带验证「输出是字符串里的 JSON 数组」这条最容易踩的兼容逻辑。
"""
from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 故意用一眼能认出来的商户名，避免把假数据当成真识别结果
MOCK_MERCHANT = "MOCK_DIFY 工作流"


def _build_payload(text: str) -> dict:
    """把问句变成两笔假账单：既验证数组取首条，也验证多笔拆单。"""
    numbers = re.findall(r"\d+(?:\.\d+)?", text or "")
    amount = float(numbers[0]) if numbers else 66.6
    return {
        "data": {
            "status": "succeeded",
            "outputs": {
                "result": json.dumps(
                    [
                        {
                            "amount": amount,
                            "category": "交通",
                            "merchant": MOCK_MERCHANT,
                            "occurred_at": "2026-11-28",
                            "note": "来自本地假工作流",
                        },
                        {
                            "amount": 8,
                            "category": "餐饮",
                            "merchant": MOCK_MERCHANT,
                            "occurred_at": "2026-11-28",
                        },
                    ],
                    ensure_ascii=False,
                )
            },
        }
    }


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 —— BaseHTTPRequestHandler 的命名约定
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}

        if not self.path.endswith("/workflows/run"):
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"message": "not found"}')
            return

        # 与真 Dify 一样要求 Bearer Key：少了它前端就会看到 401，便于验证鉴权头是否带上
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith("Bearer "):
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"message": "missing api key"}')
            return

        inputs = body.get("inputs") or {}
        # 多模态场景 inputs 里还有图片 base64（data:image/...），不能拿它当文本去正则，
        # 否则会把 base64 里的数字当成金额。优先取 user_input，其次取第一个非 data: 的字符串。
        text = str(inputs.get("user_input") or "")
        if not text:
            text = str(
                next(
                    (
                        value
                        for value in inputs.values()
                        if isinstance(value, str) and not value.startswith("data:")
                    ),
                    "",
                )
            )
        payload = _build_payload(text)

        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt: str, *args) -> None:  # 安静一点，别刷屏
        print(f"[mock-dify] {fmt % args}")


def main() -> int:
    parser = argparse.ArgumentParser(description="本地假 Dify 工作流")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8199)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[mock-dify] listening on http://{args.host}:{args.port}")
    print(f"[mock-dify] 把它当作 DIFY_BASE_URL 时请加上 /v1：http://{args.host}:{args.port}/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[mock-dify] bye")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
