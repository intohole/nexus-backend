"""r306 参数透传轮守底：env 键双断言契约（handoff/17 §二——注入生效+漂移不生效）。

覆盖：DEFAULT_TEMPERATURE 单源 / 熔断 provider-alias 分键 / Lion 缓存 TTL /
PromptCache 容量与 TTL / CostBudget env 兜底 / with_llm_retry 退避参数化 /
read_status 截断告警 / temp<=0 PromptCache 门控连锁。
"""
import subprocess
import sys

import pytest

from nexus.circuit_breaker import CircuitBreakerConfig, circuit_config_from_env
from nexus.cost_guard import _default_cost_budget


def _run_isolated(code: str, env_key: str = "", env_val: str = "") -> str:
    """import 时读 env 的模块常量用子进程隔离验证（不污染测试进程）。"""
    import os

    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("NEXUS_LLM_", "NEXUS_LION_", "NEXUS_PROMPT_"))}
    if env_key:
        env[env_key] = env_val
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


class TestDefaultTemperature:
    def test_default_when_env_missing(self):
        out = _run_isolated("import nexus.llm_budget as m; print(m.DEFAULT_TEMPERATURE)")
        assert out == "0.7"

    def test_injected_key_applies(self):
        out = _run_isolated(
            "import nexus.llm_budget as m; print(m.DEFAULT_TEMPERATURE)",
            "NEXUS_LLM_DEFAULT_TEMPERATURE", "0.3",
        )
        assert out == "0.3"

    def test_drift_key_does_not_apply(self):
        out = _run_isolated(
            "import nexus.llm_budget as m; print(m.DEFAULT_TEMPERATURE)",
            "NEXUS_DEFAULT_TEMPERATURE", "0.3",
        )
        assert out == "0.7"

    def test_single_source_three_consumers(self):
        """三消费面同源：llm_core 兜底/llm_budget 档位兜底/resilient_ask 签名默认。"""
        import inspect

        import nexus.llm_budget as m
        import nexus.llm_core
        import nexus.resilient_llm
        assert nexus.llm_core.DEFAULT_TEMPERATURE is m.DEFAULT_TEMPERATURE
        sig = inspect.signature(nexus.resilient_llm.resilient_ask)
        assert sig.parameters["temperature"].default is m.DEFAULT_TEMPERATURE


class TestCircuitConfigFromEnv:
    def test_provider_family_defaults(self):
        cfg = circuit_config_from_env("NEXUS_LLM_CIRCUIT", CircuitBreakerConfig(
            failure_threshold=5, recovery_timeout=30.0, half_open_max_calls=3, success_threshold=2))
        assert (cfg.failure_threshold, cfg.recovery_timeout, cfg.half_open_max_calls) == (5, 30.0, 3)

    def test_provider_family_env_override(self, monkeypatch):
        monkeypatch.setenv("NEXUS_LLM_CIRCUIT_RECOVERY_TIMEOUT_S", "45.0")
        cfg = circuit_config_from_env("NEXUS_LLM_CIRCUIT", CircuitBreakerConfig(
            failure_threshold=5, recovery_timeout=30.0, half_open_max_calls=3, success_threshold=2))
        assert cfg.recovery_timeout == 45.0
        assert cfg.half_open_max_calls == 3

    def test_alias_family_drift_key_does_not_apply(self, monkeypatch):
        """alias 族只认 NEXUS_LLM_ALIAS_CIRCUIT_ 前缀，provider 族键漂移不串。"""
        monkeypatch.setenv("NEXUS_LLM_CIRCUIT_RECOVERY_TIMEOUT_S", "99.0")
        cfg = circuit_config_from_env("NEXUS_LLM_ALIAS_CIRCUIT", CircuitBreakerConfig(
            failure_threshold=5, recovery_timeout=60.0, half_open_max_calls=2, success_threshold=2))
        assert cfg.recovery_timeout == 60.0

    def test_alias_family_env_override(self, monkeypatch):
        monkeypatch.setenv("NEXUS_LLM_ALIAS_CIRCUIT_HALF_OPEN_MAX_CALLS", "4")
        cfg = circuit_config_from_env("NEXUS_LLM_ALIAS_CIRCUIT", CircuitBreakerConfig(
            failure_threshold=5, recovery_timeout=60.0, half_open_max_calls=2, success_threshold=2))
        assert cfg.half_open_max_calls == 4

    def test_production_facing_defaults_pinned(self):
        """生产面默认钉死：provider 族 30/3、alias 族 60/2（R2 分键不收敛）。"""
        import nexus.circuit_breaker as cb
        import nexus.resilient_llm as rl
        assert cb._LLM_CONFIG.recovery_timeout == 30.0
        assert cb._LLM_CONFIG.half_open_max_calls == 3
        assert rl._CB_CONFIG.recovery_timeout == 60.0
        assert rl._CB_CONFIG.half_open_max_calls == 2


class TestLionCacheTTL:
    def test_default_and_injection_and_drift(self):
        assert _run_isolated("import nexus.lion as m; print(m._CACHE_TTL)") == "60"
        assert _run_isolated(
            "import nexus.lion as m; print(m._CACHE_TTL)",
            "NEXUS_LION_CACHE_TTL_S", "120") == "120"
        assert _run_isolated(
            "import nexus.lion as m; print(m._CACHE_TTL)",
            "NEXUS_LION_CACHE_TTL", "120") == "60"


class TestPromptCacheEnv:
    def test_default_and_injection_and_drift(self):
        code = "import nexus.llm_cache as m; print(m._DEFAULT_MAXSIZE, m._DEFAULT_TTL)"
        assert _run_isolated(code) == "256 3600"
        assert _run_isolated(code, "NEXUS_PROMPT_CACHE_MAXSIZE", "512") == "512 3600"
        assert _run_isolated(code, "NEXUS_PROMPT_CACHE_TTL", "7200") == "256 7200"
        assert _run_isolated(code, "NEXUS_VISION_CACHE_MAXSIZE", "999") == "256 3600"


class TestCostBudgetEnv:
    def test_defaults_pinned(self, monkeypatch):
        monkeypatch.delenv("NEXUS_COST_BUDGET_MAX_TOKENS", raising=False)
        monkeypatch.delenv("NEXUS_COST_BUDGET_MAX_COST_USD", raising=False)
        monkeypatch.delenv("NEXUS_COST_BUDGET_WARNING_THRESHOLD", raising=False)
        b = _default_cost_budget()
        assert (b.max_tokens, b.max_cost_usd, b.warning_threshold) == (100000, 10.0, 0.8)

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("NEXUS_COST_BUDGET_MAX_TOKENS", "5000")
        monkeypatch.setenv("NEXUS_COST_BUDGET_MAX_COST_USD", "2.5")
        monkeypatch.setenv("NEXUS_COST_BUDGET_WARNING_THRESHOLD", "0.9")
        b = _default_cost_budget()
        assert (b.max_tokens, b.max_cost_usd, b.warning_threshold) == (5000, 2.5, 0.9)

    def test_drift_key_does_not_apply(self, monkeypatch):
        monkeypatch.setenv("NEXUS_COST_MAX_TOKENS", "5000")
        assert _default_cost_budget().max_tokens == 100000

    def test_explicit_budget_wins_over_env(self, monkeypatch):
        """R5 优先序：显式参 > env > 默认（get_cost_guard 单例首次建时才兜底）。"""
        import nexus.cost_guard as cg

        monkeypatch.setenv("NEXUS_COST_BUDGET_MAX_TOKENS", "5000")
        explicit = cg.CostBudget(max_tokens=777)
        guard = cg.CostGuard(budget=explicit, data_path=None)
        assert guard._budget.max_tokens == 777


class TestWithLlmRetryBackoff:
    @pytest.mark.asyncio
    async def test_backoff_params_applied(self):
        import asyncio
        from nexus.llm_utils import with_llm_retry

        sleeps: list[float] = []
        real_sleep = asyncio.sleep

        async def fake_sleep(s: float) -> None:
            sleeps.append(s)
            await real_sleep(0)

        calls = {"n": 0}

        async def coro_fn() -> str:
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError()
            return "ok"

        orig_sleep = asyncio.sleep
        asyncio.sleep = fake_sleep  # type: ignore[assignment]
        try:
            result = await with_llm_retry(coro_fn, timeout=5.0, max_retries=2,
                                          backoff_base=0.25, error_backoff_base=0.1,
                                          retry_after_cap=0.5)
        finally:
            asyncio.sleep = orig_sleep  # type: ignore[assignment]
        assert result == "ok"
        assert sleeps == [0.25]


class TestReadStatusTruncationWarning:
    @pytest.mark.asyncio
    async def test_over_100_logs_warning_and_still_truncates(self, monkeypatch, caplog):
        from unittest.mock import AsyncMock, patch

        import logging as _logging

        from nexus.notify_client import NotifyClient

        client = NotifyClient.__new__(NotifyClient)
        client._headers = AsyncMock(return_value={})
        captured: dict = {}

        async def fake_call(method, path, params=None, headers=None):
            captured["ids"] = params["ids"]
            resp = AsyncMock()
            resp.raise_for_status = lambda: None
            resp.json = lambda: {"statuses": []}
            return resp

        with patch.object(client, "_call", fake_call):
            with caplog.at_level(_logging.WARNING, logger="nexus.notify_client"):
                ids = list(range(1, 121))
                result = await client.read_status(ids)
        assert result == {}
        assert len(captured["ids"].split(",")) == 100
        assert any("exceed server limit 100" in r.message for r in caplog.records)

    @pytest.mark.asyncio
    async def test_under_100_no_warning(self, caplog):
        from unittest.mock import AsyncMock, patch

        import logging as _logging

        from nexus.notify_client import NotifyClient

        client = NotifyClient.__new__(NotifyClient)
        client._headers = AsyncMock(return_value={})

        async def fake_call(method, path, params=None, headers=None):
            resp = AsyncMock()
            resp.raise_for_status = lambda: None
            resp.json = lambda: {"statuses": []}
            return resp

        with patch.object(client, "_call", fake_call):
            with caplog.at_level(_logging.WARNING, logger="nexus.notify_client"):
                await client.read_status(list(range(1, 51)))
        assert not any("exceed server limit" in r.message for r in caplog.records)


class TestPromptCacheGate:
    def test_positive_temp_does_not_open_cache(self):
        """R6 连锁锚：默认温 0.7 > 0，确定性缓存门 temp<=0 不开。"""
        import nexus.llm_budget as m
        assert m.DEFAULT_TEMPERATURE > 0.0


class TestResolveEnvRefs:
    """R3(c)：占位符未命中保留原串+告警，不再静默置空串。"""

    def test_hit_expands(self, monkeypatch):
        from nexus.lion_sdk.client import _resolve_env_refs

        monkeypatch.setenv("PM_GATEWAY_URL", "http://gw:8400/api/gateway/v1")
        out = _resolve_env_refs({"base_url": "${PM_GATEWAY_URL}", "other": "x"})
        assert out["base_url"] == "http://gw:8400/api/gateway/v1"
        assert out["other"] == "x"

    def test_miss_keeps_placeholder_not_empty(self, monkeypatch):
        from nexus.lion_sdk.client import _resolve_env_refs

        monkeypatch.delenv("PM_GATEWAY_URL", raising=False)
        out = _resolve_env_refs({"base_url": "${PM_GATEWAY_URL}"})
        assert out["base_url"] == "${PM_GATEWAY_URL}"

    def test_non_whitelisted_prefix_untouched(self, monkeypatch):
        from nexus.lion_sdk.client import _resolve_env_refs

        monkeypatch.setenv("EVIL_KEY", "pwn")
        out = _resolve_env_refs({"base_url": "${EVIL_KEY}"})
        assert out["base_url"] == "${EVIL_KEY}"
