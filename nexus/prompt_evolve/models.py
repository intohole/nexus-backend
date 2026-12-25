"""提示词进化核心模型：槽位化 PromptTarget、结构化探针、确定性指标、真实 LLM 评估。

解耦「引擎」与「目标」：任意业务只需提供 PromptTarget（可进化槽 + 固定上下文 + 锚点 + 探针），
即可复用本引擎。评估指标：真实 token / 真实缓存命中(cached_tokens) / 探针一致性 / 锚点覆盖。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass

from .client import LlmClient

W_QUALITY = 10000.0
W_TOKEN = 1.0
W_CACHE = 0.0
INFEASIBLE = 1e12

_CJK = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")


def estimate_tokens(text: str) -> int:
    src = str(text or "")
    cjk = len(_CJK.findall(src))
    return cjk + math.ceil((len(src) - cjk) / 4)


def coverage(text: str, anchors: tuple[str, ...]) -> float:
    if not anchors:
        return 1.0
    src = str(text or "")
    hit = sum(1 for anchor in anchors if anchor in src)
    return hit / len(anchors)


@dataclass(frozen=True)
class Field:
    key: str
    kind: str
    target: object = None


@dataclass(frozen=True)
class Probe:
    user: str
    fields: tuple[Field, ...]


@dataclass
class PromptTarget:
    name: str
    slots: dict[str, str]
    fixed: str = ""
    anchors: tuple[str, ...] = ()
    probes: tuple[Probe, ...] = ()

    @property
    def slot_order(self) -> list[str]:
        return list(self.slots.keys())

    def assemble(self, slots: dict[str, str] | None = None) -> str:
        chosen = slots or self.slots
        return "".join(chosen[name] for name in self.slot_order) + self.fixed


@dataclass(frozen=True)
class EvalResult:
    tokens: int
    coverage: float
    cache_hit_rate: float
    prompt_tokens: int
    quality: float
    contract_ok: bool
    feasible: bool
    score: float
    reasons: str


def parse_json(content: str) -> dict[str, object]:
    text = content.strip()
    if "```" in text:
        text = text.replace("```json", "").replace("```", "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def check_field(field: Field, data: dict[str, object]) -> bool:
    value = data.get(field.key)
    if value is None:
        return False
    if field.kind == "int_eq":
        try:
            return int(str(value).strip()) == int(field.target)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False
    if field.kind == "bool_false":
        return value is False or str(value).strip().lower() == "false"
    text = str(value).lower()
    if field.kind == "contains":
        return str(field.target).lower() in text
    if field.kind == "contains_any":
        return any(str(token).lower() in text for token in field.target)  # type: ignore[union-attr]
    return False


def measure(target: PromptTarget, slots: dict[str, str], client: LlmClient) -> EvalResult:
    prompt = target.assemble(slots)
    cov = coverage(prompt, target.anchors)
    total_prompt = total_cached = 0
    passed = total = 0
    failures: list[str] = []
    if target.probes:
        client.chat([{"role": "system", "content": prompt},
                     {"role": "user", "content": target.probes[0].user}],
                    temperature=0.0, max_tokens=500)
    for probe in target.probes:
        result = client.chat([{"role": "system", "content": prompt},
                              {"role": "user", "content": probe.user}],
                             temperature=0.0, max_tokens=500)
        total_prompt += result.prompt_tokens
        total_cached += result.cached_tokens
        data = parse_json(result.content)
        for field in probe.fields:
            total += 1
            if check_field(field, data):
                passed += 1
            else:
                failures.append(field.key)
    cache = total_cached / total_prompt if total_prompt else 0.0
    quality = passed / total if total else 1.0
    contract_ok = quality >= 0.99
    feasible = cov >= 1.0 and quality >= 0.85
    tokens = estimate_tokens(prompt)
    score = (((1.0 - quality) * W_QUALITY + tokens * W_TOKEN + (1.0 - cache) * W_CACHE)
             if feasible else INFEASIBLE)
    return EvalResult(tokens=tokens, coverage=round(cov, 4), cache_hit_rate=round(cache, 4),
                      prompt_tokens=int(total_prompt / max(1, len(target.probes))),
                      quality=round(quality, 4), contract_ok=contract_ok, feasible=feasible,
                      score=round(score, 2),
                      reasons=("全字段正确" if not failures else "答错字段：" + "、".join(failures))[:300])


__all__ = ["EvalResult", "Field", "INFEASIBLE", "Probe", "PromptTarget", "check_field",
           "coverage", "estimate_tokens", "measure", "parse_json"]
