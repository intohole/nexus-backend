"""façade approver 通道守底（S284）：spawn 三入口 approver 注入+fail-closed 复刻+门通电。"""
from __future__ import annotations

from pathlib import Path

import pytest
from ironman.agents.approval import ApprovalDecision, approval_resume_prompt, run_approval_gate
from ironman.errors import ConfigError
from ironman.types import LLMRequest, LLMResponse, TokenUsage

from nexus.agent_harness import HarnessProfile, build_agent_harness


class _Executor:
    async def __call__(self, request: LLMRequest) -> LLMResponse:
        last = request.messages[-1].content
        return LLMResponse(
            content=str(last),
            model="test-model",
            usage=TokenUsage(prompt_tokens=3, completion_tokens=3, total_tokens=6),
        )


class _DenyApprover:
    async def approve_tool(self, tool_name: str, tool_input: str) -> ApprovalDecision:
        return ApprovalDecision(approved=False, reason="测试拒绝")


class _PendingApprover:
    async def approve_tool(self, tool_name: str, tool_input: str) -> ApprovalDecision:
        return ApprovalDecision(approved=None)


class _AllowApprover:
    async def approve_tool(self, tool_name: str, tool_input: str) -> ApprovalDecision:
        return ApprovalDecision(approved=True)


async def _tool_handler() -> str:
    return "ok"


def _profile(tmp_path: Path) -> HarnessProfile:
    from ironman.tools.function_tool import FunctionTool

    profile = HarnessProfile(app_name="demo", model="test-model")
    profile.tools.register(FunctionTool(name="write_file", description="写文件", handler=_tool_handler))
    profile.tools.register(FunctionTool(name="read_file", description="读文件", handler=_tool_handler))
    return profile


@pytest.mark.anyio
async def test_spawn_react_wires_approver(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    agent = await harness.spawn_react(
        name="a",
        config_overrides={"require_approval": ["write_*"]},
        approver=_AllowApprover(),
    )
    assert agent._approver is not None
    assert tuple(agent._require_approval) == ("write_*",)


@pytest.mark.anyio
async def test_spawn_react_fail_closed_without_approver(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    with pytest.raises(ConfigError):
        await harness.spawn_react(name="a", config_overrides={"require_approval": ["write_*"]})


@pytest.mark.anyio
async def test_spawn_chat_and_super_wires_approver(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    chat_agent = await harness.spawn_chat(
        name="c",
        config_overrides={"require_approval": ["write_file"]},
        approver=_DenyApprover(),
    )
    assert chat_agent._approver is not None
    super_agent = await harness.spawn_super(
        name="s",
        config_overrides={"require_approval": ["write_file"]},
        approver=_DenyApprover(),
    )
    assert super_agent._approver is not None


@pytest.mark.anyio
async def test_spawn_react_approver_without_policy_ok(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    agent = await harness.spawn_react(name="a", approver=_AllowApprover())
    assert agent._approver is not None
    assert not agent._require_approval


@pytest.mark.anyio
async def test_gate_deny_produces_observation(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    agent = await harness.spawn_react(
        name="a",
        config_overrides={"require_approval": ["write_*"]},
        approver=_DenyApprover(),
    )
    observation, rewritten = await run_approval_gate(agent, "write_file", "{}", "call-1", sink_active=False)
    assert observation is not None and rewritten is None
    assert "denied" in observation and "测试拒绝" in observation


@pytest.mark.anyio
async def test_gate_allow_passes_through(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    agent = await harness.spawn_react(
        name="a",
        config_overrides={"require_approval": ["write_*"]},
        approver=_AllowApprover(),
    )
    observation, rewritten = await run_approval_gate(agent, "write_file", "{}", "call-1", sink_active=False)
    assert observation is None and rewritten is None
    observation2, _ = await run_approval_gate(agent, "read_file", "{}", "call-2", sink_active=False)
    assert observation2 is None


@pytest.mark.anyio
async def test_gate_pending_and_resume_prompt(tmp_path: Path):
    harness = build_agent_harness(_profile(tmp_path), llm_executor=_Executor())
    agent = await harness.spawn_react(
        name="a",
        config_overrides={"require_approval": ["write_*"]},
        approver=_PendingApprover(),
    )
    observation, _ = await run_approval_gate(agent, "write_file", '{"path": "x"}', "call-1", sink_active=False)
    assert observation is not None and "awaiting" in observation
    pending = list(agent._tool_pending_slot.values())
    assert len(pending) == 1 and pending[0].tool_call_id == "call-1"
    resume = approval_resume_prompt(pending, {"call-1": ApprovalDecision(approved=True)})
    assert "已批准" in resume and "call-1" in resume
