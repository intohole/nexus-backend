"""通用判官执行器（judge runner）：分组并行评审 → 分维解析 → 缺键重问 → 证据复核
重问 → 擦线多采样中位数 → 异族复核否决 → 阈值门 → 降级，收为单源骨架。

收编边界（judge.py / council.py 同款纪律）：只收全舰队逐字同构的编排骨架——
arcade services/judge.py（三组并行 evaluate + _run_groups + 缺键重问 + 证据复核 +
擦线重采样 + 异族复核否决）与 judge_ensemble.py（missing_evidence/median_dims/
borderline/run_with_recheck）、smartCode arch_judge（分维解析+阈值）、piying 多席
中位数聚合的公共段。rubric 维度标签、人格头、prompt 正文、阈值策略、结果展示形状
是业务域资产，经参数/JudgeRequest 注入不进共享仓。

分工：nexus 拥有=编排/解析/聚合/阈值/降级骨架；业务注入=JudgeRubric（维度+分组+
过线总分）+ judge_group 闭包（prompt 构建 + LLM 调用 + schema）+ 可选 recheck/cross
策略。fail-open 纪律（评审失败绝不阻断主流程）由调用方保持。
"""
from __future__ import annotations

import asyncio
import statistics
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field

from nexus.council import SeatResult, run_seats
from nexus.judge import DEGRADE_KIND_SUPPLY, parse_group_scores

EVIDENCE_SUPPLEMENT = (
    "补充要求：以下维度低于满分，必须在 feedback 中逐条给出具体证据"
    "（源码行/状态键/截图位置）："
)

GroupOutcome = tuple[dict[str, int], list[str], str]
RunAll = Callable[..., Awaitable[GroupOutcome]]
Recheck = Callable[[RunAll], Awaitable[GroupOutcome]]
CrossCheck = Callable[[dict[str, int], int, RunAll], Awaitable[tuple[str, ...]]]
PassFn = Callable[[dict[str, int], int], bool]
GroupJudge = Callable[["JudgeRequest"], Awaitable[object]]


class GroupInvalid(Exception):
    """单组评审无法产出合法分维（缺键/越界/调用失败），由 run_seats 捕获为失败席。"""


@dataclass(frozen=True)
class DimensionSpec:
    name: str
    max_score: int = 2
    floor: int = 1
    gate_need: int | None = None


@dataclass(frozen=True)
class JudgeGroup:
    name: str
    dims: tuple[str, ...]


@dataclass(frozen=True)
class JudgeRubric:
    dimensions: tuple[DimensionSpec, ...]
    groups: tuple[JudgeGroup, ...]
    pass_total: int

    def max_total(self) -> int:
        return sum(spec.max_score for spec in self.dimensions)


@dataclass(frozen=True)
class JudgeRequest:
    group: JudgeGroup
    temperature: float | None = None
    model: str | None = None
    rerun_hint: str = ""


@dataclass
class JudgeResult:
    dims: dict[str, int] = field(default_factory=dict)
    feedback: list[str] = field(default_factory=list)
    total: int = 0
    max_total: int = 0
    passed: bool = False
    review_failed: bool = False
    fail_kind: str = ""
    fail_reason: str = ""
    judge_model: str = ""
    cross_veto: tuple[str, ...] = ()


def median_dims(samples: Sequence[Mapping[str, int]]) -> dict[str, int]:
    keys = sorted({str(key) for sample in samples for key in sample})
    out: dict[str, int] = {}
    for key in keys:
        values = [int(sample[key]) for sample in samples if key in sample]
        if values:
            out[key] = int(round(statistics.median(values)))
    return out


def closest_feedback(
    samples: Sequence[tuple[Mapping[str, int], list[str]]],
    dims: Mapping[str, int],
) -> list[str]:
    if not samples:
        return []

    def distance(item: tuple[Mapping[str, int], list[str]]) -> int:
        sample, _ = item
        return sum(abs(int(sample.get(key, 0)) - int(dims.get(key, 0))) for key in dims)

    return list(min(samples, key=distance)[1])


def missing_evidence(
    dims: Mapping[str, int],
    feedback: Sequence[str],
    scope: Sequence[str] = (),
    *,
    aliases: Mapping[str, Sequence[str]] | None = None,
    max_score: int = 2,
) -> list[str]:
    body = "\n".join(str(item) for item in feedback).lower()
    missing: list[str] = []
    for dim in scope:
        score = dims.get(dim)
        if score is None or int(score) >= max_score:
            continue
        names = aliases.get(dim, (dim,)) if aliases else (dim,)
        if not any(alias.lower() in body for alias in names):
            missing.append(dim)
    return missing


def borderline(
    dims: Mapping[str, int],
    total: int,
    *,
    low: int = 8,
    high: int = 10,
    gate_dims: Sequence[str] = (),
    gate_floor: int = 2,
) -> bool:
    if not dims or int(total) < low:
        return False
    if int(total) <= high:
        return True
    return any(int(dims.get(dim, 0)) < gate_floor for dim in gate_dims)


async def recheck_median(
    run: RunAll,
    *,
    enabled: bool,
    samples: int = 2,
    low: int = 8,
    high: int = 10,
    gate_dims: Sequence[str] = (),
    gate_floor: int = 2,
    first_temperature: float = 0.0,
    extra_temperature: float = 0.7,
) -> GroupOutcome:
    dims, feedback, error = await run(first_temperature)
    if error:
        return dims, feedback, error
    if not enabled or not borderline(
        dims, sum(dims.values()), low=low, high=high, gate_dims=gate_dims, gate_floor=gate_floor
    ):
        return dims, feedback, ""
    collected: list[tuple[dict[str, int], list[str]]] = [(dims, feedback)]
    extras = await asyncio.gather(
        *[run(extra_temperature) for _ in range(max(1, samples))], return_exceptions=True
    )
    for extra in extras:
        if isinstance(extra, Exception):
            continue
        extra_dims, extra_feedback, extra_error = extra
        if extra_error:
            continue
        collected.append((extra_dims, extra_feedback))
    if len(collected) > 1:
        dims = median_dims([item[0] for item in collected])
        feedback = closest_feedback(collected, dims)
    return dims, feedback, ""


def evaluate_threshold(dims: Mapping[str, int], rubric: JudgeRubric) -> bool:
    for spec in rubric.dimensions:
        score = dims.get(spec.name)
        if score is None or int(score) < spec.floor:
            return False
        if spec.gate_need is not None and int(score) < spec.gate_need:
            return False
    return sum(dims.values()) >= rubric.pass_total


def _parse_group(payload: object, group_dims: tuple[str, ...], cap: int,
                 feedback_cap: int) -> tuple[dict[str, int], list[str]] | None:
    parsed = parse_group_scores(payload, group_dims, cap=cap)
    if parsed is None:
        return None
    dims, _ = parsed
    raw = payload.get("feedback", []) if isinstance(payload, dict) else []
    feedback = [str(item)[:feedback_cap] for item in raw if isinstance(item, str)]
    return dims, feedback


async def _judge_group_call(
    group: JudgeGroup,
    judge_group: GroupJudge,
    model: str,
    temperature: float | None,
    parse_cap: int,
    feedback_cap: int,
    evidence_aliases: Mapping[str, Sequence[str]] | None,
    evidence_scope: Sequence[str],
) -> tuple[dict[str, int], list[str]]:
    async def attempt(rerun_hint: str = "") -> tuple[dict[str, int], list[str]] | None:
        payload = await judge_group(
            JudgeRequest(group=group, temperature=temperature, model=model, rerun_hint=rerun_hint)
        )
        return _parse_group(payload, group.dims, parse_cap, feedback_cap)

    try:
        parsed = await attempt()
        if parsed is None:
            parsed = await attempt()
    except Exception as exc:
        raise GroupInvalid(f"judge 评审失败[{group.name}]: {exc}") from exc
    if parsed is None:
        raise GroupInvalid(f"judge 缺键或越界[{group.name}]")
    dims, feedback = parsed
    if evidence_aliases and evidence_scope:
        low = missing_evidence(
            dims, feedback, evidence_scope, aliases=evidence_aliases, max_score=parse_cap
        )
        if low:
            try:
                retried = await attempt(EVIDENCE_SUPPLEMENT + "、".join(low))
            except Exception:
                retried = None
            if retried is not None:
                dims, feedback = retried
    return dims, feedback


async def run_groups(
    rubric: JudgeRubric,
    judge_group: GroupJudge,
    *,
    model: str = "",
    temperature: float | None = None,
    parse_cap: int = 2,
    feedback_cap: int = 200,
    max_feedback: int = 8,
    evidence_aliases: Mapping[str, Sequence[str]] | None = None,
    evidence_scope: Sequence[str] = (),
) -> GroupOutcome:
    calls: dict[str, Callable[[], Awaitable[tuple[dict[str, int], list[str]]]]] = {}
    for group in rubric.groups:
        def _call(group: JudgeGroup = group) -> Awaitable[tuple[dict[str, int], list[str]]]:
            return _judge_group_call(
                group, judge_group, model, temperature, parse_cap, feedback_cap,
                evidence_aliases, evidence_scope,
            )

        calls[group.name] = _call
    seats: dict[str, SeatResult] = await run_seats(calls)
    dims: dict[str, int] = {}
    feedback: list[str] = []
    for group in rubric.groups:
        seat = seats[group.name]
        if not seat.ok or not isinstance(seat.value, tuple):
            return {}, [], seat.error or f"judge 评审失败[{group.name}]"
        group_dims, group_feedback = seat.value
        dims.update(group_dims)
        feedback.extend(group_feedback)
    return dims, feedback[:max_feedback], ""


async def run_judge(
    rubric: JudgeRubric,
    judge_group: GroupJudge,
    *,
    judge_model: str = "",
    parse_cap: int = 2,
    feedback_cap: int = 200,
    max_feedback: int = 8,
    evidence_aliases: Mapping[str, Sequence[str]] | None = None,
    evidence_scope: Sequence[str] = (),
    recheck: Recheck | None = None,
    cross_check: CrossCheck | None = None,
    pass_fn: PassFn | None = None,
) -> JudgeResult:
    async def run_all(temperature: float | None = None, model: str | None = None) -> GroupOutcome:
        return await run_groups(
            rubric, judge_group, model=model or judge_model, temperature=temperature,
            parse_cap=parse_cap, feedback_cap=feedback_cap, max_feedback=max_feedback,
            evidence_aliases=evidence_aliases, evidence_scope=evidence_scope,
        )

    outcome = await (recheck(run_all) if recheck is not None else run_all())
    dims, feedback, error = outcome
    max_total = rubric.max_total()
    if error:
        return JudgeResult(
            review_failed=True, fail_kind=DEGRADE_KIND_SUPPLY, fail_reason=error,
            judge_model=judge_model, max_total=max_total,
        )
    total = sum(dims.values())
    cross_veto = tuple(await cross_check(dims, total, run_all)) if cross_check is not None else ()
    passed = (pass_fn(dims, total) if pass_fn is not None else evaluate_threshold(dims, rubric))
    return JudgeResult(
        dims=dims, feedback=feedback, total=total, max_total=max_total,
        passed=bool(passed) and not cross_veto, judge_model=judge_model, cross_veto=cross_veto,
    )


__all__ = [
    "EVIDENCE_SUPPLEMENT",
    "DimensionSpec",
    "GroupInvalid",
    "JudgeGroup",
    "JudgeRequest",
    "JudgeResult",
    "JudgeRubric",
    "borderline",
    "closest_feedback",
    "evaluate_threshold",
    "median_dims",
    "missing_evidence",
    "recheck_median",
    "run_groups",
    "run_judge",
]
