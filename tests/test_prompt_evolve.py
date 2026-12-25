"""nexus.prompt_evolve 中间件确定性单测：指标/字段判分/目标装配/锚点覆盖，全程零网络。"""
from __future__ import annotations

from nexus.prompt_evolve import (Field, PromptTarget, check_field, coverage, estimate_tokens)


def test_estimate_tokens_cjk_and_ascii() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好世界") == 4
    assert estimate_tokens("abcd") == 1


def test_coverage() -> None:
    assert coverage("含 A 和 B", ("A", "B")) == 1.0
    assert coverage("只有 A", ("A", "B")) == 0.5
    assert coverage("任意", ()) == 1.0


def test_check_field_kinds() -> None:
    data = {"n": "8000", "flag": False, "z": "Z 轴向上", "t": "顶层扁平键"}
    assert check_field(Field("n", "int_eq", 8000), data)
    assert not check_field(Field("n", "int_eq", 14000), data)
    assert check_field(Field("flag", "bool_false"), data)
    assert check_field(Field("z", "contains", "上"), data)
    assert check_field(Field("t", "contains_any", ["扁平", "数值"]), data)
    assert not check_field(Field("missing", "contains", "x"), data)


def test_target_assemble_and_coverage() -> None:
    target = PromptTarget(name="t", slots={"a": "甲A", "b": "乙B"}, fixed="尾巴C", anchors=("A", "B", "C"))
    assert target.assemble() == "甲A乙B尾巴C"
    assert coverage(target.assemble(), target.anchors) == 1.0
    assert target.slot_order == ["a", "b"]
