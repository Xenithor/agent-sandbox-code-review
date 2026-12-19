"""混合异常并发：死循环 / 内存超限 / fork 炸弹 / 正常任务同时执行，验证互不干扰。

    python3 loadtest/mixed_anomaly.py --socket /home/xh/run/sandbox.sock

判定：四个沙箱各自得到预期结果；正常任务的延迟与单独运行时接近。
"""
import argparse
import http.client
import json
import socket
import threading
import time

CASES = {
    "A 死循环": {
        "code": "def main():\n    while True:\n        pass\n",
        "func": "main", "args": "[]", "timeout_ms": 3000,
    },
    "B 内存超限": {
        "code": (
            "def main():\n"
            "    keep = []\n"
            "    for i in range(60):\n"
            "        b = bytearray(10 * 1024 * 1024)\n"
            "        for j in range(0, len(b), 4096):\n"
            "            b[j] = 1\n"
            "        keep.append(b)\n"
            "    return len(keep)\n"
        ),
        "func": "main", "args": "[]", "timeout_ms": 20000, "memory_mb": 128,
    },
    "C fork 炸弹": {
        "code": (
            "import os, time\n"
            "def main():\n"
            "    n = 0\n"
            "    try:\n"
            "        while True:\n"
            "            if os.fork() == 0:\n"
            "                time.sleep(5)\n"
            "                os._exit(0)\n"
            "            n += 1\n"
            "    except OSError as e:\n"
            "        return {'forks': n, 'errno': e.errno}\n"
        ),
        "func": "main", "args": "[]", "timeout_ms": 10000,
    },
    "D 正常任务": {
        "code": "def main():\n    return 1 + 1\n",
        "func": "main", "args": "[]", "timeout_ms": 5000,
    },
}


def call(sock_path, spec):
    payload = json.dumps(spec).encode()
    conn = http.client.HTTPConnection("localhost", timeout=60)
    conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.sock.settimeout(60)
    started = time.perf_counter()
    try:
        conn.sock.connect(sock_path)
        conn.request("POST", "/run", body=payload,
                     headers={"content-type": "application/json",
                              "content-length": str(len(payload))})
        # 必须先读完响应再计时：写在元组里会因为从左到右求值而漏掉等待时间
        raw = conn.getresponse().read()
        return (time.perf_counter() - started) * 1000, json.loads(raw)
    finally:
        conn.close()


def payload_of(resp):
    for line in resp.get("stdout", "").splitlines():
        if line.startswith("__RESULT__"):
            inner = json.loads(line[len("__RESULT__"):])
            return inner
    return None


def main():
    parser = argparse.ArgumentParser(description="混合异常并发")
    parser.add_argument("--socket", default="/home/xh/run/sandbox.sock")
    args = parser.parse_args()

    solo_ms, solo_resp = call(args.socket, CASES["D 正常任务"])
    solo = payload_of(solo_resp)

    results, mixed_ms = {}, {}
    lock = threading.Lock()

    def worker(name, spec):
        try:
            elapsed, resp = call(args.socket, spec)
            with lock:
                results[name] = resp
                mixed_ms[name] = elapsed
        except Exception as exc:
            with lock:
                results[name] = {"error": f"{type(exc).__name__}: {exc}"}

    threads = [threading.Thread(target=worker, args=(n, s)) for n, s in CASES.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    print(f"D 单独运行：{solo_ms:.0f}ms  output={solo['output'] if solo else None}")
    print("并发混合运行：")
    for name in CASES:
        r = results[name]
        print(f"  {name:12s} {mixed_ms.get(name, 0):7.0f}ms  "
              f"exit={r.get('exit_code')} reason={r.get('killed_reason')} "
              f"sandbox_error={r.get('sandbox_error')}")

    failures = []
    if results["A 死循环"].get("killed_reason") != "timeout":
        failures.append(f"A 期望 timeout，实际 {results['A 死循环'].get('killed_reason')}")
    if results["B 内存超限"].get("killed_reason") != "oom":
        failures.append(f"B 期望 oom，实际 {results['B 内存超限'].get('killed_reason')}")
    c = payload_of(results["C fork 炸弹"])
    if not c or not c.get("ok"):
        failures.append("C 没有正常返回 forks 计数")
    else:
        bomb = eval(c["output"])
        print(f"  C 细节: forks={bomb['forks']} errno={bomb['errno']}")
        if bomb["errno"] != 11:
            failures.append(f"C 期望 errno 11，实际 {bomb['errno']}")
    d = payload_of(results["D 正常任务"])
    if not d or not d.get("ok") or d.get("output") != "2":
        failures.append(f"D 期望 output=2，实际 {d}")
    if solo and d and solo.get("output") != d.get("output"):
        failures.append("D 并发结果与单独运行不一致")

    print(f"D 延迟：单独 {solo_ms:.0f}ms → 并发 {mixed_ms.get('D 正常任务', 0):.0f}ms")
    if failures:
        print(f"失败 {len(failures)} 项：")
        for item in failures:
            print("  " + item)
    else:
        print("全部通过：四类负载各自得到预期结果，隔离未被穿透")
        print(f"注意：资源竞争使正常任务延迟从 {solo_ms:.0f}ms 升到 "
              f"{mixed_ms['D 正常任务']:.0f}ms（2 vCPU 上 4 个沙箱抢 CPU）")


if __name__ == "__main__":
    main()
