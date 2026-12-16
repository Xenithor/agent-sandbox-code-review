"""
demo：用"自建框架"搭一个 ReAct 助手并运行
用法: python demo.py
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from my_agent_framework.core.llm import LLM
from my_agent_framework.tools.registry import ToolRegistry
from my_agent_framework.tools.builtin import calculator, search
from my_agent_framework.agents.react_agent import ReActAgent


def main():
    # 1. 组装框架零件
    llm = LLM()
    tools = ToolRegistry()
    tools.register("Calculator", "计算数学表达式", calculator)
    tools.register("Search", "搜索网页信息", search)

    # 2. 用框架搭一个 ReAct 助手（继承自建基类）
    agent = ReActAgent(name="助手", llm=llm, tools=tools, max_steps=5)

    # 3. 问它问题
    print("\n" + "=" * 50)
    question = "(12+34)*56 的结果是多少？"       # 算数题
    question = "请搜索：2025年华为发布了哪些旗舰手机？"   # 搜索题 ← 新加的
    print(f"🤔 问题: {question}")
    answer = agent.run(question)
    print(f"💡 答案: {answer}")


if __name__ == "__main__":
    main()