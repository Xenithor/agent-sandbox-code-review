"""
agents/react_agent.py —— 把第四章的 ReAct 框架化（已由用户完成核心逻辑，统一缩进）
继承 core.Agent，统一 run() 入口；使用 core.LLM + tools.ToolRegistry。
"""
import re
from ..core.agent import Agent
from ..core.message import Message


REACT_PROMPT_TEMPLATE = """
请注意，你是一个有能力调用外部工具的智能助手。

可用工具如下：
{tools}

请严格按照以下格式进行回应：

Thought: 你的思考过程，用于分析问题、拆解任务和规划下一步行动。
Action: 你决定采取的行动，必须是以下格式之一：
- `{{tool_name}}[{{tool_input}}]`：调用一个可用工具。
- `Finish[最终答案]`：当你认为已经获得最终答案时。

现在，请开始解决以下问题：
Question: {question}
History: {history}
"""


class ReActAgent(Agent):
    def __init__(self, name, llm, tools, system_prompt=None, max_steps: int = 5):
        # TODO 1: 调用 super().__init__(name, llm, system_prompt)
        #          再 self.tools = tools、self.max_steps = max_steps
        super().__init__(name, llm, system_prompt)
        self.tools = tools
        self.max_steps = max_steps

    def run(self, input_text: str, **kwargs) -> str:
        # TODO 2: ReAct 主循环
        self.clear_history()
        current_step = 0
        while current_step < self.max_steps:
            current_step += 1
            print(f"--- 第 {current_step} 步 ---")

            # c. 拼提示词
            tools_desc = self.tools.available_tools()
            history_str = "\n".join(m.content for m in self._history)
            prompt = REACT_PROMPT_TEMPLATE.format(
                tools=tools_desc, question=input_text, history=history_str
            )

            # d. 调 LLM
            response_text = self.llm.think([{"role": "user", "content": prompt}])
            if not response_text:
                break

            # e. 解析
            thought, action = self._parse_output(response_text)
            print(f"Thought: {thought}")
            print(f"Action: {action}")

            # f. Finish 则返回
            if action.startswith("Finish"):
                return self._parse_action_input(action)

            # g. 执行工具 + 记历史
            tool_name, tool_input = self._parse_action(action)
            if tool_name:
                observation = self.tools.execute(tool_name, tool_input)
            else:
                observation = "错误：无法解析Action，请检查格式。"
            self.add_message(Message("assistant", f"Thought: {thought}"))
            self.add_message(Message("assistant", f"Action: {action}"))
            self.add_message(Message("assistant", f"Observation: {observation}"))

        return "已达到最大步数限制。"  # h. while 外、run 内

    def _parse_output(self, response_text: str):
        # TODO 3: 切出 Thought 和 Action
        thought_match = re.search(r"Thought:\s*(.*?)\s*(?=Action:|$)", response_text, re.DOTALL)
        action_match = re.search(r"Action:\s*(.*?)\s*$", response_text, re.DOTALL)
        thought = thought_match.group(1).strip() if thought_match else ""
        action = action_match.group(1).strip() if action_match else ""
        return thought, action

    def _parse_action(self, action_text: str):
        # TODO 4: 抠出工具名和参数
        match = re.match(r"(\w+)[\[［](.*)[\]］]", action_text, re.DOTALL)
        return (match.group(1), match.group(2)) if match else (None, None)

    def _parse_action_input(self, action_text: str):
        # TODO 5: 抠出 Finish 答案
        match = re.search(r"Finish[\[［](.*)[\]］]", action_text, re.DOTALL)
        return match.group(1).strip() if match else None