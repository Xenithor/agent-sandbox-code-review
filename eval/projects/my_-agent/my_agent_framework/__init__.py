"""
my_agent_framework —— 从零自建的极简 Agent 框架。

分层：
- core/   : Message / LLM / Agent 抽象基类
- tools/  : ToolRegistry + 内置工具

后续会把第4章的 ReAct/Reflection/Plan-and-Solve 放进 agents/ 层。
"""
from .core import Message, LLM, Agent
from .tools import ToolRegistry, calculator, search

__all__ = ["Message", "LLM", "Agent", "ToolRegistry"]