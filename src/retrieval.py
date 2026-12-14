"""规范文档检索：切片 → 向量召回 + BM25 召回 → RRF 融合 → 重排。"""
import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

import litellm

from .models import BASE_DIR, PROVIDERS

DOCS_DIR = BASE_DIR / "docs" / "规范文档"
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "qwen3.7-text-embedding-flash")

RRF_K = 60
VECTOR_TOP_K = 8
BM25_TOP_K = 5
BM25_K1 = 1.5
BM25_B = 0.75

_cache = {}


def _chunks():
    """按 `## ` 标题切分，每条规则一个块。"""
    if "chunks" in _cache:
        return _cache["chunks"]

    chunks = []
    for path in sorted(DOCS_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        parts = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
        for part in parts:
            head, _, body = part.partition("\n")
            head = head.strip()
            rule_id = head.split(" ", 1)[0]
            chunks.append({
                "id": rule_id,
                "title": head,
                "doc": path.name,
                "body": body.strip(),
                "text": head + "\n" + body.strip(),
            })

    _cache["chunks"] = chunks
    return chunks


_VIOLATION_RE = re.compile(r"\*\*违规\*\*：\s*```python\n(.*?)```", re.DOTALL)


def _violation_code(chunk):
    """取规则「违规」示例里的代码——文档中唯一与被审代码同语言的部分。"""
    m = _VIOLATION_RE.search(chunk["body"])
    return m.group(1) if m else ""


def _code_idf():
    """违规示例代码的词 IDF：conn / amount 这类通用标识符权重低，稀有模式权重高。

    文档里没出现过的词（df=0）按平滑公式取最大权重，计入 Jaccard 的并集，
    使查询越长、越不相关时相似度越低。
    """
    if "code_idf" not in _cache:
        sets = [set(_tokenize(_violation_code(c))) for c in _chunks()]
        df = Counter()
        for s in sets:
            df.update(s)
        n = len(sets)
        unseen = math.log(1 + (n + 0.5) / 0.5)
        table = defaultdict(lambda: unseen)
        table.update({
            t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()
        })
        _cache["code_idf"] = table
    return _cache["code_idf"]


def _tokenize(text):
    """英文按词、中文按字二元切分，兼顾 `commit()` 这类标识符。"""
    text = text.lower()
    words = re.findall(r"[a-z_][a-z0-9_]*", text)
    han = re.findall(r"[\u4e00-\u9fff]", text)
    bigrams = [han[i] + han[i + 1] for i in range(len(han) - 1)]
    return words + bigrams


def _embed(texts):
    provider = PROVIDERS["dashscope"]
    resp = litellm.embedding(
        model=provider["prefix"] + EMBEDDING_MODEL,
        input=texts,
        api_key=provider["api_key"],
        api_base=provider["api_base"],
        timeout=60,
    )
    return [item["embedding"] for item in resp.data]


def _chunk_vecs():
    """文档块向量只算一次；查询向量每次重算，不共用缓存键。"""
    if "vecs" not in _cache:
        _cache["vecs"] = _embed([c["text"] for c in _chunks()])
    return _cache["vecs"]


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _vector_recall(query, top_k):
    chunks = _chunks()
    try:
        q = _embed([query])[0]
        vecs = _chunk_vecs()
    except Exception as exc:
        print(f"[检索] embedding 失败（{type(exc).__name__}: {exc}），退化为纯 BM25")
        return []

    scored = [(_cosine(q, v), i) for i, v in enumerate(vecs)]
    scored.sort(reverse=True)
    return [i for _, i in scored[:top_k]]


def _bm25_recall(query, top_k):
    chunks = _chunks()
    docs = [_tokenize(c["text"]) for c in chunks]
    q_terms = _tokenize(query)
    if not q_terms:
        return []

    n = len(docs)
    avgdl = sum(len(d) for d in docs) / n
    df = Counter()
    for d in docs:
        df.update(set(d))

    scored = []
    for i, d in enumerate(docs):
        tf = Counter(d)
        dl = len(d)
        score = 0.0
        for term in set(q_terms):
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            freq = tf[term] * (BM25_K1 + 1)
            denom = tf[term] + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl)
            score += idf * freq / denom
        if score > 0:
            scored.append((score, i))

    scored.sort(reverse=True)
    return [i for _, i in scored[:top_k]]


def _rrf(rank_lists):
    """Reciprocal Rank Fusion：按各路排名倒数加权，无需归一化分数。"""
    fused = {}
    for ranks in rank_lists:
        for rank, idx in enumerate(ranks, start=1):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (RRF_K + rank)
    return fused


def retrieve(query, top_k=3, use_vector=True, verbose=False, rerank=True):
    """返回与 query 最相关的规范条目。

    use_vector=False 时退化为纯 BM25，rerank=False 时只按 RRF 融合分排序，
    两者都用于对照实验。
    """
    chunks = _chunks()
    if not chunks:
        return []

    lists = [_bm25_recall(query, BM25_TOP_K)]
    if use_vector:
        lists.append(_vector_recall(query, VECTOR_TOP_K))

    fused = _rrf(lists)

    # 重排：违规示例与被审代码的 IDF Jaccard 相似度为主，RRF 融合分作候选集与平局依据
    q_terms = set(_tokenize(query))
    idf = _code_idf()

    def score(idx):
        if not rerank:
            return fused[idx]
        code_terms = set(_tokenize(_violation_code(chunks[idx])))
        hit = q_terms & code_terms
        union = sum(idf[t] for t in (q_terms | code_terms)) or 1.0
        return fused[idx] + 0.02 * sum(idf[t] for t in hit) / union

    order = sorted(fused, key=score, reverse=True)[:top_k]

    if verbose:
        print(f"  [检索] BM25 召回 {lists[0]}"
              + (f" | 向量召回 {lists[1]}" if len(lists) > 1 else ""))

    return [chunks[i] for i in order]


def format_rules(rules):
    """拼成注入 prompt 的文本块。"""
    if not rules:
        return "（未检索到相关规范）"
    return "\n\n".join(f"### {r['title']}（{r['doc']}）\n{r['body']}" for r in rules)
