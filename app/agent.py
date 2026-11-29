"""`app.agent` —— Dify 记账工作流的兼容壳（**不再是实现**）。

为什么变成壳
------------
仓库里一度有三份 Dify 客户端：根目录 `agent.py`、本文件、`app/adapters/dify.py`。
三份逻辑只要有一处改动没同步，就会出现「本地能跑线上不能跑」这种事，而且排查时
根本分不清谁在生效。现在统一收口：

    app/adapters/dify.py      唯一传输层（可配置地址/超时/输入变量、数组与对象双兼容）
        ↑
    app/agent.py（本文件）     保留 `add_expense(user_input)` 这个交付签名
        ↑
    agent.py（仓库根）         再导出一次，兼容 `from agent import add_expense`

返回值契约与李语琛最初的实现保持一致：成功返回 JSON 字符串，失败返回 `{"error": "..."}`。
所以调用方不用改，但只有 `app/adapters/dify.py` 一处需要维护。
"""
from __future__ import annotations

import json
from typing import Any

from app.adapters import dify


def add_expense(user_input: str) -> str | dict[str, Any]:
    """把一句话交给 Dify 工作流，返回 JSON 字符串（数组或对象）。

    Raises 不出本函数：与李语琛原实现一致，失败以 `{"error": "..."}` 返回，
    方便调用方用 `isinstance(result, dict)` 判断，也避免把网络异常抛到路由层。
    """
    try:
        payload = dify.run_workflow(user_input)
    except dify.DifyError as exc:
        return {"error": str(exc)}

    if isinstance(payload, (dict, list)):
        return json.dumps(payload, ensure_ascii=False)
    return str(payload)


if __name__ == "__main__":
    print(add_expense("昨天在瑞幸买饮料花了25块"))
