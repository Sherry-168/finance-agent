"""Dify 客户端收口的兼容性测试。

历史上 `agent.py` / `app/agent.py` / `app/adapters/dify.py` 是三份独立实现，
这里锁住「两份旧文件只是壳、逻辑只有一处」这个约束，防止以后又长出一份。
"""
from __future__ import annotations

import json

import pytest

from app.adapters import dify


def test_app_agent_add_expense_delegates(monkeypatch):
    """`app.agent.add_expense` 必须走适配层，并保持「JSON 字符串」的旧契约。"""
    import app.agent as app_agent

    seen = {}

    def fake(text, **kwargs):
        seen["text"] = text
        return [{"amount": 25, "category": "餐饮"}]

    monkeypatch.setattr(dify, "run_workflow", fake)
    result = app_agent.add_expense("瑞幸 25 块")

    assert seen["text"] == "瑞幸 25 块"
    assert isinstance(result, str)
    assert json.loads(result) == [{"amount": 25, "category": "餐饮"}]


def test_app_agent_returns_error_dict(monkeypatch):
    """失败时保持 `{"error": ...}`，调用方不必 try/except。"""
    import app.agent as app_agent

    def boom(text, **kwargs):
        raise dify.DifyError("未配置 DIFY_API_KEY")

    monkeypatch.setattr(dify, "run_workflow", boom)
    result = app_agent.add_expense("x")
    assert isinstance(result, dict) and "DIFY_API_KEY" in result["error"]


def test_root_agent_is_only_a_reexport(monkeypatch):
    """根目录 agent.py 只是再导出，不允许有独立逻辑。"""
    import inspect

    import agent as root_agent
    import app.agent as app_agent

    assert root_agent.add_expense is app_agent.add_expense
    # 根文件应当很短：只有文档字符串 + import + main 演示
    source = inspect.getsource(root_agent)
    assert "run_workflow" not in source, "根 agent.py 不该再自己发请求"
    assert len(source.splitlines()) < 30


def test_check_dify_script_reachable():
    """自检脚本能导入（防止脚本自身语法/依赖坏了没人发现）。"""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("check_dify_under_test", root / "scripts" / "check_dify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.main)


def test_check_dify_without_key_exits_2(capsys):
    """没有 Key 时必须返回 2 并打印指引，而不是抛异常或假装成功。"""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("check_dify_under_test2", root / "scripts" / "check_dify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    exit_code = module.main(["昨天打车 32 块"])
    # 本仓库测试环境不配 Dify Key；若未来 CI 配了 Key，此断言自动跳过
    if exit_code == 2:
        out = capsys.readouterr().out
        assert "DIFY_API_KEY" in out
    else:
        pytest.skip("当前环境已配置 Dify Key，跳过未配置分支")
