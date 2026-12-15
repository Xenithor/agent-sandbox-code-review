import json
import os
import tempfile

from agent_console import EventStore, Tracer

from src import tracing
from src.replay import export_jsonl


def _store():
    return EventStore(os.path.join(tempfile.mkdtemp(), "t.db"))


def test_node_event_records_input_output_and_latency():
    store = _store()
    tr = Tracer(store, "s1")

    @tracing.traced("reviewer")
    def node(state):
        return {"attempts": 1}

    token = tracing._tracer.set(tr)
    try:
        node({"file_path": "a.py", "code": "x = 1", "attempts": 0, "review": None})
    finally:
        tracing._tracer.reset(token)

    event = store.events("s1")[0]
    assert event["type"] == "node"
    assert event["args"]["file_path"] == "a.py"
    assert event["args"]["code"] == "x = 1"
    assert event["result"]["attempts"] == 1
    assert event["latency_ms"] is not None


def test_export_jsonl_writes_one_line_per_event(tmp_path):
    store = _store()
    Tracer(store, "s1").user_input("x.py")

    out = tmp_path / "events.jsonl"
    export_jsonl(str(out), "s1", store)

    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["type"] == "user_input"
