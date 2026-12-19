import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MAX_OUTPUT = 4000
READ_MAX_LINES = 200
SUBPROCESS_TIMEOUT = 30
VENV_BIN = Path(sys.prefix) / "bin"

# 沙箱二进制自带资源限额，这里只加一层外层兜底：墙钟 5s、内存 256MB、进程最多 64 个
SANDBOX_WALL_MS = 5000
SANDBOX_MEM_MB = 256
SANDBOX_TIMEOUT = 10
RESULT_MARKER = "__RESULT__"

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取文件的指定行范围，单次最多 200 行。用于查看代码细节。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "start": {"type": "integer", "description": "起始行号，从 1 开始"},
                    "end": {"type": "integer", "description": "结束行号，含"},
                },
                "required": ["path", "start", "end"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_linter",
            "description": "对文件运行静态检查（ruff）。用于发现语法、类型、常见缺陷。先调用它，再报告它没覆盖的问题。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "文件路径"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_typecheck",
            "description": "对文件运行类型检查（mypy）。用于发现类型不匹配。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "文件路径"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "在项目目录中搜索关键字。用于确认跨文件引用、函数被谁调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "要搜索的文本"},
                    "path": {"type": "string", "description": "搜索目录，默认项目根"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": (
                "在隔离沙箱里真实执行一段 Python 代码，返回退出码、输出、CPU 与峰值内存。"
                "用于验证能用一个函数调用复现的缺陷（如除零、越界、None 访问）："
                "传入完整源码和复现参数，看到真实异常后再写进 evidence。"
                "沙箱无网络、不能传文件、不能装依赖。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "完整 Python 源码，需包含要调用的函数"},
                    "func": {"type": "string", "description": "入口函数名，默认 main"},
                    "args": {
                        "type": "string",
                        "description": '调用参数的 JSON 数组字面量，例如 "[[]]" 或 "[1, 0]"',
                    },
                },
                "required": ["code"],
            },
        },
    },
]


def _resolve(path):
    target = (BASE_DIR / path).resolve()
    if not str(target).startswith(str(BASE_DIR.resolve())):
        raise ValueError(f"路径越界：{path}")
    return target


def _truncate(text, label):
    if len(text) <= MAX_OUTPUT:
        return text
    kept = text[:MAX_OUTPUT]
    total_lines = text.count("\n") + 1
    kept_lines = kept.count("\n") + 1
    return f"{kept}\n... [已截断，共 {total_lines} 行，仅保留前 {kept_lines} 行]"


LINTER_LINE = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+):\d+: (?P<code>\w+) (?P<msg>.*)$"
)
MYPY_LINE = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+): error: (?P<msg>.*?)(?:  \[(?P<code>[\w-]+)\])?$"
)
GREP_KEEP = 30
FOLD_LIMIT = 3


def _fold_findings(text, pattern):
    """按规则码折叠检查结果：每码最多列 FOLD_LIMIT 条，保留 文件:行号 作为出处。"""
    groups, rest = {}, []
    for line in text.splitlines():
        m = pattern.match(line.strip())
        if not m:
            rest.append(line.strip())
            continue
        code = m.group("code") or "未标注"
        name = Path(m.group("path")).name
        where = f"{name}:{m.group('line')}"
        groups.setdefault(code, []).append(f"{where} {m.group('msg').strip()}")

    out = []
    for code, items in groups.items():
        more = ""
        if len(items) > FOLD_LIMIT:
            more = f"（另有 {len(items) - FOLD_LIMIT} 条）"
        out.append(f"{code} ×{len(items)}：" + "；".join(items[:FOLD_LIMIT]) + more)
    tail = " | ".join(r for r in rest if r)[:500]
    if tail:
        out.append(f"其他输出：{tail}")
    return "\n".join(out) or text


def _refine(name, text):
    """工具返回提炼：折叠同类项、截短长行，保留出处。"""
    if name == "run_linter":
        return _fold_findings(text, LINTER_LINE)
    if name == "run_typecheck":
        return _fold_findings(text, MYPY_LINE)
    if name == "grep":
        lines = text.splitlines()
        if not lines:
            return text
        hits = [h[:160] for h in lines[1:][:GREP_KEEP]]
        if len(lines) - 1 > GREP_KEEP:
            hits.append(f"（另有 {len(lines) - 1 - GREP_KEEP} 处已省略）")
        return "\n".join([lines[0]] + hits)
    return text


def read_file(path, start, end):
    target = _resolve(path)
    lines = target.read_text(encoding="utf-8").splitlines()
    start = max(1, start)
    end = min(len(lines), end, start + READ_MAX_LINES - 1)
    body = "\n".join(f"{i:>4}  {lines[i - 1]}" for i in range(start, end + 1))
    head = f"{path} 第 {start}-{end} 行（共 {len(lines)} 行）"
    return _truncate(f"{head}\n{body}", "read_file")


def _run(cmd):
    exe = VENV_BIN / cmd[0]
    if exe.exists():
        cmd = [str(exe)] + cmd[1:]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT, cwd=BASE_DIR,
        )
        output = (result.stdout or "") + (result.stderr or "")
        return output.strip() or "无输出"
    except subprocess.TimeoutExpired:
        return f"超时（>{SUBPROCESS_TIMEOUT}s）"
    except FileNotFoundError as exc:
        return f"工具未安装：{exc}"


LINTER_RULES = "F,E,B,S,SIM,RET,PLE"


def run_linter(path):
    target = _resolve(path)
    output = _run([
        "ruff", "check", str(target),
        "--select", LINTER_RULES,
        "--output-format", "concise",
    ])
    return _truncate(output, "linter")


def run_typecheck(path):
    target = _resolve(path)
    return _truncate(_run(["mypy", str(target), "--no-error-summary", "--show-error-codes"]), "mypy")


def grep(pattern, path="."):
    target = _resolve(path)
    hits = []
    for file in sorted(target.rglob("*.py")):
        if any(part in {".venv", "__pycache__", ".git"} for part in file.parts):
            continue
        try:
            for num, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(pattern, line):
                    rel = file.relative_to(BASE_DIR)
                    hits.append(f"{rel}:{num}: {line.strip()}")
        except (UnicodeDecodeError, OSError):
            continue
    if not hits:
        return f"未找到 {pattern!r}"
    return _truncate(f"找到 {len(hits)} 处匹配\n" + "\n".join(hits), "grep")


def _sandbox_bin():
    exe = Path(os.environ.get("SANDBOX_BIN", BASE_DIR / "sandbox" / "sandbox"))
    return exe if exe.exists() else None


def _format_run(result):
    """把沙箱返回的 JSON 压成模型能读的一段话：先结论，再输出，异常单独列。"""
    head = f"退出码 {result.get('exit_code')}"
    if result.get("killed_reason"):
        head += f"，被杀原因 {result['killed_reason']}"
    head += f"，CPU {result.get('cpu_ms')}ms，峰值内存 {result.get('peak_mem_kb')}KB"

    parts = [head]
    if result.get("sandbox_error"):
        parts.append(f"沙箱错误：{result['sandbox_error']}")

    payload = None
    for line in (result.get("stdout") or "").splitlines():
        if line.startswith(RESULT_MARKER):
            try:
                payload = json.loads(line[len(RESULT_MARKER):])
            except json.JSONDecodeError:
                payload = None
    if payload is None:
        parts.append(f"stdout:\n{(result.get('stdout') or '').strip() or '（空）'}")
    elif payload.get("ok"):
        parts.append(f"返回：{payload.get('output')}")
    else:
        parts.append(f"抛出 {payload.get('error')}：{payload.get('detail')}")

    stderr = (result.get("stderr") or "").strip()
    if stderr:
        parts.append(f"stderr:\n{stderr}")
    return _truncate("\n".join(parts), "run_tests")


def _call_service(sock_path, payload):
    """跟宿主机上的沙箱服务说话：unix socket 上跑的是 HTTP，只需 POST /run。"""
    body = json.dumps(payload, ensure_ascii=False).encode()
    conn = http.client.HTTPConnection("localhost", timeout=SANDBOX_TIMEOUT)
    conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.sock.settimeout(SANDBOX_TIMEOUT)
    conn.sock.connect(sock_path)
    try:
        conn.request(
            "POST", "/run", body=body,
            headers={"content-type": "application/json", "content-length": str(len(body))},
        )
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, json.loads(raw or b"{}")
    finally:
        conn.close()


def run_tests(code, func="main", args="[]"):
    sock = os.environ.get("SANDBOX_SOCK")
    if sock:
        payload = {
            "code": code, "func": func, "args": args,
            "timeout_ms": SANDBOX_WALL_MS, "memory_mb": SANDBOX_MEM_MB,
        }
        try:
            status, body = _call_service(sock, payload)
        except OSError as exc:
            return f"沙箱服务不可用（{sock}）：{exc}"
        except json.JSONDecodeError:
            return "沙箱服务返回的内容不是 JSON"
        if status != 200:
            return f"沙箱服务拒绝执行：{body.get('error', body)}"
        return _format_run(body)

    exe = _sandbox_bin()
    if exe is None:
        return (
            "沙箱不可用：既没有设置 SANDBOX_SOCK，也没找到本地二进制。"
            "需在 Linux 上编译 sandbox/src/main.cpp，或用 SANDBOX_BIN 指定路径。"
        )

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "target.py"
        target.write_text(code, encoding="utf-8")
        cmd = [
            str(exe), "--code-file", str(target), "--func", func, "--args", args,
            "--timeout", str(SANDBOX_WALL_MS), "--memory-mb", str(SANDBOX_MEM_MB),
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=SANDBOX_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return f"沙箱无响应（>{SANDBOX_TIMEOUT}s）"
        except OSError as exc:
            return f"沙箱启动失败：{exc}"

    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return _truncate(
            f"沙箱输出无法解析\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
            "run_tests",
        )
    return _format_run(result)


TOOL_FUNCS = {
    "read_file": read_file,
    "run_linter": run_linter,
    "run_typecheck": run_typecheck,
    "grep": grep,
    "run_tests": run_tests,
}


def call_tool(name, args):
    if name not in TOOL_FUNCS:
        return f"未知工具：{name}"
    try:
        return _refine(name, TOOL_FUNCS[name](**args))
    except Exception as exc:
        return f"工具执行失败（{type(exc).__name__}: {exc}）"
