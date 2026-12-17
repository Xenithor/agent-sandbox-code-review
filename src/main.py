import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from src.models import ROLE_MODEL
from src.nodes import graph
from src.prompts import active_versions
from src.tracing import session

BASE_DIR = Path(__file__).resolve().parent.parent
BASELINE_FILE = BASE_DIR / "eval" / "baselines.jsonl"
METRICS = ("recall", "strict_recall", "precision", "trap_rate",
           "tool_coverage", "agent_only_recall", "system_recall")


def assemble(files):
    """把多个文件拼成带文件名标注的一段代码，供跨文件用例审查。"""
    lines = []
    for f in files:
        lines.append(f"# ==== 文件: {f} ====")
        lines.extend((BASE_DIR / f).read_text(encoding="utf-8").splitlines())
        lines.append("")
    return "\n".join(lines)


def review_file(path, session_id="", project_doc=""):
    files = path if isinstance(path, list) else [path]
    if len(files) == 1:
        code = (BASE_DIR / files[0]).read_text(encoding="utf-8")
        label = files[0]
    else:
        code = assemble(files)
        label = " + ".join(files)
    with session(session_id) as tr:
        tr.user_input(label)
        result = graph.invoke({
            "file_path": label,
            "code": code,
            "project_doc": project_doc,
            "tool_results": [],
            "review": None,
            "verify": None,
            "report": None,
            "attempts": 0,
            "tool_calls": 0,
        })
        if result["report"]:
            tr.model_decision(result["report"].summary, name="report")
        return result


def print_result(result):
    review, verify, report = result["review"], result["verify"], result["report"]

    print(f"\n{'=' * 60}")
    print(f"文件：{result['file_path']}")
    print(f"轮次：{result['attempts']}   工具调用：{result['tool_calls']}")
    print(f"{'=' * 60}")

    reported = len(review.issues) if review else 0
    confirmed = [d for d in verify.decisions if d.verdict == "confirmed"] if verify else []
    rejected = [d for d in verify.decisions if d.verdict == "rejected"] if verify else []

    print(f"\n── reviewer 上报 {reported} 条")
    for i, issue in enumerate(review.issues if review else []):
        print(f"   [{i}] L{issue.line:<4} {issue.type:24} {issue.severity}")
        print(f"       {issue.description}")

    print(f"\n── verifier 确认 {len(confirmed)} 条，否决 {len(rejected)} 条")
    for d in rejected:
        print(f"   [否决] [{d.index}] {d.reason}")

    print(f"\n── summarizer 报告")
    if report:
        print(f"   {report.summary}")
        for issue in report.issues:
            print(f"\n   L{issue.line}  {issue.type}  [{issue.severity}]")
            print(f"   问题：{issue.description}")
            print(f"   建议：{issue.suggestion}")
        if report.notes:
            print(f"\n   备注：{report.notes}")


def cmd_review(path):
    print(f"审查 {path} ...")
    try:
        result = review_file(path)
    except Exception as exc:
        print(f"审查失败（{type(exc).__name__}: {exc}）", file=sys.stderr)
        return 1
    print_result(result)
    return 0


def record_baseline(summary):
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "model": ROLE_MODEL["reviewer"],
        "prompts": active_versions(),
        "cases": summary["cases"],
        **{k: round(summary[k], 4) for k in METRICS},
        "reported": summary["reported"],
        "scored": summary["scored"],
        "acceptable": summary["acceptable"],
        "false_positives": summary["false_positives"],
        "trap_hits": summary["trap_hits"],
        "tool_total": summary["tool_total"],
        "agent_only_hit": summary["agent_only_hit"],
        "agent_only_total": summary["agent_only_total"],
        "system_hit": summary["system_hit"],
        "group_total": summary["group_total"],
    }

    last = None
    if BASELINE_FILE.exists():
        lines = BASELINE_FILE.read_text(encoding="utf-8").strip().splitlines()
        if lines:
            last = json.loads(lines[-1])

    with BASELINE_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(f"\n── 基线已记录：{BASELINE_FILE.name}")
    print(f"   提示版本 {record['prompts']}")
    if last:
        same = last.get("model") == record["model"] and last.get("cases") == record["cases"]
        print(f"   对比上一版（{last['time']}，{last.get('model', '未记录模型')}）：")
        if not same:
            print("   注意：模型或用例数不同，以下差异不可归因")
        for key in METRICS:
            if key not in last:
                print(f"   {key:18} {'（旧基线无此项）':>10} → {record[key]:>7.1%}")
                continue
            delta = record[key] - last[key]
            arrow = "↑" if delta > 0 else "↓" if delta < 0 else "="
            print(f"   {key:18} {last[key]:>7.1%} → {record[key]:>7.1%}  {arrow} {abs(delta):.1%}")
        if "tool_total" not in last:
            print("   注意：上一版是旧口径（工具覆盖算 Agent 漏报），数字不可直接对比")
    else:
        print("   首次记录，无对比")


def cmd_eval(case_ids):
    sys.path.insert(0, str(BASE_DIR))
    from eval.run_eval import evaluate, report, tool_findings

    def review_fn(case):
        result = review_file(case["file"])
        return result["report"].issues if result["report"] else []

    results = evaluate(
        review_fn,
        case_ids or None,
        tool_fn=lambda c: tool_findings(c["file"]),
    )
    summary = report(results)
    record_baseline(summary)
    return 0


def cmd_review_project(path, limit):
    from src.project import review_project

    out = review_project(path, limit)
    print(f"\n{'=' * 60}")
    print(f"项目：{out['root']}")
    print(f"源文件 {len(out['files'])} 个   核心审查 {len(out['core'])} 个   项目说明 {out['doc_chars']} 字符")
    print(f"审查范围：{', '.join(out['core'])}")
    if out.get("skipped"):
        print(f"超出单文件行数上限而跳过：{', '.join(out['skipped'])}")
    print(f"{'=' * 60}")

    for item in out["results"]:
        if "error" in item:
            print(f"\n── {item['file']}（{item['lines']} 行）  失败：{item['error']}")
            continue
        print(f"\n── {item['file']}（{item['lines']} 行）  "
              f"轮次 {item['rounds']}  工具 {item['tool_calls']}")
        print(f"   {item['summary']}")
        for issue in item["issues"]:
            print(f"   L{issue['line']:<4} {issue['type']:<22} [{issue['severity']}] "
                  f"{issue['description'][:90]}")

    total = sum(len(i.get("issues", [])) for i in out["results"])
    print(f"\n{'=' * 60}")
    print(f"核心文件确认问题合计 {total} 条")
    print(f"{'=' * 60}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="多智能体代码审查")
    sub = parser.add_subparsers(dest="command", required=True)

    p_review = sub.add_parser("review", help="审查单个文件")
    p_review.add_argument("path", help="文件路径")

    p_eval = sub.add_parser("eval", help="跑评测集")
    p_eval.add_argument("--cases", nargs="*", help="只跑指定用例，如 case_01 case_02")

    p_proj = sub.add_parser("review-project", help="审查一个项目目录（项目说明 + 核心文件）")
    p_proj.add_argument("path", help="项目目录，需位于项目根内")
    p_proj.add_argument("--files", type=int, default=5, help="最多审查几个核心文件")

    args = parser.parse_args()
    if args.command == "review":
        return cmd_review(args.path)
    if args.command == "review-project":
        return cmd_review_project(args.path, args.files)
    return cmd_eval(args.cases)


if __name__ == "__main__":
    sys.exit(main())
