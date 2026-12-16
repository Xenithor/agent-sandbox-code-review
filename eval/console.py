"""评测控制台：只读展示基线趋势、当前指标与逐用例明细。

用法：
    python eval/console.py --port 8766

零外部依赖，默认只监听 127.0.0.1。
"""
import argparse
import json
import re
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
PAGE = Path(__file__).resolve().parent / "console.html"
BASELINES = BASE_DIR / "eval" / "baselines.jsonl"
ACCEPT = {"recall": 0.70, "false_positive": 0.30}

ISSUE_RE = re.compile(r'"line": (\d+), "type": "(\w+)"')
_tool_cache = {}
TASKS = {}
TASK_LOCK = threading.Lock()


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


def _case_key(case):
    """跨文件用例的 file 是列表，统一成与 user_input 一致的字符串键。"""
    f = case["file"]
    return " + ".join(f) if isinstance(f, list) else f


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
        key = _case_key(case)
        found = newest.get(key)
        if not found:
            rows.append({"id": case["id"], "title": case["title"],
                         "difficulty": case["difficulty"], "session_id": None})
            continue

        stamp, session_id, events = found
        if key not in _tool_cache:
            _tool_cache[key] = tool_findings(case["file"])
        pairs, clipped = _issues_of(events)
        r = match_case(case, [Issue(n, t) for n, t in pairs], tolerance,
                       tool=_tool_cache[key])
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


def run_evaluation(case_ids=None):
    """现场跑一次评测，返回汇总指标。不写 baselines.jsonl，避免误操作污染基线。"""
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from eval.run_eval import evaluate, summarize, tool_findings
    from src.main import review_file

    def review_fn(case):
        result = review_file(case["file"])
        return result["report"].issues if result["report"] else []

    results = evaluate(review_fn, case_ids or None,
                       tool_fn=lambda c: tool_findings(c["file"]))
    return summarize(results)


def list_sessions(limit=20):
    """最近的审查会话摘要：文件、事件数、工具数、耗时、token、模型。"""
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from src.tracing import store

    rows = []
    for s in store.sessions(limit=limit):
        events = store.events(s["session_id"])
        path = next((e["result"].get("text", "") for e in events
                     if e["type"] == "user_input" and e["result"]), "")
        nodes = [e for e in events if e["type"] == "node"]
        rows.append({
            "session_id": s["session_id"],
            "started_at": s.get("started_at"),
            "file": path,
            "events": len(events),
            "tool_calls": sum(1 for e in events if e["type"] == "tool_call"),
            "latency_ms": sum(e["latency_ms"] or 0 for e in nodes),
            "tokens": sum((e["tokens"] or {}).get("total_tokens") or 0 for e in nodes),
            "models": sorted({m for e in nodes
                              for m in ((e["tokens"] or {}).get("models") or [])}),
        })
    return rows


def session_events(session_id):
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from src.tracing import store
    return json.loads(json.dumps(store.events(session_id), default=str))


def start_project_task(path, limit):
    """在后台线程里跑项目级审查，进度与结果写入 TASKS。"""
    task_id = uuid.uuid4().hex[:8]

    def progress(done, total, current):
        with TASK_LOCK:
            TASKS[task_id].update(done=done, total=total, current=current)

    def worker():
        try:
            if str(BASE_DIR) not in sys.path:
                sys.path.insert(0, str(BASE_DIR))
            from src.project import review_project
            out = review_project(path, limit, progress=progress)
            with TASK_LOCK:
                TASKS[task_id].update(
                    status="done", result=out,
                    elapsed_s=round(time.time() - TASKS[task_id]["started"], 1))
        except Exception as exc:
            with TASK_LOCK:
                TASKS[task_id].update(status="error",
                                      error=f"{type(exc).__name__}: {exc}")

    with TASK_LOCK:
        TASKS[task_id] = {
            "status": "running", "path": path, "limit": limit,
            "done": 0, "total": 0, "current": "", "started": time.time(),
        }
    threading.Thread(target=worker, daemon=True).start()
    return task_id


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

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json({"error": "请求体不是合法 JSON"}, 400)
            return None

    def _post_run(self):
        payload = self._read_json()
        if payload is None:
            return
        case_ids = [c.strip() for c in (payload.get("cases") or []) if c.strip()]
        started = time.perf_counter()
        try:
            summary = run_evaluation(case_ids or None)
        except Exception as exc:
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        self._json({"summary": summary,
                    "elapsed_s": round(time.perf_counter() - started, 1)})

    def _post_project(self):
        payload = self._read_json()
        if payload is None:
            return
        raw = (payload.get("path") or "").strip()
        if not raw:
            self._json({"error": "缺少 path"}, 400)
            return
        try:
            limit = max(1, min(int(payload.get("files") or 5), 20))
        except (TypeError, ValueError):
            limit = 5

        target = Path(raw) if Path(raw).is_absolute() else BASE_DIR / raw
        if not target.is_dir():
            self._json({"error": f"目录不存在：{raw}"}, 400)
            return
        try:
            target.resolve().relative_to(BASE_DIR)
        except ValueError:
            self._json({"error": "项目目录必须位于本项目根目录内"}, 400)
            return

        self._json({"task_id": start_project_task(str(target), limit)})

    def do_POST(self):
        route = urlparse(self.path).path
        if route == "/api/run":
            self._post_run()
            return
        if route == "/api/review-project":
            self._post_project()
            return
        self._json({"error": "not found"}, 404)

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
        if path == "/api/sessions":
            self._json({"sessions": list_sessions()})
            return
        if path.startswith("/api/sessions/"):
            session_id = path.rsplit("/", 1)[-1]
            events = session_events(session_id)
            if not events:
                self._json({"error": "session 不存在"}, 404)
                return
            self._json({"session_id": session_id, "events": events})
            return
        if path.startswith("/api/review-project/"):
            task_id = path.rsplit("/", 1)[-1]
            with TASK_LOCK:
                task = TASKS.get(task_id)
                snapshot = json.loads(json.dumps(task, default=str)) if task else None
            if snapshot is None:
                self._json({"error": "task 不存在"}, 404)
                return
            self._json(snapshot)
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
