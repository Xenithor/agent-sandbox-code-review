import os
import tempfile

from agent_console import EventStore, Tracer

from src.metrics import online_metrics


def _store():
    return EventStore(os.path.join(tempfile.mkdtemp(), "t.db"))


def test_metrics_on_empty_store():
    assert online_metrics(_store()) == {"sessions": 0}


def test_metrics_counts_success_rounds_tokens_and_takeover():
    store = _store()

    tr = Tracer(store, "s1")
    tr.user_input("x.py")
    tr.log("node", source="agent", name="reviewer", latency_ms=10,
           tokens={"total_tokens": 100, "cost": 0.01})
    with tr.tool("read_file", {"path": "x.py"}) as slot:
        slot["result"] = "ok"
    tr.model_decision("done", name="report")

    failed = Tracer(store, "s2")
    failed.user_input("y.py")
    failed.error(ValueError("boom"))

    Tracer(store, "s3").approval(name="takeover", decision="manual", note="人工处理")

    m = online_metrics(store)
    assert m["sessions"] == 3
    assert m["success_rate"] == 1 / 3
    assert m["avg_rounds"] == 1 / 3
    assert m["avg_tokens"] == 100 / 3
    assert m["avg_tool_calls"] == 1 / 3
    assert m["takeover_rate"] == 1 / 3
