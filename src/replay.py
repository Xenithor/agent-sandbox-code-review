"""回放：从事件库按顺序打印某个 session 的每一步，或导出 JSONL。"""
import argparse

from src.tracing import store as default_store


def replay(session_id, store=None):
    store = store or default_store
    lines = []
    for e in store.events(session_id):
        head = (f"[{e['seq']:>3}] {e['type']:<14} "
                f"{e['source'] or '':<6} {e['name'] or ''}")
        detail = []
        if e["args"]:
            detail.append(f"args={e['args']}")
        if e["latency_ms"] is not None:
            detail.append(f"{e['latency_ms']}ms")
        if e["tokens"]:
            detail.append(f"tokens={e['tokens'].get('total_tokens')}")
        if e["error"]:
            detail.append(f"error={e['error']}")
        lines.append(head + ("  " + "  ".join(detail) if detail else ""))
    return "\n".join(lines) or f"session {session_id} 无事件"


def export_jsonl(path, session_id=None, store=None):
    """把事件导出成 JSONL；session_id 为空时导出全部。"""
    (store or default_store).export_jsonl(path, session_id=session_id)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="回放或导出审查事件")
    parser.add_argument("session_id", nargs="?")
    parser.add_argument("--export", help="导出到指定 JSONL 文件")
    args = parser.parse_args()

    if args.export:
        print(f"已导出到 {export_jsonl(args.export, args.session_id)}")
    elif args.session_id:
        print(replay(args.session_id))
    else:
        parser.print_help()
