"""沙箱服务压测：并发打 unix socket 上的 POST /run，统计 QPS / P95 / 成功率。

    python3 loadtest/sandbox_bench.py --socket /home/xh/run/sandbox.sock -n 200 -c 4

只依赖标准库，和 service.py 一样能跑在 Python 3.10 上。
"""
import argparse
import http.client
import json
import socket
import statistics
import threading
import time

MODES = {
    # 只算 "import + 调函数 + 返回" 的固定开销
    "quick": "def main():\n    return 1\n",
    # 真干活：算力型负载，看 CPU 限额下的吞吐
    "cpu": "def main():\n    s = 0\n    for i in range(200000):\n        s += i * i\n    return s\n",
    # 每次都触发超时，看强杀路径的延迟
    "timeout": "def main():\n    while True:\n        pass\n",
}


def call(sock_path, code, timeout_ms):
    payload = json.dumps({"code": code, "func": "main", "args": "[]",
                          "timeout_ms": timeout_ms}).encode()
    conn = http.client.HTTPConnection("localhost", timeout=timeout_ms / 1000 + 15)
    conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.sock.settimeout(timeout_ms / 1000 + 15)
    try:
        conn.sock.connect(sock_path)
        conn.request("POST", "/run", body=payload,
                     headers={"content-type": "application/json",
                              "content-length": str(len(payload))})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[idx]


def main():
    parser = argparse.ArgumentParser(description="沙箱服务压测")
    parser.add_argument("--socket", default="/home/xh/run/sandbox.sock")
    parser.add_argument("-n", "--requests", type=int, default=200)
    parser.add_argument("-c", "--concurrency", type=int, default=4)
    parser.add_argument("--mode", choices=sorted(MODES), default="quick")
    parser.add_argument("--timeout-ms", type=int, default=5000)
    args = parser.parse_args()

    code = MODES[args.mode]
    latencies, errors = [], []
    lock = threading.Lock()
    cursor = {"next": 0}

    def worker():
        while True:
            with lock:
                if cursor["next"] >= args.requests:
                    return
                cursor["next"] += 1
            start = time.perf_counter()
            try:
                status, body = call(args.socket, code, args.timeout_ms)
                elapsed = (time.perf_counter() - start) * 1000
                ok = status == 200 and body.get("exit_code") == 0
                with lock:
                    latencies.append(elapsed)
                    if not ok:
                        errors.append(f"status={status} exit={body.get('exit_code')} "
                                      f"reason={body.get('killed_reason')}")
            except Exception as exc:
                with lock:
                    errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker) for _ in range(args.concurrency)]
    started = time.perf_counter()

    # 每 2 秒打一行进度，方便另开终端 tail -f 实时看
    stop = threading.Event()

    def reporter():
        while not stop.wait(2.0):
            with lock:
                ok, bad = len(latencies), len(errors)
            elapsed = time.perf_counter() - started
            print(f"[{elapsed:6.1f}s] 完成={ok + bad}/{args.requests} 成功={ok} 失败={bad} "
                  f"成功QPS={ok / elapsed:.2f}", flush=True)

    threading.Thread(target=reporter, daemon=True).start()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stop.set()
    wall = time.perf_counter() - started

    done = len(latencies) + len(errors)
    ok = len(latencies)
    print(f"mode={args.mode} requests={args.requests} concurrency={args.concurrency} "
          f"timeout_ms={args.timeout_ms}")
    # QPS 按成功计：连接被拒（如 backlog 满）会瞬间返回，算进吞吐会得到虚高的假数字
    print(f"成功QPS={ok / wall:.2f}  总请求/秒={args.requests / wall:.2f}  "
          f"wall={wall:.2f}s  完成={done}")
    if latencies:
        print(f"P50={percentile(latencies, 50):.1f}ms  P95={percentile(latencies, 95):.1f}ms  "
              f"max={max(latencies):.1f}ms  mean={statistics.mean(latencies):.1f}ms")
    ok = args.requests - len(errors)
    print(f"成功={ok}/{args.requests}（{ok / args.requests:.1%}）")
    if errors:
        print("失败样例：")
        for item in errors[:5]:
            print("  " + item)


if __name__ == "__main__":
    main()
