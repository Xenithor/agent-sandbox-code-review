"""LLM-as-judge：独立模型评审查报告，再与人工标注对照，检验 judge 能否当代理指标。"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from eval.run_eval import group_of, load_cases, match_case  # noqa: E402
from src.main import review_file  # noqa: E402
from src.models import structured  # noqa: E402
from src.prompts import render  # noqa: E402
from src.schemas import JudgeOutput  # noqa: E402


def format_expected(case):
    return "\n".join(
        f"- 第 {e['line']} 行 | {e['type']} | {e['severity']}：{e['desc']}"
        for e in case["expected"]
    )


def format_report(report):
    lines = [report.summary]
    for issue in report.issues:
        lines.append(
            f"- 第 {issue.line} 行 | {issue.type} | {issue.severity}\n"
            f"  问题：{issue.description}\n"
            f"  建议：{issue.suggestion}"
        )
    return "\n".join(lines) if report.issues else report.summary + "\n（无问题）"


def near(lines, line, tolerance):
    return any(abs(x - line) <= tolerance for x in lines)


def judge_case(case, tolerance):
    result = review_file(case["file"])
    report = result["report"]
    prompt = render(
        "judge",
        path=case["file"],
        code=result["code"],
        expected=format_expected(case),
        report=format_report(report),
    )
    out, _ = structured("judge", [{"role": "user", "content": prompt}], JudgeOutput)

    truth = match_case(case, report.issues, tolerance)
    located = {id(i) for _, i in truth.hits + truth.type_mismatch}
    traps = {id(i) for i in truth.trap_hits}

    missed = [
        (e["line"], group_of(e) in truth.missed_groups,
         near(out.missed_lines, e["line"], tolerance))
        for e in case["expected"]
    ]
    spurious = []
    for issue in report.issues:
        judge_flag = near(out.unsupported_lines, issue.line, tolerance)
        if id(issue) in located:
            label = "命中标注"
        elif id(issue) in traps:
            label = "误报正确实现"
        else:
            label = "标注外"
        spurious.append((issue.line, label, judge_flag))
    not_actionable = [
        i.line for i in report.issues
        if near(out.not_actionable_lines, i.line, tolerance)
    ]
    return missed, spurious, not_actionable, out.reason


if __name__ == "__main__":
    cases, tolerance = load_cases()
    if len(sys.argv) > 1:
        cases = [c for c in cases if c["id"] in sys.argv[1:]]

    missed_ok = missed_total = 0
    spurious_ok = spurious_total = 0
    not_actionable_total = reported = 0
    failed = []

    for case in cases:
        try:
            missed, spurious, not_actionable, reason = judge_case(case, tolerance)
        except Exception as exc:
            failed.append(case["id"])
            print(f"\n── {case['id']} {case['title']}")
            print(f"   失败：{type(exc).__name__}: {exc}")
            continue
        print(f"\n── {case['id']} {case['title']}")
        for line, truth, judge in missed:
            missed_total += 1
            missed_ok += truth == judge
            print(f"   标注 L{line:<3} 真实{'漏报' if truth else '命中'}"
                  f"  judge {'漏报' if judge else '命中'}"
                  f"  {'一致' if truth == judge else '不一致'}")
        for line, label, judge in spurious:
            print(f"   上报 L{line:<3} {label}"
                  f"  judge {'无依据' if judge else '有依据'}"
                  + ("" if label == "标注外" else
                     f"  {'一致' if judge == (label == '误报正确实现') else '不一致'}"))
            if label == "标注外":
                continue
            spurious_total += 1
            spurious_ok += judge == (label == "误报正确实现")
        reported += len(spurious)
        not_actionable_total += len(not_actionable)
        if not_actionable:
            print(f"   judge 认为建议不可执行：{not_actionable}")
        print(f"   依据：{reason}")

    print(f"\n{'=' * 60}")
    print(f"漏报判断一致     {missed_ok}/{missed_total}")
    print(f"无依据判断一致   {spurious_ok}/{spurious_total}"
          "（只统计命中标注与误报正确实现）")
    print(f"建议不可执行     {not_actionable_total}/{reported}（无人工标注可对照）")
    if failed:
        print(f"失败用例         {' '.join(failed)}（未计入上面三项）")
    print(f"{'=' * 60}")
