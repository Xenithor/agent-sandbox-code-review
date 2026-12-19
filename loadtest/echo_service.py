"""沙箱服务的替身，用来判断 QPS 瓶颈在 Python 层还是沙箱层。

    python3 loadtest/echo_service.py --socket /tmp/echo.sock --mode echo
    python3 loadtest/echo_service.py --socket /tmp/echo.sock --mode exec

echo：只回固定 JSON，不 fork 任何进程 —— 代表 service.py 自身的 Python 上限
exec：subprocess 起一个空 Python 进程，但不起沙箱 —— 代表"解释器启动"这部分成本
沙箱：subprocess 起沙箱二进制（真实服务）—— 代表全栈

三者响应体形状一致，可以直接用 sandbox_bench.py 压。
"""
import argparse
import json
import socketserver
import subprocess
import sys

BODY = json.dumps({
    "exit_code": 0, "wall_ms": 0, "cpu_ms": 0, "peak_mem_kb": 0,
    "killed_reason": None, "sandbox_error": None,
    "stdout": '__RESULT__{"ok": true, "output": "1"}\n', "stderr": "",
}, ensure_ascii=False).encode()


class Handler(socketserver.StreamRequestHandler):
    mode = "echo"
    cmd = None

    def handle(self):
        length = 0
        while True:
            line = self.rfile.readline()
            if not line or line in (b"\r\n", b"\n"):
                break
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":", 1)[1])
        if length:
            self.rfile.read(length)
        if Handler.mode == "exec":
            subprocess.run(Handler.cmd, capture_output=True)
        self.wfile.write(
            b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
            b"content-length: " + str(len(BODY)).encode() + b"\r\n\r\n" + BODY
        )


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 128


def main():
    parser = argparse.ArgumentParser(description="沙箱服务的替身")
    parser.add_argument("--socket", default="/tmp/echo.sock")
    parser.add_argument("--mode", choices=("echo", "exec"), default="echo")
    parser.add_argument("--cmd", default="python3", help="exec 模式执行的程序名")
    args = parser.parse_args()

    Handler.mode = args.mode
    Handler.cmd = [args.cmd, "-c", "pass"] if args.cmd.endswith("python3") else [args.cmd]
    try:
        import os
        os.unlink(args.socket)
    except FileNotFoundError:
        pass
    with Server(args.socket, Handler) as srv:
        print(f"[{args.mode}] 监听 {args.socket}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
