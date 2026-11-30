"""`agent_query.py` —— 查账能力的兼容壳（**不再是实现**）。

为什么收口
----------
李语琛交付的这版是**第二个 Dify 工作流**（独立 Key `DIFY_QUERY_API_KEY`、独立输入变量 `query`），
它把答案连同数字一起算完返回。这和项目红线冲突：

> **LLM 只做理解，所有算账、统计、预算判断一律由 Python + SQL 完成。**

如果直接采信工作流返回的金额，就失去"数据库是唯一事实来源"的保证——同一个问题问两次
可能给出两个数，而且无法解释是怎么算的。

所以查账统一走 `logic/query_parser`（槽位）+ `app/routers/query`（SQL 聚合 + 模板拼句），
本模块只保留 `query_expense(question)` 这个对外签名，内部委托同一套实现。
返回值结构与 `/query` 一致：`{slots, answer_text, table}`；异常时返回 `{"error": "..."}`，
与李语琛原实现的失败契约保持一致，调用方不需要改。

如果以后确实想用 Dify 做查账理解，正确做法是**只让它产出槽位 JSON**
（时间 / 类别 / 聚合方式），数字仍由 SQL 算——那是一个 `QUERY_PROVIDER=dify` 的槽位分支，
不是把答案整段交给模型。
"""
from __future__ import annotations

from typing import Any


def query_expense(question: str) -> dict[str, Any]:
    """把一句查账问句交给统一的本地实现，返回与 `/query` 相同结构。

    Returns:
        `{slots, answer_text, table}`；出错返回 `{"error": "..."}`。

    Note:
        直接复用 `app/routers/query.query_records`（它就是普通函数），避免第二套
        聚合逻辑；连接按需建立并在结束时关闭。
    """
    try:
        from app.core.db import get_connection, init_database
        from app.routers.query import QuestionRequest, query_records

        init_database()  # 脚本单独运行时保证表存在（幂等）
        with get_connection() as conn:
            data = query_records(QuestionRequest(question=question), conn)
    except Exception as exc:  # noqa: BLE001 —— 保持原实现的「失败返回 error 字典」契约
        return {"error": str(exc)}

    return data.get("data") or {"error": "查账没有返回结果"}


if __name__ == "__main__":
    import json

    print("查询：我上个月吃饭花了多少")
    print(json.dumps(query_expense("我上个月吃饭花了多少"), indent=2, ensure_ascii=False))
