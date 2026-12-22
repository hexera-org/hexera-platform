# Responsibility: WHO OWNS THE PART, as plain data (moved out of engineer_chat.py and card_press.py, which build the data
#   from the session and import these back): Opus or an older route (owns), the plan-step half (applies), the early
#   route before the plan step (early_route), the route as it is set (route_read, flow_through), the engineer's job
#   (purpose_of), and the order in which the card's Proceed is held back (missing_of).
# Owns: nothing stored - every function here takes what engineer_chat.py read: the session's columns as a dict
#   (session_fields), with "analysis": what the plan's one record says the part is meshed for (plan_record.analysis of
#   plan_record.read; "" while nothing is set), the geometry source row's suffix_hint and original_filename as a dict (None: no upload), the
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
    OLDER_PLAN,
    OPUS_ANSWERING,
    OPUS_MISSED,
    READING_FIRST,
    RUN_GOING,
    STUDY_GOING,
    UNIT_FIRST,
    UNIT_TO_OPUS,
)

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
    if route_read_data(session)[0] != pm.OPUS_NOT:
        return False
    mesh_as, settled = _got(settled)
    return not (settled and mesh_as == pm.MESH_SOLID)


def route_read_data(session: dict) -> tuple[str, Any]:
    """engineer_chat.route_read as data: WHAT THE PART IS MESHED FOR, as purpose_map.opus_route says it - the plan's one
    record (the session's "analysis") once Opus or a Save of the card set it; else what a session from before that record
    carries on its messages, where a part Opus handed to an older route (opus_meshes false) is kept too."""
    from meshpipeline.application import purpose_map as pm
    to = str(session.get("analysis") or "")
    return pm.set_route_of(to) if to else pm.opus_route(list(session.get("messages") or []))


def route_read_fields(session: dict) -> tuple[str, dict]:
    """route_read_data with the reading as its fields, as purpose_map.opus_route_data gives them (rust/engineer-owner-rs
    ports this: a PurposeReading would cross as plain data, not as the class)."""
    from dataclasses import asdict
    kind, reading = route_read_data(session)
    return kind, asdict(reading)


def route_state_data(session: dict) -> dict:
    """engineer_chat._route_state as data: the purpose and dimensionality the part is on - the record's once it is set
    (Opus meshes solids and 3D flows), else the session's own columns, as its last plan wrote them."""
    from meshpipeline.application.plan_record import RUN_PURPOSE
    purpose = RUN_PURPOSE.get(str(session.get("analysis") or ""))
    if purpose:
        return {"purpose": purpose, "dimensionality": "3D"}
    return {"purpose": session.get("purpose") or "", "dimensionality": session.get("dimensionality") or ""}


def solid_path_data(session: dict, choice: Any) -> bool:
    """engineer_chat.solid_path as data (`choice`: shell_check.stage_choice's answer)."""
    if session is None or not session.get("id"):
        return False
    from meshpipeline.engines import fea_driver as FD
    state = {**route_state_data(session),
             "intake_patches": list(session.get("intake_patches") or [])}
    return FD.applies(state) and stage_says_solid(_got(choice))


def cfd_path_data(session: dict, source: dict | None) -> bool:
    """engineer_chat.cfd_path as data: flow round a body or through a part, from CAD or from a triangle file."""
    if session is None or not session.get("id"):
        return False
    from meshpipeline.engines import cfd_engineer as CE
    return CE.applies(route_state_data(session)) \
        and CE.engineer_upload(_ref(_got(source)))


def flow_through_data(session: dict) -> bool:
    """engineer_chat.flow_through as data: the flow goes through the part - as it is set (route_read_data), else as the
    session's last plan was. Never raises."""
    if session is None:
        return False
    try:
        from meshpipeline.application import purpose_map as pm
        _kind, reading = route_read_data(session)
        if reading.route:
            return reading.route == pm.ROUTE_FLOW and reading.topology == "internal"
        from meshpipeline.engines import cfd_engineer as CE
        return CE.internal_flow({"purpose": session.get("purpose") or ""})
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
    # (THE LATEST ROUTE OPUS SET WINS: a session whose analysis changed after its check carries the old one in its
    # purpose until the new plan is pressed)
    kind, reading = route_read_data(session)
    if kind == pm.OPUS_NOT:
        return None
    if not reading.route and str(session.get("purpose") or ""):
        return EARLY_CFD if cfd_path_data(session, source) else EARLY_FEA if solid_path_data(session, choice) else None
    if kind == pm.OPUS_FEA:
        return EARLY_FEA if stage_says_solid(_got(choice)) else None
    if reading.route == pm.ROUTE_FLOW and not CE.engineer_upload(_ref(ref)):
        return None
    return EARLY_CFD if kind == pm.OPUS_CFD else EARLY_UNSAID


# ------------------------------------------------------------------------------------------ what the card lacks
#: the facts card_press.missing reads, in the order it reads them: Opus owns the part (engineer_chat.owns), Opus is
#: still answering (engineer_chat.busy), when the newest message Opus never answered was sent (engineer_chat.missed: 0
#: when none), the part reading (card_press.part_reading: its marker, or None), what the card still needs of the part
#: (card_part.lacks' words, "" when nothing), a run going, the name of a study going (study_lead.running_study), and the
#: unit question (unit_clarification.needs_confirmation)
FACTS = ("opus", "answering", "missed", "reading", "lacks", "run", "study", "unit")


def missing_of(row: dict | None, facts: dict) -> dict:
    """card_press.missing's decision, in its order, over the facts read so far: {"say": the one thing the card still
    lacks, "" when nothing} once it is decided, else {"read": the next fact it needs (a FACTS name)}. Given every fact,
    it always decides. A fact that cannot be read holds nothing back: the caller says "" (the press checks again)."""
    if row is None or row.get("state") == APPROVED:
        return {"say": ""}
    if row.get("unread"):
        return {"say": OLDER_PLAN}
    kind = row.get("kind")
    if "opus" not in facts:
        return {"read": "opus"}
    if facts["opus"]:
        # (a message of the user's that Opus has not read yet, or never got to: no run starts from a card older than
        # the last message)
        if "answering" not in facts:
            return {"read": "answering"}
        if facts["answering"]:
            return {"say": OPUS_ANSWERING}       # (what he typed last may change what is on the card, whatever its kind)
        if "missed" not in facts:
            return {"read": "missed"}
        if facts["missed"] > float(row.get("at") or 0.0):
            return {"say": OPUS_MISSED}
    if kind in ("plan", "study", "family"):
        # (the part is read from the upload on: what the card builds needs it read - 18 Dec)
        if "reading" not in facts:
            return {"read": "reading"}
        reading = facts["reading"]
        if reading is not None and reading["state"] == "running":
            return {"say": READING_FIRST}
        if "lacks" not in facts:
            return {"read": "lacks"}
        if facts["lacks"]:
            return {"say": facts["lacks"]}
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
           "flow_through_data", "generic_upload", "handed_off_data", "missing_of", "owns_data", "purpose_of_data",
           "route_read_data", "route_read_fields", "route_state_data", "solid_path_data", "stage_says_solid",
           "unknown_owner_data"]
