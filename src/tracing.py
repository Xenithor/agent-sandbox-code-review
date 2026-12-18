import os
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path

from agent_console import EventStore, Tracer

from src.models import USAGE

BASE_DIR = Path(__file__).resolve().parent.parent
# 容器里 events.db 要落在挂载卷上，否则重建容器观测数据全丢
store = EventStore(Path(os.environ.get("EVENTS_DB", BASE_DIR / "events.db")))
_tracer: ContextVar = ContextVar("tracer", default=None)


def _totals(bucket):
    if not bucket:
        return None
    return {
        "calls": len(bucket),
        "prompt_tokens": sum(b["prompt_tokens"] for b in bucket),
        "completion_tokens": sum(b["completion_tokens"] for b in bucket),
        "total_tokens": sum(b["total_tokens"] for b in bucket),
        "cost": sum(b["cost"] for b in bucket if b["cost"] is not None),
        "models": sorted({b["model"] for b in bucket}),
    }


def _input_summary(state):
    """节点输入的可序列化摘要：标量原样，pydantic 转 dict，列表保留内容。"""
    if not isinstance(state, dict):
        return {"value": str(state)[:500]}

    out = {}
    for key, value in state.items():
        if hasattr(value, "model_dump"):
            out[key] = value.model_dump()
        elif isinstance(value, (str, int, float, bool)) or value is None:
            out[key] = value
        elif isinstance(value, list):
            out[key] = [
                v if isinstance(v, (str, int, float, bool)) else str(v)[:200]
                for v in value
            ]
        else:
            out[key] = str(value)[:500]
    return out


def traced(name: str):
    """包住一个节点，记录输入、耗时、产出和 token 用量。未启用追踪时原样调用。"""

    def deco(fn):
        @wraps(fn)
        def wrapper(state):
            tr = _tracer.get()
            if tr is None:
                return fn(state)

            bucket = []
            token = USAGE.set(bucket)
            t0 = time.perf_counter()
            try:
                out = fn(state)
            except Exception as exc:
                tr.error(exc)
                raise
            finally:
                USAGE.reset(token)
            ms = int((time.perf_counter() - t0) * 1000)

            payload = {
                k: v.model_dump() if hasattr(v, "model_dump") else v
                for k, v in out.items()
            }
            tr.log(
                "node", source="agent", name=name, args=_input_summary(state),
                latency_ms=ms, result=payload, tokens=_totals(bucket),
            )
            return out

        return wrapper

    return deco


@contextmanager
def tool_span(name, args):
    """包住一次工具执行：启用追踪时记 tool_call / tool_result 两条事件。"""
    tr = _tracer.get()
    if tr is None:
        yield {"result": None}
        return
    with tr.tool(name, args) as slot:
        yield slot


@contextmanager
def session(session_id=""):
    """在 with 块内启用追踪，块内所有节点与工具调用都会写入事件库。"""
    tr = Tracer(store, session_id or uuid.uuid4().hex[:8])
    token = _tracer.set(tr)
    try:
        yield tr
    finally:
        _tracer.reset(token)


def record_takeover(session_id, note=""):
    """标记某次审查由人工接管，用于统计人工接管率。"""
    Tracer(store, session_id).approval(name="takeover", decision="manual", note=note)
