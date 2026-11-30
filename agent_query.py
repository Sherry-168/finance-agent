import os
import json
import requests
from dotenv import load_dotenv

load_dotenv()


def query_expense(question):
    url = "https://api.dify.ai/v1/workflows/run"
    api_key = os.getenv("DIFY_QUERY_API_KEY")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    payload = {
        "inputs": {
            "query": question
        },
        "response_mode": "blocking",
        "user": "test_user"
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
        result = response.json()

        outputs = result.get("data", {}).get("outputs", {})
        query_data = outputs.get("result")

        if not query_data:
            return {"error": "Dify 没有返回查询结果"}

        return query_data

    except requests.exceptions.RequestException as e:
        return {"error": str(e)}


if __name__ == "__main__":
    print("正在请求查账工作流...")
    res = query_expense("我上个月吃饭花了多少")
    print("\n最终结果：")
    print(json.dumps(res, indent=2, ensure_ascii=False))
