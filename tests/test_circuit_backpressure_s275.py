import pytest

import nexus.circuit_backpressure as cbp
from nexus.circuit_backpressure import (
    CircuitBackpressure,
    CircuitBackpressureSkip,
    get_circuit_backpressure,
)
from nexus.circuit_breaker import CircuitBreakerOpenError


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _open_error(retry_after: float = 30.0) -> CircuitBreakerOpenError:
    return CircuitBreakerOpenError(f"Circuit 'llm:openai' is OPEN. Retry after {retry_after}s")


def _half_open_limit_error() -> CircuitBreakerOpenError:
    return CircuitBreakerOpenError("Circuit 'llm:openai' HALF_OPEN limit reached")


def test_open_parses_retry_after() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(45.0))
    assert gate.active is True
    assert 44.0 <= gate.remaining() <= 45.0
    assert gate.suppressed == 0


def test_open_fallback_without_retry_after() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock, default_cooldown=12.0)
    gate.record_open(_half_open_limit_error())
    assert gate.active is True
    assert 11.0 <= gate.remaining() <= 12.0


def test_acquire_suppresses_in_window() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(30.0))
    with pytest.raises(CircuitBackpressureSkip) as exc_info:
        gate.acquire("llm_text")
    assert exc_info.value.retry_after is not None
    assert 0 < exc_info.value.retry_after <= 30.0
    assert gate.suppressed == 1


def test_acquire_passthrough_when_idle() -> None:
    gate = CircuitBackpressure(clock=FakeClock())
    gate.acquire("llm_text")
    assert gate.suppressed == 0
    assert gate.active is False


def test_record_success_closes_window() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(30.0))
    with pytest.raises(CircuitBackpressureSkip):
        gate.acquire("llm_text")
    with pytest.raises(CircuitBackpressureSkip):
        gate.acquire("llm_text")
    assert gate.suppressed == 2
    gate.record_success("llm_text")
    assert gate.suppressed == 0
    assert gate.active is False
    gate.acquire("llm_text")
    assert gate.suppressed == 0


def test_record_open_idempotent_in_window() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(30.0))
    with pytest.raises(CircuitBackpressureSkip):
        gate.acquire("llm_text")
    gate.record_open(_open_error(30.0))
    assert gate.suppressed == 1
    clock.advance(10.0)
    gate.record_open(_open_error(30.0))
    assert gate.suppressed == 1


def test_provider_isolation() -> None:
    clock = FakeClock()
    text_gate = CircuitBackpressure(clock=clock)
    vector_gate = CircuitBackpressure(clock=clock)
    text_gate.record_open(_open_error(30.0))
    vector_gate.acquire("llm_vector")
    assert vector_gate.suppressed == 0
    assert text_gate.suppressed == 0


def test_window_expiry_via_clock() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(30.0))
    clock.advance(31.0)
    assert gate.active is False
    gate.acquire("llm_text")
    assert gate.suppressed == 0


def test_registry_same_key_same_instance() -> None:
    cbp._registry.clear()
    a = get_circuit_backpressure("openai")
    b = get_circuit_backpressure("openai")
    c = get_circuit_backpressure("zhipu")
    assert a is b
    assert a is not c
    cbp._registry.clear()


def test_skip_exception_carries_retry_after() -> None:
    exc = CircuitBackpressureSkip("skip", retry_after=7.5)
    assert exc.retry_after == 7.5
    assert "skip" in str(exc)


def test_consecutive_open_escalates_cooldown() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(30.0))
    assert 29.0 <= gate.remaining() <= 30.0
    clock.advance(31.0)
    gate.record_open(_open_error(30.0))
    assert 59.0 <= gate.remaining() <= 60.0
    clock.advance(61.0)
    gate.record_open(_open_error(30.0))
    assert 119.0 <= gate.remaining() <= 120.0
    clock.advance(121.0)
    gate.record_open(_open_error(30.0))
    assert 119.0 <= gate.remaining() <= 120.0
    clock.advance(121.0)
    gate.record_open(_open_error(30.0))
    assert 119.0 <= gate.remaining() <= 120.0


def test_record_success_resets_escalation() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock)
    gate.record_open(_open_error(30.0))
    clock.advance(31.0)
    gate.record_open(_open_error(30.0))
    clock.advance(61.0)
    gate.record_success("llm_text")
    gate.record_open(_open_error(30.0))
    assert 29.0 <= gate.remaining() <= 30.0


def test_escalation_capped_by_param() -> None:
    clock = FakeClock()
    gate = CircuitBackpressure(clock=clock, max_backoff_multiplier=2.0)
    gate.record_open(_open_error(30.0))
    clock.advance(31.0)
    gate.record_open(_open_error(30.0))
    clock.advance(61.0)
    gate.record_open(_open_error(30.0))
    assert 59.0 <= gate.remaining() <= 60.0
