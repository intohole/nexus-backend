"""agent_toolkit × ironman ReAct 环集成：真实文件工具经完整 agent loop 执行（读并行/写独占/保序/落盘）。"""
from __future__ import annotations

import json

import pytest
from ironman.agents.react_agent import ReActAgent
from ironman.types import (
    AgentConfig,
    LLMRequest,
    LLMResponse,
    TokenUsage,
    ToolCall,
    ToolCallFunction,
)

from nexus.agent_toolkit import WorkspaceFS, build_workspace_registry

pytestmark = pytest.mark.asyncio


def _resp(content: str = "", tool_calls=None) -> LLMResponse:
    return LLMResponse(
        content=content, model="m", provider="demo", usage=TokenUsage(),
        tool_calls=tool_calls or [], finish_reason="stop",
    )


def _tc(name: str, args: dict[str, object], cid: str) -> ToolCall:
    return ToolCall(id=cid, function=ToolCallFunction(name=name, arguments=json.dumps(args, ensure_ascii=False)))


async def test_real_file_tools_through_react_loop(tmp_path):
    fs = WorkspaceFS(tmp_path)
    fs.write("a.txt", "alpha\n")
    fs.write("b.txt", "beta\n")
    registry = build_workspace_registry(fs)

    calls = [
        _tc("read_file", {"path": "a.txt"}, "c1"),
        _tc("read_file", {"path": "b.txt"}, "c2"),
        _tc("write_file", {"path": "c.txt", "content": "gamma\n"}, "c3"),
        _tc("read_file", {"path": "c.txt"}, "c4"),
    ]
    responses = [_resp(tool_calls=calls), _resp(content="done")]
    seen = {"n": 0}

    async def executor(request: LLMRequest) -> LLMResponse:
        index = min(seen["n"], len(responses) - 1)
        seen["n"] += 1
        return responses[index]

    agent = ReActAgent(
        name="w",
        config=AgentConfig(system_prompt="p", max_steps=2, max_observation_chars=4000),
        tools=registry,
        llm_executor=executor,
    )
    result = await agent.run("go")
    assert result.success is True
    assert (tmp_path / "c.txt").read_text(encoding="utf-8").strip() == "gamma"
    observations = [s.observation for s in result.steps if (s.action or "") in {"read_file", "write_file"}]
    assert len(observations) == 4
    assert "alpha" in observations[0] and "beta" in observations[1]
    assert "已写入" in observations[2]
    assert "gamma" in observations[3], "屏障保证写先于其后读落盘"
