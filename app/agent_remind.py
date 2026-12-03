import os
import json
import re
import requests
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv("DIFY_REMIND_API_KEY")


def generate_reminder(category, ratio):
    url = "https://api.dify.ai/v1/workflows/run"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    payload = {
        "inputs": {
            "category": category,
            "ratio": ratio
        },
        "response_mode": "blocking",
        "user": "test_user"
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
        result = response.json()

        ai_data = result.get("data", {}).get("outputs", {}).get("result", "")

        # 清洗思考废话
        clean_text = re.sub(r"<think>.*?</think>", "", ai_data, flags=re.S).strip()

        return clean_text

    except requests.exceptions.RequestException as e:
        return f"生成提醒失败: {str(e)}"


if __name__ == "__main__":
    print("正在生成超支提醒...")
    reminder = generate_reminder("餐饮", 85)
    print("\n最终文案：", reminder)
