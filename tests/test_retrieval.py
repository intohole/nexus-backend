"""nexus.retrieval 混合融合原语契约测试：RRF/加权融合排序、通道编排、失败面与重排。"""
from __future__ import annotations

import asyncio

import pytest

from nexus.retrieval import HybridRetriever, RetrievalHit, rrf_fuse, weighted_fuse


def _hit(hid: str, score: float = 0.0) -> RetrievalHit:
    return RetrievalHit(id=hid, score=score)


def test_rrf_prefers_doc_in_both_channels():
    vec = [_hit("a"), _hit("b")]
    lex = [_hit("b"), _hit("c")]
    fused = rrf_fuse([vec, lex], k=60)
    assert fused[0].id == "b"
    assert {h.id for h in fused} == {"a", "b", "c"}


def test_rrf_weights_shift_order():
    vec = [_hit("a"), _hit("b")]
    lex = [_hit("b"), _hit("a")]
    fused = rrf_fuse([vec, lex], k=60, weights=[10.0, 1.0])
    assert fused[0].id == "a"


def test_rrf_rejects_bad_weights():
    with pytest.raises(ValueError):
        rrf_fuse([[_hit("a")]], k=60, weights=[1.0, 2.0])


def test_weighted_normalizes_scale():
    vec = [_hit("a", 100.0), _hit("b", 90.0), _hit("c", 80.0)]
    lex = [_hit("b", 0.9), _hit("c", 0.5), _hit("a", 0.1)]
    fused = weighted_fuse([vec, lex])
    assert [h.id for h in fused] == ["b", "a", "c"]


def test_weighted_rejects_bad_weights():
    with pytest.raises(ValueError):
        weighted_fuse([[_hit("a")]], weights=[1.0, 1.0])


def test_weighted_raw_sum_when_not_normalizing():
    vec = [_hit("a", 0.6), _hit("b", 0.2)]
    lex = [_hit("a", 0.3), _hit("b", 0.1)]
    fused = weighted_fuse([vec, lex], weights=[0.7, 0.3], normalize=False)
    assert [h.id for h in fused] == ["a", "b"]
    assert {h.id: round(h.score, 6) for h in fused} == {"a": 0.51, "b": 0.17}


def test_retriever_weighted_no_normalize_equivalent():
    async def vec(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a", 0.6), _hit("b", 0.2)]

    async def lex(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a", 0.3), _hit("b", 0.1)]

    retriever = HybridRetriever(
        {"vector": vec, "database": lex},
        weights={"vector": 0.7, "database": 0.3},
        mode="weighted",
        normalize=False,
    )
    out = asyncio.run(retriever.search("q", top_k=5))
    assert {h.id: round(h.score, 6) for h in out} == {"a": 0.51, "b": 0.17}


def test_search_runs_channels_and_truncates():
    async def vec(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a", 1.0), _hit("b", 0.5)]

    async def lex(q: str, n: int, f: dict[str, object] | None):
        return [_hit("b", 0.9), _hit("c", 0.2)]

    retriever = HybridRetriever({"vec": vec, "lex": lex})
    out = asyncio.run(retriever.search("q", top_k=2))
    assert len(out) == 2
    assert out[0].id == "b"


def test_channel_error_raises_by_default():
    async def bad(q: str, n: int, f: dict[str, object] | None):
        raise RuntimeError("boom")

    async def ok(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a")]

    retriever = HybridRetriever({"bad": bad, "ok": ok})
    with pytest.raises(RuntimeError):
        asyncio.run(retriever.search("q"))


def test_fail_open_skips_broken_channel():
    async def bad(q: str, n: int, f: dict[str, object] | None):
        raise RuntimeError("boom")

    async def ok(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a"), _hit("b")]

    retriever = HybridRetriever({"bad": bad, "ok": ok}, fail_open=True)
    out = asyncio.run(retriever.search("q"))
    assert [h.id for h in out] == ["a", "b"]


def test_fail_open_all_broken_still_raises():
    async def bad(q: str, n: int, f: dict[str, object] | None):
        raise RuntimeError("boom")

    retriever = HybridRetriever({"x": bad, "y": bad}, fail_open=True)
    with pytest.raises(RuntimeError):
        asyncio.run(retriever.search("q"))


def test_rerank_applied():
    async def vec(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a", 1.0), _hit("b", 0.9)]

    async def rerank(q: str, hits: list[RetrievalHit]):
        return list(reversed(hits))

    retriever = HybridRetriever({"vec": vec}, rerank=rerank)
    out = asyncio.run(retriever.search("q", top_k=2))
    assert out[0].id == "b"


def test_empty_channels_rejected():
    with pytest.raises(ValueError):
        HybridRetriever({})


def test_unknown_weight_key_rejected():
    async def vec(q: str, n: int, f: dict[str, object] | None):
        return [_hit("a")]

    with pytest.raises(ValueError):
        HybridRetriever({"vec": vec}, weights={"nope": 1.0})
