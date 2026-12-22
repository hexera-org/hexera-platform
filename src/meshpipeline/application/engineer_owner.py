# Responsibility: WHO OWNS THE PART, as plain data (moved out of engineer_chat.py and card_press.py, which build the data
#   from the session and import these back): Opus or an older route (owns), the plan-step half (applies), the early
#   route before the plan step (early_route, early_through), the engineer's job (purpose_of), and the order in which
#   the card's Proceed is held back (missing_of).
# Owns: nothing stored - every function here takes what engineer_chat.py read: the session's columns as a dict
#   (session_fields), the geometry source row's suffix_hint and original_filename as a dict (None: no upload), the
#   stage's settled shell-or-solid choice (shell_check.stage_choice: "shell", "mixed" or "solid"; None when it could
#   not be read) and shell_check.stage_settled's (mesh_as, settled) (None when not read). The source, the choice and
#   the settled pair may each be given instead as a zero-argument callable that reads it (_got): it is called only
#   where the check reads that fact, in the order it reads them, so engineer_chat reads the store no more often than
#   before the move (the recorded cases and the Rust port take plain values).
# Boundaries: no store, no database, no clock, no session object, no model call.
# Collaborates with: application/engineer_chat.py and application/card_press.py (read the facts and call these),
#   application/purpose_map.py (opus_route), engines/fea_driver.py and engines/cfd_engineer.py (applies),
#   contracts/intake_formats.py.
from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

from meshpipeline.application.card_rules import APPROVED
from meshpipeline.application.card_view import (
    OPENINGS_FIRST,
    OPUS_ANSWERING,
    READING_FIRST,
    RUN_GOING,
    STUDY_GOING,
    UNIT_FIRST,
    UNIT_TO_OPUS,
)
from meshpipeline.application.engineer_state import through_confirmed_data

logger = logging.getLogger(__name__)

#: what the mesh is for on a session before its plan step, as Opus set it (set_route): an FEA solid, a flow round or
#: through the part, or nothing set yet (Opus reads the words, sets the route, or asks what the mesh is for)
EARLY_FEA, EARLY_CFD, EARLY_UNSAID = "fea", "cfd", ""


def _got(fact: Any) -> Any:
    """A fact as it was given: its value, or a zero-argument callable that reads it, called here - at the point the
    check reads that fact - so a fact the answer does not need is never read, and its read raises where it did."""
    return fact() if callable(fact) else fact


def _ref(source: dict | None) -> Any:
    """The geometry source row's two fields as the helpers read them (getattr), None for no upload."""
    if source is None:
        return None
    return SimpleNamespace(suffix_hint=source.get("suffix_hint"), original_filename=source.get("original_filename"))


# --------------------------------------------------------------------------------------------------- which session
def owns_data(session: dict, source: dict | None, choice: Any, settled: Any) -> bool:
    """engineer_chat.owns as data. Never raises: unknown is Opus's part once there is an upload (unknown_owner_data)."""
    try:
        if applies_data(session, source, choice, settled) or early_route_data(session, source, choice, settled) \
                is not None:
            return True
        source = _got(source)
        return source is not None and generic_upload(source) and (solid_path_data(session, choice)
                                                                  or cfd_path_data(session, source)) \
            and not handed_off_data(session, settled)
    except Exception:  # noqa: BLE001
        mine = unknown_owner_data(session, source)
        logger.warning("engineer chat: whether Opus owns the part was not read - taken as %s - session=%s",
                       "Opus's" if mine else "no part yet", session.get("id") or "", exc_info=True)
        return mine


def unknown_owner_data(session: dict, source: dict | None) -> bool:
    """engineer_chat._unknown_owner as data: Opus, once the session has an upload - unless the file itself is one Opus
    has no path for (a whole thermal model). No upload yet: the older intake (False). Never raises."""
    try:
        source = _got(source)
        if source is None:
            return session is not None and bool(session.get("geometry_source_id"))
        return generic_upload(source)
    except Exception:  # noqa: BLE001 - an upload whose row cannot be read: Opus's
        return True


def applies_data(session: dict, source: dict | None, choice: Any, settled: Any) -> bool:
    """engineer_chat.applies as data: an FEA solid or a CFD session at the plan step or after a run."""
    if not (solid_path_data(session, choice) or cfd_path_data(session, source)) or handed_off_data(session, settled):
        return False
    approval = (session.get("intake_gate") or {}).get("approval") or {}
    # no plan yet: the intake's questions still run. The same once the part check was opened again after the plan (the
    # analysis or the openings changed): the old plan's route is over, and the part check speaks until the new plan
    return bool(approval.get("payload")) and not approval.get("part_reopened")


def handed_off_data(session: dict, settled: Any) -> bool:
    """engineer_chat.handed_off as data (`settled`: shell_check.stage_settled's (mesh_as, settled)). Unknown raises."""
    from meshpipeline.application import purpose_map as pm
    if pm.opus_route(list(session.get("messages") or []))[0] != pm.OPUS_NOT:
        return False
    mesh_as, settled = _got(settled)
    return not (settled and mesh_as == pm.MESH_SOLID)


def solid_path_data(session: dict, choice: Any) -> bool:
    """engineer_chat.solid_path as data (`choice`: shell_check.stage_choice's answer)."""
    if session is None or not session.get("id"):
        return False
    from meshpipeline.engines import fea_driver as FD
    state = {"purpose": session.get("purpose") or "",
             "dimensionality": session.get("dimensionality") or "",
             "intake_patches": list(session.get("intake_patches") or [])}
    return FD.applies(state) and stage_says_solid(_got(choice))


def cfd_path_data(session: dict, source: dict | None) -> bool:
    """engineer_chat.cfd_path as data: flow round a body or through a part, from CAD or from a triangle file."""
    if session is None or not session.get("id"):
        return False
    from meshpipeline.engines import cfd_engineer as CE
    return CE.applies({"purpose": session.get("purpose") or "",
                       "dimensionality": session.get("dimensionality") or ""}) \
        and CE.engineer_upload(_ref(_got(source)))


def early_through_data(session: dict) -> bool:
    """engineer_chat.early_through as data: before the plan step, the flow goes through the part as Opus set it. Never
    raises."""
    if session is None or str(session.get("purpose") or "").strip():
        return False
    try:
        from meshpipeline.application import purpose_map as pm
        _kind, reading = pm.opus_route(list(session.get("messages") or []))
        return reading.route == pm.ROUTE_FLOW and reading.topology == "internal"
    except Exception:  # noqa: BLE001 - unknown: round a body, as before
        return False


def purpose_of_data(session: dict, source: dict | None, choice: Any, settled: Any) -> str:
    """engineer_chat.purpose_of as data: "cfd" on a CFD session (or, before the plan step, when Opus set a flow), else
    "fea"."""
    try:
        early = early_route_data(session, source, choice, settled)
    except Exception:  # noqa: BLE001 - unknown: the session's own route, as before
        early = None
    if early is not None:
        return "cfd" if early == EARLY_CFD else "fea"
    return "cfd" if cfd_path_data(session, source) else "fea"


def generic_upload(source: dict | None) -> bool:
    """engineer_chat._generic_upload as data: the upload is read by the generic part check (CAD or a triangle file):
    not a whole thermal model, nor a drawing."""
    ref = _ref(source)
    from meshpipeline.contracts.intake_formats import generic_check
    return generic_check(str(getattr(ref, "suffix_hint", "") or ""), str(getattr(ref, "original_filename", "") or ""))


def stage_says_solid(choice: Any) -> bool:
    """engineer_chat._stage_says_solid as data: the stage's settled choice (shell_check.stage_choice) left the part a
    solid; unknown (None: the read failed) is a solid."""
    return choice not in ("shell", "mixed")


def early_route_data(session: dict, source: dict | None, choice: Any, settled: Any) -> str | None:
    """engineer_chat.early_route as data: EARLY_FEA, EARLY_CFD or EARLY_UNSAID on a session before its plan step whose
    every message Opus answers at once, None when it is not Opus's this way."""
    if session is None or not session.get("id") or session.get("job_id"):
        return None
    ref = source = _got(source)
    if ref is None or not generic_upload(ref) or applies_data(session, source, choice, settled):
        return None
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.engines import cfd_engineer as CE
    messages = list(session.get("messages") or [])
    # (THE LATEST ROUTE OPUS SET WINS: a session whose analysis changed after its check carries the old one in its
    # purpose until the new plan is pressed)
    kind, reading = pm.opus_route(messages)
    if kind == pm.OPUS_NOT:
        return None
    if not reading.route and str(session.get("purpose") or ""):
        return EARLY_CFD if cfd_path_data(session, source) else EARLY_FEA if solid_path_data(session, choice) else None
    if kind == pm.OPUS_FEA:
        return EARLY_FEA if stage_says_solid(_got(choice)) else None
    if reading.route == pm.ROUTE_FLOW and not CE.engineer_upload(_ref(ref)):
        return None
    return EARLY_CFD if kind == pm.OPUS_CFD else EARLY_UNSAID


def openings_due_data(session: dict, source: dict | None, choice: Any, settled: Any) -> bool:
    """card_press._openings_due as data: flow through a part on Opus's early route that the part check has not
    confirmed yet (an inlet and an outlet among intake_patches, and input_kind)."""
    try:
        return early_route_data(session, source, choice, settled) == EARLY_CFD and early_through_data(session) \
            and not through_confirmed_data(session.get("intake_patches"), session.get("input_kind", ""))
    except Exception:  # noqa: BLE001 - unknown holds nothing back (the press checks again)
        return False


# ------------------------------------------------------------------------------------------ what the card lacks
#: the facts card_press.missing reads, in the order it reads them: Opus owns the part (engineer_chat.owns), Opus is
#: still answering (engineer_chat.busy), the part reading (card_press.part_reading: its marker, or None), the
#: openings due (card_press._openings_due), a run going, the name of a study going (study_lead.running_study), and
#: the unit question (unit_clarification.needs_confirmation)
FACTS = ("opus", "answering", "reading", "openings", "run", "study", "unit")


def missing_of(row: dict | None, facts: dict) -> dict:
    """card_press.missing's decision, in its order, over the facts read so far: {"say": the one thing the card still
    lacks, "" when nothing} once it is decided, else {"read": the next fact it needs (a FACTS name)}. Given every fact,
    it always decides. A fact that cannot be read holds nothing back: the caller says "" (the press checks again)."""
    if row is None or row.get("state") == APPROVED:
        return {"say": ""}
    kind = row.get("kind")
    if "opus" not in facts:
        return {"read": "opus"}
    if facts["opus"]:
        if "answering" not in facts:
            return {"read": "answering"}
        if facts["answering"]:
            return {"say": OPUS_ANSWERING}       # (what he typed last may change what is on the card, whatever its kind)
    if kind in ("plan", "study", "family"):
        # (the part is read from the upload on: what the card builds needs it read - 18 Dec)
        if "reading" not in facts:
            return {"read": "reading"}
        reading = facts["reading"]
        if reading is not None and reading["state"] == "running":
            return {"say": READING_FIRST}
        if "openings" not in facts:
            return {"read": "openings"}
        if facts["openings"]:
            return {"say": OPENINGS_FIRST}
    if kind not in ("plan", "change"):
        return {"say": ""}
    if "run" not in facts:
        return {"read": "run"}
    if facts["run"]:
        return {"say": RUN_GOING}
    if "study" not in facts:
        return {"read": "study"}
    going = facts["study"]
    if going:
        return {"say": STUDY_GOING.format(name=going)}
    if kind == "plan":
        if "unit" not in facts:
            return {"read": "unit"}
        if facts["unit"]:
            return {"say": UNIT_TO_OPUS if facts["opus"] else UNIT_FIRST}
    return {"say": ""}


__all__ = ["EARLY_CFD", "EARLY_FEA", "EARLY_UNSAID", "FACTS", "applies_data", "cfd_path_data", "early_route_data",
           "early_through_data", "generic_upload", "handed_off_data", "missing_of", "openings_due_data", "owns_data",
           "purpose_of_data", "solid_path_data", "stage_says_solid", "unknown_owner_data"]
