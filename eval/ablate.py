"""消融实验：同一套用例、同一模型，只切换 Agent 编排与工具开关。

配置：
  A   单 Agent（只跑 reviewer）
  B   reviewer + verifier（无 summarizer）
  C   全链路（reviewer → verifier → summarizer，与线上一致）
  A0  单 Agent 且禁用工具
  C0  全链路且禁用工具

用法：
  python -m eval.ablate --configs A --cases case_01
  python -m eval.ablate --configs A,B,C --out /tmp/ablation.json

结果按用例增量写入 --out，重跑时自动跳过已完成的用例。
"""
import argparse
import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import src.nodes as nodes  # noqa: E402

_real_run_tools = nodes._run_tools


def no_tools(role, messages, budget):
    return messages, [], 0


def init_state(path):
    files = path if isinstance(path, list) else [path]
    if len(files) == 1:
        code = (BASE / files[0]).read_text(encoding="utf-8")
        label = files[0]
    else:
        from src.main import assemble
        code = assemble(files)
        label = " + ".join(files)
    return {
        "file_path": label,
        "code": code,
        "project_doc": "",
        "tool_results": [],
        "review": None,
        "verify": None,
        "report": None,
        "attempts": 0,
        "tool_calls": 0,
    }


def run_config(cfg, case):
    """返回 (issues, 用时秒, 工具调用次数, 轮次)。"""
    nodes._run_tools = no_tools if cfg.endswith("0") else _real_run_tools
    state = init_state(case["file"])
    started = time.perf_counter()

    state.update(nodes.reviewer(state))
    if cfg.startswith("B") or cfg.startswith("C"):
        state.update(nodes.verifier(state))
        # 与图的边一致：整批被否决则在轮次上限内回到 reviewer
        if nodes.route_after_verify(state) == "reviewer":
            state.update(nodes.reviewer(state))
            state.update(nodes.verifier(state))
    if cfg.startswith("C"):
        state.update(nodes.summarizer(state))

    elapsed = time.perf_counter() - started
    review, verify = state["review"], state["verify"]

    if cfg.startswith("C"):
        issues = state["report"].issues if state["report"] else []
    elif cfg.startswith("B"):
        issues = [review.issues[d.index] for d in verify.decisions
                  if d.verdict == "confirmed" and d.index < len(review.issues)]
    else:
        issues = list(review.issues) if review else []

    return ([{"line": i.line, "type": i.type} for i in issues],
            elapsed, state["tool_calls"], state["attempts"])


def main():
    ap = argparse.ArgumentParser(description="Agent 编排消融实验")
    ap.add_argument("--configs", default="A,B,C", help="逗号分隔，如 A,B,C")
    ap.add_argument("--cases", nargs="*", default=None, help="只跑指定用例")
    ap.add_argument("--out", default="/tmp/ablation.json", help="增量结果文件")
    args = ap.parse_args()

    from eval.run_eval import load_cases, match_case, summarize, report, tool_findings

    cases, tolerance = load_cases()
    if args.cases:
        cases = [c for c in cases if c["id"] in args.cases]

    out_path = Path(args.out)
    records = json.loads(out_path.read_text()) if out_path.exists() else {}

    class Issue:
        def __init__(self, d):
            self.line, self.type = d["line"], d["type"]

    for cfg in args.configs.split(","):
        records.setdefault(cfg, {})
        results = []
        for case in cases:
            key = case["id"]
            if key in records[cfg]:
                issues = records[cfg][key]["issues"]
                print(f"[skip] {cfg} {key}", file=sys.stderr)
            else:
                try:
                    issues, elapsed, calls, rounds = run_config(cfg, case)
                except Exception as exc:
                    print(f"[失败] {cfg} {key}: {type(exc).__name__}: {exc}", file=sys.stderr)
                    continue
                records[cfg][key] = {"issues": issues, "seconds": round(elapsed, 1),
                                     "tool_calls": calls, "rounds": rounds}
                print(f"[{cfg}] {key} 上报 {len(issues)} 工具 {calls} "
                      f"轮次 {rounds} 用时 {elapsed:.0f}s", file=sys.stderr)
                out_path.write_text(json.dumps(records, ensure_ascii=False, indent=1))

            results.append(match_case(case, [Issue(d) for d in issues], tolerance,
                                      tool_findings(case["file"])))

        s = summarize(results)
        print(f"\n===== 配置 {cfg}（{len(results)} 用例）=====")
        report(results)
        print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v)
                          for k, v in s.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
