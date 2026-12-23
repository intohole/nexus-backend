"""nexus.judge_runner 通用判官执行器守底：纯函数口径 + 编排骨架（并行解析/缺键重问/
证据复核/擦线重采样中位数/异族否决/阈值/降级）。零真网关——judge_group 闭包注入。"""

from __future__ import annotations

import asyncio

from nexus.judge_runner import (
    DimensionSpec,
    JudgeGroup,
    JudgeRequest,
    JudgeRubric,
    borderline,
    closest_feedback,
    evaluate_threshold,
    median_dims,
    missing_evidence,
    recheck_median,
    run_groups,
    run_judge,
)

_RUBRIC = JudgeRubric(
    dimensions=(DimensionSpec("a"), DimensionSpec("b"), DimensionSpec("c")),
    groups=(JudgeGroup("g1", ("a", "b")), JudgeGroup("g2", ("c",))),
    pass_total=4,
)


def _run(coro):
    return asyncio.run(coro)


def _scripted(script: dict[str, list[object]], calls: list[str]):
    async def judge_group(req: JudgeRequest) -> object:
        calls.append(req.group.name)
        queue = script[req.group.name]
        action = queue.pop(0)
        if isinstance(action, Exception):
            raise action
        return action

    return judge_group


class TestPureHelpers:
    def test_median_dims(self) -> None:
        samples = [{"a": 1, "b": 2}, {"a": 2, "b": 2}, {"a": 1, "b": 1}]
        assert median_dims(samples) == {"a": 1, "b": 2}

    def test_closest_feedback(self) -> None:
        samples = [({"a": 1, "b": 2}, ["near"]), ({"a": 2, "b": 2}, ["far"])]
        assert closest_feedback(samples, {"a": 1, "b": 2}) == ["near"]

    def test_missing_evidence_scope_and_alias(self) -> None:
        aliases = {"a": ("a", "甲")}
        assert missing_evidence({"a": 1, "b": 2}, ["整体还行"], ("a", "b"), aliases=aliases) == ["a"]
        assert missing_evidence({"a": 1}, ["[甲] 有证据"], ("a",), aliases=aliases) == []
        assert missing_evidence({"b": 1}, ["整体还行"], ("a",), aliases=aliases) == []

    def test_borderline_band_and_gate(self) -> None:
        assert borderline({"a": 1}, 7) is False
        assert borderline({"a": 1}, 9) is True
        assert borderline({"a": 2, "b": 2}, 14, gate_dims=("a",)) is False
        assert borderline({"a": 1, "b": 2}, 13, gate_dims=("a",)) is True

    def test_evaluate_threshold(self) -> None:
        rubric = JudgeRubric(
            dimensions=(DimensionSpec("a", gate_need=2), DimensionSpec("b")),
            groups=(JudgeGroup("g", ("a", "b")),),
            pass_total=3,
        )
        assert evaluate_threshold({"a": 2, "b": 1}, rubric) is True
        assert evaluate_threshold({"a": 1, "b": 2}, rubric) is False
        assert evaluate_threshold({"a": 2}, rubric) is False


class TestRecheckMedian:
    def test_recheck_runs_extra_samples_and_medians(self) -> None:
        calls: list[float] = []

        async def run(temp: float = 0.0):
            calls.append(temp)
            if len(calls) == 1:
                return {"a": 1, "b": 8}, ["first"], ""
            return {"a": 2, "b": 8}, ["retry"], ""

        dims, _feedback, error = _run(
            recheck_median(run, enabled=True, samples=2, low=8, high=10, gate_dims=("a",))
        )
        assert error == ""
        assert calls == [0.0, 0.7, 0.7]
        assert dims["a"] == 2

    def test_recheck_skipped_when_not_borderline(self) -> None:
        calls: list[float] = []

        async def run(temp: float = 0.0):
            calls.append(temp)
            return {"a": 0, "b": 1}, ["low"], ""

        _run(recheck_median(run, enabled=True, samples=2, low=8, high=10))
        assert calls == [0.0]

    def test_recheck_passes_error_through(self) -> None:
        async def run(temp: float = 0.0):
            return {}, [], "boom"

        dims, _feedback, error = _run(recheck_median(run, enabled=True))
        assert dims == {} and error == "boom"


class TestRunGroups:
    def test_happy_merges_groups_and_caps_feedback(self) -> None:
        calls: list[str] = []
        judge = _scripted({
            "g1": [{"a": 2, "b": 1, "feedback": ["f1", "x", 5]}],
            "g2": [{"c": 2, "feedback": ["f2"]}],
        }, calls)
        dims, feedback, error = _run(run_groups(_RUBRIC, judge, max_feedback=8))
        assert error == ""
        assert dims == {"a": 2, "b": 1, "c": 2}
        assert feedback == ["f1", "x", "f2"]
        assert sorted(calls) == ["g1", "g2"]

    def test_missing_key_reasks_once_then_recovers(self) -> None:
        calls: list[str] = []
        judge = _scripted({
            "g1": [{"a": 2, "feedback": []}, {"a": 2, "b": 2, "feedback": []}],
            "g2": [{"c": 2, "feedback": []}],
        }, calls)
        dims, _feedback, error = _run(run_groups(_RUBRIC, judge))
        assert error == "" and dims["b"] == 2
        assert calls.count("g1") == 2

    def test_missing_key_honest_fail_after_retry(self) -> None:
        calls: list[str] = []
        judge = _scripted({
            "g1": [{"a": 2, "feedback": []}, {"a": 2, "feedback": []}],
            "g2": [{"c": 2, "feedback": []}],
        }, calls)
        _dims, _feedback, error = _run(run_groups(_RUBRIC, judge))
        assert "缺键或越界" in error and "[g1]" in error

    def test_group_exception_marks_failure(self) -> None:
        calls: list[str] = []
        judge = _scripted({
            "g1": [RuntimeError("gateway down")],
            "g2": [{"c": 2, "feedback": []}],
        }, calls)
        _dims, _feedback, error = _run(run_groups(_RUBRIC, judge))
        assert "[g1]" in error and "评审失败" in error

    def test_evidence_reask_when_gate_dim_unproven(self) -> None:
        calls: list[str] = []
        judge = _scripted({
            "g1": [
                {"a": 1, "b": 2, "feedback": ["整体还行"]},
                {"a": 1, "b": 2, "feedback": ["[a] 输入后无反馈"]},
            ],
            "g2": [{"c": 2, "feedback": []}],
        }, calls)
        _dims, feedback, error = _run(
            run_groups(_RUBRIC, judge, evidence_aliases={"a": ("a",)}, evidence_scope=("a",))
        )
        assert error == ""
        assert calls.count("g1") == 2
        assert "[a] 输入后无反馈" in feedback


class TestRunJudge:
    def test_passes_and_reports_threshold(self) -> None:
        judge = _scripted({
            "g1": [{"a": 2, "b": 2, "feedback": []}],
            "g2": [{"c": 2, "feedback": []}],
        }, [])
        result = _run(run_judge(_RUBRIC, judge, judge_model="glm-4.5-air"))
        assert result.review_failed is False
        assert result.total == 6 and result.max_total == 6
        assert result.passed is True
        assert result.judge_model == "glm-4.5-air"

    def test_degrade_on_group_error(self) -> None:
        judge = _scripted({
            "g1": [RuntimeError("down")],
            "g2": [{"c": 2, "feedback": []}],
        }, [])
        result = _run(run_judge(_RUBRIC, judge))
        assert result.review_failed is True
        assert result.fail_kind == "supply_broken"

    def test_cross_veto_blocks_pass(self) -> None:
        judge = _scripted({
            "g1": [{"a": 2, "b": 2, "feedback": []}],
            "g2": [{"c": 2, "feedback": []}],
        }, [])

        async def cross_check(dims, total, run_all):
            return ("a",)

        result = _run(run_judge(_RUBRIC, judge, cross_check=cross_check))
        assert result.cross_veto == ("a",)
        assert result.passed is False

    def test_pass_fn_override(self) -> None:
        judge = _scripted({
            "g1": [{"a": 2, "b": 2, "feedback": []}],
            "g2": [{"c": 2, "feedback": []}],
        }, [])
        result = _run(run_judge(_RUBRIC, judge, pass_fn=lambda dims, total: False))
        assert result.passed is False
