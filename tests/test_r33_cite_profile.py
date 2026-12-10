"""r33 有效性闭环守底（nexus 侧）：recall_context 渲染即引用回写（fire-and-forget，
失败零影响）+ render_working_context_bounded 画像段渲染与预算装填。"""
from __future__ import annotations

import pytest

from nexus.harness_working import PROFILE_HEADER, render_working_context_bounded
from nexus.memory import recall_context


class _FakeSDK:
    def __init__(self, result: object, cite_exc: Exception | None = None) -> None:
        self._result = result
        self._cite_exc = cite_exc
        self.cite_calls: list[list[int]] = []

    async def recall_memories(self, **kwargs: object) -> object:
        return self._result

    async def cite_events(self, event_ids: list) -> dict:
        self.cite_calls.append(list(event_ids))
        if self._cite_exc is not None:
            raise self._cite_exc
        return {"cited": len(event_ids)}


_OK = {
    "memories": [
        {"content": "用户偏好简洁回答", "source_app": "nexus-agent", "created_at": "2026-12-01"},
    ],
    "event_id": 42,
}


async def _drain_tasks() -> None:
    import asyncio

    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_recall_context_cites_when_rendered() -> None:
    sdk = _FakeSDK(_OK)
    text = await recall_context("u1", "怎么配置止损", sdk=sdk, app_name="nexus-agent")
    assert "用户偏好简洁回答" in text
    await _drain_tasks()
    assert sdk.cite_calls == [[42]], "渲染成功且带 event_id → 回写 cited"


@pytest.mark.asyncio
async def test_recall_context_no_cite_without_event_id() -> None:
    sdk = _FakeSDK({"memories": _OK["memories"]})
    text = await recall_context("u1", "问", sdk=sdk, app_name="nexus-agent")
    assert text
    await _drain_tasks()
    assert sdk.cite_calls == [], "旧信封（无 event_id）不回写，形态向后兼容"


@pytest.mark.asyncio
async def test_recall_context_cite_failure_silent() -> None:
    sdk = _FakeSDK(_OK, cite_exc=RuntimeError("bee down"))
    text = await recall_context("u1", "问", sdk=sdk, app_name="nexus-agent")
    assert "用户偏好简洁回答" in text, "回写失败绝不影响注入主路径"
    await _drain_tasks()


# ---------- 渲染器画像段 ----------

def _payload(profile=None, memories=True, history=True):
    p: dict = {}
    if profile is not None:
        p["profile"] = profile
    if history:
        p["history_window"] = [{"role": "user", "content": "帮我看看最近支出"}]
    if memories:
        p["memories"] = [{"content": "用户在做投资组合分析", "source_app": "golden", "created_at": "2026-11-20"}]
    return p


def test_renderer_profile_section_rendered() -> None:
    text, readout = render_working_context_bounded(_payload(profile=[
        {"section": "preference", "content": "喜欢简洁回复"},
        {"section": "ongoing", "content": "正在准备考试"},
    ]))
    assert PROFILE_HEADER.format(count=2) in text
    assert "【preference】喜欢简洁回复" in text
    assert readout["profile_items"] == 2


def test_renderer_without_profile_unchanged() -> None:
    text_no, readout_no = render_working_context_bounded(_payload())
    assert "画像摘要" not in text_no
    assert readout_no["profile_items"] == 0


def test_renderer_profile_in_budget_order() -> None:
    tight = 300
    text, readout = render_working_context_bounded(
        _payload(profile=[{"section": "fact", "content": "在杭州工作"}]), budget_chars=tight
    )
    assert "【fact】" in text, "紧预算下画像段优先装填"
    assert readout["n_chars"] <= tight + 40, "预算账如旧律（尾标余量 ≤40）"
