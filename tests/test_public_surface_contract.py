"""下游直连子模块公开面契约（r352）：删名/改名即红，防静默漂移。

包根 _REEXPORTS 金集由 test_init_reexport_progressive 守；本测试守「不经包根、直连 import」的
子模块面（storage / llm_trace / usage_ledger / llm_budget / judge / vision / skills / media_store …）。
只断言「必需名仍在且可取」（子集），不钉死全集——新增公开名不破坏契约，删/改才破坏。
"""

from __future__ import annotations

import importlib

import pytest

_CONTRACT: dict[str, list[str]] = {
    "nexus.storage": ["atomic_write_text", "atomic_write_bytes", "read_jsonl", "write_jsonl"],
    "nexus.llm_trace": [
        "configure", "record", "tail_lines", "read_traces", "sweep", "sweep_async",
        "set_scope", "trace_scope", "set_attempt", "set_stage", "trace_stage", "image_meta",
    ],
    "nexus.usage_ledger": [
        "record_usage", "record_usage_bills", "record_usage_error", "usage_day", "usage_heartbeat",
    ],
    "nexus.llm_budget": ["TASK_BUDGETS", "resolve_effective_budget", "canonicalize_task_type"],
    "nexus.judge": ["resolve_judge_model"],
    "nexus.judge_health": ["dimension_histogram", "degenerate_dimensions", "dimension_discrimination"],
    "nexus.media_store": ["get_data_url", "offload_data_urls", "put_data_url"],
    "nexus.file_lifecycle": ["FileFace", "quota_check"],
    "nexus.vision": ["VisionService", "get_vision_service", "to_data_url"],
    "nexus.skills": ["SkillRegistry", "SkillDirSpec", "scan_skill_dir", "security_gate"],
}


@pytest.mark.parametrize("module,names", sorted(_CONTRACT.items()))
def test_public_surface_contract(module: str, names: list[str]) -> None:
    mod = importlib.import_module(module)
    exported = set(getattr(mod, "__all__", []) or [n for n in dir(mod) if not n.startswith("_")])
    missing = [n for n in names if n not in exported or not hasattr(mod, n)]
    assert not missing, (
        f"{module} 公开面契约漂移（缺失/改名）: {missing}——下游直连依赖，删面须走两仪协议并同步本快照"
    )
