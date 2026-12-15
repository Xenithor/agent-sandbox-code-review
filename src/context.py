"""上下文组装：系统提示 + 场景片段 + 角色提示，并对代码与工具结果做裁剪、压缩。"""
import keyword
import os
import re

from src.prompts import SCENES, load, render
from src.retrieval import _code_idf, _tokenize, _violation_code

MAX_CODE_CHARS = int(os.getenv("MAX_CODE_CHARS", "12000"))
MAX_TOOL_CHARS = int(os.getenv("MAX_TOOL_CHARS", "6000"))

BLOCK_START = re.compile(r"^(def |class |@)")
STOPWORDS = set(keyword.kwlist) | {"self", "cls"}


def split_blocks(code):
    """按顶层 def / class / 装饰器切块，返回 [(起始行, 结束行, 文本)]。"""
    lines = code.splitlines()
    starts = [i for i, line in enumerate(lines) if BLOCK_START.match(line)]
    if not starts or starts[0] != 0:
        starts = [0] + starts

    blocks = []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        blocks.append((start + 1, end, "\n".join(lines[start:end])))
    return blocks


def _block_scores(blocks, rules):
    """每块得分 = 命中规则违规示例词的 IDF 之和 ÷ 块行数。"""
    idf = _code_idf()
    terms = {
        t for rule in rules for t in _tokenize(_violation_code(rule))
        if len(t) > 1 and t not in STOPWORDS
    }
    scores = []
    for start, end, text in blocks:
        low = text.lower()
        scores.append(sum(idf[t] for t in terms if t in low) / (end - start + 1))
    return scores


def clip_code(code, rules=(), max_chars=MAX_CODE_CHARS):
    """超预算代码按顶层块裁剪：保留文件头和与规范最相关的块，其余只留签名摘要。"""
    if len(code) <= max_chars:
        return code

    blocks = split_blocks(code)
    scores = _block_scores(blocks, rules)
    order = sorted(range(len(blocks)), key=lambda i: (i != 0, -scores[i], i))

    kept, dropped, total = {}, [], 0
    for i in order:
        start, end, text = blocks[i]
        room = max_chars - total
        if room <= 0 or (kept and len(text) > room):
            dropped.append(i)
            continue
        if len(text) > room:
            text = text[:room]
            end = start + text.count("\n")
        kept[i] = (start, end, text)
        total += len(text)

    parts = [f"# 第 {kept[i][0]}-{kept[i][1]} 行\n{kept[i][2]}" for i in sorted(kept)]
    if dropped:
        heads = "；".join(
            f"{blocks[i][2].splitlines()[0][:60]}（L{blocks[i][0]}-{blocks[i][1]}）"
            for i in sorted(dropped)[:20]
        )
        parts.append(f"# 已省略 {len(dropped)} 个块：{heads}")
    return "\n\n".join(parts)


def pack_tool_results(results, budget=MAX_TOOL_CHARS):
    """工具输出按时间倒序装入预算，装不下的较早输出只留摘要（滑动窗口）。"""
    if not results:
        return "（无工具输出）"

    kept, total = [], 0
    for item in reversed(results):
        if kept and total + len(item) > budget:
            break
        kept.append(item)
        total += len(item)
    kept.reverse()

    dropped = results[: len(results) - len(kept)]
    text = "\n\n".join(kept)
    if dropped:
        names = "、".join(sorted({i.split("]", 1)[0].lstrip("[") for i in dropped}))
        text = f"（已省略较早的 {len(dropped)} 次工具输出：{names}）\n\n{text}"
    return text


def build_messages(role, scene=None, **variables):
    """系统提示 + 场景片段 + 角色提示；scene 为 None 时不带场景片段。"""
    body = render(role, **variables)
    if scene:
        fragment = render(f"{role}_scene_{scene}", SCENES[role][scene], **variables)
        body = fragment + "\n\n" + body
    return [
        {"role": "system", "content": load("system")},
        {"role": "user", "content": body},
    ]


def final_messages(base_messages, tool_results):
    """结构化输出用的消息：丢弃工具调用历史，工具结果只作为文本附上。"""
    return [
        {"role": "system", "content": load("system")},
        {"role": "user", "content": base_messages[-1]["content"]},
        {"role": "user", "content": "工具查证结果：\n"
                                    + pack_tool_results(tool_results)
                                    + "\n\n现在停止调用工具，只输出结构化结果。"},
    ]
