# Responsibility: THE PART'S ROWS ON THE CARD AS VALUES (split out of application/card_part.py, text unchanged): the
#   part's rows and the flow's defaults beside the plan's own, what the card still needs of the part before Proceed, and
#   the part's own size for the values it cannot have.
# Owns: the rows' keys and choices (UNIT ... SET_UNIT), part_rows, default_rows, live_rows, lacks, is_part.
# Boundaries: pure - no store, no session row, no DB, no clock, no model. Reading the part (part_of), keeping a Save on
#   the plan's record and the run made from a revision stay in application/card_part.py, which imports these back.
"""THE PART'S ROWS ON THE CARD (see application/card_part.py for the part as each revision holds it)."""
from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

UNIT, FILE, FLOW, REFERENCE, OPENING = "part.unit", "part.file", "part.flow", "part.reference", "part.opening"
#: the far field's ground row (default_rows), and what the card says when its mesher cannot lay that ground
GROUND = "ground"
UNITS = (("mm", "Millimetres"), ("cm", "Centimetres"), ("m", "Metres"), ("in", "Inches"))
FILES = (("body-surface", "Hollow wall"), ("fluid-domain", "Fluid volume"),
         ("solid-body", "Solid body"), ("solid-assembly", "Assembly"))
FLOWS = (("external", "Around the part"), ("internal", "Through the part"))
ROLES = (("inlet", "Inlet"), ("outlet", "Outlet"), ("not_an_opening", "Not an opening"))
#: a value the part check does not have yet
CHOOSE = "Choose"
#: far-field margin (engines/far_field) -> its row
_MARGINS = (("up", "domain.upstream"), ("down", "domain.downstream"), ("side", "domain.sides"), ("vert", "domain.top"))
UNIT_ALONE = "Save the unit first: the lengths are read again in it."
SET_OPENINGS = "Set {due} here or on the part. Proceed opens then."
PLAN_OF_OTHER = "The plan on this card is for {had}, and the part is set for {now}. Ask Opus for the plan in the chat."
SET_UNIT = "Choose the file's unit. Proceed opens then."
SET_GROUND = "{why}. Proceed opens then."


def _positive(v: Any) -> float | None:
    from meshpipeline.engineer.ws_tools.stage_inputs import _positive as positive
    return positive(v)


def _choices(value: Any, options: tuple) -> tuple[Any, list[dict[str, Any]]]:
    """(the value, its choices): one that is not known yet is said as a choice still to make."""
    allowed = [{"value": v, "label": label} for v, label in options]
    if any(v == value for v, _label in options):
        return value, allowed
    return "", [{"value": "", "label": CHOOSE}, *allowed]


def part_rows(stage: dict[str, Any], unit: str, *, editable: bool = True, axis: str = "") -> list[dict]:
    """The part's rows: its unit always (`editable`: not once it was meshed in it); on a flow part the flow, with the
    reference length of a flow around it (along `axis`), or what the file is and the openings of a flow through it. An opening with no
    role set says so. A hole read as no opening is shown once a role was set for it, or while the part has too few
    openings for an inlet and an outlet; the place an opening was corrected away from is not."""
    from meshpipeline.application.card_form import _setting
    from meshpipeline.engineer.ws_tools.stage_inputs import CLOSED

    def choice(key: str, value: Any, options: tuple, *, can: bool = True, **kw: Any) -> dict:
        value, allowed = _choices(value, options)
        return _setting(key, value, editable=can, allowed=allowed, **kw)
    rows = [choice(UNIT, unit, UNITS, can=editable)]
    if not stage:
        return rows
    if stage.get("flow") == "external":
        rows.append(choice(FLOW, "external", FLOWS))
        ref = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None
        size = _size(stage)
        if not ref and size is not None:
            ref = _ruler(stage, size, axis or flow_direction(stage))[0]
        if ref:
            rows.append(_setting(REFERENCE, float(f"{ref:.6g}"), editable=True))
        return rows
    # (what the file is says which side of it the fluid is on: a flow around the part takes its outside whatever it is)
    rows += [choice(FILE, stage.get("input_kind"), FILES), choice(FLOW, stage.get("flow"), FLOWS)]
    openings = [o for o in stage.get("openings") or [] if isinstance(o, dict) and o.get("id") is not None]
    short = sum(1 for o in openings if o.get("role") != CLOSED) < 2
    for o in openings:
        if o.get("role") == CLOSED and (o.get("moved") or not o.get("set") and not short):
            continue
        row = choice(OPENING, o.get("role") if o.get("set") else None, ROLES, where=[str(o["id"])])
        rows.append({**row, "label": str(o.get("name") or "") or f"Opening {o['id']}"})
    return rows


def _size(stage: dict[str, Any]) -> list[float] | None:
    size = stage.get("size_mm")
    if not isinstance(size, list) or len(size) != 3:
        return None
    got = [_positive(v) for v in size]
    return [float(v) for v in got if v] if all(got) else None


def flow_direction(stage: dict[str, Any]) -> str:
    """The way the flow runs when no command says it: the stage's, else as the mesher takes it - along the length of a
    long or flat body, else +x."""
    axis = str(stage.get("flow_axis") or "").lower()
    from meshpipeline.application.card_form import _FLOWS
    if axis in _FLOWS:
        return axis
    from meshpipeline.contracts.geometry_fields import long_axis
    along = long_axis(_size(stage) or [])
    if along and not (stage.get("grounded") and str(stage.get("up_axis") or "+z")[-1:] == along[0]):
        return "+" + along[0]
    return "+x"


def _ruler(stage: dict[str, Any], size: list[float], axis: str) -> tuple[float, bool]:
    """(the length one far-field body length is, in mm, for a flow along `axis`; whether the body is flat across it)."""
    from meshpipeline.engines import far_field as FF
    typed = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None
    ref, flat, _words = FF.chosen_ruler([0.0] * 3, size, axis, {"reference_length_m": typed,
                                                                "reference_length_typed": bool(typed)})
    return FF.ruler_of([0.0] * 3, size, axis, ref), flat


def default_rows(form: dict[str, Any], stage: dict[str, Any]) -> list[dict]:
    """THE DIRECTION AND THE FAR FIELD THE BUILD USES WHEN NOTHING SET THEM, for a flow around the part: the rows the
    plan does not have, with the values the platform's one far-field rule gives (engines/far_field), in body lengths,
    or in the plan's own unit when it set some of the sides in mm; and beside each side, set or not, what a body length
    is in mm and whether it is above the ground alone. None for a flow through the part."""
    from meshpipeline.application.card_form import _FLOWS, ABOVE, ABOVE_AND_BELOW, _choice, _setting
    from meshpipeline.engines import far_field as FF
    have = {r.get("key"): r for r in form.get("settings") or []}
    if stage.get("flow") != "external" or have.get("mesher", {}).get("value") == "shell":
        return []
    rows = []
    axis = str((have.get("flow.direction") or {}).get("value") or flow_direction(stage))
    if "flow.direction" not in have:
        rows.append(_setting("flow.direction", axis, editable=True,
                             allowed=[_choice(d, d.replace("-", "\u2212")) for d in _FLOWS]))
    if "ground" not in have:
        rows.append(_setting("ground", bool(stage.get("grounded")), editable=True,
                             allowed=[_choice(True, "Yes"), _choice(False, "No")]))
    size = _size(stage)
    if size is None:
        return rows
    ruler, flat = _ruler(stage, size, axis)
    margins = FF.margins_from(None, None, flat=flat)
    in_mm = any(have.get(key, {}).get("unit") == "mm" for _k, key in _MARGINS)
    ground = bool((have.get("ground") or {}).get("value", stage.get("grounded")))
    lengths = {a: float(f"{_ruler(stage, size, '+' + a)[0]:.6g}") for a in "xyz"}
    for name, key in _MARGINS:
        unit = have[key].get("unit") if key in have else "mm" if in_mm else "body lengths"
        beside = {**({"lengths_mm": lengths} if unit != "mm" else {}),
                  **({"label": ABOVE if ground else ABOVE_AND_BELOW} if key == "domain.top" else {})}
        if key in have:
            rows.append({"key": key, **beside})
            continue
        value = float(f"{margins[name] * ruler:.4g}") if in_mm else margins[name]
        rows.append({**_setting(key, value, editable=True, unit=unit), **beside})
    return rows


def live_rows(session: Any, form: dict[str, Any] | None, part: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every row the card shows beside the plan's own, from the part this revision holds; [] on a card with no plan form.
    Never raises."""
    if not form or not form.get("settings") or not part:
        return []
    try:
        stage = part.get("stage") or {}
        axis = next((str(r.get("value")) for r in form["settings"] if r.get("key") == "flow.direction"), "")
        # (a part that was meshed keeps the unit it was meshed in)
        return [*part_rows(stage, str(part.get("unit") or ""), editable=getattr(session, "job_id", None) is None, axis=axis),
                *default_rows(form, stage)]
    except Exception:  # noqa: BLE001 - the plan's own rows stand
        logger.warning("card part: the part's rows were not read - session=%s", getattr(session, "id", ""),
                       exc_info=True)
        return []


def lacks(form: dict[str, Any] | None, part: dict[str, Any] | None) -> tuple[str, str]:
    """(what the card still needs of the part before Proceed, the row it is set on): a plan for the analysis the part is
    set for now, an inlet and an outlet on a flow through it, and on a flow around it a mesher that can stand the part
    on the ground the card has on (run_of refuses the press otherwise). ("", "") when nothing."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.ws_tools.stage_inputs import openings_due
    to = str((part or {}).get("analysis") or "")
    goal = (form or {}).get("goal") or {}
    if to in PLAN.RUN_PURPOSE and goal.get("analysis"):
        had = PLAN.OF_FLOW.get(str(goal.get("flow") or ""), PLAN.CFD) if goal["analysis"] == "cfd" else PLAN.FEA
        if had != to and not (had == PLAN.CFD and to != PLAN.FEA):
            return PLAN_OF_OTHER.format(had=PLAN.WHAT[had], now=PLAN.WHAT[to]), ""
    stage = (part or {}).get("stage") or {}
    if to == PLAN.EXTERNAL:
        why = _ground_lacks(form, stage)
        return (SET_GROUND.format(why=why), GROUND) if why else ("", "")
    if to != PLAN.INTERNAL:
        return "", ""
    due = openings_due({**stage, "flow": "internal"})
    return (SET_OPENINGS.format(due=due), OPENING if stage.get("openings") else "") if due else ("", "")


def _ground_lacks(form: dict[str, Any] | None, stage: dict[str, Any]) -> str:
    """THE CARD SAYS PROCEED IS READY ONLY WHEN PROCEED CAN START IT (prod, 24 Dec: the part check guessed the part
    stands on the ground, Opus planned cfMesh, the card said can_approve and every press answered 409): why the ground
    on the card and its mesher cannot go together, read as run_of reads them (_no_ground); "" when they can or the card
    has no plan form. Never raises: the press still refuses on its own."""
    if not form or not form.get("settings"):
        return ""
    try:
        from meshpipeline.application.card_form import with_live
        from meshpipeline.application.card_run import _no_ground
        shown = with_live(form, default_rows(form, stage))
        row: dict[str, Any] = next((r for r in shown.get("settings") or [] if r.get("key") == GROUND and not r.get("where")),
                                   {})
        return _no_ground(shown) if row.get("value") else ""
    except Exception:  # noqa: BLE001 - the press reads it again and refuses with the same words
        logger.warning("card part: the ground and the mesher were not read together", exc_info=True)
        return ""


def is_part(op: Any) -> bool:
    return isinstance(op, dict) and str(op.get("key") or "").startswith("part.")


def part_size_of(stage: dict[str, Any], check: Any) -> dict[str, Any]:
    """THE PART'S OWN SIZE, for the values it cannot have (card_form.edit_form): {"size_mm", "opening_mm": the narrowest
    inlet or outlet of a flow through it}; what is not known is left out. Never raises. `check`: the part check as
    card_part.part_size read it (geometry_check.read_check), None when the stage's own size was enough."""
    out: dict[str, Any] = {}
    try:
        size = _size(stage) or _size((check or {}).get("facts") or {})
        if size:
            out["size_mm"] = size
        if stage.get("flow") == "internal":
            wide = [min((v for v in (_positive(o.get(k)) for k in ("diameter_mm", "width_mm", "height_mm")) if v),
                        default=0.0) for o in stage.get("openings") or [] if o.get("set") and o.get("role") in ("inlet", "outlet")]
            if wide and all(wide):
                out["opening_mm"] = min(wide)
    except Exception:  # noqa: BLE001 - what is not known is not checked
        logger.warning("card part: the part's size was not read", exc_info=True)
    return out

def live_rows_of(job_id: Any, form: dict[str, Any] | None, part: dict[str, Any] | None) -> list[dict[str, Any]]:
    """live_rows with the session's run as a value (the one thing it reads of the session): `job_id` the session's run,
    None before one."""
    return live_rows(SimpleNamespace(id="", job_id=job_id), form, part)


def up_of(form: dict[str, Any] | None, stage: dict[str, Any]) -> str | None:
    """Which way is up in the file: as the ground on the card was set with, else as the part check has it."""
    said = [c.get("up") for c in (form or {}).get("commands") or [] if c.get("op") == "ground" and c.get("up")]
    return str(said[-1]) if said else stage.get("up_axis") or None


__all__ = ["up_of", "CHOOSE", "FILE", "FILES", "FLOW", "FLOWS", "GROUND", "OPENING", "PLAN_OF_OTHER", "REFERENCE", "ROLES",
           "SET_GROUND", "SET_OPENINGS",
           "SET_UNIT", "UNIT", "UNITS", "UNIT_ALONE", "_size", "default_rows", "flow_direction", "is_part", "lacks",
           "live_rows_of", "part_rows", "part_size_of"]
