"""
core/llm.py —— LLM 客户端封装
复用第四章的调用方式：基于 OpenAI 兼容 API。
"""
import os
from openai import OpenAI
from dotenv import load_dotenv
from typing import List, Dict

# 让 import 时能读到项目根目录 .env
load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".env"))


class LLM:
    """极简 LLM 客户端，兼容 DeepSeek/OpenAI 等 API。"""

    def __init__(self, model: str = None, api_key: str = None, base_url: str = None):
        self.model = model or os.getenv("LLM_MODEL_ID", "deepseek-chat")
        api_key = api_key or os.getenv("LLM_API_KEY")
        base_url = base_url or os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
        if not api_key:
            raise ValueError("LLM_API_KEY 未配置")
        self.client = OpenAI(api_key=api_key, base_url=base_url)

    def think(self, messages: List[Dict[str, str]], temperature: float = 0) -> str:
        """调用大模型，返回完整响应文本。"""
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
        )
        return response.choices[0].message.content or ""