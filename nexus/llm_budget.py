"""LLM 输出预算：按任务类型解析 token 预算与输出模式。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from nexus.logging import get_logger


class OutputMode(str, Enum):
    DEFAULT = "default"
    CONCISE = "concise"
    JSON = "json"
    PROSE = "prose"


@dataclass(frozen=True)
class TaskBudget:
    max_tokens: int
    temperature: Optional[float] = None
    output_mode: OutputMode = OutputMode.CONCISE
    thinking: Optional[bool] = None
    thinking_budget: Optional[int] = None


PROSE_HINT = (
    "这是创作任务：请输出完整作品，正文充实、有细节、有层次，结尾完整不悬空，"
    "不要截断、不要为节省篇幅而简化内容或草草收尾。"
)

DEFAULT_THINKING_BUDGET = 8192

# 默认对话温度单源（三消费面：llm_core._prepare_call 末级兜底 /
# resolve_effective_budget 档位无温度兜底 / resilient_ask 签名默认）。
# env 为启动级覆盖（import 时读一次，改后重启生效）；探针基线不消费此键。
DEFAULT_TEMPERATURE: float = float(
    os.environ.get("NEXUS_LLM_DEFAULT_TEMPERATURE", "0.7")
)

TASK_BUDGETS: dict[str, TaskBudget] = {
    "chat": TaskBudget(max_tokens=512, output_mode=OutputMode.CONCISE, thinking=False),
    "assistant": TaskBudget(max_tokens=512, output_mode=OutputMode.CONCISE, thinking=False),
    "extract": TaskBudget(max_tokens=300, temperature=0.2, output_mode=OutputMode.JSON, thinking=False),
    "extraction": TaskBudget(max_tokens=3000, temperature=0.2, output_mode=OutputMode.JSON, thinking=False),
    "classify": TaskBudget(max_tokens=200, temperature=0.2, output_mode=OutputMode.JSON, thinking=False),
    "intent": TaskBudget(max_tokens=200, temperature=0.2, output_mode=OutputMode.JSON, thinking=False),
    "summarize": TaskBudget(max_tokens=800, temperature=0.3, output_mode=OutputMode.CONCISE, thinking=False),
    "analyze": TaskBudget(max_tokens=1200, temperature=0.3, output_mode=OutputMode.DEFAULT, thinking=False),
    "evaluation": TaskBudget(max_tokens=2000, temperature=0.2, output_mode=OutputMode.JSON, thinking=False),
    "code": TaskBudget(max_tokens=1500, temperature=0.3, output_mode=OutputMode.DEFAULT, thinking=False),
    "creative": TaskBudget(max_tokens=8000, temperature=0.85, output_mode=OutputMode.PROSE,
                           thinking=True, thinking_budget=6000),
    "writing": TaskBudget(max_tokens=8000, temperature=0.8, output_mode=OutputMode.PROSE,
                          thinking=True, thinking_budget=6000),
    "article": TaskBudget(max_tokens=6000, temperature=0.8, output_mode=OutputMode.PROSE,
                          thinking=True, thinking_budget=4000),
    "report": TaskBudget(max_tokens=4000, temperature=0.3, output_mode=OutputMode.DEFAULT,
                         thinking=True, thinking_budget=2500),
    "research": TaskBudget(max_tokens=2000, temperature=0.3, output_mode=OutputMode.DEFAULT, thinking=False),
    "ppt": TaskBudget(max_tokens=3000, temperature=0.4, output_mode=OutputMode.JSON, thinking=False),
    "three_d_write": TaskBudget(
        max_tokens=int(os.environ.get("NEXUS_THREE_D_WRITE_MAX_TOKENS") or 64000),
        temperature=0.4, output_mode=OutputMode.DEFAULT, thinking=False,
    ),
}

def resolve_effective_budget(
    task_type: Optional[str],
    max_tokens: Optional[int],
    temperature: Optional[float],
    output_mode: Optional[OutputMode],
    enable_thinking: Optional[bool] = None,
    thinking_budget: Optional[int] = None,
) -> tuple[Optional[int], float, Optional[OutputMode], Optional[bool], Optional[int]]:
    """任务预算与显式参数叠加：显式传参优先，未传参回退任务预算档位。

    thinking 档位语义：机械结构化/小预算/危险邻域档显式 False（GLM 思考吃
    max_tokens，1024~2048 邻域不触发网关 guard 但厂商默认开思考会挤空 content）；
    大预算创作/报告档显式 True+预算封顶（跨 vendor 一致开思考，qwen/volc
    vendor 默认关的释放面）。显式传参恒优先；无档位返回 None 透传网关兜底链。
    """
    if not task_type:
        return max_tokens, temperature, output_mode, enable_thinking, thinking_budget
    budget = TASK_BUDGETS.get(task_type)
    if budget is None:
        return max_tokens, temperature, output_mode, enable_thinking, thinking_budget
    resolved_max = max_tokens if max_tokens is not None else budget.max_tokens
    resolved_temp = temperature if temperature is not None else (
        budget.temperature if budget.temperature is not None else DEFAULT_TEMPERATURE
    )
    resolved_mode = output_mode if output_mode is not None else budget.output_mode
    resolved_thinking = enable_thinking if enable_thinking is not None else budget.thinking
    resolved_thinking_budget = (thinking_budget if thinking_budget is not None
                                else budget.thinking_budget)
    return resolved_max, resolved_temp, resolved_mode, resolved_thinking, resolved_thinking_budget


TASK_ALIASES: dict[str, str] = {
    "eval": "evaluation",
    # lyra 检索判定族（r199 意图路由贯通）：rerank=相关度排序抽取、eval_batch=
    # entailment 批量判定——归 canonical 档后网关 THINKING_DISABLED/意图守卫全链生效
    "rerank": "extraction",
    "eval_batch": "evaluation",
    # resumeAI 语音面试复盘报告（r45，唯一生产消费者）：结构化抽取语义归
    # extraction 族（mt 3000 容量+二供路由；evaluation 判官线不插二供不适配），
    # 归档后网关 THINKING_DISABLED/意图守卫全链生效。原中性态下 r40 调用点
    # 直传 max_tokens 无通道（包装层/nexus extract 均无此形参）=TypeError
    # 生产死链 14 天。
    "interview_report": "extraction",
    # threeD 双通道（一句话→3D）：classify 单跳三分类归 classify 族；
    # write=自包含 three.js HTML 大输出独立档（12000 字符帽 ≈ max_tokens 8000）
    "three_d_classify": "classify",
}

TASK_NEUTRAL_VALUES: frozenset[str] = frozenset({
    "counter", "binary", "word", "vision", "promo", "generation", "timer",
    "checkin", "simple", "qa", "text", "polish", "embedding", "diet",
    "video_blueprint", "recite", "page", "json_mode",
    "feedback_triage", "feedback_draft", "daily", "complex",
    "character_match", "business_custom", "bugfix",
    # yiwei 内容链结构化任务：全链显式传参（temp/max_tokens），只求归桶消告警；
    # 不挂 creative 档——PROSE+thinking 会挤空小预算 JSON 输出（llm_budget 雷区注释）。
    "creation",
    # smartCode agent 规划族（planner/architect/spec_writer，r104）：归桶消告警；
    # 不挂档（调用面显式 max_tokens 自管），网关 TASK_TYPE_PREFERRED_PROVIDERS["reasoning"]
    # 意图路由键保留生效。
    "reasoning",
    # 平台探针档（r151 D1 收口，终审 R6 措辞降格）：nexus/llm_probes.py 探针链
    # task_type=probe 直传，原不在 canonical 词表=每次探针走 unregistered warning
    # 路径；本行登记兑现「canonical 已声明/可见」半句。probe 为中性档无 TaskBudget
    # （thinking=False 声明载体=预算档字段，probe 不挂档）——网关
    # THINKING_DISABLED 含 probe（provider_constants.py:361）是 probe 思考关档的
    # 唯一执法点；网关注释「nexus 已声明 thinking=False」对 probe 半句失真=登记
    # promptManager 措辞残粒（r151 台账）。
    "probe",
})

TASK_KNOWN_VALUES: frozenset[str] = (
    frozenset(TASK_BUDGETS) | frozenset(TASK_ALIASES) | TASK_NEUTRAL_VALUES
)


def _refresh_known_values() -> None:
    global TASK_KNOWN_VALUES
    TASK_KNOWN_VALUES = (
        frozenset(TASK_BUDGETS) | frozenset(TASK_ALIASES) | TASK_NEUTRAL_VALUES
    )


def register_task_budget(task_type: str, budget: TaskBudget) -> None:
    TASK_BUDGETS[task_type] = budget
    _refresh_known_values()


def register_task_alias(alias: str, target: str) -> None:
    TASK_ALIASES[alias] = target
    _refresh_known_values()


def register_task_type_neutral(task_type: str) -> None:
    global TASK_NEUTRAL_VALUES
    TASK_NEUTRAL_VALUES = TASK_NEUTRAL_VALUES | {task_type}
    _refresh_known_values()


_task_type_warned: set[str] = set()


def canonicalize_task_type(task_type: Optional[str]) -> Optional[str]:
    """近义键归一并告警未登记值：eval→evaluation（extraction 自 r92 起为独立档，
    不再归并 extract），白名单外仅告警不拦截。"""
    logger = get_logger("nexus.llm")
    if not task_type:
        return task_type
    canonical: str = TASK_ALIASES.get(task_type, task_type)
    if canonical not in TASK_KNOWN_VALUES and canonical not in _task_type_warned:
        _task_type_warned.add(canonical)
        logger.warning(
            "unregistered task_type '%s' (no budget tier, split bucket); "
            "register alias or neutral value in llm_budget",
            canonical,
        )
    return canonical


__all__ = [
    "DEFAULT_TEMPERATURE",
    "OutputMode",
    "TaskBudget",
    "PROSE_HINT",
    "DEFAULT_THINKING_BUDGET",
    "TASK_BUDGETS",
    "TASK_ALIASES",
    "TASK_NEUTRAL_VALUES",
    "TASK_KNOWN_VALUES",
    "resolve_effective_budget",
    "canonicalize_task_type",
    "register_task_budget",
    "register_task_alias",
    "register_task_type_neutral",
]
