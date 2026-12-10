import json
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
EVAL_DIR = BASE_DIR / "eval"


def group_of(exp):
    return exp.get("group") or f"L{exp['line']}"


@dataclass
class Issue:
    line: int
    type: str
    severity: str = "medium"
    desc: str = ""


@dataclass
class CaseResult:
    case_id: str
    title: str
    difficulty: str
    expected: list = field(default_factory=list)
    groups: dict = field(default_factory=dict)
    hits: list = field(default_factory=list)
    type_mismatch: list = field(default_factory=list)
    missed_groups: list = field(default_factory=list)
    false_positives: list = field(default_factory=list)
    trap_hits: list = field(default_factory=list)

    @property
    def group_total(self):
        return len(self.groups)

    @property
    def group_hit(self):
        return self.group_total - len(self.missed_groups)

    @property
    def group_strict(self):
        return len({group_of(exp) for exp, _ in self.hits})

    @property
    def reported_count(self):
        return len(self.hits) + len(self.type_mismatch) + len(self.false_positives) + len(self.trap_hits)


def load_cases():
    data = json.loads((EVAL_DIR / "expectations.json").read_text(encoding="utf-8"))
    return data["cases"], data["match"]["line_tolerance"]


def match_case(case, reported, tolerance):
    expected = case["expected"]
    distractors = case["distractors"]
    used, hit_groups, strict_groups = set(), set(), set()
    result = CaseResult(case["id"], case["title"], case["difficulty"], expected=expected)

    for issue in reported:
        matched = None
        for idx, exp in enumerate(expected):
            if idx in used:
                continue
            if abs(issue.line - exp["line"]) <= tolerance:
                matched = idx
                break

        if matched is not None:
            used.add(matched)
            exp = expected[matched]
            hit_groups.add(group_of(exp))
            if issue.type == exp["type"]:
                strict_groups.add(group_of(exp))
                result.hits.append((exp, issue))
            else:
                result.type_mismatch.append((exp, issue))
            continue

        if any(abs(issue.line - d["line"]) <= tolerance for d in distractors):
            result.trap_hits.append(issue)
        else:
            result.false_positives.append(issue)

    for exp in expected:
        result.groups.setdefault(group_of(exp), []).append(exp)
    result.missed_groups = [g for g in result.groups if g not in hit_groups]
    return result


def evaluate(review_fn, case_ids=None):
    cases, tolerance = load_cases()
    if case_ids:
        cases = [c for c in cases if c["id"] in case_ids]
    return [match_case(c, review_fn(c), tolerance) for c in cases]


def summarize(results):
    group_total = sum(r.group_total for r in results)
    group_hit = sum(r.group_hit for r in results)
    group_strict = sum(r.group_strict for r in results)
    reported = sum(r.reported_count for r in results)
    located = sum(len(r.hits) + len(r.type_mismatch) for r in results)
    fp = sum(len(r.false_positives) for r in results)
    trap = sum(len(r.trap_hits) for r in results)

    return {
        "cases": len(results),
        "answer_total": sum(len(r.expected) for r in results),
        "group_total": group_total,
        "group_hit": group_hit,
        "group_strict": group_strict,
        "reported": reported,
        "located": located,
        "false_positives": fp,
        "trap_hits": trap,
        "recall": group_hit / group_total if group_total else 0.0,
        "strict_recall": group_strict / group_total if group_total else 0.0,
        "precision": located / reported if reported else 0.0,
        "trap_rate": trap / reported if reported else 0.0,
    }


def report(results):
    for r in results:
        print(f"\n── {r.case_id}  {r.difficulty:6} {r.title}")
        print(f"   缺陷 {r.group_hit}/{r.group_total}   答案 {len(r.hits) + len(r.type_mismatch)}/{len(r.expected)}   上报 {r.reported_count}")
        for exp, issue in r.hits:
            print(f"   [命中]   L{exp['line']:<3} {exp['type']:22} {group_of(exp)}")
        for exp, issue in r.type_mismatch:
            print(f"   [类型错] L{exp['line']:<3} 期望 {exp['type']} 实际 {issue.type}")
        for g in r.missed_groups:
            for exp in r.groups[g]:
                print(f"   [漏报]   L{exp['line']:<3} {exp['type']:22} {g}")
        for issue in r.false_positives:
            print(f"   [误报]   L{issue.line:<3} {issue.type}")
        for issue in r.trap_hits:
            print(f"   [踩陷阱] L{issue.line:<3} {issue.type}")

    s = summarize(results)
    print(f"\n{'=' * 60}")
    print(f"用例 {s['cases']}   逻辑缺陷 {s['group_total']}   细粒度答案 {s['answer_total']}   上报 {s['reported']}")
    print(f"{'-' * 60}")
    print(f"召回率      {s['recall']:>6.1%}   缺陷命中 {s['group_hit']}/{s['group_total']}")
    print(f"严格召回    {s['strict_recall']:>6.1%}   类型也对 {s['group_strict']}/{s['group_total']}")
    print(f"精确率      {s['precision']:>6.1%}   上报中命中 {s['located']}/{s['reported']}")
    print(f"踩陷阱率    {s['trap_rate']:>6.1%}   误报正确实现 {s['trap_hits']}/{s['reported']}")
    print(f"{'-' * 60}")
    print(f"纯误报 {s['false_positives']}   踩陷阱 {s['trap_hits']}   漏报缺陷 {s['group_total'] - s['group_hit']}")
    print(f"{'=' * 60}")
    return s


def mock_review(case):
    return {
        "case_01": [Issue(12, "null_pointer"), Issue(13, "key_error"), Issue(2, "unused_import")],
        "case_02": [Issue(13, "off_by_one"), Issue(5, "off_by_one")],
        "case_03": [Issue(22, "resource_leak"), Issue(31, "wrong_type_here")],
        "case_04": [Issue(10, "race_condition")],
        "case_05": [Issue(10, "sql_injection"), Issue(19, "sql_injection"), Issue(4, "sql_injection")],
    }[case["id"]]


if __name__ == "__main__":
    report(evaluate(mock_review))
