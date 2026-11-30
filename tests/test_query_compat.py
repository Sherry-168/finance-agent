"""`agent_query.py` 收口测试：查账只允许一套实现，且不联网。

李语琛原来那版会调第二个 Dify 工作流，把金额一起算好返回——违反「LLM 不算数」红线。
收口后 `query_expense()` 必须走本地 SQL 聚合，且**绝不发网络请求**。
"""
from __future__ import annotations

import datetime as dt

from db import dao

TODAY = dt.date.today()
MONTH = TODAY.strftime("%Y-%m")
DAY = f"{MONTH}-05"


def test_query_expense_uses_local_engine(api, conn):
    """返回结构与 /query 一致，金额来自数据库。"""
    import agent_query

    dao.add_record(conn, {"amount_cents": 12345, "category": "餐饮", "occurred_at": f"{DAY} 12:00"})

    result = agent_query.query_expense("这个月餐饮花了多少")
    assert "answer_text" in result and "slots" in result
    assert "123.45" in result["answer_text"]
    assert result["slots"]["categories"] == ["餐饮"]


def test_query_expense_never_calls_dify(monkeypatch):
    """收口后不允许再打 Dify：把网络入口换成"一调就炸"，函数仍应正常返回。"""
    import agent_query

    from app.adapters import dify

    def boom(*args, **kwargs):
        raise AssertionError("查账不该调用 Dify 工作流")

    monkeypatch.setattr(dify, "run_workflow", boom)
    result = agent_query.query_expense("上个月哪类花得最多")
    assert "error" not in result
    assert result.get("answer_text")


def test_query_expense_error_contract(monkeypatch):
    """异常时保持 `{"error": ...}` 契约（与李语琛原实现一致）。"""
    import agent_query
    import app.routers.query as query_module

    def boom(_payload, _conn):
        raise RuntimeError("数据库炸了")

    monkeypatch.setattr(query_module, "query_records", boom)
    result = agent_query.query_expense("这个月花了多少")
    assert "error" in result and "数据库炸了" in result["error"]


def test_query_expense_module_has_no_http_client():
    """静态约束：壳文件里不该再出现 requests/httpx 这类网络客户端。"""
    from pathlib import Path

    source = Path(__file__).resolve().parent.parent.joinpath("agent_query.py").read_text(encoding="utf-8")
    assert "requests.post" not in source
    assert "httpx.post" not in source
    assert "api.dify.ai" not in source
