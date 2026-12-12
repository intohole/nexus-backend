"""LLM 横切装配单源（r328）：core/probes/stream 三链共用的横切原语聚合门面.

S5 装配点单源化：计费(llm_meter)/熔断(circuit_breaker)/积分(credits)/预算(llm_budget)/
档位配置(llm_config)/报文助手(llm_helpers)/重试(llm_utils) 此前由三链各自拉线
（llm_core:7-29 / llm_probes:7-19 / llm_stream:7-17 同组 import×3），新横切原语
接入须改三处——本门面收敛为一处；仅收 ≥2 链共用件，单链专属件（run_guarded/
PromptCache/resolve_namespace 等）留原链。消费方命名空间 from-import 绑定保持
（tests monkeypatch "nexus.llm_probes._preflight" 等 8 处 patch 面零改）。
"""
from __future__ import annotations

from nexus.circuit_breaker import get_llm_circuit, llm_provider_key
from nexus.context import get_request_id
from nexus.credits import credits_gateway_handled
from nexus.logging import get_logger
from nexus.llm_budget import OutputMode, canonicalize_task_type, resolve_effective_budget
from nexus.llm_config import configure_ironman, effective_retries, resolve_app_name
from nexus.llm_helpers import (
    apply_output_discipline,
    convert_messages,
    extract_content,
    record_usage,
)
from nexus.llm_meter import charge, meter, preflight
from nexus.llm_metrics import llm_telemetry
from nexus.llm_utils import with_llm_retry

__all__ = [
    "OutputMode",
    "apply_output_discipline",
    "canonicalize_task_type",
    "charge",
    "configure_ironman",
    "convert_messages",
    "credits_gateway_handled",
    "effective_retries",
    "extract_content",
    "get_llm_circuit",
    "get_logger",
    "get_request_id",
    "llm_provider_key",
    "llm_telemetry",
    "meter",
    "preflight",
    "record_usage",
    "resolve_app_name",
    "resolve_effective_budget",
    "with_llm_retry",
]
