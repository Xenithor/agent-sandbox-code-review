import re
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MAX_OUTPUT = 4000
SUBPROCESS_TIMEOUT = 30
VENV_BIN = Path(sys.prefix) / "bin"

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取文件的指定行范围。用于查看代码细节。",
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


def read_file(path, start, end):
    target = _resolve(path)
    lines = target.read_text(encoding="utf-8").splitlines()
    start = max(1, start)
    end = min(len(lines), end)
    body = "\n".join(f"{i:>4}  {lines[i - 1]}" for i in range(start, end + 1))
    return f"{path} 第 {start}-{end} 行（共 {len(lines)} 行）\n{body}"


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


TOOL_FUNCS = {
    "read_file": read_file,
    "run_linter": run_linter,
    "run_typecheck": run_typecheck,
    "grep": grep,
}


def call_tool(name, args):
    if name not in TOOL_FUNCS:
        return f"未知工具：{name}"
    try:
        return TOOL_FUNCS[name](**args)
    except Exception as exc:
        return f"工具执行失败（{type(exc).__name__}: {exc}）"
