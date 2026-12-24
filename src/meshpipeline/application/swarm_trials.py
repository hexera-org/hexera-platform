# Responsibility: A REGION SWARM'S PLANNED TRIALS (text moved out of engineer/ws_tools/region_swarm.trial_briefs, which
#   reads the lead's state and calls this): one brief per planned region, each a rework of the base on its own copy.
# Boundaries: no store or clock: the lead's state (`meta`) and the study are handed in.
# Collaborates with: engineer/ws_tools/region_swarm.py (the only caller), engineer/region_swarm.py (the rework command),
#   application/study_lead.py (Refused).
from __future__ import annotations

from typing import Any

from meshpipeline.application import study_lead as LEAD
from meshpipeline.engineer import region_swarm as RS


def planned_trials(meta: dict[str, Any], study: dict[str, Any]) -> list[dict[str, Any]]:
    """The planned swarm's trials from the lead's state for the study: one brief per region."""
    if meta.get("trials_started"):
        raise LEAD.Refused("the trials of this swarm have started already: join the kept reworks with join_reworks")
    base = meta.get("base")
    regions = list(meta.get("regions") or [])
    if base is None or not regions:
        raise LEAD.Refused("this swarm has no planned regions; give the points")
    out = []
    for r in regions:
        commands = [RS.command(r, int(base))] if r.get("tool") else []
        out.append({"commands": commands, "mode": "fix", "report": list(study.get("card_numbers") or []),
                    "parent": int(base), "rework_of": int(base),
                    "note": (f"Region “{r['name']}” of #{base}. {r.get('note') or ''} Try fixes in this area only, "
                             f"with rework_region on base #{base} where {r.get('where')}: every element outside it "
                             "stays as it was. Report the rework that worked (tool, where, args) with its numbers and "
                             "seconds.").replace("  ", " ")})
    return out


__all__ = ["planned_trials"]
