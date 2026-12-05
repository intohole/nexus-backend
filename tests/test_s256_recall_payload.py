"""S256 B1 首接解耦原语守底：recall_payload（召回+分型直返 payload）+render_recall（渲染半段）
+recall_context 组合等价（签名/日志/行为三不变）。

解耦目的：nexus-agent 旗开态需要原始 payload 交 SDK build_memory_user_tail 渲染单源
（supersede 头+fence 契约 7），旗关态走 recall_context 组合（行为逐字节等价）。
"""
from __future__ import annotations

import pytest

from nexus.memory import recall_context, recall_payload, render_recall


class _FakeSDK:
    def __init__(self, result: object, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc
        self.calls: list[dict] = []

    async def recall_memories(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self._exc is not None:
            raise self._exc
        return self._result


_OK = {
    "memories": [
        {"content": "用户偏好简洁回答", "source_app": "nexus-agent", "created_at": "2026-12-01"},
        {"content": "用户在做投资组合分析", "source_app": "golden", "created_at": "2026-11-20"},
    ],
}


@pytest.mark.asyncio
async def test_recall_payload_success_returns_envelope() -> None:
    sdk = _FakeSDK(_OK)
    payload = await recall_payload("u1", "怎么配置止损", sdk=sdk, app_name="nexus-agent")
    assert payload == _OK
    assert sdk.calls[0]["user_id"] == "u1"
    assert sdk.calls[0]["top_k"] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs,result",
    [
        ({}, _OK),  # guest
        ({"content": ""}, _OK),  # 空 content
        ({"user_id": "u1"}, "not-a-dict"),  # 载荷非 dict
        ({"user_id": "u1"}, {"unavailable": True, "message": "down"}),  # 不可用
        ({"user_id": "u1"}, {"success": False, "message": "boom"}),  # 失败信封
        ({"user_id": "u1"}, {"memories": [], "empty_reason": "no_scope"}),  # 空结果
    ],
)
async def test_recall_payload_failure_forms_return_empty_dict(kwargs: dict, result: object) -> None:
    user_id = kwargs.get("user_id", "guest")
    content = kwargs.get("content", "问题")
    payload = await recall_payload(user_id, content, sdk=_FakeSDK(result))
    assert payload == {}


@pytest.mark.asyncio
async def test_recall_payload_sdk_exception_return_empty_dict() -> None:
    payload = await recall_payload("u1", "问题", sdk=_FakeSDK(None, exc=RuntimeError("net")))
    assert payload == {}


@pytest.mark.asyncio
async def test_recall_payload_without_recall_method_return_empty_dict() -> None:
    class _NoRecall:
        pass

    payload = await recall_payload("u1", "问题", sdk=_NoRecall())
    assert payload == {}


@pytest.mark.asyncio
async def test_render_recall_empty_payload_empty_string() -> None:
    assert await render_recall({}) == ""
    assert await render_recall({"memories": []}) == ""


@pytest.mark.asyncio
async def test_render_recall_fenced_text() -> None:
    text = await render_recall(_OK, self_app="nexus-agent")
    assert "<memory_context" in text
    assert "用户偏好简洁回答" in text
    assert "golden" in text  # 跨应用来源标注（self_app 同源不标注）


@pytest.mark.asyncio
async def test_recall_context_combination_equivalent() -> None:
    """组合等价：recall_context(user_id, content, sdk=...) == render_recall(recall_payload(...))。"""
    sdk_a = _FakeSDK(_OK)
    via_context = await recall_context("u1", "怎么配置止损", sdk=sdk_a, app_name="nexus-agent", self_app="nexus-agent")
    sdk_b = _FakeSDK(_OK)
    payload = await recall_payload("u1", "怎么配置止损", sdk=sdk_b, app_name="nexus-agent")
    via_parts = await render_recall(payload, self_app="nexus-agent")
    assert via_context == via_parts
    assert via_context  # 非空（真信封）
