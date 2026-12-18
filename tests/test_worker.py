import time

import src.worker as w


def test_run_once_requeues_on_timeout(monkeypatch):
    calls = {}
    monkeypatch.setattr(w, "claim", lambda: {"id": 7, "kind": "review", "payload": {}, "attempts": 1})
    monkeypatch.setattr(w, "requeue",
                        lambda tid, note: calls.update(id=tid, note=note) or
                        {"status": "queued", "attempts": 1})
    monkeypatch.setattr(w, "finish",
                        lambda *a, **k: calls.update(finished=True))
    monkeypatch.setattr(w, "run_task", lambda task: time.sleep(2))

    assert w.run_once(deadline=0.2) == "timeout"
    assert calls["id"] == 7
    assert "超时" in calls["note"]
    # 超时不能直接判死，必须走 requeue
    assert "finished" not in calls


def test_timeout_note_carries_attempt_number(monkeypatch):
    seen = {}
    monkeypatch.setattr(w, "claim", lambda: {"id": 9, "kind": "review", "payload": {}, "attempts": 3})
    monkeypatch.setattr(w, "requeue",
                        lambda tid, note: seen.update(note=note) or
                        {"status": "failed", "attempts": 3})
    monkeypatch.setattr(w, "run_task", lambda task: time.sleep(2))

    assert w.run_once(deadline=0.2) == "timeout"
    assert "第 3 次" in seen["note"]


def test_run_once_finishes_with_result(monkeypatch):
    calls = {}
    monkeypatch.setattr(w, "claim", lambda: {"id": 8, "kind": "review", "payload": {}, "attempts": 1})
    monkeypatch.setattr(w, "finish",
                        lambda tid, result=None, error=None: calls.update(result=result, error=error))
    monkeypatch.setattr(w, "run_task", lambda task: {"summary": "ok"})

    assert w.run_once(deadline=5) is True
    assert calls["result"] == {"summary": "ok"}
    assert calls["error"] is None


def test_run_once_returns_false_when_queue_empty(monkeypatch):
    monkeypatch.setattr(w, "claim", lambda: None)
    assert w.run_once() is False
