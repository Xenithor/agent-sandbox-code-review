"""本地网页控制台：只读展示会话、时间线、统计与搜索。

用法：
    python -m agent_console.console --db events.db
    python -m agent_console.console --jsonl events.sample.jsonl --port 8765

零外部依赖，默认只监听 127.0.0.1。
"""

import argparse
import importlib
import json
import os
import time
import traceback
import uuid
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .trace import EventStore, read_jsonl

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "console.html")


def _token_total(tokens):
    if isinstance(tokens, dict):
        if isinstance(tokens.get("total"), (int, float)):
            return int(tokens["total"])
        return int(tokens.get("input") or 0) + int(tokens.get("output") or 0)
    if isinstance(tokens, (int, float)):
        return int(tokens)
    return 0


def _error_kind(message):
    """把错误归成短标签：'ValueError: xxx' -> 'ValueError'。"""
    if not message:
        return ""
    head = message.split(":")[0].strip()
    return head[:40] if head else "unknown"


def compute_stats(events):
    sessions = {e["session_id"] for e in events}
    errors = sum(1 for e in events if e.get("error"))
    tokens = sum(_token_total(e.get("tokens")) for e in events)

    calls = Counter()
    failures = Counter()
    latencies = defaultdict(list)
    for e in events:
        if e["type"] == "tool_call":
            calls[e.get("name") or "-"] += 1
        elif e["type"] == "tool_result":
            name = e.get("name") or "-"
            if e.get("error"):
                failures[name] += 1
            if isinstance(e.get("latency_ms"), int):
                latencies[name].append(e["latency_ms"])

    tools = []
    for name, count in calls.most_common():
        lats = latencies.get(name, [])
        tools.append({
            "name": name,
            "calls": count,
            "errors": failures.get(name, 0),
            "avg_ms": round(sum(lats) / len(lats)) if lats else 0,
        })

    kinds = Counter(_error_kind(e.get("error")) for e in events if e.get("error"))

    return {
        "sessions": len(sessions),
        "events": len(events),
        "errors": errors,
        "avg_steps": round(len(events) / len(sessions), 2) if sessions else 0,
        "tokens": tokens,
        "tools": tools,
        "error_kinds": [{"kind": k, "count": c} for k, c in kinds.most_common(5)],
    }


class DbSource:
    def __init__(self, path):
        self.store = EventStore(path)

    def all_events(self):
        rows = self.store._db.execute(
            "SELECT * FROM events ORDER BY session_id, seq"
        ).fetchall()
        return [EventStore._row_to_dict(r) for r in rows]

    def sessions(self):
        return self.store.sessions()

    def events(self, session_id):
        return self.store.events(session_id)


class JsonlSource:
    """只读模式：别人把导出的 JSONL 丢过来就能看。"""

    def __init__(self, path):
        self._grouped = read_jsonl(path)
        self._sessions = []
        for sid, items in self._grouped.items():
            self._sessions.append({
                "session_id": sid,
                "steps": len(items),
                "started_at": items[0].get("created_at") or 0,
                "ended_at": items[-1].get("created_at") or 0,
                "tool_calls": sum(1 for e in items if e["type"] == "tool_call"),
                "errors": sum(1 for e in items if e.get("error")),
            })
        self._sessions.sort(key=lambda s: s["ended_at"], reverse=True)

    def all_events(self):
        return [e for sid in self._grouped for e in self._grouped[sid]]

    def sessions(self):
        return self._sessions

    def events(self, session_id):
        return self._grouped.get(session_id, [])


def search_events(events, keyword, limit=60):
    q = (keyword or "").strip().lower()
    if not q:
        return []
    hits = []
    for e in events:
        blob = " ".join(str(x) for x in (
            e.get("session_id"), e.get("name"), e.get("args"),
            e.get("result"), e.get("error"),
        ) if x is not None).lower()
        if q in blob:
            hits.append({
                "session_id": e["session_id"],
                "seq": e["seq"],
                "type": e["type"],
                "name": e.get("name"),
                "snippet": blob[:160],
            })
            if len(hits) >= limit:
                break
    return hits


def load_entry(spec):
    """从 'module:function' 加载可执行入口。"""
    if ":" not in spec:
        raise ValueError("入口格式应为 module:function，例如 myapp.main:run_agent")
    module_name, func_name = spec.split(":", 1)
    module = importlib.import_module(module_name)
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ValueError("找不到可调用对象: %s" % spec)
    return func


def call_entry(entry, query, session_id):
    """兼容两种签名：f(query, session_id) 或 f(query)。"""
    try:
        return entry(query, session_id)
    except TypeError as exc:
        if "positional" not in str(exc) and "argument" not in str(exc):
            raise
        return entry(query)


def judge_run(events, answer, expect_tools, keyword):
    """根据期望工具链和关键词判定本次运行。"""
    chain = [e["name"] for e in events if e["type"] == "tool_call"]
    reasons = []

    expected = [t.strip() for t in (expect_tools or []) if t.strip()]
    if expected and chain != expected:
        reasons.append("工具链 %s ≠ 期望 %s" % (chain, expected))

    if keyword and keyword not in (answer or ""):
        reasons.append("回答未包含关键词「%s」" % keyword)

    errors = [e for e in events if e.get("error")]
    if errors:
        reasons.append("运行中有 %d 条 error 事件：%s" % (
            len(errors), str(errors[0]["error"])[:80]))
    if not chain and not events:
        reasons.append("本次运行没有产生任何事件，检查埋点是否接入")

    return {
        "passed": not reasons,
        "reasons": reasons,
        "tools": chain,
        "steps": len(events),
        "errors": len(errors),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "agent-console/0.1"

    def _send(self, code, body, content_type="application/json; charset=utf-8", extra=None):
        payload = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False))

    def do_POST(self):
        if self.path != "/api/run":
            self._json({"error": "not found"}, 404)
            return

        entry = getattr(self.server, "entry", None)
        if entry is None:
            self._json({"error": "未配置执行入口，启动时加 --app module:function"}, 400)
            return

        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json({"error": "请求体不是合法 JSON"}, 400)
            return

        query = (payload.get("query") or "").strip()
        if not query:
            self._json({"error": "query 不能为空"}, 400)
            return

        session_id = (payload.get("session_id") or "").strip() or \
            "ui_%s_%s" % (time.strftime("%m%d%H%M%S"), uuid.uuid4().hex[:4])

        started = time.perf_counter()
        error = None
        try:
            output = call_entry(entry, query, session_id)
            if isinstance(output, (tuple, list)) and len(output) == 2:
                answer = output[1]
            else:
                answer = output
        except Exception as exc:
            answer = ""
            error = "%s: %s" % (type(exc).__name__, exc)
            traceback.print_exc()

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        events = self.server.source.events(session_id)
        verdict = judge_run(events, answer, payload.get("expect_tools"),
                            payload.get("keyword"))
        if error:
            verdict["passed"] = False
            verdict["reasons"].append("运行异常: " + error)

        self._json({
            "session_id": session_id,
            "answer": answer,
            "error": error,
            "elapsed_ms": elapsed_ms,
            "verdict": verdict,
            "events": events,
        })

    def do_GET(self):
        source = self.server.source
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/":
            with open(PAGE, encoding="utf-8") as fh:
                self._send(200, fh.read(), "text/html; charset=utf-8")
            return

        if path == "/api/stats":
            self._json(compute_stats(source.all_events()))
            return

        if path == "/api/sessions":
            self._json(source.sessions())
            return

        if path == "/api/events":
            session_id = (query.get("session") or [""])[0]
            if not session_id:
                self._json({"error": "缺少 session 参数"}, 400)
                return
            self._json(source.events(session_id))
            return

        if path == "/api/search":
            keyword = (query.get("q") or [""])[0]
            self._json(search_events(source.all_events(), keyword))
            return

        if path == "/api/export":
            session_id = (query.get("session") or [""])[0]
            events = source.events(session_id) if session_id else source.all_events()
            if not events:
                self._json({"error": "没有可导出的数据"}, 404)
                return
            body = "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"
            name = (session_id or "all") + ".jsonl"
            self._send(200, body, "application/x-ndjson",
                       {"Content-Disposition": 'attachment; filename="%s"' % name})
            return

        self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        pass


def serve(source, host="127.0.0.1", port=8765, entry=None):
    server = ThreadingHTTPServer((host, port), Handler)
    server.source = source
    server.entry = entry
    print("agent-console: http://%s:%d" % (host, port))
    if entry is None:
        print("提示：只读模式，加 --app module:function 可在页面直接跑 Agent")
    server.serve_forever()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Agent 会话控制台")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--db", help="SQLite 事件库路径")
    group.add_argument("--jsonl", help="导出的 JSONL 路径（只读模式）")
    parser.add_argument("--app", help="可执行入口 module:function，用于页面现场运行")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    source = JsonlSource(args.jsonl) if args.jsonl else DbSource(args.db)
    entry = load_entry(args.app) if args.app else None
    serve(source, args.host, args.port, entry)


if __name__ == "__main__":
    main()
