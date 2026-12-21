"""nexus.judge_health 通用判官维度健康原语守底（r204 自 arcade r202/r203 移植）。

纯函数零 LLM：直方图计数、退化维度方向标签、区分度镜头与通过-失败均值差。
"""
from __future__ import annotations

from nexus.judge_health import (
    degenerate_dimensions,
    dimension_discrimination,
    dimension_histogram,
)

_DIMS = ("playability", "clarity", "controls", "difficulty", "completeness", "depth", "polish")


def test_dimension_histogram_counts_per_value() -> None:
    rows = [
        {"playability": 2, "polish": 1},
        {"playability": 2, "polish": 0},
        {"playability": 1, "polish": 1},
    ]
    hist = dimension_histogram(rows, _DIMS)
    assert hist["playability"] == {1: 1, 2: 2}
    assert hist["polish"] == {0: 1, 1: 2}
    assert hist["controls"] == {}


def test_histogram_skips_bool_and_non_int() -> None:
    hist = dimension_histogram(
        [{"polish": True}, {"polish": 1.5}, {"polish": "2"}, {"polish": 2}],
        ("polish",),
    )
    assert hist["polish"] == {2: 1}


def test_constant_dimension_flagged() -> None:
    flags = degenerate_dimensions({"polish": {2: 20}})
    assert flags and flags[0]["dim"] == "polish"
    assert flags[0]["reason"] == "恒定"


def test_constant_at_one_flagged() -> None:
    flags = degenerate_dimensions({"clarity": {1: 30}})
    assert flags and flags[0]["dominant"] == 1


def test_near_constant_full_marks_flagged() -> None:
    flags = degenerate_dimensions({"depth": {2: 19, 1: 1}})
    assert flags and flags[0]["reason"] == "近恒定满分"


def test_mid_skew_degenerate_flagged() -> None:
    flags = degenerate_dimensions({"polish": {0: 3, 1: 29, 2: 1}})
    assert flags and flags[0]["dim"] == "polish"
    assert flags[0]["dominant"] == 1
    assert "偏置" in str(flags[0]["reason"])


def test_near_floor_degenerate_flagged() -> None:
    flags = degenerate_dimensions({"difficulty": {0: 18, 1: 2}})
    assert flags and flags[0]["reason"] == "近恒定零分"


def test_varied_dimension_not_flagged() -> None:
    assert degenerate_dimensions({"difficulty": {0: 4, 1: 8, 2: 6}}) == []
    assert degenerate_dimensions({"controls": {1: 10, 2: 8}}) == []


def test_below_min_samples_skipped() -> None:
    assert degenerate_dimensions({"polish": {2: 3}}) == []


def test_custom_thresholds_and_max_score() -> None:
    flags = degenerate_dimensions(
        {"arch": {3: 9, 2: 1}}, min_samples=8, dominant_share=0.95, max_score=3)
    assert flags == []
    flagged = degenerate_dimensions(
        {"arch": {3: 19, 2: 1}}, min_samples=8, dominant_share=0.95, max_score=3)
    assert flagged and flagged[0]["reason"] == "近恒定满分"


def test_discrimination_flag_dead_dim_and_separate_live_dim() -> None:
    rows: list[dict[str, object]] = []
    for index in range(12):
        rows.append({"polish": 1, "_failed": index % 4 == 3})
        rows.append({"depth": 1 if index % 2 else 2, "_failed": index % 4 == 3})
    disc = dimension_discrimination(rows, ("polish", "depth"))
    assert disc["polish"]["flat"] is True
    assert disc["polish"]["mean"] == 1.0 and disc["polish"]["var"] == 0.0
    assert disc["depth"]["flat"] is False
    assert disc["depth"]["distinct"] == 2


def test_discrimination_pass_fail_delta() -> None:
    rows = [{"polish": 2, "_failed": False}, {"polish": 2, "_failed": False},
            {"polish": 0, "_failed": True}, {"polish": 0, "_failed": True}] * 3
    disc = dimension_discrimination(rows, ("polish",))
    assert disc["polish"]["mean_pass"] == 2.0
    assert disc["polish"]["mean_fail"] == 0.0
    assert disc["polish"]["delta"] == 2.0


def test_discrimination_without_failed_marker_delta_none() -> None:
    disc = dimension_discrimination([{"polish": 1}, {"polish": 2}], ("polish",))
    assert disc["polish"]["delta"] is None
    assert disc["polish"]["mean_fail"] is None
    assert disc["polish"]["mean_pass"] == 1.5
