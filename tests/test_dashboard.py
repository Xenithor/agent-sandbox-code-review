import importlib

from fastapi.testclient import TestClient


def test_dashboard_and_review_api(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENTS_DB", str(tmp_path / "events.db"))
    monkeypatch.setattr("src.db.init_schema", lambda: None)
    api = importlib.import_module("src.api")
    monkeypatch.setattr(api, "enqueue", lambda kind, payload: 42)
    monkeypatch.setattr(api, "get", lambda task_id: {"id": task_id, "status": "done", "result": {}})

    with TestClient(api.app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "代码审查工作台" in page.text
        submitted = client.post("/review", json={"path": "src/tools.py"})
        assert submitted.json() == {"task_id": 42, "status": "queued"}
        assert client.get("/tasks/42").json()["status"] == "done"
