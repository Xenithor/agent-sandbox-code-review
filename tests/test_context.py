from src.context import (
    build_messages,
    clip_code,
    final_messages,
    pack_tool_results,
    split_blocks,
)

LONG_CODE = "import os\n\n\n" + "\n\n".join(
    f"def f{i}(x):\n    return x + {i}\n" for i in range(200)
)


def test_split_blocks_finds_top_level_defs():
    blocks = split_blocks("import os\n\n\ndef a():\n    pass\n\n\nclass B:\n    pass\n")
    assert [b[0] for b in blocks] == [1, 4, 8]


def test_clip_code_keeps_short_code_unchanged():
    code = "def a():\n    return 1\n"
    assert clip_code(code) == code


def test_clip_code_drops_blocks_and_summarizes():
    clipped = clip_code(LONG_CODE, rules=(), max_chars=600)
    assert len(clipped.splitlines()) < len(LONG_CODE.splitlines())
    assert "已省略" in clipped


def test_clip_code_keeps_header_and_rule_related_block():
    blocks = [f"def f{i}():\n    return {i}\n" for i in range(200)]
    blocks[150] = "def risky(conn):\n    conn.execute(select_user)\n"
    code = "import os\n\n\n" + "\n\n".join(blocks)
    rule = {"body": "**违规**：\n```python\nconn.execute(select_user)\n```"}

    clipped = clip_code(code, rules=[rule], max_chars=600)
    assert "import os" in clipped
    assert "select_user" in clipped


def test_pack_tool_results_keeps_latest_within_budget():
    results = [f"[read_file] {{}}\n{'x' * 500}" for _ in range(30)]
    packed = pack_tool_results(results, budget=2000)
    assert "已省略较早的 27 次" in packed
    assert packed.count("[read_file]") == 3


def test_pack_tool_results_without_results():
    assert pack_tool_results([]) == "（无工具输出）"


def test_build_messages_includes_system_and_scene():
    messages = build_messages(
        "reviewer", scene="retry", path="a.py", code="x=1",
        rules="（无）", rejected="- 第 1 行：证据不足",
    )
    assert [m["role"] for m in messages] == ["system", "user"]
    assert "本轮是重审" in messages[1]["content"]
    assert "- 第 1 行：证据不足" in messages[1]["content"]


def test_final_messages_drops_tool_history():
    base = build_messages("verifier", path="a.py", count=1, issues="[0] 第 1 行")
    final = final_messages(base, ["[read_file] {}\nok"])
    assert [m["role"] for m in final] == ["system", "user", "user"]
    assert "只输出结构化结果" in final[-1]["content"]
