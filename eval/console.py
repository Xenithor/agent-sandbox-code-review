"""评测控制台：只读展示基线趋势、当前指标与逐用例明细。

用法：
    python eval/console.py --port 8766

零外部依赖，默认只监听 127.0.0.1。
"""
import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
PAGE = Path(__file__).resolve().parent / "console.html"
BASELINES = BASE_DIR / "eval" / "baselines.jsonl"
ACCEPT = {"recall": 0.70, "false_positive": 0.30}

ISSUE_RE = re.compile(r'"line": (\d+), "type": "(\w+)"')
_tool_cache = {}


def load_baselines():
    if not BASELINES.exists():
        return []
    lines = BASELINES.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _issues_of(events):
    result = next((e["result"] for e in events
                   if e["type"] == "node" and e["name"] == "summarizer"), None)
    if not result:
        return [], False
    if "report" in result:
        return [(i["line"], i["type"]) for i in result["report"]["issues"]], False
    return [(int(n), t) for n, t in ISSUE_RE.findall(result["text"])], True


def latest_cases():
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from eval.run_eval import Issue, load_cases, match_case, summarize, tool_findings
    from src.tracing import store

    cases, tolerance = load_cases()
    newest = {}
    for s in store.sessions(limit=10000):
        events = store.events(s["session_id"])
        entry = next((e for e in events if e["type"] == "user_input"), None)
        if not entry:
            continue
        path = (entry["result"] or {}).get("text", "")
        stamp = s.get("ended_at") or s.get("started_at") or 0
        if path and (path not in newest or stamp > newest[path][0]):
            newest[path] = (stamp, s["session_id"], events)

    rows, results = [], []
    for case in cases:
        found = newest.get(case["file"])
        if not found:
            rows.append({"id": case["id"], "title": case["title"],
                         "difficulty": case["difficulty"], "session_id": None})
            continue

        stamp, session_id, events = found
        if case["file"] not in _tool_cache:
            _tool_cache[case["file"]] = tool_findings(case["file"])
        pairs, clipped = _issues_of(events)
        r = match_case(case, [Issue(n, t) for n, t in pairs], tolerance,
                       tool=_tool_cache[case["file"]])
        results.append(r)
        rows.append({
            "id": case["id"],
            "title": case["title"],
            "difficulty": case["difficulty"],
            "session_id": session_id,
            "time": stamp,
            "clipped": clipped,
            "models": sorted({m for e in events if e["type"] == "node" and e["tokens"]
                              for m in e["tokens"].get("models", [])}),
            "tool_calls": sum(1 for e in events if e["type"] == "tool_call"),
            "rounds": sum(1 for e in events
                          if e["type"] == "node" and e["name"] == "reviewer"),
            "group_total": r.group_total,
            "group_hit": r.group_hit,
            "group_strict": r.group_strict,
            "reported": r.reported_count,
            "hits": [{"line": exp["line"], "type": exp["type"]} for exp, _ in r.hits],
            "type_mismatch": [{"line": exp["line"], "expected": exp["type"],
                               "actual": i.type}
                              for exp, i in r.type_mismatch],
            "missed": [{"line": exp["line"], "type": exp["type"],
                        "tool_covered": g in r.tool_groups}
                       for g in r.missed_groups for exp in r.groups[g]],
            "false_positives": [{"line": i.line, "type": i.type}
                                for i in r.false_positives],
            "trap_hits": [{"line": i.line, "type": i.type} for i in r.trap_hits],
            "tool_findings": [{"line": n, "code": c} for n, c in r.tool_findings],
        })

    return rows, (summarize(results) if results else {})


class Handler(BaseHTTPRequestHandler):
    server_version = "eval-console/0.1"

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        payload = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False))

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            page = PAGE.read_text(encoding="utf-8")
            self._send(200, page, "text/html; charset=utf-8")
            return
        if path == "/api/overview":
            self._json({"baselines": load_baselines(), "accept": ACCEPT})
            return
        if path == "/api/cases":
            rows, summary = latest_cases()
            self._json({"cases": rows, "summary": summary})
            return
        self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="代码审查评测控制台（只读）")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print("eval-console: http://%s:%d" % (args.host, args.port))
    server.serve_forever()


if __name__ == "__main__":
    main()
