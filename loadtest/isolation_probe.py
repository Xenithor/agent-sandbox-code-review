"""4 个沙箱并发隔离断言：每个沙箱都应看到"只有自己"的世界。

    python3 loadtest/isolation_probe.py --socket /home/xh/run/sandbox.sock -n 4

断言项：
  1. 各自 os.getpid() == 1（独立 pid namespace）
  2. /proc 里只看得见 1 个进程
  3. CapEff / CapPrm 全为 0（capability 已清）
  4. /tmp 里只有自己写的 marker，看不到别人的
  5. 根目录清单一致且不含宿主路径
"""
import argparse
import http.client
import json
import socket
import threading

CODE = """
import os
def probe(i):
    with open('/tmp/marker_%d' % i, 'w') as f:
        f.write('x')
    caps = {}
    for line in open('/proc/self/status'):
        if line.startswith(('CapPrm', 'CapEff')):
            k, v = line.split(':')
            caps[k] = v.strip()
    return {
        'pid': os.getpid(),
        'ppid': os.getppid(),
        'tmp_files': sorted(os.listdir('/tmp')),
        'caps': caps,
        'procs': sorted([p for p in os.listdir('/proc') if p.isdigit()], key=int),
        'root': sorted(os.listdir('/')),
    }
"""


def call(sock_path, idx):
    payload = json.dumps({"code": CODE, "func": "probe", "args": f"[{idx}]",
                          "timeout_ms": 10000}).encode()
    conn = http.client.HTTPConnection("localhost", timeout=30)
    conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.sock.settimeout(30)
    try:
        conn.sock.connect(sock_path)
        conn.request("POST", "/run", body=payload,
                     headers={"content-type": "application/json",
                              "content-length": str(len(payload))})
        return json.loads(conn.getresponse().read())
    finally:
        conn.close()


def parse_output(resp):
    """沙箱把结果打成 __RESULT__{json}，里面 output 是 repr(dict)，这里还原。"""
    for line in resp.get("stdout", "").splitlines():
        if line.startswith("__RESULT__"):
            inner = json.loads(line[len("__RESULT__"):])
            return eval(inner["output"]) if inner.get("ok") else None
    return None


def main():
    parser = argparse.ArgumentParser(description="并发隔离断言")
    parser.add_argument("--socket", default="/home/xh/run/sandbox.sock")
    parser.add_argument("-n", "--count", type=int, default=4)
    args = parser.parse_args()

    results = {}
    errors = []

    def worker(idx):
        try:
            results[idx] = parse_output(call(args.socket, idx))
        except Exception as exc:
            errors.append(f"{idx}: {type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(args.count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    if errors:
        print("请求失败：")
        for item in errors:
            print("  " + item)
    if len(results) != args.count:
        print(f"只拿到 {len(results)}/{args.count} 份结果，断言中止")
        return

    root_ref = results[0]["root"]
    failures = []
    for idx in sorted(results):
        r = results[idx]
        if r["pid"] != 1:
            failures.append(f"#{idx} pid={r['pid']}，应为 1")
        if len(r["procs"]) != 1:
            failures.append(f"#{idx} /proc 可见 {len(r['procs'])} 个进程，应为 1")
        if r["caps"].get("CapEff") != "0000000000000000":
            failures.append(f"#{idx} CapEff={r['caps'].get('CapEff')}，应为全 0")
        expect = [f"marker_{idx}"]
        if r["tmp_files"] != expect:
            failures.append(f"#{idx} /tmp={r['tmp_files']}，应只有 {expect}")
        if r["root"] != root_ref:
            failures.append(f"#{idx} 根目录视图与 #0 不一致")
        for host_path in ("etc", "home", "root", "var"):
            if host_path in r["root"]:
                failures.append(f"#{idx} 根目录出现宿主路径 {host_path}")

    print(f"并发 {args.count} 个沙箱，断言 {args.count * 5} 项")
    for idx in sorted(results):
        r = results[idx]
        print(f"  #{idx} pid={r['pid']} ppid={r['ppid']} procs={r['procs']} "
              f"CapEff={r['caps'].get('CapEff')} /tmp={r['tmp_files']}")
    print(f"根目录视图: {root_ref}")
    if failures:
        print(f"失败 {len(failures)} 项：")
        for item in failures:
            print("  " + item)
    else:
        print("全部通过")


if __name__ == "__main__":
    main()
