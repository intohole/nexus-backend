"""判官维度健康度通用原语：把「恒定装饰分/维度无区分」的橡皮章体检做成可测量信号。

llm-judge-honesty 三橡皮章形态之一「恒定装饰分」——某维度长期只落同一个分即该维没在
区分好坏，对玩家/对运营都是假绿灯。本模块零 LLM、纯函数，适用于任何「多维多档 0-N
评分」的判官（arcade 七维游戏评审、smartCode arch_judge 五维架构评审等）。

三件套：
- dimension_histogram：逐维取值直方图（非整数/bool 脏值跳过）；
- degenerate_dimensions：任一单桶占比 ≥ dominant_share 即判退化，带方向标签
  （恒定/近恒定满分/近满分偏置/近恒定偏置(n)/近恒定零分）；
- dimension_discrimination：离散度镜头（distinct/均值/方差 + 通过-失败均值差 delta），
  flat=True 直接指认「死维」，比直方图更直白。

r204 自 arcade_app.services.judge_health 晋升（生产 3D polish 88%@1 死维驱动），
arcade 侧保留同名 re-export 薄壳；阈值均为关键字参数，消费方可按档位制覆盖。
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

_MAX_SCORE = 2
_MIN_SAMPLES = 8
_NEAR_CONSTANT_SHARE = 0.95
_DOMINANT_SHARE = 0.80
_LOW_VAR = 0.15


def dimension_histogram(
    rows: Iterable[Mapping[str, object]], dims: Sequence[str]
) -> dict[str, dict[int, int]]:
    hist: dict[str, dict[int, int]] = {dim: {} for dim in dims}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        for dim in dims:
            value = row.get(dim)
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            bucket = hist[dim]
            bucket[value] = bucket.get(value, 0) + 1
    return {dim: dict(sorted(bucket.items())) for dim, bucket in hist.items()}


def _direction(dominant: int, share: float, max_score: int,
               near_constant_share: float) -> str:
    if dominant <= 0:
        return "近恒定零分"
    if dominant >= max_score and share >= near_constant_share:
        return "近恒定满分"
    if dominant >= max_score:
        return "近满分偏置"
    return f"近恒定偏置({dominant})"


def degenerate_dimensions(
    hist: Mapping[str, Mapping[int, int]],
    *,
    min_samples: int = _MIN_SAMPLES,
    near_constant_share: float = _NEAR_CONSTANT_SHARE,
    max_score: int = _MAX_SCORE,
    dominant_share: float = _DOMINANT_SHARE,
) -> list[dict[str, object]]:
    flags: list[dict[str, object]] = []
    for dim, bucket in hist.items():
        total = sum(bucket.values())
        if total < min_samples:
            continue
        dominant_value, dominant_count = max(bucket.items(), key=lambda kv: (kv[1], -kv[0]))
        share = dominant_count / total
        constant = len(bucket) == 1
        saturated = dominant_value >= max_score and share >= near_constant_share
        skewed = share >= dominant_share
        if not (constant or saturated or skewed):
            continue
        flags.append({
            "dim": dim,
            "n": total,
            "dominant": dominant_value,
            "share": round(share, 3),
            "reason": "恒定" if constant else _direction(
                dominant_value, share, max_score, near_constant_share),
        })
    return flags


def dimension_discrimination(
    rows: Iterable[Mapping[str, object]],
    dims: Sequence[str],
    *,
    min_samples: int = _MIN_SAMPLES,
    low_var: float = _LOW_VAR,
) -> dict[str, dict[str, object]]:
    """区分度镜头：每个维度看「取值离散度 + 通过/失败均值差」。方差低（或单一取值）
    且样本够，即该维对结果没有区分力（flat=True）。

    行内 `_failed=True` 标记该样本终态为失败，用于算通过-失败均值差（delta）；缺该键则
    delta=None（只有离散度镜头）。"""
    materialized = [row for row in rows if isinstance(row, Mapping)]
    out: dict[str, dict[str, object]] = {}
    for dim in dims:
        values: list[int] = []
        fail_values: list[int] = []
        for row in materialized:
            value = row.get(dim)
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            values.append(value)
            if row.get("_failed"):
                fail_values.append(value)
        total = len(values)
        if not total:
            continue
        mean = sum(values) / total
        variance = sum((value - mean) ** 2 for value in values) / total
        distinct = len(set(values))
        n_fail = len(fail_values)
        n_pass = total - n_fail
        mean_fail = round(sum(fail_values) / n_fail, 2) if n_fail else None
        mean_pass = round((sum(values) - sum(fail_values)) / n_pass, 2) if n_pass else None
        delta = (round(abs(mean_pass - mean_fail), 2)
                 if mean_pass is not None and mean_fail is not None else None)
        out[dim] = {
            "n": total,
            "distinct": distinct,
            "mean": round(mean, 2),
            "var": round(variance, 3),
            "mean_pass": mean_pass,
            "mean_fail": mean_fail,
            "delta": delta,
            "flat": total >= min_samples and (distinct <= 1 or variance < low_var),
        }
    return out


__all__ = ["degenerate_dimensions", "dimension_discrimination", "dimension_histogram"]
