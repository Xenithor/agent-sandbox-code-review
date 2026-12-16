"""tools 包：工具系统（注册表 + 内置工具）。"""
from .registry import ToolRegistry
from .builtin import calculator, search

__all__ = ["ToolRegistry", "calculator", "search"]