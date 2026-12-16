import json

from langgraph.graph import END, START, StateGraph

from src.context import build_messages, clip_code, final_messages
from src.models import ROLE_MODEL, _call_with_fallback, structured
from src.retrieval import format_rules, retrieve
from src.schemas import (
    Decision,
    ReviewOutput,
    ReviewReport,
    ReviewState,
    VerifyOutput,
)
from src.tools import TOOL_SCHEMAS, call_tool
from src.tracing import tool_span, traced

MAX_ROUNDS = 2
MAX_TOOL_CALLS = 6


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
            with tool_span(name, args) as slot:
                slot["result"] = call_tool(name, args)
            result = slot["result"]
            calls += 1
            tool_results.append(f"[{name}] {json.dumps(args, ensure_ascii=False)}\n{result}")
            messages = messages + [{
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": result,
            }]

    return messages, tool_results, calls


def _rejected_notes(state):
    review, verify = state.get("review"), state.get("verify")
    if not review or not verify:
        return ""
    return "\n".join(
        f"- 第 {review.issues[d.index].line} 行：{d.reason}"
        for d in verify.decisions
        if d.verdict == "rejected" and d.index < len(review.issues)
    )


@traced("reviewer")
def reviewer(state: ReviewState) -> dict:
    path = state["file_path"]
    rules = retrieve(state["code"], top_k=3)
    rules_text = format_rules(rules)
    doc = state.get("project_doc", "")
    if doc:
        rules_text = f"【项目说明】\n{doc}\n\n【相关规范】\n{rules_text}"
    messages = build_messages(
        "reviewer",
        scene="retry" if state.get("attempts", 0) else "first",
        path=path,
        code=clip_code(state["code"], rules),
        rules=rules_text,
        rejected=_rejected_notes(state),
    )

    _, tool_results, calls = _run_tools("reviewer", messages, MAX_TOOL_CALLS)

    output, _ = structured(
        "reviewer", final_messages(messages, tool_results), ReviewOutput
    )

    return {
        "review": output,
        "tool_results": state.get("tool_results", []) + tool_results,
        "tool_calls": state.get("tool_calls", 0) + calls,
        "attempts": state.get("attempts", 0) + 1,
    }


@traced("verifier")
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
    messages = build_messages(
        "verifier",
        path=state["file_path"],
        count=len(review.issues),
        issues=issues_text,
    )

    _, tool_results, calls = _run_tools("verifier", messages, MAX_TOOL_CALLS)

    output, _ = structured(
        "verifier", final_messages(messages, tool_results), VerifyOutput
    )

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


@traced("summarizer")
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

    messages = build_messages("summarizer", path=state["file_path"], issues=issues_text)
    output, _ = structured("summarizer", messages, ReviewReport)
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
