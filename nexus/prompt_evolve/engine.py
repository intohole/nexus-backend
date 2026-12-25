"""通用提示词进化引擎：反显式遗传搜索（LLM 变异+交叉+锦标赛+精英）+ 锚点硬约束 + 基因库。

与业务解耦：入参为 PromptTarget；变异/交叉产物锚点覆盖跌破 100% 即回退，保证不丢硬契约。
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

from .client import LlmClient
from .models import EvalResult, PromptTarget, coverage, measure

_MUT_SYS = "你是顶尖的提示词工程师，擅长在保语义与硬约束的前提下压缩与去矛盾。只输出 JSON。"


@dataclass(frozen=True)
class Genome:
    slots: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, str]:
        return dict(self.slots)

    @staticmethod
    def from_dict(data: dict[str, str], order: list[str]) -> "Genome":
        return Genome(tuple((name, data[name]) for name in order))


def anchors_ok(target: PromptTarget, data: dict[str, str]) -> bool:
    return coverage(target.assemble(data), target.anchors) >= 1.0


def mutate(client: LlmClient, target: PromptTarget, genome: Genome, feedback: str,
           rng: random.Random) -> Genome:
    base = genome.to_dict()
    order = target.slot_order
    k = min(len(order), rng.choice([1, 2, 2, 3]))
    names = rng.sample(order, k=k)
    payload = {name: base[name] for name in names}
    user = (
        "把下面小节压缩到原长度的约 60%~80%（可整段重写），删除重复/冗余、合并同类、改更短句式；"
        "但【必须原样保留】每个数字、工具名、路径与以下锚点，且保留原语义与可执行性；不得新增原文没有的规则。"
        "有反馈则针对性修正。\n"
        f"【必须保留的锚点】{'、'.join(target.anchors)}\n"
        f"【反馈】{feedback or '（无，做无损压缩与去重）'}\n"
        f"【要改写的小节】\n{json.dumps(payload, ensure_ascii=False, indent=1)}\n\n"
        "只返回 JSON：键=小节名，值=压缩后的新正文。"
    )
    try:
        data = client.chat_json([{"role": "system", "content": _MUT_SYS},
                                 {"role": "user", "content": user}],
                                temperature=0.7, max_tokens=2600)
    except RuntimeError:
        return genome
    merged = dict(base)
    for name in names:
        value = data.get(name)
        if isinstance(value, str) and value.strip():
            merged[name] = value.strip() + "\n"
    return Genome.from_dict(merged, order) if anchors_ok(target, merged) else genome


def crossover(a: Genome, b: Genome, target: PromptTarget, rng: random.Random) -> Genome:
    left, right = a.to_dict(), b.to_dict()
    order = target.slot_order
    merged = {name: (left[name] if rng.random() < 0.5 else right[name]) for name in order}
    return Genome.from_dict(merged, order) if anchors_ok(target, merged) else a


def tournament(scored: list[tuple[float, Genome]], rng: random.Random, k: int = 3) -> Genome:
    picks = rng.sample(scored, min(k, len(scored)))
    picks.sort(key=lambda item: item[0])
    return picks[0][1]


def _load_pool(path: Path | None) -> dict[str, object]:
    if path and path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def evolve(target: PromptTarget, client: LlmClient, population: int = 4, generations: int = 3,
           seed: int = 20261226, genepool_path: Path | None = None) -> dict[str, object]:
    rng = random.Random(seed)
    order = target.slot_order
    base = dict(target.slots)
    base_genome = Genome.from_dict(base, order)
    cache: dict[tuple[tuple[str, str], ...], EvalResult] = {}

    def ev(genome: Genome) -> EvalResult:
        if genome.slots not in cache:
            cache[genome.slots] = measure(target, genome.to_dict(), client)
        return cache[genome.slots]

    base_result = ev(base_genome)
    pool = _load_pool(genepool_path)
    pop: list[Genome] = [base_genome]
    for item in (pool.get("seed_slots") or [])[:2]:
        if isinstance(item, dict) and all(name in item for name in order):
            data = {name: str(item[name]) for name in order}
            if anchors_ok(target, data):
                pop.append(Genome.from_dict(data, order))
    while len(pop) < population:
        pop.append(mutate(client, target, base_genome, "", rng))
    pop = pop[:population]

    best_genome, best_result = base_genome, base_result
    history: list[dict[str, object]] = []
    evals = 0
    for gen in range(generations):
        scored = []
        for genome in pop:
            result = ev(genome)
            evals += 1
            scored.append((result.score, genome, result))
        scored.sort(key=lambda item: item[0])
        if scored[0][0] < best_result.score:
            best_genome, best_result = scored[0][1], scored[0][2]
        for score, _g, result in scored:
            history.append({"gen": gen, "score": score, "tokens": result.tokens,
                            "quality": result.quality, "cache": result.cache_hit_rate,
                            "feasible": result.feasible})
        feedback = scored[-1][2].reasons
        elites = [g for _s, g, _r in scored[:max(1, population // 2)]]
        ranked = [(s, g) for s, g, _r in scored]
        children = list(elites)
        while len(children) < population:
            child = crossover(tournament(ranked, rng), tournament(ranked, rng), target, rng)
            children.append(mutate(client, target, child, feedback, rng))
        pop = children

    summary = _summary(target, base_result, best_genome, best_result, history, evals)
    if genepool_path:
        _persist_pool(genepool_path, pool, best_genome, best_result, base_result)
    return summary


def _summary(target: PromptTarget, base_result: EvalResult, best_genome: Genome,
             best_result: EvalResult, history: list[dict[str, object]], evals: int) -> dict[str, object]:
    def row(result: EvalResult) -> dict[str, object]:
        return {"tokens": result.tokens, "quality": result.quality,
                "cache_hit_rate": result.cache_hit_rate, "coverage": result.coverage,
                "contract_ok": result.contract_ok, "feasible": result.feasible,
                "score": result.score, "reasons": result.reasons}

    return {"target": target.name, "evals": evals, "baseline": row(base_result),
            "winner": row(best_result), "history": history,
            "winner_slots": best_genome.to_dict(),
            "token_delta": base_result.tokens - best_result.tokens}


def _persist_pool(path: Path, pool: dict[str, object], best_genome: Genome,
                  best_result: EvalResult, base_result: EvalResult) -> None:
    seeds = pool.get("seed_slots") if isinstance(pool.get("seed_slots"), list) else []
    new_seed = best_genome.to_dict()
    dedup = [s for s in seeds if isinstance(s, dict) and s != new_seed]
    pool["seed_slots"] = [new_seed] + dedup[:4]
    runs = pool.get("runs") if isinstance(pool.get("runs"), list) else []
    runs.append({"tokens": best_result.tokens, "quality": best_result.quality,
                 "cache_hit_rate": best_result.cache_hit_rate, "baseline_tokens": base_result.tokens})
    pool["runs"] = runs[-20:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pool, ensure_ascii=False, indent=1), encoding="utf-8")


__all__ = ["Genome", "anchors_ok", "crossover", "evolve", "mutate", "tournament"]
