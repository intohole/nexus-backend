"""熔断背压闸 — 熔断器消费侧的快速跳过路径（S275 平台原语上收）。

S274 在 financialKG 业务仓落地 CircuitBackpressureGate 后（a438ce5），六应用同指纹
的消费侧根治收归中间件层：消费侧捕获 CircuitBreakerOpenError 后喂 record_open 开
冷却窗（解析 Retry after Ns），窗内 acquire 快速抛 CircuitBackpressureSkip 不再满速
撞熔断墙逐条打 ERROR；任一次真实成功 record_success 汇总窗内跳过数并清窗。

与 circuit_guard（per-call 记账守卫）互补：守卫管「一次调用的成败归因」，本原语
管「OPEN 冷却窗内后续调用的快速失败」——两族语义正交，文件分域与
circuit_breaker/circuit_guard/llm_failure 拓扑一致。
"""
from __future__ import annotations

import re
import time
from typing import Callable, Dict, Optional

from nexus.logging import get_logger

logger = get_logger("nexus.circuit_backpressure")

_RETRY_AFTER_PATTERN = re.compile(r"Retry after (\d+(?:\.\d+)?)s")
_DEFAULT_COOLDOWN_SECONDS = 30.0


class CircuitBackpressureSkip(Exception):
    """背压窗内快速跳过时抛出；retry_after=冷却剩余秒数。"""

    def __init__(self, message: str, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class CircuitBackpressure:
    """单通道背压窗状态机（open→窗口期 suppressed 计数→success 清窗）。

    clock 注入供测试推进时间；生产默认 time.time()。实例非线程安全，
    与熔断器一致按事件循环内单线程使用。
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        default_cooldown: float = _DEFAULT_COOLDOWN_SECONDS,
        max_backoff_multiplier: float = 4.0,
    ) -> None:
        self._clock = clock
        self._default_cooldown = default_cooldown
        self._max_backoff_multiplier = max_backoff_multiplier
        self._open_until: float = 0.0
        self._suppressed: int = 0
        self._consecutive_opens: int = 0

    @property
    def active(self) -> bool:
        return self._clock() < self._open_until

    @property
    def suppressed(self) -> int:
        return self._suppressed

    def remaining(self) -> float:
        return max(0.0, self._open_until - self._clock())

    def acquire(self, entry: str = "") -> None:
        """窗活跃则计数并快速抛 Skip；非窗零副作用直通。"""
        if not self.active:
            return
        self._suppressed += 1
        raise CircuitBackpressureSkip(
            f"LLM 熔断背压跳过: 通道冷却中（剩余 {self.remaining():.0f}s，"
            f"本窗已跳过 {self._suppressed} 次）",
            retry_after=self.remaining(),
        )

    def record_open(self, exc: BaseException) -> None:
        """消费侧喂 CircuitBreakerOpenError 开窗；窗内幂等（不重置不重开）。

        连续开窗退避（S275）：窗尾探测立即再失败=上游仍不可达，窗长按
        2^n 递增（封顶 max_backoff_multiplier）减少「30s 循环探测」浪费；
        任一次真实成功清零退避（恢复即时性只牺牲一个窗长）。"""
        if self.active:
            return
        multiplier = min(self._max_backoff_multiplier, 2.0 ** self._consecutive_opens)
        cooldown = self._parse_cooldown(exc) * multiplier
        self._open_until = self._clock() + cooldown
        self._suppressed = 0
        self._consecutive_opens += 1
        logger.error("LLM 熔断背压窗开启（%.0fs）: %s", cooldown, exc)

    def record_success(self, entry: str = "") -> None:
        """任一次真实成功即清窗；窗内有跳过则打一行汇总。"""
        suppressed = self._suppressed
        if suppressed:
            logger.info("LLM 熔断背压窗关闭: %s 恢复成功, suppressed=%d", entry, suppressed)
        self._suppressed = 0
        self._open_until = 0.0
        self._consecutive_opens = 0

    def _parse_cooldown(self, exc: BaseException) -> float:
        # 结构化属性优先（r345），字符串正则兜底兼容旧消息形态
        retry_after = getattr(exc, "retry_after", None)
        if isinstance(retry_after, (int, float)) and retry_after > 0:
            return max(1.0, float(retry_after))
        match = _RETRY_AFTER_PATTERN.search(str(exc))
        if match:
            return max(1.0, float(match.group(1)))
        return self._default_cooldown


_registry: Dict[str, CircuitBackpressure] = {}


def get_circuit_backpressure(key: str = "default") -> CircuitBackpressure:
    """按通道键取背压闸实例（registry 隔离——llm:openai 熔断不挡 zhipu 通道）。"""
    if key not in _registry:
        _registry[key] = CircuitBackpressure()
    return _registry[key]

__all__ = ["CircuitBackpressureSkip", "CircuitBackpressure", "get_circuit_backpressure"]
