"""
tools/builtin.py —— 内置工具（calculator + search）
基于第四章的两个工具函数。
"""
import os
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".env"))


def calculator(expr: str) -> str:
    """计算一个数学表达式。"""
    try:
        allowed = set("0123456789+-*/. %()")
        if not set(expr).issubset(allowed):
            return f"错误：表达式 '{expr}' 包含不允许的字符。"
        result = eval(expr, {"__builtins__": {}}, {})
        return f"计算结果: {result}"
    except Exception as e:
        return f"计算错误: {e}"


def search(query: str) -> str:
    """用 Tavily 搜索网页并返回结果文本。"""
    try:
        from tavily import TavilyClient
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            return "错误: TAVILY_API_KEY 未在 .env 文件中配置。"
        tavily = TavilyClient(api_key=api_key)
        response = tavily.search(query=query, max_results=3)
        answer = response.get("answer")
        if answer:
            return f"摘要答案: {answer}"
        parts = []
        for i, r in enumerate(response.get("results", [])[:3], 1):
            title = r.get("title", "")
            content = r.get("content", "")
            parts.append(f"[{i}] {title}\n{content}")
        return "\n\n".join(parts) if parts else f"没有找到关于 '{query}' 的信息。"
    except Exception as e:
        return f"搜索时发生错误: {e}"