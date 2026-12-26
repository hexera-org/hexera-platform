# Responsibility: WHAT THE PLAN STEP'S NUMBERS ARE READ FROM, decided over what was read: the check's facts as
#   fea_check.planned_sizes reads them through the check's time box (boxed_facts: TIME-11, a sizing that will never end
#   is not "still sizing") and the bodies' treatments of a model that shells some bodies and keeps others solid (mix_in:
#   application/plan_cost.mix_of past its reads).
# Boundaries: pure; nothing here reads the store, the database or the clock (each read handed in, a zero-argument
#   function called only where the original read it), and nothing is written.
# Collaborates with: application/fea_check.py (planned_sizes) and application/plan_cost.py (mix_of), which call these;
#   application/check_hold.py (time_boxed); rust/size-reads-rs (the port, for the Rust app).
"""The plan step's reads (moved out of fea_check.py and plan_cost.py, text unchanged)."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _called(v: Any) -> Any:
    """A value given as itself, or as a zero-argument function to call when it is needed."""
    return v() if callable(v) else v


def boxed_facts(stored: Any, requested: Any, progress: Any, now: float | None) -> dict:
    """The check's facts as fea_check.planned_sizes reads them: `stored` the check as stored, `requested` the naming's
    marker and `progress` the worker's record, through the check's time box at the clock reading `now` (None: the time
    box reads the clock) - their sizing alone ({PLAN_FACT_KEY: ...}), {} when there is none or a read raises. Never
    raises."""
    from meshpipeline.application.fea_check import PLAN_FACT_KEY
    try:
        # read as every reader reads the check (TIME-11): a sizing that will never end is not "still sizing"
        from meshpipeline.application.geometry_check import time_boxed
        clock = {} if now is None else {"now": now}
        stored = time_boxed(_called(stored), _called(requested), progress=_called(progress), **clock)
        facts = (stored or {}).get("facts") or {}
        got = facts.get(PLAN_FACT_KEY)
    except Exception:  # noqa: BLE001 - not known: said as not known yet
        return {}
    return {} if got is None else {PLAN_FACT_KEY: got}


def mix_in(session_id: str, spec: Any, ids: Any) -> dict[str, list[str]] | None:
    """application/plan_cost.mix_of over what it read: `spec` the model spec the run obeys (application/model_spec
    .for_run), `ids` the part's body ids (model_spec.body_ids); `session_id` names the session in the log line only.
    Never raises."""
    try:
        from meshpipeline.contracts import model_spec as MSC
        from meshpipeline.engines import body_treatment as BT

        spec = _called(spec)
        if MSC.mesh_as(spec) != "shell":
            return None
        ids = _called(ids)
        p = BT.plan(spec, ids) if len(ids) > 1 else None
        return p if p and p["shell"] and p["solid"] else None
    except Exception as exc:  # noqa: BLE001 - not known: costed as before
        logger.info("plan cost: the bodies' treatments not read (%s) - session=%s", type(exc).__name__, session_id)
        return None


__all__ = ["boxed_facts", "mix_in"]
