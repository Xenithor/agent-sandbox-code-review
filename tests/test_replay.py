import os
import tempfile

from agent_console import EventStore, Tracer

from src.replay import replay


def _store():
    return EventStore(os.path.join(tempfile.mkdtemp(), "t.db"))


def test_replay_lists_events_in_order():
    store = _store()
    tr = Tracer(store, "s1")
    tr.user_input("x.py")
    with tr.tool("read_file", {"path": "x.py"}) as slot:
        slot["result"] = "ok"

    lines = replay("s1", store).splitlines()
    assert len(lines) == 3
    assert "user_input" in lines[0]
    assert "tool_call" in lines[1] and "read_file" in lines[1]
    assert "tool_result" in lines[2]


def test_replay_reports_empty_session():
    assert "无事件" in replay("nope", _store())
