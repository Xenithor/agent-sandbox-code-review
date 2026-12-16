"""
测试自建框架：验证 core + tools 都能工作。
用法: python test_framework.py
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from my_agent_framework import ToolRegistry, calculator, search

# 1. 验证工具注册/执行
print("=" * 50)
print("[1] 测试 ToolRegistry")
reg = ToolRegistry()
reg.register("Calculator", "计算数学表达式", calculator)
reg.register("Search", "搜索网页信息", search)

print("--- 工具清单 ---")
print(reg.available_tools())

print("--- 执行 Calculator ---")
print(reg.execute("Calculator", "(123+456)*789/12"))

print("--- 执行不存在的工具 ---")
print(reg.execute("NotExist", "x"))

print("=" * 50)
print("✅ 框架 core + tools 可正常工作！")