"""
core/message.py —— Message 消息类
对应 7.3.1。消息是 Agent 对话的基本单位，就是一个(role, content)结构。
"""
from typing import Optional


class Message:
    """一条对话消息。"""

    def __init__(self, role: str, content: str):
        # role: 'system' / 'user' / 'assistant' / 'tool'
        self.role = role
        self.content = content

    def to_dict(self) -> dict:
        """转成 OpenAI 兼容的字典格式，方便传给 llm。"""
        return {"role": self.role, "content": self.content}

    def __repr__(self) -> str:
        return f"Message(role={self.role!r}, content={self.content[:30]}...)"