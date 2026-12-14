"""检索层评测：按 expectations.json 里每个用例的 rules，量化向量召回与重排的贡献。"""
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.retrieval import retrieve  # noqa: E402

TOP_K = 3

CONFIGS = [
    ("BM25 + RRF", False, False),
    ("BM25 + 向量 + RRF", True, False),
    ("BM25 + 向量 + 重排", True, True),
]


def load_cases():
    path = BASE_DIR / "eval" / "expectations.json"
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def run(cases, use_vector, rerank):
    rows = []
    for case in cases:
        code = (BASE_DIR / case["file"]).read_text(encoding="utf-8")
        rules = retrieve(code, top_k=TOP_K, use_vector=use_vector, rerank=rerank)
        rows.append((case["id"], case["rules"], [r["id"] for r in rules]))
    return rows


def summarize(rows):
    want_total = sum(len(want) for _, want, _ in rows)
    covered = sum(len(set(want) & set(got)) for _, want, got in rows)
    return {
        "hit1": sum(1 for _, want, got in rows if got and got[0] in want),
        "hit3": sum(1 for _, want, got in rows if set(want) & set(got)),
        "full3": sum(1 for _, want, got in rows if set(want) <= set(got)),
        "covered": covered,
        "want": want_total,
    }


if __name__ == "__main__":
    cases = load_cases()
    detail = {}

    print(f"用例 {len(cases)}   标注规则 {sum(len(c['rules']) for c in cases)} 条"
          f"   top_k={TOP_K}\n")
    print(f"{'配置':<20} {'hit@1':>6} {'hit@3':>6} {'全覆盖':>6} {'规则覆盖':>10}")
    for name, use_vector, rerank in CONFIGS:
        rows = run(cases, use_vector, rerank)
        detail[name] = rows
        s = summarize(rows)
        print(f"{name:<20} {s['hit1']:>4}/{len(cases)} {s['hit3']:>4}/{len(cases)} "
              f"{s['full3']:>4}/{len(cases)} {s['covered']:>5}/{s['want']}")

    print()
    for cid, want, _ in detail[CONFIGS[0][0]]:
        print(f"── {cid}  应命中 {want}")
        for name, _, _ in CONFIGS:
            got = next(g for c, _, g in detail[name] if c == cid)
            missed = [w for w in want if w not in got]
            print(f"   {name:<16} {got}" + (f"   缺 {missed}" if missed else ""))
