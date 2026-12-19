"""任务消费者：循环领取任务并执行审查。"""
import argparse
import sys
import threading
import time

from src.db import init_schema
from src.main import review_file
from src.tasks import claim, finish, reclaim_stale, requeue

# 单个任务的硬上限。litellm 的 timeout 不总是生效（实测卡在 socket 读上），
# 没有这一层的话一个卡死的调用会把唯一的 worker 永久占住，任务一直停在 running。
DEFAULT_DEADLINE = 300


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
        # 工具输出（含沙箱真实执行结果）一并落库，事后可追 Agent 凭什么下的结论
        "tool_results": result["tool_results"],
    }


def run_once(deadline=DEFAULT_DEADLINE):
    """返回 True 表示处理过任务，"timeout" 表示超时。"""
    task = claim()
    if task is None:
        return False

    box = {}
    done = threading.Event()

    def body():
        try:
            box["result"] = run_task(task)
        except Exception as exc:
            box["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            done.set()

    threading.Thread(target=body, daemon=True).start()
    if not done.wait(deadline):
        # 超时不判死：放回队列再试，模型卡一下不该等于任务丢失。到 attempts 上限才 failed。
        state = requeue(task["id"], f"第 {task['attempts']} 次执行超时（>{deadline}s）")
        print(f"[超时] 任务 {task['id']} → {state['status']}（attempts={state['attempts']}）",
              flush=True)
        return "timeout"

    if "error" in box:
        finish(task["id"], error=box["error"])
    else:
        finish(task["id"], result=box["result"])
    return True


def main():
    parser = argparse.ArgumentParser(description="任务消费者")
    parser.add_argument("--interval", type=float, default=1.0, help="空队列轮询间隔（秒）")
    parser.add_argument("--reclaim", type=int, default=600, help="running 超过多少秒放回队列")
    parser.add_argument("--deadline", type=int, default=DEFAULT_DEADLINE,
                        help="单个任务的硬超时（秒）")
    args = parser.parse_args()

    init_schema()
    while True:
        stale = reclaim_stale(args.reclaim)
        if stale["requeued"]:
            print(f"[回收] {len(stale['requeued'])} 个超时任务放回队列: {stale['requeued']}",
                  flush=True)
        if stale["failed"]:
            print(f"[回收] {len(stale['failed'])} 个任务已达重试上限，判失败: {stale['failed']}",
                  flush=True)
        outcome = run_once(args.deadline)
        if outcome == "timeout":
            # 卡住的线程收不回来，只能让进程退出，交给 restart: unless-stopped 重启
            print("[退出] 卡住的线程无法回收，进程退出等待重启", flush=True)
            sys.exit(1)
        if not outcome:
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
