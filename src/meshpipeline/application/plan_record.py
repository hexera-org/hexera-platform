# Responsibility: THE ONE RECORD OF WHAT A PART IS MESHED FOR (Areen, 22 Dec: Opus reads every message; if the user means a
#   flow around the part or through it, Opus sets it, and the card is that kind of card): FEA, a flow around the part or a
#   flow through it, with what belongs to that flow - the direction, the ground and the reference length of a flow around
#   it; the openings of a flow through it.
# Owns: reading and changing which analysis a part Opus owns is meshed for, and dropping what belonged to the other one.
# Boundaries: written by Opus's tools (engineer/ws_tools/route_set, stage_flow, stage_inputs) and by a Save of the card
#   (application/card_part) alone; the part check only measures and proposes. It is stored beside the check
#   (geometry_check.OPUS_STAGE), where the check draws its proposal from it. A part no Opus path owns has none. No
#   database, no model, no reading of words.
# Collaborates with: application/geometry_check.py (the store, restage), application/engineer_chat.py (which route a turn
#   and the card are on), application/card_part.py (the card's rows and what its Proceed gives the run).
from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

FEA, EXTERNAL, INTERNAL, CFD = "fea", "external_cfd", "internal_cfd", "cfd"
#: analysis -> (the engineer's purpose, the flow)
ANALYSES = {FEA: ("fea", ""), EXTERNAL: ("cfd", "external"), INTERNAL: ("cfd", "internal"), CFD: ("cfd", "")}
#: analysis -> the run's purpose
RUN_PURPOSE = {FEA: "structural", EXTERNAL: "external_cfd", INTERNAL: "internal_cfd"}
OF_FLOW = {"external": EXTERNAL, "internal": INTERNAL}
#: each analysis in plain words
WHAT = {FEA: "an FEA solid (structural)", EXTERNAL: "CFD, the flow around the part",
        INTERNAL: "CFD, the flow through the part", CFD: "CFD, through or around not said yet"}


def read(session_id: Any) -> dict[str, Any]:
    """What is set for the part ({} while nothing is, or on a part no Opus path owns). Never raises."""
    from meshpipeline.application import geometry_check as GC
    return GC.read_opus_stage(str(session_id)) or {} if session_id else {}


def analysis(record: dict[str, Any] | None) -> str:
    """The analysis the record holds: a key of ANALYSES, or "" when none is set."""
    got = str((record or {}).get("analysis") or "")
    # (a record from before the analysis was kept on it says its flow alone)
    return got if got in ANALYSES else OF_FLOW.get(str((record or {}).get("flow") or ""), "")


def flow(record: dict[str, Any] | None) -> str:
    """"external", "internal", or "" (FEA, or nothing set)."""
    return ANALYSES.get(analysis(record), ("", ""))[1]


def set_analysis(session_id: Any, to: str, *, said: str = "", why: str = "") -> dict[str, Any] | None:
    """The part is meshed for `to` (a key of ANALYSES) from now on: the record as it is now, or None when it could not be
    kept (nothing changed). The same analysis again keeps everything set for it; another one starts with nothing set -
    a direction and a reference length are a flow around it's, the openings a flow through it's."""
    from meshpipeline.application import geometry_check as GC
    if to not in ANALYSES:
        return None
    sid = str(session_id)
    now = read(sid)
    kept = now if analysis(now) == to else {}
    record = {**kept, "analysis": to, "flow": ANALYSES[to][1], "said": str(said), "why": str(why),
              "at": round(time.time(), 1)}
    if not GC.keep_opus_stage(sid, record):
        return None
    draw(sid)
    return record


def clear(session_id: Any) -> bool:
    """Nothing is set: the part is not Opus's to mesh (its set_route with opus_meshes false)."""
    from meshpipeline.application import geometry_check as GC
    return GC.keep_opus_stage(str(session_id), {})


def draw(session_id: str) -> bool:
    """The part check's proposal drawn again with what is set. Never raises: the next read of the check draws it."""
    from meshpipeline.application import geometry_check as GC
    try:
        return GC.restage(str(session_id)) is not None
    except Exception:  # noqa: BLE001
        logger.warning("plan record: the part check was not drawn again - session=%s", session_id, exc_info=True)
        return False


__all__ = ["ANALYSES", "CFD", "EXTERNAL", "FEA", "INTERNAL", "OF_FLOW", "RUN_PURPOSE", "WHAT", "analysis", "clear", "draw",
           "flow", "read", "set_analysis"]
