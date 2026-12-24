# Responsibility: THE RUN'S OWN FACTS the notes' acts are told against (NOTE-15): the engine an attempt meshes with, the
#   ladder's attempts, the flow topology of the purpose, the conditions the user confirmed, and what the user's model
#   sets a part to be meshed as (NOTE-spec25).
# Boundaries: rules only, no model call, no store; never raises.
# Collaborates with: engines/notes_acted.py (which imports these back: its callers read them there),
#   contracts/flow_conditions.py, engines/purposes.py, engines/fea_review.py, contracts/model_spec.py,
#   rust/acted-facts-rs (the port).
"""The run's facts for the notes' acts (moved out of engines/notes_acted.py, text unchanged)."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)


# #
# the run's facts
# #

def facts_of(state: Mapping | None, engine: str = "") -> dict:
    """What the product acted on for this attempt: the engine it meshes with, the ladder's attempts so far, the flow
    topology of the purpose, the conditions the user confirmed. Never raises."""
    s = state if isinstance(state, Mapping) else {}
    out: dict = {"engine": str(engine or s.get("engine") or "").strip().lower(), "attempts": [], "topology": "",
                 "conditions": None}
    try:
        ladder = s.get("engine_ladder") if isinstance(s.get("engine_ladder"), Mapping) else {}
        out["attempts"] = [dict(a) for a in (ladder or {}).get("attempts") or [] if isinstance(a, Mapping)]
        from meshpipeline.engines.fea_review import is_fea
        from meshpipeline.engines.purposes import topology_of
        purpose = str(s.get("purpose") or "")
        out["topology"] = "fea" if purpose and is_fea(purpose) else topology_of(purpose)
        from meshpipeline.contracts import flow_conditions as FC
        out["conditions"] = FC.read(str(s.get("request_txt") or ""), s.get("intake_patches") or [])
        out["model"] = model_facts(s.get("model_spec"))
    except Exception:  # noqa: BLE001 - a fact not read is an act not claimed
        logger.debug("notes acted: facts not read", exc_info=True)
    return out


def model_facts(spec: Any) -> dict:
    """NOTE-spec25: what the user's model sets a part to be meshed as: {"kinds": the treatments it sets, "quotes": the
    user's words its reader set a treatment from}. {} with none. Never raises."""
    try:
        from meshpipeline.contracts import model_spec as MS
        kinds = sorted(set(MS.treatments(spec).values())) if isinstance(spec, Mapping) else []
        if not kinds:
            return {}
        quotes = [str(r.get("quote") or "") for r in spec.get("brief") or [] if isinstance(r, Mapping)
                  and any(str((s or {}).get("path") or "").endswith(".treatment") for s in r.get("set") or []
                          if isinstance(s, Mapping))]
        return {"kinds": kinds, "quotes": [q for q in quotes if q.strip()]}
    except Exception:  # noqa: BLE001 - a fact not read is an act not claimed
        logger.debug("notes acted: the model's treatments not read", exc_info=True)
        return {}


__all__ = ["facts_of", "model_facts"]
