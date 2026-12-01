import os
import json
import re
import requests
from dotenv import load_dotenv
load_dotenv()
api_key = os.getenv("DIFY_ANALYSIS_API_KEY")


def analyze_expense(query, conversation_id=""):
    """
    调用归因分析 Chatflow
    :param query: 用户的提问，例如“那交通呢”
    :param conversation_id: 会话ID。第一次传空字符串，之后传入上一次返回的ID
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
        "conversation_id": conversation_id,
        "user": "test_user"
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

        # 返回解析后的字典 和 必须保存的 conversation_id
        return {
            "data": parsed_data,
            "conversation_id": result.get("conversation_id", "")
        }

    except requests.exceptions.RequestException as e:
        return {"error": str(e)}


if __name__ == "__main__":
    print("正在测试归因分析...")

    # 第一次提问
    res1 = analyze_expense("本月餐饮同比上月同期如何")
    print("\n第一次结果：", json.dumps(res1, indent=2, ensure_ascii=False))

    # 第二次提问
    if isinstance(res1, dict) and "conversation_id" in res1 and "data" in res1:
        conv_id = res1["conversation_id"]
        print("\n--- 正在发起带记忆的追问 ---")
        res2 = analyze_expense("那交通呢", conversation_id=conv_id)
        print("\n第二次结果（带记忆）：", json.dumps(res2, indent=2, ensure_ascii=False))
    else:
        print("\n第一次请求失败，无法进行多轮追问。")
