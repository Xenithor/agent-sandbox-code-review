import json

from langgraph.graph import END, START, StateGraph

from src.models import ROLE_MODEL, _call_with_fallback, structured
from src.schemas import (
    Decision,
    ReviewOutput,
    ReviewReport,
    ReviewState,
    VerifyOutput,
)
from src.tools import TOOL_SCHEMAS, call_tool

MAX_ROUNDS = 2
MAX_TOOL_CALLS = 6

REVIEWER_PROMPT = """你是代码审查员。审查文件 {path}。

工作流程：
1. 先调用 run_linter 获取静态检查结果
2. 调用 read_file 阅读代码，理解逻辑
3. 需要确认跨文件影响时，调用 grep 查引用

报告原则：
- 不要重复报告 run_linter 已经指出的问题
- 只报告工具无法覆盖的问题：业务逻辑错误、并发缺陷、设计问题
- 每条问题必须给出 evidence（工具输出或代码片段）
- 行号必须准确
- 没有问题就返回空列表，不要为了凑数编造

代码：
{code}"""

VERIFIER_PROMPT = """你是代码审查复核员。文件 {path} 有 {count} 条待核实的问题。

对每条问题，判断它是否真实存在：
- confirmed：证据充分，问题真实
- rejected：误报，或该写法是正确的实现

你可以调用 read_file / grep / run_linter 查证。

待核实问题：
{issues}"""

SUMMARIZER_PROMPT = """你是代码审查报告撰写员。文件 {path} 已完成审查和复核。

请基于已确认的问题撰写报告：
- summary：一句话概括结论
- issues：按严重程度排序
- notes：补充说明

已确认问题：
{issues}"""


def _run_tools(role, messages, budget):
    """让模型自主调工具，直到它不再要求调用或预算用完。返回 (消息列表, 工具输出, 调用次数)。"""
    model = ROLE_MODEL[role]
    tool_results = []
    calls = 0

    for _ in range(budget):
        resp, _ = _call_with_fallback(model, messages, TOOL_SCHEMAS, 0.0, force_tool=False)
        message = resp.choices[0].message

        if not message.tool_calls:
            messages = messages + [{"role": "assistant", "content": message.content or ""}]
            return messages, tool_results, calls

        messages = messages + [{
            "role": "assistant",
            "content": message.content or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in message.tool_calls
            ],
        }]
        for tool_call in message.tool_calls:
            name = tool_call.function.name
            try:
                args = json.loads(tool_call.function.arguments)
            except json.JSONDecodeError:
                args = {}
            result = call_tool(name, args)
            calls += 1
            tool_results.append(f"[{name}] {json.dumps(args, ensure_ascii=False)}\n{result}")
            messages = messages + [{
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": result,
            }]

    return messages, tool_results, calls


def reviewer(state: ReviewState) -> dict:
    path = state["file_path"]
    prompt = REVIEWER_PROMPT.format(path=path, code=state["code"])
    messages = [{"role": "user", "content": prompt}]

    messages, tool_results, calls = _run_tools("reviewer", messages, MAX_TOOL_CALLS)

    output, _ = structured("reviewer", messages, ReviewOutput)

    return {
        "review": output,
        "tool_results": state.get("tool_results", []) + tool_results,
        "tool_calls": state.get("tool_calls", 0) + calls,
        "attempts": state.get("attempts", 0) + 1,
    }


def verifier(state: ReviewState) -> dict:
    review = state["review"]
    if not review or not review.issues:
        return {"verify": VerifyOutput(decisions=[])}

    issues_text = "\n".join(
        f"[{i}] 第 {issue.line} 行 | {issue.type} | {issue.severity}\n"
        f"    问题：{issue.description}\n"
        f"    证据：{issue.evidence}"
        for i, issue in enumerate(review.issues)
    )
    prompt = VERIFIER_PROMPT.format(path=state["file_path"], count=len(review.issues), issues=issues_text)
    messages = [{"role": "user", "content": prompt}]

    messages, tool_results, calls = _run_tools("verifier", messages, MAX_TOOL_CALLS)

    output, _ = structured("verifier", messages, VerifyOutput)

    valid = {d.index for d in output.decisions}
    for i in range(len(review.issues)):
        if i not in valid:
            output.decisions.append(
                Decision(index=i, verdict="confirmed", reason="复核未覆盖，默认保留")
            )

    return {
        "verify": output,
        "tool_results": state.get("tool_results", []) + tool_results,
        "tool_calls": state.get("tool_calls", 0) + calls,
    }


def summarizer(state: ReviewState) -> dict:
    review, verify = state["review"], state["verify"]
    confirmed = []
    rejected = []

    for decision in verify.decisions:
        if decision.index >= len(review.issues):
            continue
        issue = review.issues[decision.index]
        if decision.verdict == "confirmed":
            confirmed.append(issue)
        else:
            rejected.append((issue, decision.reason))

    if confirmed:
        issues_text = "\n".join(
            f"- 第 {issue.line} 行 | {issue.type} | {issue.severity}\n"
            f"  问题：{issue.description}\n"
            f"  建议：{issue.suggestion}"
            for issue in confirmed
        )
    else:
        issues_text = "无已确认问题"

    notes = ""
    if rejected:
        notes = "复核否决 " + str(len(rejected)) + " 条：" + "；".join(
            f"第 {issue.line} 行（{reason}）" for issue, reason in rejected
        )

    prompt = SUMMARIZER_PROMPT.format(path=state["file_path"], issues=issues_text)
    output, _ = structured("summarizer", [{"role": "user", "content": prompt}], ReviewReport)
    output.notes = notes

    return {"report": output}


def route_after_verify(state: ReviewState) -> str:
    review, verify = state["review"], state["verify"]
    if not review or not review.issues:
        return "summarizer"
    rejected = [d for d in verify.decisions if d.verdict == "rejected"]
    if len(rejected) == len(review.issues) and state["attempts"] < MAX_ROUNDS:
        return "reviewer"
    return "summarizer"


def build_graph():
    builder = StateGraph(ReviewState)
    builder.add_node("reviewer", reviewer)
    builder.add_node("verifier", verifier)
    builder.add_node("summarizer", summarizer)

    builder.add_edge(START, "reviewer")
    builder.add_edge("reviewer", "verifier")
    builder.add_conditional_edges(
        "verifier",
        route_after_verify,
        {"reviewer": "reviewer", "summarizer": "summarizer"},
    )
    builder.add_edge("summarizer", END)

    return builder.compile()


graph = build_graph()
