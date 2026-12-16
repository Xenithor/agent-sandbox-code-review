"""
tools/registry.py —— 工具注册表（练习题版）
请根据提示，自己实现完整代码。

目标：封装"注册/查询/执行工具"。
- register: name -> {description, func}，同名覆盖时发警告
- get_tool: 按名字取函数，不存在返回 None
- available_tools: 列出工具清单（给模型看的说明书）
- execute: 执行工具；找不到时返回错误字符串（不抛异常）
"""
from typing import Callable, Dict, Any


class ToolRegistry:
    def __init__(self):
        # TODO 1: self._tools = {}
      self._tools={}

    def register(self, name: str, description: str, func: Callable):
        # TODO 2: 若 name 已在 _tools 里，打印警告"将覆盖"
        #          然后 self._tools[name] = {"description":..., "func":...}
        if name in self._tools:
            print ( f"⚠️ 警告: 工具 ' {name} ' 已被注册，将覆盖原工具。" )
        self._tools[name]={"description":description,"func":func}

    def get_tool(self, name: str):
        return self._tools.get(name,{}).get("func")
      
    def available_tools(self) -> str:
        # TODO 4: 用推导式生成 "- name: description" 列表，再用 "\n".join 拼起来
        return "\n".join([
    f"- {name}: {info['description']}"
    for name, info in self._tools.items()
])

    def execute(self, name: str, tool_input: str) -> str:
        # TODO 5: get_tool 拿到函数，有则调用并返回结果
        #          没有则返回 f"错误：未找到名为 '{name}' 的工具。"
        tool_function=self.get_tool(name)
        if tool_function:
            return tool_function(tool_input)
        return f"错误：未找到名为 ' {name} ' 的工具。"
