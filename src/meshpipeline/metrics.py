# Responsibility: Record the counters and states the deployment is observed through.
# Boundaries: instrumentation; it changes no behaviour and is safe to no-op.
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

try:
    from prometheus_client import Counter
    _OK = True
except Exception:
    _OK = False

if _OK:
    _RESILIENCE = Counter(
        "mesh_resilience_events_total",
        "Resilience events by type and dependency",
        ["event", "dependency"],
    )
    _FAILURES = Counter(
        "mesh_system_failures_total",
        "System failures by class and dependency",
        ["failure_class", "dependency"],
    )


def inc(event: str, dependency: str) -> None:
    if _OK:
        try:
            _RESILIENCE.labels(event=event, dependency=dependency).inc()
        except Exception:
            pass


def failure(failure_class: str, dependency: str) -> None:
    if _OK:
        try:
            _FAILURES.labels(failure_class=failure_class, dependency=dependency).inc()
        except Exception:
            pass
