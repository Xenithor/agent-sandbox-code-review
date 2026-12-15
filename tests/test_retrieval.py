from pathlib import Path

from src.retrieval import (
    _bm25_recall,
    _chunks,
    _code_idf,
    _rrf,
    _tokenize,
    _violation_code,
    retrieve,
)

BASE_DIR = Path(__file__).resolve().parent.parent
CASE_05 = (BASE_DIR / "eval/cases/case_05.py").read_text(encoding="utf-8")


def test_chunks_cover_all_rules():
    ids = {c["id"] for c in _chunks()}
    assert len(ids) == 16
    assert {"DB-02", "CC-01", "AM-04", "EH-04"} <= ids


def test_every_rule_has_violation_code():
    assert all(_violation_code(c) for c in _chunks())


def test_tokenize_splits_identifiers_and_chinese():
    terms = _tokenize("conn.execute(sql) 事务边界")
    assert "execute" in terms
    assert "事务" in terms


def test_rrf_sums_reciprocal_ranks():
    fused = _rrf([[0, 1], [1]])
    assert fused[1] > fused[0]
    assert _rrf([[0], [1]])[0] == _rrf([[0], [1]])[1]


def test_bm25_recall_is_deterministic():
    assert _bm25_recall(CASE_05, 5) == _bm25_recall(CASE_05, 5)


def test_retrieve_finds_sql_rule_without_vector():
    ids = [r["id"] for r in retrieve(CASE_05, top_k=3, use_vector=False, rerank=False)]
    assert "DB-02" in ids


def test_retrieve_returns_requested_count():
    assert len(retrieve(CASE_05, top_k=3, use_vector=False, rerank=True)) == 3


def test_rerank_puts_matching_violation_code_first():
    target = next(c for c in _chunks() if c["id"] == "EH-04")
    rules = retrieve(_violation_code(target), top_k=1, use_vector=False, rerank=True)
    assert rules[0]["id"] == "EH-04"


def test_idf_penalizes_common_terms():
    docs = [set(_tokenize(_violation_code(c))) for c in _chunks()]
    df = {}
    for doc in docs:
        for term in doc:
            df[term] = df.get(term, 0) + 1
    rare = min(df, key=lambda t: df[t])
    common = max(df, key=lambda t: df[t])
    idf = _code_idf()
    assert df[rare] < df[common]
    assert idf[rare] > idf[common]
