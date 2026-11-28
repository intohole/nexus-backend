"""统计口径单源原语：回归门禁/判官校准/校准读数的公共统计层（r145 EE2）。

舰队直替史：arcade s149_score.py wilson_ci（判官校准评分器）、goldenStock
calibration.py shrunk_rate/laplace_rate/warming 门（选股桶兑现率收缩）、
s149_dual_label_gate.py 裸 recall——三份独立实现形态同构（比例估计+不确定度
量化），此处收归单源。纯函数零依赖，无 LLM 无 IO。

立法语义（handoff/02 回归门禁统计口径四则的本体面）：
- agreement 陷阱：裸 percent agreement 在类不平衡下误导（S149 实锤
  agreement>0.85 与 TNR<0.2 并存），必须与 TPR/TNR/Kappa 同表输出；
- 小样本裸读数：比例估计必须带 Wilson 区间，分桶统计必须过 warming 门
  （n<TRACKED_MIN_SAMPLE 时不冒充分辨率，向基准率收缩）。
"""
from __future__ import annotations

import math

TRACKED_MIN_SAMPLE = 10
STATE_WARMING = "warming"
STATE_TRACKED = "tracked"


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """二项比例 Wilson 置信区间；n=0 退化为全开区间 (0, 1)。"""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def proportion_fmt(value: float | None, k: int, n: int) -> str:
    """比例读数带 Wilson 区间的显示形态；n=0 或 None 显影 n/a 不冒充。"""
    if value is None:
        return "n/a"
    lo, hi = wilson_ci(k, n)
    return f"{value:.3f} [{lo:.2f},{hi:.2f}]"


def laplace_rate(hits: int, total: int) -> float:
    """全局基准率（Laplace 平滑，零样本时为无偏 0.5）。"""
    return (hits + 1.0) / (total + 2.0)


def shrunk_rate(hits: int, total: int, prior_rate: float, strength: float = 8.0) -> float:
    """分桶比例的 Beta-Binomial 收缩估计：n→0 退化为先验，n→∞ 逼近经验率。"""
    return round((hits + strength * prior_rate) / (total + strength), 4)


def sample_state(n: int, min_sample: int = TRACKED_MIN_SAMPLE) -> str:
    """分桶统计的 warming 门：样本不足返回 warming，不冒充分辨率。"""
    return STATE_TRACKED if n >= min_sample else STATE_WARMING


def binary_confusion(tp: int, fn: int, tn: int, fp: int) -> dict[str, object]:
    """混淆矩阵→口径同表：TPR/TNR/agreement/Kappa 四列恒同出（立法列完整性）。

    Kappa（Cohen，1960）校正随机一致：po=observed agreement，pe=边缘乘积
    期望一致率；po=1 时定义式 0/0，按约定取 1.0（完全一致）。n=0 全 None。
    """
    n = tp + fn + tn + fp
    out: dict[str, object] = {
        "n": n, "tp": tp, "fn": fn, "tn": tn, "fp": fp,
        "tpr": None, "tnr": None, "agreement": None, "kappa": None,
    }
    if n == 0:
        return out
    tpr = tp / (tp + fn) if tp + fn else None
    tnr = tn / (tn + fp) if tn + fp else None
    agreement = (tp + tn) / n
    pe = ((tp + fp) / n) * ((tp + fn) / n) + ((tn + fn) / n) * ((tn + fp) / n)
    if pe < 1.0:
        kappa = (agreement - pe) / (1 - pe)
    else:
        kappa = 1.0
    out.update({"tpr": tpr, "tnr": tnr, "agreement": agreement, "kappa": kappa})
    return out


__all__ = [
    "TRACKED_MIN_SAMPLE",
    "STATE_WARMING",
    "STATE_TRACKED",
    "wilson_ci",
    "proportion_fmt",
    "laplace_rate",
    "shrunk_rate",
    "sample_state",
    "binary_confusion",
]
