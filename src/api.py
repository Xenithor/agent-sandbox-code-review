"""HTTP 接口：审查、在线指标、session 查询与人工接管标记。"""
import uuid

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from src.main import review_file
from src.metrics import online_metrics
from src.replay import replay
from src.tracing import record_takeover, store

app = FastAPI(title="多智能体代码审查")


class ReviewRequest(BaseModel):
    path: str
    session_id: str = ""


class TakeoverRequest(BaseModel):
    note: str = ""


@app.post("/review")
def review(req: ReviewRequest):
    session_id = req.session_id or uuid.uuid4().hex[:8]
    try:
        result = review_file(req.path, session_id)
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"{type(exc).__name__}: {exc}"
        ) from exc
    report = result["report"]
    return {
        "session_id": session_id,
        "summary": report.summary if report else "",
        "issues": [i.model_dump() for i in report.issues] if report else [],
        "rounds": result["attempts"],
        "tool_calls": result["tool_calls"],
    }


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
