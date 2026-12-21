# Responsibility: Stop calling a dependency that is failing, and let it recover before trying again.
# Owns: the circuit-breaker state machine and the per-dependency registry.
# Boundaries: it decides whether a call is attempted.
# Collaborates with: the model-inference routing layer.
from __future__ import annotations

import logging
import threading
import time
from enum import Enum

logger = logging.getLogger(__name__)


def _cfg(name: str, default):
    try:
        import meshpipeline.settings.runtime as rtcfg
        return getattr(rtcfg, name, default)
    except Exception:
        return default


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:

    def __init__(self, name: str, *, failure_threshold: int = 5,
                 recovery_timeout: float = 30.0, half_open_max: int = 1,
                 clock=time.monotonic):
        self.name = name
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout = float(recovery_timeout)
        self.half_open_max = max(1, int(half_open_max))
        self._clock = clock
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._opened_at = 0.0
        self._half_open_inflight = 0

    @property
    def state(self) -> CircuitState:
        with self._lock:
            self._maybe_half_open()
            return self._state

    def _maybe_half_open(self) -> None:
        if (self._state == CircuitState.OPEN
                and self._clock() - self._opened_at >= self.recovery_timeout):
            self._state = CircuitState.HALF_OPEN
            self._half_open_inflight = 0
            logger.info("circuit '%s': OPEN → HALF_OPEN (probing)", self.name)

    def allow(self) -> bool:
        with self._lock:
            self._maybe_half_open()
            if self._state == CircuitState.CLOSED:
                return True
            if self._state == CircuitState.OPEN:
                return False
            # HALF_OPEN: allow a limited number of probes
            if self._half_open_inflight < self.half_open_max:
                self._half_open_inflight += 1
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            if self._state in (CircuitState.HALF_OPEN, CircuitState.OPEN):
                logger.info("circuit '%s': %s → CLOSED (recovered)", self.name, self._state.value)
            self._state = CircuitState.CLOSED
            self._half_open_inflight = 0

    def release_probe(self) -> None:
        # Hand back a half-open probe slot that allow() took. Every caller that was admitted
        # calls this once the call is over, whatever way it ended - success, any failure,
        # timeout or cancellation. Without it a probe that ends recording neither success nor
        # failure keeps the only slot forever, and this process refuses every later call.
        # No-op outside HALF_OPEN (record_success/record_failure already reset the count) and
        # never below zero; a late release from an earlier half-open window can at worst let
        # one extra probe through, which is harmless.
        with self._lock:
            if self._state == CircuitState.HALF_OPEN and self._half_open_inflight > 0:
                self._half_open_inflight -= 1

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if self._state == CircuitState.HALF_OPEN:
                self._trip()
            elif self._consecutive_failures >= self.failure_threshold:
                self._trip()

    def _trip(self) -> None:
        if self._state != CircuitState.OPEN:
            logger.warning("circuit '%s': → OPEN after %d consecutive failures",
                           self.name, self._consecutive_failures)
        self._state = CircuitState.OPEN
        self._opened_at = self._clock()
        self._half_open_inflight = 0


# per-process registry  #
_BREAKERS: dict[str, CircuitBreaker] = {}
_REGISTRY_LOCK = threading.Lock()


def get_breaker(name: str) -> CircuitBreaker:
    with _REGISTRY_LOCK:
        b = _BREAKERS.get(name)
        if b is None:
            b = CircuitBreaker(
                name,
                failure_threshold=int(_cfg("CIRCUIT_FAILURE_THRESHOLD", 5)),
                recovery_timeout=float(_cfg("CIRCUIT_RECOVERY_SECONDS", 30.0)),
                half_open_max=int(_cfg("CIRCUIT_HALF_OPEN_MAX", 1)),
            )
            _BREAKERS[name] = b
        return b


def breaker_states() -> dict[str, str]:
    with _REGISTRY_LOCK:
        return {n: b.state.value for n, b in _BREAKERS.items()}


def reset_breakers() -> None:  # test helper
    with _REGISTRY_LOCK:
        _BREAKERS.clear()
