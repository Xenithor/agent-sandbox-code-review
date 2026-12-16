# MyAgentFramework

从零手写的极简 Agent 框架，纯 Python + OpenAI 兼容 API，不依赖 LangChain 等第三方 Agent 框架。

## 结构

| 路径 | 作用 |
|---|---|
| `my_agent_framework/core/message.py` | `Message`：role + content |
| `my_agent_framework/core/llm.py` | `LLM`：OpenAI 兼容客户端封装 |
| `my_agent_framework/core/agent.py` | `Agent`：抽象基类，统一 `run(input_text) -> str` |
| `my_agent_framework/tools/registry.py` | `ToolRegistry`：注册 / 查找 / 执行工具 |
| `my_agent_framework/tools/builtin.py` | 内置工具 `calculator` / `search` |
| `my_agent_framework/agents/react_agent.py` | `ReActAgent`：ReAct 循环，继承 `core.Agent` |
| `demo.py` | 组装并运行一个 ReAct 助手 |
| `test_framework.py` | 验证 core + tools 可正常工作 |

架构细节与设计说明见 [my_agent_framework/README.md](my_agent_framework/README.md)。

## 运行

```bash
pip install openai tavily-python python-dotenv

python test_framework.py   # 只测工具层，不需要 API key
python demo.py             # 真实调用 LLM，需要 API key
```

`demo.py` 需要在项目根目录有 `.env`（仓库未提供 `.env.example`，需自行创建）：

```
LLM_API_KEY=你的密钥
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL_ID=deepseek-chat
TAVILY_API_KEY=你的密钥
```

## 环境

Python 3.9+，依赖 `openai`、`tavily-python`、`python-dotenv`。
