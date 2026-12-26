# Responsibility: THE SHELL PLAN'S OWN COUNT over the inputs the part check kept (shell_count: application/plan_cost
#   .shell_planned past its read), so the plan card and the plan step say the count the shell mesh plans with.
# Boundaries: pure; the inputs are read by the caller (application/shell_check.plan_inputs_of) and may be handed in as a
#   zero-argument function, called only where the original read them; nothing is written.
# Collaborates with: application/plan_cost.py (shell_planned, which imports it back), engines/gmsh/shell_adapter
#   (planned_elements), rust/shell-plan-count-rs (the port, for the Rust app's plan card).
"""The shell plan's count (moved out of plan_cost.py, text unchanged)."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)


def _called(v: Any) -> Any:
    """A value given as itself, or as a zero-argument function to call when it is needed."""
    return v() if callable(v) else v


def shell_count(session_id: str, inputs: Any, requirements: Mapping | None = None,
                target: Mapping | None = None) -> dict | None:
    """application/plan_cost.shell_planned over what it read: `inputs` the shell plan's kept inputs
    (application/shell_check.plan_inputs_of, None when that reader is missing); `session_id` names the session in the
    log line only. Never raises."""
    try:
        from meshpipeline.engines.gmsh import shell_adapter as SA
        count = getattr(SA, "planned_elements", None)
        inputs = _called(inputs) if callable(count) else None
        got = count(inputs, requirements=dict(requirements) if requirements else None,
                    target=dict(target) if target else None) if inputs and callable(count) else None
        return dict(got) if isinstance(got, Mapping) and int(got.get("elements") or 0) > 0 else None
    except Exception as exc:  # noqa: BLE001 - no shell count said
        logger.warning("plan cost: no shell count (%s) - session=%s", type(exc).__name__, session_id)
        return None


__all__ = ["shell_count"]
