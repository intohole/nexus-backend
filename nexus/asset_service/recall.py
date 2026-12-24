"""资产召回：本地词法检索（零 LLM/零网络/零 embedding），按字段命中打分。

收归 imageKit/scultaKit 复制的召回实现：文本打分与排序是通用算法，
卡片形态（thumb_url 构造）由消费方以回调注入。
"""
from __future__ import annotations

import re
from collections.abc import Callable

from nexus.asset_service.store import AssetStore

MAX_TOPK = 12
_PUNCT = re.compile(r"[\s，。、；：！？,.;:!?（）()\[\]【】\"'“”‘’/\\\-_]+")


def _normalize(text: str) -> str:
    return _PUNCT.sub("", str(text or "").lower())


def _bigrams(text: str) -> set[str]:
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) >= 2 else {text}


def score_text(query: str, text: str) -> float:
    q = _normalize(query)
    t = _normalize(text)
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    qb = _bigrams(q)
    tb = _bigrams(t)
    hit = len(qb & tb)
    return round(hit / len(qb), 4) if qb else 0.0


def recall(
    store: AssetStore,
    query: str,
    *,
    owner: str = "",
    limit: int = MAX_TOPK,
    text_keys: tuple[str, ...] = ("title", "profile", "prompt"),
    card_builder: Callable[[dict[str, object], float], dict[str, object]],
) -> list[dict[str, object]]:
    q = _normalize(query)
    if not q:
        return []
    rows: list[tuple[float, int, dict[str, object]]] = []
    for meta in store.iter_metas():
        if owner and str(meta.get("owner") or "") != owner:
            continue
        text = " ".join(str(meta.get(key) or "") for key in text_keys)
        score = score_text(q, text)
        if score <= 0:
            continue
        rows.append((score, int(meta.get("created_at") or 0), meta))
    rows.sort(key=lambda row: (-row[0], -row[1]))
    return [card_builder(meta, score) for score, _created, meta in rows[: max(1, limit)]]


__all__ = ["MAX_TOPK", "recall", "score_text"]
