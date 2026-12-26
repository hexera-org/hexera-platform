# Responsibility: The checks a plan card's brief asserts (the requirement captured, the engine x purpose x input gate,
#   the boundary roles, the dimensionality, unique names, the submission), each with what the card shows and what
#   stays internal. Text moved unchanged out of application/intake_brief.py, which imports these names back
#   (build_checks there is `checks_of` with the loose-surface words brief_labels makes).
# Boundaries: pure - over the brief only; the compatibility gate is agents/intake/validation's (pure).
# Collaborates with: application/intake_brief.py, application/brief_card.py and brief_labels.py;
#   rust/brief-checks-rs is checked against this module.
"""THE PLAN CARD'S CHECKS: text moved unchanged out of application/intake_brief.py."""
from __future__ import annotations

import logging
import re
from typing import Any, Final

from meshpipeline.application.brief_card import _is_fea

#: (the brief's own log, as before the move)
logger = logging.getLogger("meshpipeline.application.intake_brief")


# The check vocabulary. Closed on purpose: a check is a statement the
# application can stand behind, not a free-form label.
PASS: Final = "pass"        # noqa: S105 - a check verdict, not a credential
FAIL: Final = "fail"
UNKNOWN: Final = "unknown"          # not evaluable from what was finalized
STATUSES: Final[frozenset[str]] = frozenset({PASS, FAIL, UNKNOWN})

#: Text that is the system's own bookkeeping, never a sentence for the user: a parameter key, a
#: field name, an instruction to the intake model. A check's detail carrying any of it is kept off
#: the card (in the check's "internal" field and the log) - the card says only what a person reads.
_INTERNAL = re.compile(r"engine_params|intake_params|missing required param|ask the user|param '\w+'")


def user_detail(detail: str) -> tuple[str, str]:
    """(what the card shows, what stays internal) for a check's detail."""
    text = str(detail or "").strip()
    if text and _INTERNAL.search(text):
        return "", text
    return text, ""


def checks_of(brief: dict[str, Any], loose_said: str | None = None) -> list[dict[str, Any]]:
    """intake_brief.build_checks: the checks the brief asserts. `loose_said`: how a model of loose surfaces is meshed
    for flow around it (brief_labels.loose_said: loose_surface.meshed_words of the engine), None when it is not said or
    could not be made. Pure."""
    checks: list[dict[str, Any]] = []

    def add(cid: str, label: str, status: str, detail: str = "") -> None:
        if status not in STATUSES:
            raise ValueError(f"{status!r} is not a check status")
        shown, internal = user_detail(detail)
        row = {"id": cid, "label": label, "status": status,
               "detail": shown, "stage": "intake",
               "sequence": len(checks) + 1}
        if internal:
            logger.info("intake brief: check %s detail kept off the card: %s", cid, internal[:300])
            row["internal"] = internal
        checks.append(row)

    purpose = brief.get("purpose")
    engine = brief.get("engine")
    input_kind = brief.get("input_kind")
    dimensionality = brief.get("dimensionality")
    patches = brief.get("boundary_assignments") or []

    # 1. the requirement text and the reviewer's criteria both exist
    has_req = bool(brief.get("requirements_text"))
    has_brief = bool(brief.get("review_brief_text"))
    add("requirements_captured",
        "Requirements captured and acceptance criteria written",
        PASS if (has_req and has_brief) else FAIL,
        "" if (has_req and has_brief) else
        "the submission is missing its requirement summary or its reviewer criteria")

    # 2. engine x purpose x input admissibility - the real compatibility gate
    if engine and purpose and input_kind:
        try:
            from meshpipeline.agents.intake.validation import check_engine_compatibility
            r = check_engine_compatibility(str(engine), str(purpose), str(input_kind))
            ok = r.get("result") == "supported"
            if brief.get("check_mode") == "thermal":
                # a thermal model's sheet speaks in words, not in the registry's keys
                from meshpipeline.engines.registry import engine_label
                add("engine_compatible",
                    f"{engine_label(str(engine), start=True)} meshes this thermal model for a conjugate "
                    "heat-transfer solve", PASS if ok else FAIL, "" if ok else str(r.get("explanation") or ""))
            else:
                # a supported engine needs no explanation on the card (the admission's message is
                # about what is still open, which the intake settles - FEA sets its element order)
                # in words, never the registry's keys ("snappy", "external_cfd", "solid-body")
                from meshpipeline.engines.cell_census import planned_engine_words
                from meshpipeline.engines.purposes import purpose_label
                from meshpipeline.engines.registry import engine_label
                # LAD-cfd-tmp3: no "hex core" on a flow the CAD-fitted mesher builds no cube core for
                label = engine_label(str(engine), start=True)
                who = planned_engine_words(str(engine), str(purpose), label)
                # NOTE-spec20: a model with hex or mixed parts is named by what will be built
                from meshpipeline.application.model_spec import plan_engine_words
                who = plan_engine_words(brief.get("model_kinds")) or who
                if who != label:
                    who = who[:1].upper() + who[1:]
                said = f"{who} can mesh this part for {purpose_label(str(purpose))}"
                if ok and brief.get("loose_surfaces") and str(purpose) == "external_cfd":
                    # LOOSE-3: a wrapped mesh is never silent - how loose surfaces are meshed for flow around them
                    said = _said(loose_said)
                add("engine_compatible", said, PASS if ok else FAIL, "" if ok else str(r.get("explanation") or ""))
        except Exception:
            # A gate that cannot run is not a gate that passed.
            add("engine_compatible", "Engine, purpose and input are compatible",
                UNKNOWN, "the compatibility gate could not be evaluated")
    else:
        add("engine_compatible", "Engine, purpose and input are compatible",
            UNKNOWN, "engine, purpose or input kind was never settled")

    # 3. boundary roles are the ones this purpose admits
    if purpose and patches:
        try:
            from meshpipeline.engines.purposes import PURPOSES, purpose_keys
            if purpose in set(purpose_keys()):
                allowed = set(PURPOSES[purpose].boundary_roles)
                bad = sorted({p["role"] for p in patches if p.get("role") not in allowed})
                from meshpipeline.engines.purposes import purpose_label
                add("boundary_roles_valid",
                    f"{len(patches)} boundary assignment(s) valid for {purpose_label(str(purpose))}",
                    PASS if not bad else FAIL,
                    "" if not bad else f"roles not admitted by {purpose}: {', '.join(bad)}")
            else:
                add("boundary_roles_valid", "Boundary roles are valid for the purpose",
                    UNKNOWN, f"{purpose} is not a known purpose")
        except Exception:
            add("boundary_roles_valid", "Boundary roles are valid for the purpose",
                UNKNOWN, "the boundary vocabulary could not be resolved")
    elif purpose and _is_fea(purpose):
        # AN FEA PART declares no boundaries on purpose: supports and loads are the user's to set in
        # their own solver, on faces the deck names one by one
        add("boundary_roles_valid", "Supports and loads: set in your own solver (every face is named)", PASS)
    elif purpose and brief.get("check_mode") == "thermal":
        # A WHOLE THERMAL MODEL declares no boundaries on purpose: the air box's sides are the
        # file's, open to the room unless the file puts a fan, a vent or a wall there
        add("boundary_roles_valid", "The air box's sides are kept as the file has them", PASS)
    elif purpose:
        # A purpose that needs no patches is not a failure; say so rather than pass.
        add("boundary_roles_valid", "Boundary roles are valid for the purpose",
            UNKNOWN, "no boundary assignments were declared")

    # 4. dimensionality is one the system models
    if dimensionality:
        try:
            from meshpipeline.pipeline.enums import Dimensionality
            ok = dimensionality in {d.value for d in Dimensionality}
            add("dimensionality_known", f"Dimensionality {dimensionality} is supported",
                PASS if ok else FAIL,
                "" if ok else f"{dimensionality} is not a modelled dimensionality")
        except Exception:
            add("dimensionality_known", "Dimensionality is supported", UNKNOWN, "")

    # 5. names are unique - the viewer maps a selection back by name
    names = [p["name"] for p in patches]
    if names:
        dupes = sorted({n for n in names if names.count(n) > 1})
        add("boundary_names_unique", "Boundary names are unique",
            PASS if not dupes else FAIL,
            "" if not dupes else f"duplicated: {', '.join(dupes)}")

    # 6. the brief was structurally admitted. This reports WHETHER authorization
    #    exists, never the token that carries it.
    add("submission_authorized", "Submission authorized for dispatch",
        PASS if brief.get("submitted") else UNKNOWN,
        "" if brief.get("submitted") else "the brief has not been submitted yet")

    return checks



def _said(loose_said: str | None) -> str:
    """The loose-surface words checks_of was given; raises when they could not be made (the gate is then "could not be
    evaluated", as when meshed_words raised there)."""
    if loose_said is None:
        raise ValueError("the loose surfaces' words could not be made")
    return loose_said


__all__ = ["FAIL", "PASS", "STATUSES", "UNKNOWN", "checks_of", "user_detail"]
