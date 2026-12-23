# Responsibility: One check list per build (spec F7, contract workspace-v1 Check): each check the part's list names
#   (Opus's `set_checks`, else Hexera's own default limits that apply to the route), its value read from the build's
#   facts and marked passed, failed or not measured.
# Owns: the check evaluation, the field words of the checks, Hexera's default limits as facts, and writing a build's
#   list into the ledger (build_ledger.set_checks).
# Boundaries: it reads facts; it measures nothing and decides nothing. Which checks apply is Opus's choice
#   (set_checks); code only measures and marks. A value that is not in the build's facts is `not_measured`, never
#   `passed`. The shape limits stay `set_quality_limits`' (the route keeps them); a check on a shape measure only reads
#   the build's figure.
# Collaborates with: application/build_ledger.py (part_checks, set_checks, get_build), engineer/ws_tools/
#   checks_compare.py (the tool and the build-end hook), contracts/workspace.py (Check).
from __future__ import annotations

import logging

# The pure part (the limits, the routes, the judging) lives in application/build_check_rules; imported back so every
# caller keeps its address.
from meshpipeline.application.build_check_rules import (  # noqa: F401 - moved; the old addresses stand
    AT_LIMIT,
    FEA_ENGINES,
    FIELDS,
    OPS,
    STUDY_LIMIT,
    _as_checks,
    _get,
    _num,
    _passes,
    _study_specs,
    clean_specs,
    default_facts,
    default_limits,
    defaults_for,
    evaluate,
    is_flow_build,
    route_of,
)

logger = logging.getLogger(__name__)

def specs_for(session_id: str, engine: str | None, *, flow: bool = False) -> list[dict]:
    """The part's own list (Opus's set_checks), else Hexera's defaults for the build's route."""
    from meshpipeline.application import build_ledger as L
    try:
        own = list(L.part_checks(session_id) or [])
    except Exception:  # noqa: BLE001 - no list read is no list
        logger.warning("part checks not read - session=%s", session_id, exc_info=True)
        own = []
    return own if own else defaults_for(engine, flow=flow)


def check_build(session_id: str, number: int) -> list[dict] | None:
    """Work out build `number`'s check list from its facts and write it into the ledger: the part's list, then the
    build's own study-limit checks judged again. None when the build is not there. Never raises (a check list is never
    worth a build): failures are logged and None comes back."""
    from meshpipeline.application import build_ledger as L
    try:
        b = L.get_build(session_id, int(number))
        if b is None:
            return None
        facts = _get(b, "facts") or {}
        rows = evaluate(specs_for(session_id, _get(b, "engine"), flow=is_flow_build(b)), facts)
        rows += evaluate(_study_specs(b, rows), facts)
        L.set_checks(session_id, int(number), _as_checks(rows))
        return rows
    except Exception:  # noqa: BLE001
        logger.warning("checks not written - session=%s build=%s", session_id, number, exc_info=True)
        return None


def recheck_part(session_id: str) -> int:
    """Every build of the part checked again against its list (after Opus changes it). The count re-checked."""
    from meshpipeline.application import build_ledger as L
    n = 0
    try:
        for b in L.list_builds(session_id) or []:
            if _get(b, "status") == "building":
                continue
            if check_build(session_id, int(_get(b, "number"))) is not None:
                n += 1
    except Exception:  # noqa: BLE001
        logger.warning("part not re-checked - session=%s", session_id, exc_info=True)
    return n


__all__ = ["FIELDS", "OPS", "STUDY_LIMIT", "check_build", "clean_specs", "default_facts", "default_limits", "defaults_for",
           "evaluate", "is_flow_build", "recheck_part", "route_of", "specs_for"]
