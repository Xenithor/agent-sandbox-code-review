"""HTTP 接口：审查、在线指标、session 查询与人工接管标记。"""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from src.db import init_schema
from src.metrics import online_metrics
from src.replay import replay
from src.tasks import enqueue, get
from src.tracing import record_takeover, store

app = FastAPI(title="多智能体代码审查")
init_schema()


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).parent / "dashboard.html")


class ReviewRequest(BaseModel):
    path: str
    session_id: str = ""


class TakeoverRequest(BaseModel):
    note: str = ""


@app.post("/review")
def review(req: ReviewRequest):
    task_id = enqueue("review", {"path": req.path, "session_id": req.session_id})
    return {"task_id": task_id, "status": "queued"}


@app.get("/tasks/{task_id}")
def task_detail(task_id: int):
    row = get(task_id)
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return row


@app.get("/metrics")
def metrics():
    return online_metrics()


@app.get("/sessions")
def sessions(limit: int = 50):
    return store.sessions(limit=limit)


@app.get("/sessions/{session_id}/events")
def events(session_id: str):
    return store.events(session_id)


@app.get("/sessions/{session_id}/replay")
def replay_session(session_id: str):
    return {"text": replay(session_id)}


@app.post("/sessions/{session_id}/takeover")
def takeover(session_id: str, req: TakeoverRequest):
    record_takeover(session_id, req.note)
    return {"ok": True}
