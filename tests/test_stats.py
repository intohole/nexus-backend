"""nexus.stats 统计口径单源守底（r145 EE2 立法三件）。

守恒锚=直替前三份实现的真实数值（goldenStock calibration.py / arcade
s149_score.py 原实现逐位一致）；prove-red 锚=口径列完整性（列被删即红）。
"""
from __future__ import annotations

import pytest

from nexus.stats import (
    binary_confusion,
    laplace_rate,
    proportion_fmt,
    sample_state,
    shrunk_rate,
    wilson_ci,
)

TRACKED_MIN_SAMPLE = 10


class TestWilsonCI:
    def test_normal_center_narrowing(self) -> None:
        lo, hi = wilson_ci(80, 100)
        assert lo < 0.8 < hi
        assert (hi - lo) < 0.2

    def test_k_zero_interval_touches_zero(self) -> None:
        lo, hi = wilson_ci(0, 10)
        assert lo == 0.0
        assert 0 < hi < 0.4

    def test_n_zero_wide_open(self) -> None:
        assert wilson_ci(0, 0) == (0.0, 1.0)

    def test_monotonic_in_k(self) -> None:
        lo10, _ = wilson_ci(1, 10)
        lo90, _ = wilson_ci(9, 10)
        assert lo90 > lo10


class TestGoldenStockConservation:
    """goldenStock calibration.py 直替守恒：数值逐位一致（round 4 语义）。"""

    def test_shrunk_rate_matches_legacy(self) -> None:
        assert shrunk_rate(3, 5, 0.5, 8.0) == round((3 + 8.0 * 0.5) / (5 + 8.0), 4)
        assert shrunk_rate(3, 5, 0.5, 8.0) == 0.5385
        assert shrunk_rate(0, 0, 0.5) == round((0 + 8.0 * 0.5) / 8.0, 4)

    def test_laplace_rate_matches_legacy(self) -> None:
        assert laplace_rate(0, 0) == 0.5
        assert laplace_rate(3, 5) == (3 + 1.0) / (5 + 2.0)

    def test_sample_state_warming_gate(self) -> None:
        assert sample_state(9, TRACKED_MIN_SAMPLE) == "warming"
        assert sample_state(10, TRACKED_MIN_SAMPLE) == "tracked"


class TestProportionFmt:
    def test_formats_with_interval(self) -> None:
        s = proportion_fmt(0.8, 80, 100)
        assert s.startswith("0.800")
        assert "[" in s and "]" in s

    def test_none_value_renders_na(self) -> None:
        assert proportion_fmt(None, 0, 0) == "n/a"


class TestBinaryConfusion:
    def test_full_columns_present(self) -> None:
        """prove-red 锚：agreement 必须与 tpr/tnr/kappa 同表输出（EE2 立法则 1）。"""
        out = binary_confusion(tp=10, fn=2, tn=70, fp=18)
        for key in ("n", "tp", "fn", "tn", "fp", "tpr", "tnr", "agreement", "kappa"):
            assert key in out, f"口径列 {key} 缺失=裸 agreement 回潮"

    def test_imbalance_trap_visible(self) -> None:
        """S149 实锤形态：正例占绝对多数时 agreement 好看但 F 局漏杀——同表可见。"""
        out = binary_confusion(tp=94, fn=0, tn=1, fp=5)
        assert out["agreement"] > 0.85
        assert out["tpr"] == 1.0
        assert out["tnr"] < 0.2

    def test_cohen_kappa_value(self) -> None:
        out = binary_confusion(tp=10, fn=2, tn=70, fp=18)
        n = 100
        po = 80 / n
        pe = (28 / n) * (12 / n) + (72 / n) * (88 / n)
        assert out["kappa"] == pytest.approx((po - pe) / (1 - pe), abs=1e-9)

    def test_zero_n_no_crash(self) -> None:
        out = binary_confusion(tp=0, fn=0, tn=0, fp=0)
        assert out["n"] == 0
        assert out["tpr"] is None
        assert out["kappa"] is None

    def test_perfect_agreement_kappa_handles_one(self) -> None:
        out = binary_confusion(tp=10, fn=0, tn=90, fp=0)
        assert out["agreement"] == 1.0
        assert out["kappa"] == 1.0
