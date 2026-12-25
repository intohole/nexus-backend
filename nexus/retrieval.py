"""通用混合检索融合原语（收归层）：通道并行编排 + RRF/加权融合 + 可选重排。

存储与召回仍由业务侧提供（向量走 nexus.chroma_sdk，关键词走各业务库），
本原语只做「多通道取数 -> 融合 -> 重排 -> 截断」，不含业务语义，
保持向量库最小存储单元定位，供全工作区 RAG / KG / 记忆等检索场景复用。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Literal


@dataclass
class RetrievalHit:
    """统一检索命中项。score 为通道内或融合后得分，量纲由调用方与融合模式决定。"""

    id: str
    score: float = 0.0
    content: str = ""
    metadata: dict[str, object] = field(default_factory=dict)
    source: str = ""


SearchChannel = Callable[[str, int, dict[str, object] | None], Awaitable[list[RetrievalHit]]]
RerankFn = Callable[[str, list[RetrievalHit]], Awaitable[list[RetrievalHit]]]
FusionMode = Literal["rrf", "weighted"]


def _rekey(hit: RetrievalHit, score: float) -> RetrievalHit:
    return RetrievalHit(
        id=hit.id,
        score=score,
        content=hit.content,
        metadata=hit.metadata,
        source=hit.source,
    )


def rrf_fuse(
    ranked_lists: list[list[RetrievalHit]],
    k: int = 60,
    weights: list[float] | None = None,
) -> list[RetrievalHit]:
    """Reciprocal Rank Fusion：按名次而非原始分融合，免跨通道分数标定。"""
    if weights is not None and len(weights) != len(ranked_lists):
        raise ValueError("weights 长度必须与通道数一致")
    rank_score: dict[str, float] = {}
    merged: dict[str, RetrievalHit] = {}
    for idx, hits in enumerate(ranked_lists):
        weight = 1.0 if weights is None else weights[idx]
        for rank, hit in enumerate(hits):
            key = hit.id
            rank_score[key] = rank_score.get(key, 0.0) + weight / (k + rank + 1)
            if key not in merged:
                merged[key] = hit
    fused = [_rekey(merged[key], score) for key, score in rank_score.items()]
    fused.sort(key=lambda h: h.score, reverse=True)
    return fused


def _min_max(hits: list[RetrievalHit]) -> dict[str, float]:
    if not hits:
        return {}
    scores = [h.score for h in hits]
    low, high = min(scores), max(scores)
    span = high - low
    if span <= 0:
        return {h.id: 1.0 for h in hits}
    return {h.id: (h.score - low) / span for h in hits}


def weighted_fuse(
    ranked_lists: list[list[RetrievalHit]],
    weights: list[float] | None = None,
    normalize: bool = True,
) -> list[RetrievalHit]:
    """加权融合：normalize=True 时各通道先 min-max 归一再加权（压平量纲差）；
    normalize=False 时直接用原始分加权（适用于各通道分数已同量纲、需行为等价的场景）。"""
    if weights is not None and len(weights) != len(ranked_lists):
        raise ValueError("weights 长度必须与通道数一致")
    acc: dict[str, float] = {}
    merged: dict[str, RetrievalHit] = {}
    for idx, hits in enumerate(ranked_lists):
        weight = 1.0 if weights is None else weights[idx]
        normalized = _min_max(hits) if normalize else None
        for hit in hits:
            key = hit.id
            base = normalized[hit.id] if normalized is not None else hit.score
            acc[key] = acc.get(key, 0.0) + weight * base
            if key not in merged:
                merged[key] = hit
    fused = [_rekey(merged[key], score) for key, score in acc.items()]
    fused.sort(key=lambda h: h.score, reverse=True)
    return fused


class HybridRetriever:
    """多通道混合检索器。channels 为 名->检索函数，签名 (query, top_k, filters)->list[RetrievalHit]。"""

    def __init__(
        self,
        channels: dict[str, SearchChannel],
        weights: dict[str, float] | None = None,
        mode: FusionMode = "rrf",
        rrf_k: int = 60,
        normalize: bool = True,
        rerank: RerankFn | None = None,
        channel_top_k: int = 50,
        fail_open: bool = False,
    ) -> None:
        if not channels:
            raise ValueError("channels 不能为空")
        if weights is not None and (set(weights) - set(channels)):
            raise ValueError("weights 含未注册通道")
        if mode not in ("rrf", "weighted"):
            raise ValueError("mode 仅支持 rrf 或 weighted")
        self._channels = dict(channels)
        self._names = list(channels)
        self._weights = [weights.get(n, 1.0) for n in self._names] if weights else None
        self._mode = mode
        self._rrf_k = rrf_k
        self._normalize = normalize
        self._rerank = rerank
        self._channel_top_k = channel_top_k
        self._fail_open = fail_open

    async def _collect(
        self, query: str, filters: dict[str, object] | None
    ) -> list[list[RetrievalHit]]:
        results = await asyncio.gather(
            *(fn(query, self._channel_top_k, filters) for fn in self._channels.values()),
            return_exceptions=True,
        )
        ranked: list[list[RetrievalHit]] = []
        errors: list[BaseException] = []
        for outcome in results:
            if isinstance(outcome, BaseException):
                errors.append(outcome)
                ranked.append([])
            else:
                ranked.append(outcome)
        if errors and not self._fail_open:
            raise errors[0]
        if errors and len(errors) == len(results):
            raise errors[0]
        return ranked

    async def search(
        self,
        query: str,
        top_k: int = 10,
        filters: dict[str, object] | None = None,
    ) -> list[RetrievalHit]:
        ranked = await self._collect(query, filters)
        if self._mode == "weighted":
            fused = weighted_fuse(ranked, self._weights, self._normalize)
        else:
            fused = rrf_fuse(ranked, self._rrf_k, self._weights)
        if self._rerank is not None and fused:
            fused = await self._rerank(query, fused[: self._channel_top_k])
        return fused[:top_k]
