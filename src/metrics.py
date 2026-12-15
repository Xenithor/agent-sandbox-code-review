"""在线指标：从事件库汇总成功率、平均轮次、token 成本与人工接管率。"""
from src.tracing import store as default_store


def online_metrics(store=None):
    store = store or default_store
    rows = []
    for s in store.sessions(limit=10000):
        events = store.events(s["session_id"])
        nodes = [e for e in events if e["type"] == "node"]
        tokens = [n["tokens"] or {} for n in nodes]
        rows.append({
            "success": any(e["type"] == "model_decision" for e in events)
                      and not any(e["error"] for e in events),
            "rounds": sum(1 for n in nodes if n["name"] == "reviewer"),
            "total_tokens": sum(t.get("total_tokens", 0) for t in tokens),
            "cost": sum(t.get("cost") or 0 for t in tokens),
            "tool_calls": sum(1 for e in events if e["type"] == "tool_call"),
            "takeover": any(e["type"] == "approval" and e["name"] == "takeover"
                            for e in events),
        })

    total = len(rows)
    if not total:
        return {"sessions": 0}

    return {
        "sessions": total,
        "success_rate": sum(r["success"] for r in rows) / total,
        "avg_rounds": sum(r["rounds"] for r in rows) / total,
        "avg_tokens": sum(r["total_tokens"] for r in rows) / total,
        "avg_cost": sum(r["cost"] for r in rows) / total,
        "avg_tool_calls": sum(r["tool_calls"] for r in rows) / total,
        "takeover_rate": sum(r["takeover"] for r in rows) / total,
    }
