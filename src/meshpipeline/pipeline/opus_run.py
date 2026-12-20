# Responsibility: Say whether a run is Opus's from its start, and hand a check's refusal of Opus's mesh back to it.
# Owns: owns(state) (every CFD run and every FEA solid, read from the run's payload - never from the delivery mark),
#   the hand-back record on state (REFUSAL_KEY) and the words Opus's next turn reads from it (handback_words).
# Boundaries: no routing (pipeline/graph.py) and no judging (pipeline/executor.py); the session that reads the words is
#   engines/fea_engineer.drive_with (engineer/session.py).
# Collaborates with: engines/cfd_engineer.applies, engines/fea_driver.applies / mesh_as_of, pipeline/graph.py.
from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

#: the state field the hand-back record rides in: the check that refused Opus's delivered mesh and what it measured
REFUSAL_KEY = "engineer_refusal"


def owns(state: Mapping | None) -> bool:
    """The run is Opus's from its first attempt: every CFD run (engines/cfd_engineer.applies, whichever mesher) and
    every FEA solid (engines/fea_driver: a structural 3D part meshed as a solid). Read from the payload, so a run that
    fails, or whose mesh a check refuses, before Opus delivered is still Opus's - never the rule ladder's. Shell,
    shell + solid, 2D and multi-region (ECXML thermal) runs are not: they keep their own routes. Never raises."""
    s = state or {}
    try:
        from meshpipeline.engines import cfd_engineer as CE
        if CE.applies(s):
            return True
        from meshpipeline.engines import fea_driver as FD
        return bool(FD.applies(s) and FD.mesh_as_of(s) == "solid")
    except Exception:  # noqa: BLE001 - a payload that cannot be read keeps the route it always had
        logger.warning("opus run: whose run this is could not be read - kept route", exc_info=True)
        return False


def refusal_of(state: Mapping) -> dict[str, Any]:
    """The hand-back record for the attempt the executor just judged: the check that refused Opus's mesh, what it
    proves, and what it measured (the executor's facts, as measured - no sentence of ours)."""
    from meshpipeline.engines.registry import get_spec
    gate = str(state.get("executor_failed_gate") or "")
    proves = ""
    try:
        proves = next((g.proves or "" for g in get_spec(str(state.get("engine") or "")).gates if g.key == gate), "")
    except Exception:  # noqa: BLE001 - the key is said instead
        proves = ""
    facts = state.get("executor_failure_facts")
    return {"gate": gate, "proves": proves or gate, "cause": str(state.get("executor_failure_cause") or ""),
            "facts": dict(facts) if isinstance(facts, Mapping) else {},
            "attempt": int(state.get("retry_count", 0) or 0)}


def handback_words(state: Mapping | None) -> str:
    """What Opus's next turn reads when a check after its delivery refused its mesh ("" when none did): the check, what
    it measured, and that Opus decides - fix it and deliver again, or deliver its best mesh and tell the user plainly
    what the check found, or ask the user when only they can settle it (the part's size or unit)."""
    rec = (state or {}).get(REFUSAL_KEY)
    if not isinstance(rec, Mapping) or not rec.get("gate"):
        return ""
    measured = json.dumps(rec.get("facts") or {}, default=str, sort_keys=True)
    return (f"[The product's check after your delivery refused the mesh you delivered (attempt {rec.get('attempt')}): "
            f"\"{rec.get('proves')}\" did not hold. What it measured: {measured}. Review it: fix what it found and "
            "deliver again; or, if no build can meet it, deliver your best mesh and tell the user plainly what the "
            "check found and why; or, if only the user can settle it (the part's size or unit, say), ask them.]")


__all__ = ["REFUSAL_KEY", "handback_words", "owns", "refusal_of"]
