"""API 层压测：asyncio 长连接并发打只读接口，避免往任务队列灌数据。

    python3 loadtest/api_bench.py -c 100 -n 5000 --path /tasks/25

单线程事件循环，500 并发连接不涉及线程切换；服务端是 2 vCPU 上的 uvicorn + Postgres。
"""
import argparse
import asyncio
import statistics
import time


async def worker(host, port, path, count, latencies, failures, lock):
    reader, writer = await asyncio.open_connection(host, port)
    request = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
               f"Connection: keep-alive\r\n\r\n").encode()
    done = 0
    while done < count:
        started = time.perf_counter()
        try:
            writer.write(request)
            await writer.drain()
            status = await reader.readline()
            length = 0
            while True:
                line = await reader.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            if length:
                await reader.readexactly(length)
            elapsed = (time.perf_counter() - started) * 1000
            ok = status.startswith(b"HTTP/1.1 200")
            if ok:
                async with lock:
                    latencies.append(elapsed)
            else:
                async with lock:
                    failures.append(status.strip().decode(errors="replace"))
        except (asyncio.IncompleteReadError, ConnectionResetError, asyncio.TimeoutError):
            async with lock:
                failures.append("连接中断")
            # 连接坏了就重连，继续把剩余请求做完
            try:
                writer.close()
                reader, writer = await asyncio.open_connection(host, port)
            except OSError:
                break
        done += 1
    writer.close()


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[idx]


async def run(args, latencies, failures):
    lock = asyncio.Lock()
    share = args.requests // args.connections
    tasks = []
    for i in range(args.connections):
        count = share + (1 if i < args.requests % args.connections else 0)
        tasks.append(asyncio.create_task(
            asyncio.wait_for(worker(args.host, args.port, args.path, count,
                                    latencies, failures, lock), timeout=args.timeout)))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for item in results:
        if isinstance(item, BaseException):
            print(f"[worker 异常] {type(item).__name__}: {item}")


def main():
    parser = argparse.ArgumentParser(description="API 层并发压测（只读接口）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--path", default="/tasks/25")
    parser.add_argument("-c", "--connections", type=int, default=100)
    parser.add_argument("-n", "--requests", type=int, default=5000)
    parser.add_argument("--timeout", type=float, default=120, help="单个连接的总时长上限（秒）")
    args = parser.parse_args()

    latencies, failures = [], []
    started = time.perf_counter()
    asyncio.run(run(args, latencies, failures))
    wall = time.perf_counter() - started

    ok = len(latencies)
    print(f"path={args.path} connections={args.connections} requests={args.requests}")
    print(f"成功QPS={ok / wall:.1f}  总请求/秒={(ok + len(failures)) / wall:.1f}  wall={wall:.2f}s")
    if latencies:
        print(f"P50={percentile(latencies, 50):.1f}ms  P95={percentile(latencies, 95):.1f}ms  "
              f"max={max(latencies):.1f}ms  mean={statistics.mean(latencies):.1f}ms")
    print(f"成功={ok}/{args.requests}  失败={len(failures)}")
    for item in failures[:5]:
        print("  " + item)


if __name__ == "__main__":
    main()
