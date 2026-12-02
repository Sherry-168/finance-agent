import os
import json
import re
import requests
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv("DIFY_ANALYSIS_API_KEY")

def analyze_expense(query):
    """
    调用归因分析 Chatflow (无状态模式)
    :param query: 后端拼好的完整上下文语句，或用户的单次提问
    """
    url = "https://api.dify.ai/v1/chat-messages"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    payload = {
        "inputs": {
            "query": query
        },
        "query": query,
        "response_mode": "blocking",
        "user": "test_user" # 无状态模式下，user 随便填个固定值就行
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)

        if response.status_code != 200:
            print("【Dify 返回的详细错误】：", response.text)

        response.raise_for_status()
        result = response.json()

        ai_text = result.get("answer", "")

        clean_text = re.sub(r"<think>.*?</think>", "", ai_text, flags=re.S).strip()

        try:
            parsed_data = json.loads(clean_text)
        except json.JSONDecodeError:
            return {"error": f"未能解析出 JSON，原始返回: {clean_text}"}

        return {
            "data": parsed_data
        }

    except requests.exceptions.RequestException as e:
        return {"error": str(e)}


if __name__ == "__main__":
    print("正在测试归因分析（无状态模式）...")

    # 测试 1：正常单次提问
    res1 = analyze_expense("本月餐饮同比上月同期如何")
    print("\n测试 1（单次）：", json.dumps(res1, indent=2, ensure_ascii=False))

    # 测试 2：模拟后端拼好的长句（把上下文塞进去）
    print("\n--- 正在发起模拟上下文追问 ---")
    context_query = "用户上一句问的是本月餐饮同比，现在用户追问：那交通呢"
    res2 = analyze_expense(context_query)
    print("\n测试 2（带上下文长句）：", json.dumps(res2, indent=2, ensure_ascii=False))
