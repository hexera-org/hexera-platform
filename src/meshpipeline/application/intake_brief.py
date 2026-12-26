# Responsibility: Build the requirements summary the user approves, and the checks it asserts.
# Boundaries: presentation of a decided intent; it decides nothing.
# The card's fields, checks and labels are pure modules (application/brief_card.py, brief_checks.py, brief_labels.py:
# text moved out of here, imported back); this module reads what they are made from.
from __future__ import annotations

import logging
from typing import Any

from meshpipeline.application.brief_card import (  # noqa: F401 - imported back for callers
    _FLOW_WORDS,
    _REPAIR_LABELS,
    _SHELL_WORDS,
    _TET_WORDS,
    _TRIA_WORDS,
    BRIEF_FIELDS,
    UPDATING,
    _clean,
    _fea_declaration,
    _is_fea,
    _mm,
    _params_words,
    _patches,
    _shell_numbers,
    _whole_ask_mm,
    auto_accept_of,
    brief_of,
    costing_now,
    mesh_plan_of,
    repair_goal_of,
    repair_plan_rows,
)
from meshpipeline.application.brief_checks import (  # noqa: F401 - imported back for callers
    _INTERNAL,
    FAIL,
    PASS,
    STATUSES,
    UNKNOWN,
    checks_of,
    user_detail,
)
from meshpipeline.application.brief_labels import _add_display_labels, labelled, loose_said  # noqa: F401

logger = logging.getLogger(__name__)


def build_checks(brief: dict[str, Any]) -> list[dict[str, Any]]:
    """The checks the brief asserts (brief_checks.checks_of, with the loose-surface words brief_labels makes)."""
    return checks_of(brief, loose_said(brief))


def build_brief(session: Any, *, part_matches: dict | None = None,
                stage_plan: dict | None = None) -> dict[str, Any] | None:
    """The request card. `part_matches`: the parts checklist (application/part_matches.view, read off the event
    loop by the caller): "Reading your notes…" while the notes are tied to the parts, then the rows
    "words → parts → size" and the phrases it could not place; left out when the notes name no part.
    `stage_plan`: an FEA part's sizing as the stage made it (fea_check.planned_sizes, read off the loop too) - the plan
    card's numbers (`mesh_plan`, mesh_plan_of) until a typed ask is costed."""
    if session is None or not _clean(getattr(session, "request_txt", None)):
        return None
    # WHAT THE CARD READS beside the session's columns (store reads); the card itself is brief_card.brief_of's, its
    # checks brief_checks', its labels brief_labels' (pure, ported)
    view = _thermal_view(session)
    sheet = None
    if view is not None:
        from meshpipeline.application.thermal_wording import job_sheet
        sheet = job_sheet(view, level=_clean(getattr(session, "requested_mesh_fidelity", None)) or _declared_detail(session),
                          engine=_clean(getattr(session, "mesh_engine", None)) or "snapgrid")
    fea = None
    if _is_fea(_clean(getattr(session, "purpose", None))):
        from meshpipeline.application.card_read import first_read_pending
        from meshpipeline.application.model_spec import plan_kinds, plan_mix, plan_sizes
        fea = {"mix": plan_mix(session), "kinds": plan_kinds(session), "sizes": plan_sizes(session),
               "reading": first_read_pending(session)}
    from meshpipeline.application import loose_surface
    loose = loose_surface.of_session(str(getattr(session, "id", "") or ""))
    brief = brief_of({k: getattr(session, k, None) for k in BRIEF_FIELDS}, sheet=sheet, fea=fea, loose=loose,
                     part_matches=part_matches, stage_plan=stage_plan)
    if brief is None:
        return None
    brief["checks"] = build_checks(brief)
    return labelled(brief)


def _thermal_view(session: Any) -> dict | None:
    """The thermal view the geometry check read from the file (application/thermal_view), when
    the conversation's declaration is a whole thermal model's; None otherwise, or when the check
    cannot be read - the brief is then the generic one."""
    from meshpipeline.application.geometry_confirmation import thermal_declared

    if not thermal_declared(getattr(session, "messages", None) or []):
        return None
    try:
        from meshpipeline.application.geometry_check import read_check

        view = (read_check(str(getattr(session, "id", ""))) or {}).get("thermal")
    except Exception:  # noqa: BLE001 - a brief without its job sheet is still the brief
        return None
    return view if isinstance(view, dict) and view else None


def _declared_detail(session: Any) -> str:
    """The detail level the user picked on the thermal model's panel, as the declaration says it
    ("mesh_fidelity standard"); "" when it says none."""
    import re

    from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK

    for m in reversed(list(getattr(session, "messages", None) or [])):
        if not isinstance(m, dict):
            continue
        text = str(m.get("content") or "")
        if m.get("role") == "assistant" and text.startswith(CONFIRMED_MARK):
            found = re.search(r"\(mesh_fidelity (draft|standard|max)\)", text)
            return found.group(1) if found else ""
    return ""
