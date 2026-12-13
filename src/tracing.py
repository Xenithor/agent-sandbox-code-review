import time
import uuid
from contextvars import ContextVar
from functools import wraps
from pathlib import Path

from agent_console import EventStore, Tracer

from src.models import USAGE

BASE_DIR = Path(__file__).resolve().parent.parent
store = EventStore(BASE_DIR / "events.db")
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


def traced(name: str):
    """包住一个节点，记录耗时、产出和本节点的 token 用量。未启用追踪时原样调用。"""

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
                "node", source="agent", name=name,
                latency_ms=ms, result=payload, tokens=_totals(bucket),
            )
            return out

        return wrapper

    return deco


def run_review(path: str, session_id: str = "") -> str:
    """调试台入口：审查单个文件，返回报告文本。"""
    from src.nodes import graph
    from src.tools import _resolve

    tr = Tracer(store, session_id or uuid.uuid4().hex[:8])
    tr.user_input(path)

    try:
        target = _resolve(path)
        code = target.read_text(encoding="utf-8")
    except Exception as exc:
        tr.error(exc)
        return f"读取失败：{exc}"

    token = _tracer.set(tr)
    try:
        result = graph.invoke({"file_path": path, "code": code})
    except Exception as exc:
        tr.error(exc)
        return f"审查失败：{exc}"
    finally:
        _tracer.reset(token)

    report = result.get("report")
    if report is None:
        return "未生成报告"

    text = f"{report.summary}\n"
    for issue in report.issues:
        text += f"\n第 {issue.line} 行  {issue.type}  [{issue.severity}]\n"
        text += f"问题：{issue.description}\n"
        text += f"建议：{issue.suggestion}\n"
    if report.notes:
        text += f"\n{report.notes}\n"

    tr.model_decision(report.summary, name="report")
    return text
