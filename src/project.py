"""项目级审查：读项目说明，挑核心文件，逐个审查后汇总。"""
import re
from pathlib import Path

SKIP_DIRS = {
    ".venv", "venv", "__pycache__", ".git", "node_modules",
    "build", "dist", ".pytest_cache", ".ruff_cache", ".mypy_cache",
}
ENTRY_NAMES = ("main.py", "__main__.py", "app.py", "cli.py", "run.py", "server.py")
DOC_NAMES = ("README.md", "README.rst", "README.txt", "readme.md", "README")
MAX_DOC_CHARS = 3000


def read_doc(root):
    """读项目说明：根目录优先，其次一级子目录。"""
    candidates = [root / name for name in DOC_NAMES]
    candidates += [p for name in DOC_NAMES for p in sorted(root.glob(f"*/{name}"))]
    for path in candidates:
        if path.exists():
            return path.read_text(encoding="utf-8", errors="ignore")[:MAX_DOC_CHARS]
    return ""


def source_files(root):
    return [
        p for p in sorted(root.rglob("*.py"))
        if not any(part in SKIP_DIRS for part in p.parts)
    ]


def symbols_of(text):
    """提取顶层 def / class 名，用于结构摘要。"""
    return re.findall(r"^(?:async\s+)?(?:def|class)\s+(\w+)", text, re.MULTILINE)


def scan_project(root):
    """文件清单：相对路径、行数、顶层符号。"""
    files = []
    for path in source_files(root):
        text = path.read_text(encoding="utf-8", errors="ignore")
        files.append({
            "path": str(path.relative_to(root)),
            "lines": len(text.splitlines()),
            "symbols": symbols_of(text),
        })
    return files


def pick_core(files, root, limit=5):
    """挑核心文件：入口文件优先，其余按被其他文件引用的次数、再按行数排序。

    `__init__.py` 不参与：它的文件名会在每个类的 `def __init__` 里出现，
    按文件名统计引用次数会得到虚高分。
    """
    texts = {
        f["path"]: (root / f["path"]).read_text(encoding="utf-8", errors="ignore")
        for f in files
    }
    candidates = [f for f in files if Path(f["path"]).name != "__init__.py"] or files

    def import_hits(name):
        stem = Path(name).stem
        pattern = re.compile(rf"\b{re.escape(stem)}\b")
        return sum(1 for other, text in texts.items()
                   if other != name and pattern.search(text))

    def rank(item):
        is_entry = Path(item["path"]).name in ENTRY_NAMES
        return (not is_entry, -import_hits(item["path"]), -item["lines"])

    return sorted(candidates, key=rank)[:limit]


def review_project(root, limit=5, max_lines=800, progress=None):
    """逐核心文件审查，返回项目说明、文件清单与每个文件的报告。

    progress(done, total, current) 在每个文件开始审查前回调，供异步任务汇报进度。
    """
    from src.main import review_file

    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(f"不是目录：{root}")

    files = scan_project(root)
    doc = read_doc(root)
    picked = pick_core(files, root, limit)
    core = [f for f in picked if f["lines"] <= max_lines]
    skipped = [f["path"] for f in picked if f["lines"] > max_lines]

    results = []
    for index, item in enumerate(core, start=1):
        if progress:
            progress(index, len(core), item["path"])
        rel = str(root / item["path"])
        try:
            out = review_file(rel, project_doc=doc)
        except Exception as exc:
            results.append({"file": item["path"], "lines": item["lines"],
                            "error": f"{type(exc).__name__}: {exc}"})
            continue
        report = out.get("report")
        results.append({
            "file": item["path"],
            "lines": item["lines"],
            "symbols": item["symbols"],
            "summary": report.summary if report else "",
            "issues": [i.model_dump() for i in report.issues] if report else [],
            "rounds": out.get("attempts", 0),
            "tool_calls": out.get("tool_calls", 0),
        })

    return {
        "root": str(root),
        "doc_chars": len(doc),
        "files": files,
        "core": [f["path"] for f in core],
        "skipped": skipped,
        "results": results,
    }
