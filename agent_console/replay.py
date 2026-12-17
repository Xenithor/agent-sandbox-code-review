"""回放 CLI：把一条会话的事件按顺序打印成时间线。

用法：
    python -m agent_console.replay events.db --session t1
    python -m agent_console.replay events.db --list
    python -m agent_console.replay events.sample.jsonl --session demo1
"""

import argparse
import json
import sys

from .trace import EventStore, read_jsonl


def _short(value, limit=120):
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "..."


def _detail(event):
    event_type = event["type"]
    name = event.get("name")
    result = event.get("result")
    error = event.get("error")
    latency = event.get("latency_ms")

    if event_type == "user_input":
        return _short(result.get("text") if isinstance(result, dict) else result)

    if event_type == "model_decision":
        calls = (result or {}).get("tool_calls") or [] if isinstance(result, dict) else []
        if calls:
            names = ",".join(c.get("name", "?") if isinstance(c, dict) else str(c) for c in calls)
            return "tool_calls=" + names
        content = result.get("content") if isinstance(result, dict) else result
        return "final: " + _short(content)

    if event_type == "tool_call":
        return "%s %s" % (name, _short(event.get("args")))

    if event_type == "tool_result":
        status = "ERR" if error else "ok"
        tail = error if error else _short(result)
        return "%s %s %sms %s" % (name or "-", status, latency if latency is not None else "-", tail)

    if event_type == "approval":
        decision = (result or {}).get("decision") if isinstance(result, dict) else None
        return "%s decision=%s" % (name or "-", decision)

    if event_type == "node":
        message = (result or {}).get("message") if isinstance(result, dict) else None
        return "%s %s" % (name or "-", _short(message))

    return _short(error or result)


def _load(source):
    """返回 (sessions 列表, 取事件函数)。"""
    if source.endswith(".jsonl"):
        grouped = read_jsonl(source)
        return sorted(grouped), lambda sid: grouped[sid]

    store = EventStore(source)
    return [row["session_id"] for row in store.sessions()], store.events


def main(argv=None):
    parser = argparse.ArgumentParser(description="回放 Agent 会话事件")
    parser.add_argument("source", help="events.db 或导出的 .jsonl")
    parser.add_argument("--session", help="会话 ID，缺省回放最近一条")
    parser.add_argument("--list", action="store_true", help="只列出会话")
    args = parser.parse_args(argv)

    sessions, get_events = _load(args.source)
    if not sessions:
        print("没有找到任何会话")
        return 1

    if args.list:
        for sid in sessions:
            print(sid)
        return 0

    session_id = args.session or sessions[0]
    if args.session and args.session not in sessions:
        print("没有找到会话 %s" % session_id)
        return 1

    events = get_events(session_id)
    print("# session %s（%d 步）" % (session_id, len(events)))
    for event in events:
        failed = event["type"] == "error" or bool(event.get("error"))
        mark = "!! " if failed else "   "
        clock = event.get("created_at") or 0
        import datetime
        stamp = datetime.datetime.fromtimestamp(clock).strftime("%H:%M:%S")
        print("%s#%-3d %s %-14s %s" % (
            mark, event["seq"], stamp, event["type"], _detail(event),
        ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
