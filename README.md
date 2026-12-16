# 多智能体代码审查系统

三个 Agent（reviewer → verifier → summarizer）审查单个 Python 文件：按需调用只读工具，对照项目规范文档找缺陷，输出带证据和修复建议的报告。带全链路事件追踪、离线评测集、检索层评测和 LLM-as-judge。

## 架构

| 角色 | 模型 | 职责 | 工具 |
|---|---|---|---|
| reviewer | deepseek-reasoner | 找问题，输出结构化 issues | read_file / run_linter / run_typecheck / grep |
| verifier | deepseek-chat | 逐条核实，confirmed / rejected | 同上 |
| summarizer | deepseek-chat | 汇总已确认问题成报告 | 无 |

verifier 全部否决时打回 reviewer 重审，最多 2 轮（`MAX_ROUNDS`）。judge 用 qwen3.8-flash，主模型失败时降级到 qwen-plus。角色到模型的映射在 `src/models.py` 的 `ROLE_MODEL`，可用环境变量覆盖。

## 运行

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # 填 DEEPSEEK_API_KEY 和 DASHSCOPE_API_KEY

.venv/bin/python -m src.main review eval/cases/case_01.py   # 审查单个文件
.venv/bin/python -m src.main eval                           # 离线评测，写 eval/baselines.jsonl
.venv/bin/python eval/eval_retrieval.py                     # 检索层评测
.venv/bin/python eval/judge.py                              # LLM-as-judge 与人工标注对照
.venv/bin/python eval/console.py --port 8766                # 评测控制台，页面里可直接跑评测
.venv/bin/python -m src.replay <session_id>                 # 回放某次审查
.venv/bin/python -m src.replay <session_id> --export events.jsonl   # 导出 JSONL
.venv/bin/uvicorn src.api:app --port 8000                   # HTTP 接口
.venv/bin/pytest -q                                         # 单元测试
```

## 上下文工程（`src/context.py`）

- **组装**：系统提示 + 场景片段（首轮 / 重审）+ 角色提示 + 代码 + 规范片段；工具结果以文本附在最后一轮。
- **裁剪**：代码超过 `MAX_CODE_CHARS`（默认 12000 字符）时按顶层 def / class 切块，保留文件头和与规范最相关的块（命中违规示例词的 IDF 之和 ÷ 块行数），装不下的块跳过或截断，其余只留签名摘要。
- **压缩**：工具结果按 `MAX_TOOL_CHARS`（默认 6000）做滑动窗口，装不下的较早输出只留摘要。
- **工具返回提炼**（`src/tools.py`）：linter / mypy 结果按规则码折叠，每码最多 3 条，保留 `文件:行号` 出处；grep 结果截短并限量；`read_file` 单次最多 200 行、4000 字符。
- **结构化输出**：最终一轮不继承工具调用历史，只把工具结果作为文本交给模型。

## 检索（`src/retrieval.py`）

规范文档按 `## ` 切片 → 向量召回 + BM25 → RRF 融合 → 重排（违规示例代码与被审代码的 IDF Jaccard）→ 取 top-k 注入提示。

## 观测与评测

- **事件**：`events.db` 记录 user_input / node / tool_call / tool_result / model_decision / error；节点事件含输入、输出、耗时和 token，单条负载超过 2KB 时被 agent_console 截断。
- **在线指标**（`src/metrics.py`）：成功率、平均轮次、平均 token、平均成本、平均工具调用数、人工接管率。
- **离线评测**（`eval/run_eval.py`）：7 个带已知缺陷的用例，三层口径——Agent 召回、工具覆盖率、Agent 独立召回、系统总召回。精确率与踩陷阱率的分母排除 `expectations.json` 里 `acceptable` 标注的条目（标注外经人工核实为真实问题的上报），这条口径自 2026-12-15 起生效，此前的基线记录仍是旧口径。
- **检索层评测**（`eval/eval_retrieval.py`）：按 `expectations.json` 里每个用例的 `rules` 算 hit@1 / hit@3 / 规则覆盖。
- **LLM-as-judge**（`eval/judge.py`）：独立模型判断漏报、无依据上报、建议是否可执行，再与人工标注对照。

## 已知限制

- 词重叠重排在 7 个用例上只改顺序，不改变命中集合；case_02 的 EH-04 检索不到。
- 规范文档没有覆盖除零、差一等缺陷类型。
- `MAX_TOOL_CALLS` 按轮次计，单轮可发起多次调用，总调用数会超过名义上限。
- 人工接管率需要显式调用 `POST /sessions/{id}/takeover` 才有数据。
- 评测集只有 7 个用例，judge 的样本量小，一致率不能说明可靠性。
