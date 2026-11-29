"""`agent.py`（仓库根）—— 兼容入口，实现见 `app/agent.py`，传输层见 `app/adapters/dify.py`。

保留这个文件只是为了 `from agent import add_expense` 这种老写法不失效
（历史上脚本 / 别人的笔记都这么 import）。**不要在这里写新逻辑**：
三份 Dify 客户端并存过一次，已经踩过「改了 A、跑的是 B」的坑。
"""
from __future__ import annotations

from app.agent import add_expense  # noqa: F401  兼容再导出

if __name__ == "__main__":
    print(add_expense("昨天在瑞幸买饮料花了25块"))
