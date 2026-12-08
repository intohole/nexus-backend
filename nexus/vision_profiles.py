"""视觉任务档位：把业务语义 profile 映射为 detail/尺寸/token 预算。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Literal

VisionProfile = Literal["auto", "ocr", "chart", "ui", "photo", "quick"]


@dataclass(frozen=True)
class VisionPlan:
    detail: str
    max_side: int
    target_tokens: int


_PLANS: dict[str, VisionPlan] = {
    "auto": VisionPlan(detail="auto", max_side=2048, target_tokens=1600),
    "ocr": VisionPlan(detail="high", max_side=2560, target_tokens=2500),
    "chart": VisionPlan(detail="high", max_side=2048, target_tokens=2000),
    "ui": VisionPlan(detail="auto", max_side=2048, target_tokens=1800),
    "photo": VisionPlan(detail="auto", max_side=1568, target_tokens=1200),
    "quick": VisionPlan(detail="low", max_side=1024, target_tokens=400),
}

_ALIASES: dict[str, str] = {
    "": "auto",
    "default": "auto",
    "image": "auto",
    "text": "ocr",
    "document": "ocr",
    "doc": "ocr",
    "table": "ocr",
    "screenshot": "ui",
    "screen": "ui",
    "web": "ui",
    "diagram": "chart",
    "graph": "chart",
    "avatar": "quick",
    "thumbnail": "quick",
}

MODEL_VISION_TOKEN_CAPS: dict[str, int] = {"deepseek-flash": 1024}
MODEL_VISION_TOKEN_CAPS.update(
    json.loads(os.getenv("NEXUS_VISION_TOKEN_CAPS", "") or "{}")
)


def resolve_profile(profile: str | None) -> str:
    key = str(profile or "").strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in _PLANS else "auto"


def plan_for(profile: str | None) -> VisionPlan:
    return _PLANS[resolve_profile(profile)]


def token_cap_for(model: str | None) -> int | None:
    key = str(model or "").strip().lower()
    for prefix, cap in MODEL_VISION_TOKEN_CAPS.items():
        if key.startswith(prefix):
            return cap
    return None


def plan_for_model(profile: str | None, model: str | None) -> VisionPlan:
    plan = plan_for(profile)
    cap = token_cap_for(model)
    if cap is None or plan.target_tokens <= cap:
        return plan
    return VisionPlan(detail=plan.detail, max_side=plan.max_side, target_tokens=cap)


def detail_for(profile: str | None, explicit: str | None = None) -> str:
    if explicit:
        return str(explicit).strip().lower()
    return plan_for(profile).detail


__all__ = [
    "MODEL_VISION_TOKEN_CAPS",
    "detail_for",
    "plan_for",
    "plan_for_model",
    "resolve_profile",
    "token_cap_for",
]
