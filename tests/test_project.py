from pathlib import Path

from src.project import pick_core, read_doc, scan_project, symbols_of


def make_project(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_pick_core_skips_init_files(tmp_path):
    make_project(tmp_path, {
        "__init__.py": "from .core import thing\n",
        "core/__init__.py": "from .impl import thing\n",
        "core/impl.py": "def thing():\n    return 1\n",
        "core/big.py": "class Big:\n    def __init__(self):\n        pass\n",
    })
    files = scan_project(tmp_path)
    picked = [f["path"] for f in pick_core(files, tmp_path, limit=2)]
    assert not any(Path(p).name == "__init__.py" for p in picked)
    assert "core/impl.py" in picked or "core/big.py" in picked


def test_pick_core_prefers_entry_file(tmp_path):
    make_project(tmp_path, {
        "main.py": "print(1)\n",
        "helper.py": "def f():\n    return 1\n" * 20,
    })
    files = scan_project(tmp_path)
    assert pick_core(files, tmp_path, limit=1)[0]["path"] == "main.py"


def test_read_doc_falls_back_to_subdir(tmp_path):
    make_project(tmp_path, {"pkg/README.md": "# 子目录说明\n内容\n"})
    assert read_doc(tmp_path).startswith("# 子目录说明")


def test_read_doc_prefers_root(tmp_path):
    make_project(tmp_path, {
        "README.md": "# 根目录\n",
        "pkg/README.md": "# 子目录\n",
    })
    assert read_doc(tmp_path).startswith("# 根目录")


def test_read_doc_returns_empty_when_missing(tmp_path):
    assert read_doc(tmp_path) == ""


def test_symbols_of_extracts_top_level_only():
    text = "def top():\n    pass\n\nclass C:\n    def method(self):\n        pass\n"
    assert symbols_of(text) == ["top", "C"]
