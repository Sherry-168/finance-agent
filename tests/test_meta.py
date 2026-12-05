"""账本类别接口（/categories、/categories/custom）测试。

审计报告 T2：`meta.py` 新增后没有测试，类别名校验、保留字冲突、重复创建等
分支完全裸奔，补上。
"""
from __future__ import annotations

import pytest

BASE = "/api/v1"


@pytest.fixture()
def clean_custom_categories(conn, api):
    """自定义类别是库级数据，用例之间必须清干净。"""
    with conn:
        conn.execute("DELETE FROM custom_categories")
    yield api
    with conn:
        conn.execute("DELETE FROM custom_categories")


def test_default_categories_are_the_eight_fixed_ones(clean_custom_categories):
    data = clean_custom_categories.get(f"{BASE}/categories").json()["data"]
    assert data["items"] == ["餐饮", "交通", "购物", "居住", "娱乐", "医疗", "教育", "其他"]


def test_custom_category_can_be_created_and_listed(clean_custom_categories):
    api = clean_custom_categories
    created = api.post(f"{BASE}/categories/custom", json={"name": "  宠物用品  "})
    assert created.json()["code"] == 0
    assert created.json()["data"] == {"name": "宠物用品", "items": ["宠物用品"]}
    assert api.get(f"{BASE}/categories/custom").json()["data"]["items"] == ["宠物用品"]


def test_custom_category_creation_is_idempotent(clean_custom_categories):
    api = clean_custom_categories
    for _ in range(3):
        assert api.post(f"{BASE}/categories/custom", json={"name": "订阅"}).json()["code"] == 0
    assert api.get(f"{BASE}/categories/custom").json()["data"]["items"] == ["订阅"]


@pytest.mark.parametrize(
    "name",
    [
        "",              # 空
        "   ",           # 纯空白 → strip 后为空
        "一" * 21,       # 超长
        "餐饮",          # 与固定类别冲突
        "全部",          # 与筛选标签冲突
        "自定义类别",    # 与前端保留文案冲突
        "总预算",
        "总额",
        "总额（不限类别）",
        "bad\nname",     # 控制字符（换行会被 UI 截断）
        "tab\tname",
    ],
)
def test_invalid_custom_category_names_are_rejected(clean_custom_categories, name):
    response = clean_custom_categories.post(f"{BASE}/categories/custom", json={"name": name})
    assert response.json()["code"] == 1001
    # 参数错误现在回 HTTP 422，并带 X-Error-Code（审计 B1）
    assert response.status_code == 422
    assert response.headers["X-Error-Code"] == "1001"


def test_custom_category_is_usable_for_records_and_budgets(clean_custom_categories):
    api = clean_custom_categories
    assert api.post(f"{BASE}/categories/custom", json={"name": "咖啡"}).json()["code"] == 0
    record = api.post(
        f"{BASE}/records",
        json={"amount": 28, "category": "咖啡", "occurred_at": "2026-12-05", "raw_text": ""},
    ).json()
    assert record["code"] == 0
    budget = api.post(
        f"{BASE}/budgets", json={"month": "2026-12", "category": "咖啡", "amount": 100}
    ).json()
    assert budget["code"] == 0
    item, = api.get(f"{BASE}/budgets/alerts", params={"month": "2026-12"}).json()["data"]["items"]
    assert item["category"] == "咖啡" and item["used"] == 28
