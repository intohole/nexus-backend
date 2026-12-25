"""通用系统提示词自进化中间件（LLM 在环，跨仓复用）。

用法：定义 PromptTarget（可进化槽 + 固定上下文 + 锚点 + 结构化探针），
再调 evolve(target, LlmClient(...))；引擎做真实 token/缓存/一致性度量 + 反思式遗传搜索 + 基因库。
"""
from __future__ import annotations

from .client import ChatResult, LlmClient
from .engine import Genome, evolve
from .models import (EvalResult, Field, Probe, PromptTarget, check_field, coverage,
                     estimate_tokens, measure, parse_json)

__all__ = ["ChatResult", "EvalResult", "Field", "Genome", "LlmClient", "Probe", "PromptTarget",
           "check_field", "coverage", "estimate_tokens", "evolve", "measure", "parse_json"]
