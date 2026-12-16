# MyAgentFramework

一个从零手写的极简 Agent 框架。不依赖任何第三方 Agent 框架，纯 Python + OpenAI 兼容 API 实现，分层清晰，适合学习与快速搭建 Agent 应用。

## 为什么要有这个框架

市面上的 Agent 框架（如 LangChain）功能强大，但**过度抽象、概念多、API 变动频繁、内部是黑盒**。这个框架反其道而行：
- **轻量**：只依赖 OpenAI SDK 和几个基础库
- **可读**：核心代码少，任何人能看懂每一步在干嘛
- **可控**：每行代码都属于自己，想怎么改怎么改
- **统一**：基于 OpenAI 标准 API，接任何兼容模型都行

## 架构

三层解耦，职责单一：

```
my_agent_framework/
├── core/        # 核心层
│   ├── message.py   # Message：消息类(role + content)
│   ├── llm.py       # LLM：OpenAI 兼容客户端封装
│   └── agent.py     # Agent：抽象基类，统一 run() 接口 + 历史管理
├── tools/       # 工具层
│   ├── registry.py  # ToolRegistry：注册/查找/执行工具
│   └── builtin.py   # 内置工具：calculator + search
└── agents/      # 实现层
    └── react_agent.py  # ReActAgent：ReAct 范式，继承 Agent 基类
```

### 各层职责

| 层 | 文件 | 作用 |
|---|---|---|
| core | agent.py | 定义"所有智能体"的统一基类：`@abstractmethod run()` + `add_message/clear_history/get_history` |
| core | llm.py | 封装 LLM 调用，`llm.think(messages)` 返回响应 |
| core | message.py | 一条消息 = role + content |
| tools | registry.py | 把工具(name, description, func)注册、按名查找、统一执行 |
| agents | react_agent.py | ReAct 循环：思考→行动→看结果→循环，继承 core.Agent |

## 核心设计

### 1. 统一接口

所有 Agent 都继承 `core.Agent`，强制实现 `run(input_text) -> str`。上层调用不看内部是什么范式，统一 `agent.run("问题")`：

```python
from core.llm import LLM
from tools.registry import ToolRegistry
from tools.builtin import calculator, search
from agents.react_agent import ReActAgent

# 组装
llm = LLM()
tools = ToolRegistry()
tools.register("Calculator", "计算数学表达式", calculator)
tools.register("Search", "搜索网页信息", search)

# 用框架搭一个 ReAct 助手
agent = ReActAgent(name="助手", llm=llm, tools=tools, max_steps=5)

# 统一入口
print(agent.run("(12+34)*56 的结果是多少？"))   # -> 2576
```

### 2. 万物皆工具

除了 Agent 核心，一切外部能力统一抽象为**工具**（工具可插拔）。加一个工具只需两步：写函数 + `tools.register(...)`，Agent 循环无需改动。

### 3. 容错与防幻觉

- 工具找不到时**返回错误字符串**而非抛异常，让模型看到后自我纠正
- ReAct 循环设 `max_steps` 上限，防止无限循环
- 输出解析兼容半角/全角括号，提高鲁棒性

## 快速开始

```bash
# 1. 配置 .env（LLM_API_KEY / LLM_BASE_URL / TAVILY_API_KEY）
cp .env.example .env

# 2. 运行 demo（真实调用 LLM + 工具）
python demo.py
```

## 环境

- Python 3.9+
- 依赖：`openai`、`tavily-python`、`python-dotenv`