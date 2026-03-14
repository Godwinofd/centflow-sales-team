"""
Circuit Breaker — prevents cascading failures from broken external APIs.

States:
  CLOSED   — normal operation, requests pass through
  OPEN     — too many failures, requests blocked immediately
  HALF_OPEN — testing if service has recovered (limited requests)

Usage:
    cb = CircuitBreaker("apollo", failure_threshold=5, recovery_timeout=60)

    async with cb:
        result = await apollo_client.search(...)

    # Or with a fallback:
    result = await cb.call(apollo_client.search, query, fallback=lambda: [])
"""
import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine, Dict, Optional

from core.logger import get_logger

logger = get_logger("circuit_breaker")


class CBState(str, Enum):
    CLOSED    = "closed"
    OPEN      = "open"
    HALF_OPEN = "half_open"


@dataclass
class CircuitBreakerStats:
    name: str
    state: CBState = CBState.CLOSED
    failure_count: int = 0
    success_count: int = 0
    total_calls: int = 0
    last_failure_time: Optional[float] = None
    last_success_time: Optional[float] = None
    last_error: Optional[str] = None
    opened_at: Optional[float] = None
    recovered_count: int = 0   # times it has recovered

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "state": self.state.value,
            "failure_count": self.failure_count,
            "success_count": self.success_count,
            "total_calls": self.total_calls,
            "last_error": self.last_error,
            "recovered_count": self.recovered_count,
        }


class CircuitBreakerOpenError(Exception):
    """Raised when a request is blocked because the circuit is OPEN."""
    def __init__(self, name: str, retry_after: float):
        self.name = name
        self.retry_after = retry_after
        super().__init__(f"Circuit '{name}' is OPEN. Retry after {retry_after:.0f}s")


class CircuitBreaker:
    """
    Async circuit breaker wrapping external API calls.

    Args:
        name: Identifier for this breaker (e.g. "apollo", "smtp")
        failure_threshold: Failures before opening (default 5)
        recovery_timeout: Seconds to wait before trying HALF_OPEN (default 60)
        half_open_max_calls: Max calls allowed in HALF_OPEN state (default 1)
        success_threshold: Successes in HALF_OPEN to close again (default 2)
        exclude: Exception types that should NOT count as failures
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout: float = 60.0,
        half_open_max_calls: int = 1,
        success_threshold: int = 2,
        exclude: tuple = (),
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls
        self.success_threshold = success_threshold
        self.exclude = exclude
        self.stats = CircuitBreakerStats(name=name)
        self._half_open_calls = 0
        self._half_open_successes = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> CBState:
        return self.stats.state

    def _should_attempt_reset(self) -> bool:
        if self.stats.opened_at is None:
            return False
        return (time.monotonic() - self.stats.opened_at) >= self.recovery_timeout

    async def __aenter__(self):
        async with self._lock:
            await self._check_state()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            await self._on_success()
        elif exc_type is CircuitBreakerOpenError:
            return False  # propagate
        elif not (self.exclude and issubclass(exc_type, self.exclude)):
            await self._on_failure(str(exc_val))
        return False

    async def _check_state(self):
        if self.stats.state == CBState.CLOSED:
            return
        if self.stats.state == CBState.OPEN:
            if self._should_attempt_reset():
                self.stats.state = CBState.HALF_OPEN
                self._half_open_calls = 0
                self._half_open_successes = 0
                logger.info(f"Circuit '{self.name}': OPEN → HALF_OPEN (testing recovery)")
            else:
                retry_after = self.recovery_timeout - (
                    time.monotonic() - (self.stats.opened_at or 0)
                )
                raise CircuitBreakerOpenError(self.name, max(retry_after, 0))
        if self.stats.state == CBState.HALF_OPEN:
            if self._half_open_calls >= self.half_open_max_calls:
                raise CircuitBreakerOpenError(self.name, 0)
            self._half_open_calls += 1

    async def _on_success(self):
        async with self._lock:
            self.stats.total_calls += 1
            self.stats.success_count += 1
            self.stats.last_success_time = time.monotonic()

            if self.stats.state == CBState.HALF_OPEN:
                self._half_open_successes += 1
                if self._half_open_successes >= self.success_threshold:
                    self.stats.state = CBState.CLOSED
                    self.stats.failure_count = 0
                    self.stats.recovered_count += 1
                    logger.info(
                        f"Circuit '{self.name}': HALF_OPEN → CLOSED (recovered after "
                        f"{self.stats.recovered_count} incident(s))"
                    )

    async def _on_failure(self, error: str):
        async with self._lock:
            self.stats.total_calls += 1
            self.stats.failure_count += 1
            self.stats.last_failure_time = time.monotonic()
            self.stats.last_error = error

            if self.stats.state == CBState.HALF_OPEN:
                # Single failure in half-open → back to OPEN
                self.stats.state = CBState.OPEN
                self.stats.opened_at = time.monotonic()
                logger.warning(
                    f"Circuit '{self.name}': HALF_OPEN → OPEN "
                    f"(recovery test failed: {error})"
                )
            elif self.stats.failure_count >= self.failure_threshold:
                self.stats.state = CBState.OPEN
                self.stats.opened_at = time.monotonic()
                logger.error(
                    f"Circuit '{self.name}': CLOSED → OPEN "
                    f"(threshold reached: {self.failure_count} failures)"
                )

    async def call(
        self,
        fn: Callable[..., Coroutine],
        *args,
        fallback: Optional[Callable] = None,
        **kwargs,
    ) -> Any:
        """
        Call an async function through the circuit breaker.
        If the circuit is OPEN (or the call fails), returns fallback() if provided.
        """
        try:
            async with self._lock:
                await self._check_state()
            result = await fn(*args, **kwargs)
            await self._on_success()
            return result
        except CircuitBreakerOpenError:
            logger.warning(f"Circuit '{self.name}' blocked call to {fn.__name__}")
            if fallback is not None:
                return fallback()
            raise
        except self.exclude:
            raise
        except Exception as e:
            await self._on_failure(str(e))
            if fallback is not None:
                logger.warning(
                    f"Circuit '{self.name}': call to {fn.__name__} failed, using fallback"
                )
                return fallback()
            raise

    def reset(self):
        """Manually reset the circuit to CLOSED."""
        self.stats.state = CBState.CLOSED
        self.stats.failure_count = 0
        self.stats.opened_at = None
        logger.info(f"Circuit '{self.name}' manually reset to CLOSED")


# ─── Registry of all circuit breakers ────────────────────────────────────────

class CircuitBreakerRegistry:
    """
    Central registry so the dashboard and monitor can inspect all breakers.
    """

    _breakers: Dict[str, CircuitBreaker] = {}

    @classmethod
    def register(cls, breaker: CircuitBreaker) -> CircuitBreaker:
        cls._breakers[breaker.name] = breaker
        return breaker

    @classmethod
    def get(cls, name: str) -> Optional[CircuitBreaker]:
        return cls._breakers.get(name)

    @classmethod
    def get_all_stats(cls) -> list:
        return [b.stats.to_dict() for b in cls._breakers.values()]

    @classmethod
    def any_open(cls) -> bool:
        return any(b.state == CBState.OPEN for b in cls._breakers.values())


def make_breaker(
    name: str,
    failure_threshold: int = 5,
    recovery_timeout: float = 60.0,
    **kwargs,
) -> CircuitBreaker:
    """Create and register a circuit breaker."""
    cb = CircuitBreaker(name, failure_threshold, recovery_timeout, **kwargs)
    CircuitBreakerRegistry.register(cb)
    return cb


# ─── Pre-built breakers for each external service ────────────────────────────

apollo_breaker   = make_breaker("apollo",   failure_threshold=3, recovery_timeout=120)
hunter_breaker   = make_breaker("hunter",   failure_threshold=3, recovery_timeout=120)
clearbit_breaker = make_breaker("clearbit", failure_threshold=3, recovery_timeout=120)
pagespeed_breaker = make_breaker("pagespeed", failure_threshold=5, recovery_timeout=60)
smtp_breaker     = make_breaker("smtp",     failure_threshold=3, recovery_timeout=300)
instantly_breaker = make_breaker("instantly", failure_threshold=3, recovery_timeout=300)
calendly_breaker = make_breaker("calendly", failure_threshold=5, recovery_timeout=120)
slack_breaker    = make_breaker("slack",    failure_threshold=5, recovery_timeout=60)
claude_breaker   = make_breaker("claude",   failure_threshold=3, recovery_timeout=30,
                                half_open_max_calls=2, success_threshold=1)
