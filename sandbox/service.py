"""沙箱服务：以 root 常驻，通过 unix socket 暴露 POST /run，内部调 sandbox 二进制。

拆出来的原因：沙箱需要 root + cgroup 写权限，而业务进程（worker）跑在容器里、不该有 root。
接口与 docs/阶段计划.md 里约定的 POST /run 一致。

    sudo python3 sandbox/service.py --socket /home/xh/run/sandbox.sock
"""
import argparse
import json
import os
import re
import socketserver
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_BIN = HERE / "sandbox"
DEFAULT_SOCK = "/home/xh/run/sandbox.sock"

MAX_CODE = 64 * 1024
MAX_ARGS = 512
FUNC_RE = re.compile(r"^[A-Za-z_]\w*$")


def clamp(value, low, high):
    return max(low, min(high, value))


def run_in_sandbox(payload, exe=DEFAULT_BIN):
    """校验入参 → 写临时文件 → 调 sandbox → 返回它打印的 JSON。"""
    code = payload.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code 必须是非空字符串")
    if len(code.encode()) > MAX_CODE:
        raise ValueError(f"code 超过 {MAX_CODE} 字节")

    func = str(payload.get("func") or "main")
    if not FUNC_RE.match(func):
        raise ValueError("func 必须是合法函数名")

    args = str(payload.get("args") or "[]")
    if len(args) > MAX_ARGS:
        raise ValueError(f"args 超过 {MAX_ARGS} 字符")

    timeout_ms = clamp(int(payload.get("timeout_ms") or 5000), 100, 10000)
    memory_mb = clamp(int(payload.get("memory_mb") or 256), 32, 512)

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "target.py"
        target.write_text(code, encoding="utf-8")
        target.chmod(0o644)
        cmd = [
            str(exe), "--code-file", str(target),
            "--func", func, "--args", args,
            "--timeout", str(timeout_ms), "--memory-mb", str(memory_mb),
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout_ms / 1000 + 10,
        )

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(
            f"沙箱输出无法解析：stdout={proc.stdout!r} stderr={proc.stderr[:500]!r}"
        )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    exe = DEFAULT_BIN

    def do_POST(self):
        if self.path != "/run":
            return self._send(404, {"error": "只支持 POST /run"})
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            return self._send(400, {"error": "content-length 非法"})
        if length <= 0 or length > MAX_CODE * 2:
            return self._send(400, {"error": "请求体为空或过大"})
        try:
            payload = json.loads(self.rfile.read(length))
            result = run_in_sandbox(payload, self.exe)
        except ValueError as exc:
            return self._send(400, {"error": str(exc)})
        except Exception as exc:  # 沙箱自身异常要让调用方看见，不能吞
            return self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
        self._send(200, result)

    def _send(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("[sock] " + fmt % args, flush=True)


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    # socketserver 默认 backlog 只有 5，并发连接超过 5 个时 connect 直接 EAGAIN
    request_queue_size = 128


def main():
    parser = argparse.ArgumentParser(description="沙箱常驻服务")
    parser.add_argument("--socket", default=os.environ.get("SANDBOX_SOCK", DEFAULT_SOCK))
    parser.add_argument("--bin", default=str(DEFAULT_BIN))
    args = parser.parse_args()

    exe = Path(args.bin)
    if not exe.exists():
        raise SystemExit(f"沙箱二进制不存在：{exe}")
    Handler.exe = exe

    sock = Path(args.socket)
    sock.parent.mkdir(parents=True, exist_ok=True)
    if sock.exists():
        sock.unlink()

    with Server(str(sock), Handler) as server:
        sock.chmod(0o666)  # 容器内以 root 连，容器外 xh 也能测
        print(f"[sock] 监听 {sock}，沙箱 {exe}，uid={os.getuid()}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
