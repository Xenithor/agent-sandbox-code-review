"""任务消费者：循环领取任务并执行审查。"""
import argparse
import time

from src.db import init_schema
from src.main import review_file
from src.tasks import claim, finish, reclaim_stale


def run_task(task):
    if task["kind"] != "review":
        raise ValueError(f"未知任务类型: {task['kind']}")
    payload = task["payload"]
    session_id = payload.get("session_id") or f"task-{task['id']}"
    result = review_file(payload["path"], session_id)
    report = result["report"]
    return {
        "summary": report.summary if report else "",
        "issues": [i.model_dump() for i in report.issues] if report else [],
        "rounds": result["attempts"],
        "tool_calls": result["tool_calls"],
    }


def run_once():
    task = claim()
    if task is None:
        return False
    try:
        finish(task["id"], result=run_task(task))
    except Exception as exc:
        finish(task["id"], error=f"{type(exc).__name__}: {exc}")
    return True


def main():
    parser = argparse.ArgumentParser(description="任务消费者")
    parser.add_argument("--interval", type=float, default=1.0, help="空队列轮询间隔（秒）")
    parser.add_argument("--reclaim", type=int, default=600, help="running 超过多少秒放回队列")
    args = parser.parse_args()

    init_schema()
    while True:
        stale = reclaim_stale(args.reclaim)
        if stale:
            print(f"[回收] {len(stale)} 个超时任务: {stale}")
        if not run_once():
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
