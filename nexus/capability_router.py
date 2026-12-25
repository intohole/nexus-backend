"""通用能力路由（底层能力·全业务复用）：关键词召回 → 大模型语义裁决 → 渐进披露。

范式（2026 交叉验证：Anthropic Tool Search、Progressive Disclosure of Skills、Scaling
Enterprise Agent Routing）：不靠穷举关键词当唯一裁决、也不设独立“先判定再分流”的硬闸——
关键词只做廉价召回把候选收窄，大模型对候选做语义裁决（能泛化同义/口语/换说法），命中后只把
能力的“摘要”渐进披露、正文按需取用。任意 app 注册 Capability 即可复用同一层。

llm_fn 可注入（测试/无网关时传假实现或 enable_llm=False 走关键词兜底），保证确定性可测。
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

LlmFn = Callable[[str, "list[dict[str, object]]", str], Awaitable[dict[str, object]]]

_SYSTEM = (
    "你是能力路由器。只在给定候选能力里挑最贴合用户需求的一个；要能识别同义、口语、"
    "换了说法的需求（不要只按字面关键词）。只输出严格 JSON："
    '{"name": 候选能力的 name 或 null, "confidence": 0 到 1 的小数}。'
)


@dataclass(frozen=True)
class Capability:
    name: str
    description: str
    keywords: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()
    body: str = ""
    meta: dict[str, object] = field(default_factory=dict)


@dataclass
class RouteResult:
    query: str
    chosen: str | None
    confidence: float
    via: str
    shortlist: tuple[str, ...] = ()
    surfaced: tuple[dict[str, object], ...] = ()


async def default_llm_fn(query: str, candidates: list[dict[str, object]], system: str) -> dict[str, object]:
    from nexus.llm import get_llm_service

    prompt = (
        "用户需求：" + str(query) + "\n候选能力(JSON)：" + json.dumps(candidates, ensure_ascii=False)
        + '\n只输出 JSON：{"name": 选中的 name 或 null, "confidence": 0~1}'
    )
    data = await get_llm_service().ask_json(prompt, system=system, raise_on_error=False)
    return data if isinstance(data, dict) else {}


class CapabilityRouter:
    def __init__(
        self,
        capabilities: list[Capability],
        *,
        app: str = "",
        llm_fn: LlmFn | None = None,
        enable_llm: bool = True,
        top_k: int = 6,
        min_confidence: float = 0.5,
    ) -> None:
        self._caps: dict[str, Capability] = {c.name: c for c in capabilities}
        self._app = app
        self._llm: LlmFn = llm_fn or default_llm_fn
        self._enable_llm = enable_llm
        self._top_k = max(1, top_k)
        self._min_conf = min_confidence

    def names(self) -> tuple[str, ...]:
        return tuple(self._caps)

    def summaries(self) -> list[dict[str, object]]:
        return [{"name": c.name, "description": c.description} for c in self._caps.values()]

    def body(self, name: str) -> str:
        cap = self._caps.get(str(name or ""))
        return cap.body if cap else ""

    def _keyword_shortlist(self, query: str) -> list[str]:
        q = query.lower()
        scored: list[tuple[int, int, str]] = []
        for cap in self._caps.values():
            hits = sum(1 for k in cap.keywords if k and str(k).lower() in q)
            if hits:
                scored.append((hits, len(cap.description), cap.name))
        scored.sort(key=lambda row: (-row[0], row[1]))
        return [name for _h, _d, name in scored][: self._top_k]

    def _surfaced(self, names: list[str]) -> tuple[dict[str, object], ...]:
        seen: list[dict[str, object]] = []
        for name in names:
            cap = self._caps.get(name)
            if cap is not None:
                seen.append({"name": cap.name, "description": cap.description})
        return tuple(seen)

    async def route(self, query: str, *, top_k: int | None = None) -> RouteResult:
        q = str(query or "").strip()
        if not q or not self._caps:
            return RouteResult(q, None, 0.0, "none")
        k = top_k or self._top_k
        shortlist = self._keyword_shortlist(q)[:k]
        choose_pool = shortlist if shortlist else list(self._caps)
        chosen: str | None = None
        confidence = 0.0
        via = "none"
        if self._enable_llm:
            candidates = [
                {"name": self._caps[name].name, "description": self._caps[name].description,
                 "examples": list(self._caps[name].examples)}
                for name in choose_pool
            ]
            try:
                decision = await self._llm(q, candidates, _SYSTEM)
            except Exception:
                decision = {}
            name = str(decision.get("name") or "").strip()
            try:
                confidence = float(decision.get("confidence") or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            if name in self._caps and confidence >= self._min_conf:
                chosen = name
                via = "llm"
            elif shortlist and "name" not in decision:
                chosen = shortlist[0]
                confidence = 0.5
                via = "keyword"
        if chosen is None and shortlist and not self._enable_llm:
            chosen = shortlist[0]
            confidence = 0.6
            via = "keyword"
        surfaced = self._surfaced([chosen] if chosen else shortlist)
        return RouteResult(q, chosen, confidence, via, tuple(shortlist), surfaced)


__all__ = ["Capability", "CapabilityRouter", "RouteResult", "default_llm_fn"]
