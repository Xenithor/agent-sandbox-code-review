import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
EVAL_DIR = BASE_DIR / "eval"

LINTER_RULES = "F,E,B,S,SIM,RET,PLE"
VENV_BIN = Path(sys.prefix) / "bin"


def group_of(exp):
    return exp.get("group") or f"L{exp['line']}"


def tool_findings(path):
    """跑 ruff，返回 [(行号, 规则码)]。跨文件时行号对齐到拼接后的坐标。"""
    files = path if isinstance(path, list) else [path]
    exe = VENV_BIN / "ruff"
    findings = []
    offset = 0
    for f in files:
        cmd = [str(exe) if exe.exists() else "ruff", "check", str(BASE_DIR / f),
               "--select", LINTER_RULES, "--output-format", "concise"]
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=BASE_DIR)
        except (subprocess.TimeoutExpired, FileNotFoundError):
            continue
        for line in out.stdout.splitlines():
            m = re.match(r"^.+?:(\d+):\d+: (\w+)", line)
            if m:
                findings.append((int(m.group(1)) + offset, m.group(2)))
        offset += len((BASE_DIR / f).read_text(encoding="utf-8").splitlines()) + 2
    return findings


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
    acceptable_hits: list = field(default_factory=list)
    tool_groups: set = field(default_factory=set)
    tool_findings: list = field(default_factory=list)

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
        return (len(self.hits) + len(self.type_mismatch) + len(self.false_positives)
                + len(self.trap_hits) + len(self.acceptable_hits))

    @property
    def scored_count(self):
        """参与精确率与踩陷阱率计算的上报数：排除人工核实为真实问题的 acceptable。"""
        return self.reported_count - len(self.acceptable_hits)

    @property
    def agent_only_total(self):
        """工具覆盖不到、只能靠 Agent 的逻辑缺陷数。"""
        return self.group_total - len(self.tool_groups)

    @property
    def agent_only_hit(self):
        """Agent 命中、且工具覆盖不到的逻辑缺陷数。"""
        agent_hit = set(self.groups) - set(self.missed_groups)
        return len(agent_hit - self.tool_groups)


def load_cases():
    data = json.loads((EVAL_DIR / "expectations.json").read_text(encoding="utf-8"))
    return data["cases"], data["match"]["line_tolerance"]


def match_case(case, reported, tolerance, tool=None):
    expected = case["expected"]
    distractors = case["distractors"]
    acceptable = case.get("acceptable", [])
    used, hit_groups, strict_groups = set(), set(), set()
    result = CaseResult(case["id"], case["title"], case["difficulty"], expected=expected)

    for exp in expected:
        result.groups.setdefault(group_of(exp), []).append(exp)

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

        if any(abs(issue.line - a["line"]) <= tolerance for a in acceptable):
            result.acceptable_hits.append(issue)
            continue

        if any(abs(issue.line - d["line"]) <= tolerance for d in distractors):
            result.trap_hits.append(issue)
        else:
            result.false_positives.append(issue)

    result.tool_findings = tool or []
    tool_lines = [ln for ln, _ in result.tool_findings]
    for g, exps in result.groups.items():
        if any(abs(exp["line"] - ln) <= tolerance for exp in exps for ln in tool_lines):
            result.tool_groups.add(g)

    result.missed_groups = [g for g in result.groups if g not in hit_groups]
    return result


def evaluate(review_fn, case_ids=None, tool_fn=None):
    cases, tolerance = load_cases()
    if case_ids:
        cases = [c for c in cases if c["id"] in case_ids]
    results = []
    for c in cases:
        tool = tool_fn(c) if tool_fn else None
        results.append(match_case(c, review_fn(c), tolerance, tool))
    return results


def summarize(results):
    group_total = sum(r.group_total for r in results)
    group_hit = sum(r.group_hit for r in results)
    group_strict = sum(r.group_strict for r in results)
    reported = sum(r.reported_count for r in results)
    scored = sum(r.scored_count for r in results)
    located = sum(len(r.hits) + len(r.type_mismatch) for r in results)
    fp = sum(len(r.false_positives) for r in results)
    trap = sum(len(r.trap_hits) for r in results)
    acceptable = sum(len(r.acceptable_hits) for r in results)
    tool_total = sum(len(r.tool_groups) for r in results)
    agent_only_total = sum(r.agent_only_total for r in results)
    agent_only_hit = sum(r.agent_only_hit for r in results)
    system_hit = sum(len(set(r.groups) - set(r.missed_groups) | r.tool_groups) for r in results)

    return {
        "cases": len(results),
        "answer_total": sum(len(r.expected) for r in results),
        "group_total": group_total,
        "group_hit": group_hit,
        "group_strict": group_strict,
        "reported": reported,
        "scored": scored,
        "acceptable": acceptable,
        "located": located,
        "false_positives": fp,
        "trap_hits": trap,
        "tool_total": tool_total,
        "agent_only_total": agent_only_total,
        "agent_only_hit": agent_only_hit,
        "system_hit": system_hit,
        "recall": group_hit / group_total if group_total else 0.0,
        "strict_recall": group_strict / group_total if group_total else 0.0,
        "precision": located / scored if scored else 0.0,
        "trap_rate": trap / scored if scored else 0.0,
        "tool_coverage": tool_total / group_total if group_total else 0.0,
        "agent_only_recall": agent_only_hit / agent_only_total if agent_only_total else 0.0,
        "system_recall": system_hit / group_total if group_total else 0.0,
    }


def report(results):
    for r in results:
        tool_note = f"   工具覆盖 {len(r.tool_groups)}" if r.tool_findings else ""
        print(f"\n── {r.case_id}  {r.difficulty:6} {r.title}{tool_note}")
        print(f"   缺陷 {r.group_hit}/{r.group_total}   答案 {len(r.hits) + len(r.type_mismatch)}/{len(r.expected)}   上报 {r.reported_count}")
        for exp, _ in r.hits:
            print(f"   [命中]   L{exp['line']:<3} {exp['type']:22} {group_of(exp)}")
        for exp, issue in r.type_mismatch:
            print(f"   [类型错] L{exp['line']:<3} 期望 {exp['type']} 实际 {issue.type}")
        for g in r.missed_groups:
            covered = "（工具已覆盖，不算 Agent 漏报）" if g in r.tool_groups else ""
            for exp in r.groups[g]:
                print(f"   [漏报]   L{exp['line']:<3} {exp['type']:22} {g}{covered}")
        for issue in r.acceptable_hits:
            print(f"   [合法]   L{issue.line:<3} {issue.type:22} 标注外核实为真实问题")
        for issue in r.false_positives:
            print(f"   [误报]   L{issue.line:<3} {issue.type}")
        for issue in r.trap_hits:
            print(f"   [踩陷阱] L{issue.line:<3} {issue.type}")

    s = summarize(results)
    print(f"\n{'=' * 60}")
    print(f"用例 {s['cases']}   逻辑缺陷 {s['group_total']}   细粒度答案 {s['answer_total']}   上报 {s['reported']}")
    print(f"{'-' * 60}")
    print(f"Agent 召回     {s['recall']:>6.1%}   缺陷命中 {s['group_hit']}/{s['group_total']}")
    print(f"Agent 严格召回 {s['strict_recall']:>6.1%}   类型也对 {s['group_strict']}/{s['group_total']}")
    print(f"精确率         {s['precision']:>6.1%}   上报中命中 {s['located']}/{s['scored']}")
    print(f"踩陷阱率       {s['trap_rate']:>6.1%}   误报正确实现 {s['trap_hits']}/{s['scored']}")
    print(f"{'-' * 60}")
    print(f"工具覆盖率     {s['tool_coverage']:>6.1%}   ruff 覆盖 {s['tool_total']}/{s['group_total']}")
    print(f"Agent 独立召回 {s['agent_only_recall']:>6.1%}   工具覆盖不到的命中 {s['agent_only_hit']}/{s['agent_only_total']}")
    print(f"系统总召回     {s['system_recall']:>6.1%}   Agent + 工具合计 {s['system_hit']}/{s['group_total']}")
    print(f"{'-' * 60}")
    print(f"纯误报 {s['false_positives']}   踩陷阱 {s['trap_hits']}   合法额外 {s['acceptable']}   Agent 漏报 {s['group_total'] - s['group_hit']}")
    print(f"{'=' * 60}")
    return s


def mock_review(case):
    """只覆盖各分支的假数据，用于验证匹配与计分逻辑，不代表真实能力。"""
    return {
        "case_01": [Issue(12, "null_pointer"), Issue(13, "key_error"), Issue(2, "unused_import")],
        "case_02": [Issue(13, "off_by_one"), Issue(5, "off_by_one")],
        "case_03": [Issue(22, "resource_leak"), Issue(31, "wrong_type_here")],
        "case_04": [Issue(10, "race_condition")],
        "case_05": [Issue(10, "sql_injection"), Issue(19, "sql_injection"), Issue(4, "sql_injection")],
        "case_06": [Issue(11, "logic_error"), Issue(16, "logic_error"), Issue(28, "logic_error")],
        "case_07": [Issue(35, "logic_error"), Issue(13, "logic_error")],
    }.get(case["id"], [])


if __name__ == "__main__":
    report(evaluate(mock_review, tool_fn=lambda c: tool_findings(c["file"])))
