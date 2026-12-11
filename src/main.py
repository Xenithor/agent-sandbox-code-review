import argparse
import sys
from pathlib import Path

from src.nodes import graph

BASE_DIR = Path(__file__).resolve().parent.parent


def review_file(path):
    target = (BASE_DIR / path).resolve()
    code = target.read_text(encoding="utf-8")
    return graph.invoke({
        "file_path": path,
        "code": code,
        "tool_results": [],
        "review": None,
        "verify": None,
        "report": None,
        "attempts": 0,
        "tool_calls": 0,
    })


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


def cmd_eval(case_ids):
    sys.path.insert(0, str(BASE_DIR))
    from eval.run_eval import evaluate, report

    def review_fn(case):
        result = review_file(case["file"])
        return result["report"].issues if result["report"] else []

    results = evaluate(review_fn, case_ids or None)
    report(results)
    return 0


def main():
    parser = argparse.ArgumentParser(description="多智能体代码审查")
    sub = parser.add_subparsers(dest="command", required=True)

    p_review = sub.add_parser("review", help="审查单个文件")
    p_review.add_argument("path", help="文件路径")

    p_eval = sub.add_parser("eval", help="跑评测集")
    p_eval.add_argument("--cases", nargs="*", help="只跑指定用例，如 case_01 case_02")

    args = parser.parse_args()
    if args.command == "review":
        return cmd_review(args.path)
    return cmd_eval(args.cases)


if __name__ == "__main__":
    sys.exit(main())
