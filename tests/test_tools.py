import http.server
import json
import shutil
import socketserver
import tempfile
import threading
from pathlib import Path

from src.tools import LINTER_LINE, _fold_findings, _refine, call_tool

LINTER_OUTPUT = (
    "eval/cases/case_05.py:10:29: S608 Hardcoded SQL expression\n"
    "eval/cases/case_05.py:19:29: S608 Hardcoded SQL expression\n"
    "eval/cases/case_01.py:2:1: F401 `os` imported but unused\n"
)


def test_fold_findings_groups_by_code_and_keeps_origin():
    folded = _fold_findings(LINTER_OUTPUT, LINTER_LINE)
    assert "S608 ×2" in folded
    assert "case_05.py:10" in folded
    assert "F401 ×1" in folded


def test_refine_grep_caps_hits():
    text = "找到 40 处匹配\n" + "\n".join(f"a.py:{i}: x" for i in range(40))
    refined = _refine("grep", text)
    assert "另有 10 处已省略" in refined


def test_refine_leaves_read_file_untouched():
    assert _refine("read_file", "原文") == "原文"


def test_read_file_caps_range_and_output():
    out = call_tool("read_file", {"path": "src/tools.py", "start": 1, "end": 999})
    end = int(out.split("第 1-")[1].split(" ")[0])
    assert end <= 200
    assert "已截断" in out


def _fake_sandbox(tmp_path, payload):
    exe = tmp_path / "fake-sandbox"
    body = json.dumps(payload, ensure_ascii=False)
    exe.write_text(f"#!/bin/sh\ncat <<'EOF'\n{body}\nEOF\n", encoding="utf-8")
    exe.chmod(0o755)
    return exe


def test_run_tests_reports_missing_binary(monkeypatch, tmp_path):
    monkeypatch.setenv("SANDBOX_BIN", str(tmp_path / "nope"))
    out = call_tool("run_tests", {"code": "def main():\n    return 1\n"})
    assert "沙箱不可用" in out


def test_run_tests_unwraps_runner_result(monkeypatch, tmp_path):
    exe = _fake_sandbox(tmp_path, {
        "exit_code": 0, "killed_reason": None, "sandbox_error": None,
        "cpu_ms": 42, "peak_mem_kb": 10000,
        "stdout": '__RESULT__{"ok": true, "output": "3"}\n', "stderr": "",
    })
    monkeypatch.setenv("SANDBOX_BIN", str(exe))
    out = call_tool("run_tests", {
        "code": "def main():\n    return 3\n", "func": "main", "args": "[]",
    })
    assert "返回：3" in out
    assert "CPU 42ms" in out


def test_run_tests_shows_exception_and_degrade(monkeypatch, tmp_path):
    exe = _fake_sandbox(tmp_path, {
        "exit_code": 0, "killed_reason": None,
        "sandbox_error": "cgroup 不可用，内存/进程数/CPU 限额未生效，超时只能杀直接子进程",
        "cpu_ms": 41, "peak_mem_kb": 10240,
        "stdout": '__RESULT__{"ok": false, "error": "ZeroDivisionError", "detail": "division by zero"}\n',
        "stderr": "Traceback (most recent call last):\nZeroDivisionError: division by zero\n",
    })
    monkeypatch.setenv("SANDBOX_BIN", str(exe))
    out = call_tool("run_tests", {"code": "def main():\n    return 1/0\n"})
    assert "抛出 ZeroDivisionError：division by zero" in out
    assert "沙箱降级" in out
    assert "Traceback" in out


class _FakeService(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    reply = {}
    last_payload = {}

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        type(self).last_payload = json.loads(body)
        data = json.dumps(type(self).reply).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_run_tests_talks_to_unix_socket_service(monkeypatch, tmp_path):
    # AF_UNIX 路径上限 104 字节，tmp_path 在 macOS 上会超，改用 /tmp 下的短路径
    sock_dir = tempfile.mkdtemp(dir="/tmp", prefix="sbx")
    sock_path = str(Path(sock_dir) / "s.sock")
    _FakeService.reply = {
        "exit_code": 137, "killed_reason": "timeout", "sandbox_error": None,
        "cpu_ms": 2000, "peak_mem_kb": 10000, "stdout": "", "stderr": "",
    }
    server = socketserver.ThreadingUnixStreamServer(sock_path, _FakeService)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("SANDBOX_SOCK", sock_path)
        out = call_tool("run_tests", {"code": "def main():\n    while True: pass\n",
                                      "func": "main", "args": "[]"})
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(sock_dir, ignore_errors=True)

    assert "被杀原因 timeout" in out
    assert _FakeService.last_payload["code"].startswith("def main")
    assert _FakeService.last_payload["timeout_ms"] == 5000
