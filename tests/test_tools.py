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
