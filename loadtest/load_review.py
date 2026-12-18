"""任务链路压测：并发 POST /review 提交任务，再轮询 GET /tasks/{id} 等完成。

    python3 loadtest/load_review.py --base http://127.0.0.1:8000 --path src/prompts/__init__.py -n 3

口径：QPS = 完成任务数 / 墙钟；延迟 = 单任务从提交到 status 变成 done/failed 的时间。
只依赖标准库，服务器上的 python3.10 直接能跑。
"""
import argparse
import json
import statistics
import threading
import time
import urllib.request


def post_json(url, body):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def get_json(url):
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read())


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[idx]


def main():
    parser = argparse.ArgumentParser(description="任务链路压测")
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--path", default="src/prompts/__init__.py", help="被审查的文件")
    parser.add_argument("-n", "--requests", type=int, default=3)
    parser.add_argument("-c", "--concurrency", type=int, default=1, help="并发提交数")
    parser.add_argument("--poll", type=float, default=5.0, help="轮询间隔（秒）")
    parser.add_argument("--limit", type=float, default=900, help="单任务等待上限（秒）")
    args = parser.parse_args()

    tasks, lock = [], threading.Lock()
    cursor = {"next": 0}

    def submitter():
        while True:
            with lock:
                if cursor["next"] >= args.requests:
                    return
                cursor["next"] += 1
            try:
                resp = post_json(f"{args.base}/review",
                                 {"path": args.path, "session_id": "loadtest"})
                with lock:
                    tasks.append({"id": resp["task_id"], "at": time.perf_counter()})
            except Exception as exc:
                with lock:
                    tasks.append({"error": f"{type(exc).__name__}: {exc}"})

    started = time.perf_counter()
    threads = [threading.Thread(target=submitter) for _ in range(args.concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    submit_errors = [t["error"] for t in tasks if "error" in t]
    pending = [t for t in tasks if "id" in t]
    latencies, failures = [], list(submit_errors)

    while pending and time.perf_counter() - started < args.limit:
        still = []
        for item in pending:
            try:
                detail = get_json(f"{args.base}/tasks/{item['id']}")
            except Exception as exc:
                still.append(item)
                failures.append(f"task {item['id']} 查询失败 {type(exc).__name__}")
                continue
            status = detail.get("status")
            if status in ("done", "failed"):
                latencies.append((time.perf_counter() - item["at"]))
                if status == "failed":
                    failures.append(f"task {item['id']} failed: {str(detail.get('error'))[:80]}")
            else:
                still.append(item)
        pending = still
        if pending:
            time.sleep(args.poll)

    wall = time.perf_counter() - started
    done = len(latencies)
    succeeded = done - len([f for f in failures if f.startswith("task ") and " failed" in f])
    print(f"path={args.path} requests={args.requests} concurrency={args.concurrency} "
          f"worker 数由部署决定")
    print(f"QPS={succeeded / wall:.3f}  wall={wall:.1f}s  完成={done}/{args.requests}  "
          f"成功={succeeded}/{args.requests}")
    if latencies:
        print(f"任务延迟 P50={percentile(latencies, 50):.1f}s  P95={percentile(latencies, 95):.1f}s  "
              f"max={max(latencies):.1f}s  mean={statistics.mean(latencies):.1f}s")
        print(f"成功率={succeeded / args.requests:.1%}")
    if failures:
        print("失败：")
        for item in failures[:5]:
            print("  " + item)


if __name__ == "__main__":
    main()
