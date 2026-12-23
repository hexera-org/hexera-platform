# Responsibility: WHAT THE PART IS MESHED FOR, ON THE CARD (22 Dec: everything configurable is on the card): the file's unit,
#   what the file is, a flow around the part (its direction, the ground, the reference length, the far field) or through
#   it (its openings) - and what a press of Proceed gives the run, made from the card's revision alone.
# Owns: the part as each revision of the card holds it (part_of), its rows, what a Save of them sets on the plan's record,
#   and the run's inputs from a revision (run_of).
# Boundaries: one record says it (application/plan_record; what was measured is the part check's): the card holds a copy
#   per revision, taken again when the record or the check moves on (application/card_press), so what is drawn, what is
#   pressed and what runs are the same. No HTTP, no database, no model.
# Collaborates with: application/plan_record.py, engineer/ws_tools/stage_inputs.py (the openings), application/card_form.py
#   (the form, its checks), application/card_press.py (draws, saves and presses), engines/far_field.py (the default
#   margins), agents/intake/approval.engineer_payload (takes run_of).
from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

UNIT, FILE, FLOW, REFERENCE, OPENING = "part.unit", "part.file", "part.flow", "part.reference", "part.opening"
UNITS = (("mm", "Millimetres"), ("cm", "Centimetres"), ("m", "Metres"), ("in", "Inches"))
FILES = (("body-surface", "Hollow wall"), ("fluid-domain", "Fluid volume"),
         ("solid-body", "Solid body"), ("solid-assembly", "Assembly"))
FLOWS = (("external", "Around the part"), ("internal", "Through the part"))
ROLES = (("inlet", "Inlet"), ("outlet", "Outlet"), ("not_an_opening", "Not an opening"))
#: a value the part check does not have yet
CHOOSE = "Choose"
#: far-field margin (engines/far_field) -> its row
_MARGINS = (("up", "domain.upstream"), ("down", "domain.downstream"), ("side", "domain.sides"), ("vert", "domain.top"))

#: the turn nobody typed that plans again after a change of the flow or the unit
REPLAN_KIND = "card changed"
REPLAN_TEXT = ("[Nobody typed this. The user changed the part on the card and saved it: {said}. The plan was for the part "
               "as it was. Make the plan again for the part as it is now: choose the mesher "
               "and set the commands that fit, drop the ones that do not, and show the new plan. If something it needs "
               "is not known, ask for that in one short line.]")
UNIT_ALONE = "Save the unit first: the lengths are read again in it."
SET_OPENINGS = "Set {due} here or on the part. Proceed opens then."
PLAN_OF_OTHER = "The plan on this card is for {had}, and the part is set for {now}. Ask Opus for the plan in the chat."
#: a far field set so small that the part blocks much of the flow (tight)
TIGHT = "The part can block {much} of the flow in this far field. Under {usual} is usual."
SET_UNIT = "Choose the file's unit. Proceed opens then."


def _positive(v: Any) -> float | None:
    from meshpipeline.engineer.ws_tools.stage_inputs import _positive as positive
    return positive(v)


def _choices(value: Any, options: tuple) -> tuple[Any, list[dict[str, Any]]]:
    """(the value, its choices): one that is not known yet is said as a choice still to make."""
    allowed = [{"value": v, "label": label} for v, label in options]
    if any(v == value for v, _label in options):
        return value, allowed
    return "", [{"value": "", "label": CHOOSE}, *allowed]


def stage_of(session_id: str) -> dict[str, Any]:
    """The part as measured, for the flow that is set, with what Opus and the user set; {} on FEA or with no flow set.
    Never raises."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    try:
        return SI._stage(str(session_id))[0] or {}
    except Exception:  # noqa: BLE001 - the card is drawn without the part's rows
        logger.warning("card part: the stage was not read - session=%s", session_id, exc_info=True)
        return {}


#: of the measured part, what the card's rows and its run are made from
_STAGE = ("part", "input_kind", "flow", "openings", "seed_point_mm", "size_mm", "scale_to_m", "up_axis", "flow_axis",
          "grounded", "reference_length_mm", "reference_length_typed", "air_region", "leaks", "perforated_answer")


def part_of(session_id: str) -> dict[str, Any]:
    """THE PART AS THE CARD HOLDS IT: {"analysis" (application/plan_record), "unit", "scale_to_m", "stage"} - the unit it
    is read in, and for a flow what was measured with what is set."""
    import json

    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application.engineer_part import bound_unit
    sid = str(session_id)
    stage = stage_of(sid)
    unit = bound_unit(sid) or {}
    got = {"analysis": PLAN.analysis(PLAN.read(sid)), "unit": str(unit.get("unit") or ""),
           "scale_to_m": unit.get("scale_to_metres"), "stage": {k: stage[k] for k in _STAGE if stage.get(k) is not None}}
    return json.loads(json.dumps(got, default=str))


def settle_record(session: Any) -> None:
    """A PART FROM BEFORE ITS RECORD KEPT THE ANALYSIS (application/plan_record): what the session was planned for, and
    the openings, direction and length it was confirmed with, are written on the record once, so its card and the next
    run read the one place (only on a part Opus owns: card_press asks first). Nothing on a part whose record says it.
    Never raises."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    sid = str(session.id)
    try:
        record = PLAN.read(sid)
        if record.get("analysis"):
            return
        _kind, reading = EC.route_read(session)
        to = PLAN.analysis(record) or {pm.ROUTE_FEA: PLAN.FEA, pm.ROUTE_FLOW: PLAN.OF_FLOW.get(reading.topology, "")}.get(
            reading.route, "") or next((a for a, p in PLAN.RUN_PURPOSE.items()
                                        if p == str(getattr(session, "purpose", "") or "")), "")
        if not to:
            return
        inputs = dict(record.get(SI.INPUTS) or {})
        was = _confirmed(sid)
        if was.get("flow") and was["flow"] == PLAN.ANALYSES[to][1]:
            scale = was.get("scale_to_m")
            edits = {str(k): dict(v) for k, v in (inputs.get("openings") or {}).items() if isinstance(v, dict)}
            for o in was.get("openings") or []:
                if isinstance(o, dict) and o.get("id") is not None and o.get("role") in SI.ROLES:
                    edits[str(o["id"])] = {**edits.get(str(o["id"]), {}), "role": o["role"], "at": SI.place_of(o, scale),
                                           **({"name": str(o["name"])[:40]} if o.get("name") else {})}
            if edits and to == PLAN.INTERNAL:
                inputs["openings"] = edits
            if was.get("input_kind"):
                inputs.setdefault("input_kind", was["input_kind"])
            if was.get("reference_length_typed") and _positive(was.get("reference_length_mm")):
                inputs.setdefault("reference_length_mm", _positive(was["reference_length_mm"]))
        if GC.keep_opus_stage(sid, {**record, "analysis": to, "flow": PLAN.ANALYSES[to][1],
                                    **({SI.INPUTS: inputs} if inputs else {})}):
            PLAN.draw(sid)
    except Exception:  # noqa: BLE001 - the next read of the card does it
        logger.warning("card part: the part's record was not settled - session=%s", sid, exc_info=True)


def _confirmed(session_id: str) -> dict[str, Any]:
    import json

    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - none
        return {}
    return got if isinstance(got, dict) else {}


# ------------------------------------------------------------------------------------------------------ the rows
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
    in_mm = any(have.get(key, {}).get("unit") == "mm" for _k, key in _MARGINS)
    ground = bool((have.get("ground") or {}).get("value", stage.get("grounded")))
    margins = FF.own_margins([0.0] * 3, size, axis, ruler, flat=flat, up_axis=stage.get("up_axis"), floor=ground)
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


def tight(form: dict[str, Any] | None, stage: dict[str, Any]) -> str:
    """WHAT A FAR FIELD SET THIS SMALL MEANS, on the card's rows as shown: the share of the flow the part (its bounding
    box) can block, past the usual limit. It is said and nothing is changed or held back - the user's room is built.
    "" within the limit, or with nothing to say it from."""
    from meshpipeline.engines import far_field as FF
    rows = {r.get("key"): r for r in (form or {}).get("settings") or [] if not r.get("where")}
    size = _size(stage)
    if stage.get("flow") != "external" or size is None or not all(key in rows for _k, key in _MARGINS):
        return ""
    axis = str((rows.get("flow.direction") or {}).get("value") or flow_direction(stage))
    ruler = _ruler(stage, size, axis)[0]
    room = {name: (_positive(rows[key].get("value")) or 0.0) / (ruler if rows[key].get("unit") == "mm" else 1.0)
            for name, key in _MARGINS}
    lo, hi = FF.far_field_box([0.0] * 3, size, room, flow_axis=axis, reference_length_m=ruler,
                              up_axis=stage.get("up_axis"))
    ax = FF.flow_axis_of(axis)[0]
    side, vert = FF.side_and_vertical(ax, stage.get("up_axis"))
    if (rows.get("ground") or {}).get("value"):
        lo[vert] = 0.0
    much = FF.blocked_words(FF.blocked_share(size[side] * size[vert], lo, hi, ax))
    return TIGHT.format(much=much, usual=f"{FF.BLOCKAGE_MAX:.0%}") if much else ""


def part_size(session_id: str, stage: dict[str, Any]) -> dict[str, Any]:
    """THE PART'S OWN SIZE, for the values it cannot have (card_form.edit_form): {"size_mm", "opening_mm": the narrowest
    inlet or outlet of a flow through it}; what is not known is left out. Never raises."""
    from meshpipeline.application import geometry_check as GC
    out: dict[str, Any] = {}
    try:
        size = _size(stage) or _size((GC.read_check(str(session_id)) or {}).get("facts") or {})
        if size:
            out["size_mm"] = size
        if stage.get("flow") == "internal":
            wide = [min((v for v in (_positive(o.get(k)) for k in ("diameter_mm", "width_mm", "height_mm")) if v),
                        default=0.0) for o in stage.get("openings") or [] if o.get("set") and o.get("role") in ("inlet", "outlet")]
            if wide and all(wide):
                out["opening_mm"] = min(wide)
    except Exception:  # noqa: BLE001 - what is not known is not checked
        logger.warning("card part: the part's size was not read - session=%s", session_id, exc_info=True)
    return out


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
    set for now, and an inlet and an outlet on a flow through it. ("", "") when nothing."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.ws_tools.stage_inputs import openings_due
    to = str((part or {}).get("analysis") or "")
    goal = (form or {}).get("goal") or {}
    if to in PLAN.RUN_PURPOSE and goal.get("analysis"):
        had = PLAN.OF_FLOW.get(str(goal.get("flow") or ""), PLAN.CFD) if goal["analysis"] == "cfd" else PLAN.FEA
        if had != to and not (had == PLAN.CFD and to != PLAN.FEA):
            return PLAN_OF_OTHER.format(had=PLAN.WHAT[had], now=PLAN.WHAT[to]), ""
    if to != PLAN.INTERNAL:
        return "", ""
    stage = (part or {}).get("stage") or {}
    due = openings_due({**stage, "flow": "internal"})
    return (SET_OPENINGS.format(due=due), OPENING if stage.get("openings") else "") if due else ("", "")


def part_said(part: dict[str, Any] | None) -> list[list[str]]:
    """What is set about the part, a [key, label, value] each: what a line about the plan may say of it."""
    stage = (part or {}).get("stage") or {}
    typed = bool(stage.get("reference_length_typed"))            # (else it is measured, and nobody set it)
    return [[r["key"], str(r["label"]), str(r["value"] or "")] for r in part_rows(stage, str((part or {}).get("unit") or ""))
            if r["key"] != REFERENCE or typed]


def part_moved(was: list[list[str]] | None, now: list[list[str]]) -> list[str]:
    """What is set otherwise about the part than it was, in words. Only what was known then can have changed: the check
    measures more after a plan was made, and that makes no line old."""
    knew, still = {k for k, _l, v in was or [] if v or k == OPENING}, {k for k, _l, _v in now}
    old, new = ({(k, name): v for k, name, v in rows} for rows in (was or [], now))
    return [*(f"{name}: {v.replace('_', ' ') or 'not set'}" for (k, name), v in new.items() if k in knew and old.get((k, name)) != v),
            *(f"{name}: gone" for (k, name) in old if k in knew & still and (k, name) not in new)]


# ------------------------------------------------------------------------------------------------------ the Save
def is_part(op: Any) -> bool:
    return isinstance(op, dict) and str(op.get("key") or "").startswith("part.")


def stage_edits(ops: list[dict[str, Any]]) -> dict[str, Any]:
    """What checked ops set: {"unit", "flow", "inputs": {input_kind, reference_length_mm}, "roles": {id: role}}."""
    out: dict[str, Any] = {"inputs": {}, "roles": {}}
    for op in ops:
        key, value = op.get("key"), op.get("value")
        if key == UNIT:
            out["unit"] = value
        elif key == FLOW:
            out["flow"] = value
        elif key == FILE:
            out["inputs"]["input_kind"] = value
        elif key == REFERENCE:
            out["inputs"]["reference_length_mm"] = _positive(value)
        elif key == OPENING:
            out["roles"][str((op.get("where") or [""])[0])] = value
    return out


def set_on_record(session_id: str, edits: dict[str, Any], said: str) -> bool:
    """The user's edits kept on the plan's record, as Opus's tools keep theirs: False when they could not be kept
    (nothing changed)."""
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    sid = str(session_id)
    if edits.get("flow") and PLAN.set_analysis(sid, PLAN.OF_FLOW[edits["flow"]], said=said,
                                               why="set on the card") is None:
        return False
    if edits["inputs"] or edits["roles"]:
        held = {**SI._held(sid), **edits["inputs"]}
        openings = {str(k): dict(v) for k, v in (held.get("openings") or {}).items() if isinstance(v, dict)}
        for oid, role in edits["roles"].items():
            openings[oid] = {**openings.get(oid, {}), "role": role, "by": SI.USER}
            openings[oid].pop("gone", None)
        if openings:
            stage = stage_of(sid)
            SI.keep_places(openings, [], {str(o.get("id")): o for o in stage.get("openings") or []}, [],
                           stage.get("scale_to_m"))
            held["openings"] = openings
        if not GC.keep_opus_stage(sid, {**PLAN.read(sid), SI.INPUTS: {**held, "said": said, "why": "set on the card",
                                                                      "at": round(time.time(), 1)}}):
            return False
        PLAN.draw(sid)
    return True


# ------------------------------------------------------------------------------------------------------- the run
_OPENING_FIELDS = ("centroid_mm", "normal", "diameter_mm", "inner_diameter_mm", "flow_area_mm2")


class _Opening:
    """An opening as application/geometry_confirmation reads one (its confirm form's row)."""
    id: int
    name: str

    def __init__(self, **fields: Any):
        self.__dict__.update(fields)

    def model_copy(self, update: dict[str, Any]) -> _Opening:
        return _Opening(**{**self.__dict__, **update})


def openings_of(stage: dict[str, Any]) -> list[_Opening]:
    """The openings of a flow through the part that count: each one a role was set for, and every hole that is no opening
    (closed for the run), names kept apart."""
    from meshpipeline.application.geometry_confirmation import distinct_opening_names
    from meshpipeline.engineer.ws_tools.stage_inputs import CLOSED
    rows = []
    for o in stage.get("openings") or []:
        if not isinstance(o, dict) or o.get("id") is None or (not o.get("set") and o.get("role") != CLOSED):
            continue
        # (a rectangle keeps its sides alone: its equal-area diameter beside them would make a circle of it)
        sides = o.get("shape") != "circle"
        rows.append(_Opening(id=o["id"], name=str(o.get("name") or f"opening_{o['id']}")[:40], role=o.get("role"),
                             width_mm=o.get("width_mm") if sides else None,
                             height_mm=o.get("height_mm") if sides else None,
                             **{k: o.get(k) for k in _OPENING_FIELDS}))
    return distinct_opening_names(rows)


def patches_of(stage: dict[str, Any]) -> list[dict[str, Any]]:
    """The boundary patches a run is given: the set inlets and outlets of a flow through the part with where each is
    (application/geometry_confirmation.patches_from); [] round a body."""
    from types import SimpleNamespace

    from meshpipeline.application.geometry_confirmation import patches_from
    if stage.get("flow") != "internal":
        return []
    return patches_from(SimpleNamespace(flow="internal", openings=openings_of(stage)))


def around_of(session_id: str) -> dict[str, Any]:
    """WHAT A STUDY'S OR FAMILY'S BUILD NEEDS OF A FLOW AROUND THE PART, from the plan's record: which way the fluid goes,
    the typed reference length and which way is up. (Its own commands carry the ground and the far field, as a single
    run's do; a direction among them stands over this one.)"""
    stage = stage_of(session_id)
    ref = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None
    up = stage.get("up_axis") or None
    return {"flow_topology": "external", **({"up_axis": up} if up else {}), "far_field": {
        "flow_axis": flow_direction(stage), **({"reference_length_m": ref / 1000.0} if ref else {}),
        **({"up_axis": up} if up else {})}}


def up_of(form: dict[str, Any] | None, stage: dict[str, Any]) -> str | None:
    """Which way is up in the file: as the ground on the card was set with, else as the part check has it."""
    said = [c.get("up") for c in (form or {}).get("commands") or [] if c.get("op") == "ground" and c.get("up")]
    return str(said[-1]) if said else stage.get("up_axis") or None


def mesher_of(form: dict[str, Any] | None, analysis: str) -> str:
    """THE MESHER OF THE RUN MADE FROM THIS CARD (engines/registry's name): the one on its Mesher row, the hex core on a
    flow card that names none. An FEA run starts on gmsh, whose own route the shell mesher is. Raises when the mesher on
    the card cannot make this mesh: a run is never quietly made on another one than its card says."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engines import cfd_engineer as CE
    if analysis == PLAN.FEA:
        return "gmsh"
    row: dict[str, Any] = next((r for r in (form or {}).get("settings") or []
                                if r.get("key") == "mesher" and not r.get("where")), {})
    asked = str(row.get("value") or CE.ROUTE_ENGINE)
    name = CE.route_name(asked, {"purpose": analysis})
    if name is None:
        from meshpipeline.engineer.catalog import ENGINES
        said = str((ENGINES.get(asked) or {}).get("name_user_reads") or asked)
        raise ValueError(f"{said} cannot mesh {PLAN.WHAT[analysis]}. Choose another mesher on the card")
    return name


def _no_ground(mesher: str) -> str:
    """Why this mesher cannot stand the part on a ground, with the way on; "" when it can."""
    from meshpipeline.engineer.catalog import ENGINES
    from meshpipeline.engineer.settable import EXTERNAL, MESHERS
    from meshpipeline.engines.registry import ENGINE_CATALOG
    lays = [m for m, flow in MESHERS if flow == EXTERNAL and ENGINE_CATALOG[m].supports_ground_plane]
    if mesher in lays:
        return ""

    def says(name: str) -> str:
        return str((ENGINES.get(name) or {}).get("name_user_reads") or name)
    return (f"{says(mesher)} cannot stand the part on a ground. Set On the ground to No, or choose "
            f"{' or '.join(map(says, lays))} as the mesher")


def run_of(form: dict[str, Any] | None, part: dict[str, Any]) -> dict[str, Any]:
    """WHAT PROCEED GIVES THE RUN, from one revision of the card: {"analysis", "mesher", "input_kind", "patches"} and, for a flow
    around the part, "flow_axis", "reference_length_m" (a typed one: otherwise the mesher measures the body, as the card
    shows it) and "requested_extents" (in body lengths, each side as shown); with "record", what the run's staging reads
    of the part (which way is up, the holes and leaks to close). Pure."""
    import time as _time

    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application.card_form import with_live
    from meshpipeline.application.fea_check import STAGE_FEA
    from meshpipeline.application.geometry_check import rescaled_lengths
    from meshpipeline.engines.ground_plane import GROUND_PATCH, GROUND_ROLE
    to = str(part.get("analysis") or "")
    if to not in PLAN.RUN_PURPOSE:
        raise ValueError("the card does not say what the part is meshed for")
    if to == PLAN.FEA:
        return {"analysis": to, "mesher": mesher_of(form, to), "input_kind": "solid-body", "patches": [],
                "record": {"check_mode": STAGE_FEA}}
    stage = dict(part.get("stage") or {})
    now, was = _positive(part.get("scale_to_m")), _positive(stage.get("scale_to_m"))
    if now and was and abs(now / was - 1.0) > 1e-9:
        stage = {**rescaled_lengths({k: v for k, v in stage.items() if k != "scale_to_m"}, now / was), "scale_to_m": now}
    flow = PLAN.ANALYSES[to][1]
    # (a flow around the part is meshed from its outside, whatever the file is)
    kind = "body-surface" if flow == "external" else str(stage.get("input_kind") or "")
    if not kind:
        raise ValueError("the card does not say what the file is")
    record: dict[str, Any] = {"flow": flow, "input_kind": kind, "part": str(stage.get("part") or "")[:80],
                              "size_mm": stage.get("size_mm"), "seed_point_mm": None, "openings": [],
                              "scale_to_m": now or was, "unit": part.get("unit") or None,
                              "up_axis": stage.get("up_axis") or None, "check_mode": ""}
    out: dict[str, Any] = {"analysis": to, "mesher": mesher_of(form, to), "input_kind": kind, "patches": patches_of(stage),
                           "record": record}
    if flow == "internal":
        leaks = stage.get("leaks")
        record.update(openings=[dict(vars(o)) for o in openings_of(stage)], seed_point_mm=stage.get("seed_point_mm"))
        if isinstance(leaks, dict) and leaks.get("found"):
            record["close_leaks_mm"] = 0 if leaks.get("off") else _positive(leaks.get("close_up_to_mm")) or 0
    else:
        shown = with_live(form or {"settings": []}, default_rows(form or {}, stage))
        rows = {r.get("key"): r for r in shown.get("settings") or [] if not r.get("where")}
        axis = str((rows.get("flow.direction") or {}).get("value") or flow_direction(stage))
        out["flow_axis"] = axis
        grounded = bool((rows.get("ground") or {}).get("value"))
        record["up_axis"] = up_of(form, stage)
        if grounded:
            if why := _no_ground(out["mesher"]):
                raise ValueError(why)
            # (the ground's name beside the others: the part's wall and the far field are the mesher's own,
            # engines/declared_boundary.boundary_of)
            out["patches"] = [*out["patches"], {"name": GROUND_PATCH, "type": GROUND_ROLE}]
        ref = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None
        if ref:
            out["reference_length_m"] = ref / 1000.0
        size = _size(stage)
        ruler = _ruler(stage, size, axis)[0] if size else None
        ext = {}
        for name, key in (("upstream", "domain.upstream"), ("downstream", "domain.downstream"),
                          ("lateral", "domain.sides"), ("vertical", "domain.top")):
            value = _positive((rows.get(key) or {}).get("value"))
            if value and (rows[key].get("unit") != "mm" or ruler):
                ext[name] = float(f"{value / ruler if rows[key].get('unit') == 'mm' and ruler else value:.6g}")
        if ext:
            out["requested_extents"] = ext
        air = stage.get("air_region")
        record.update(flow_axis=axis, grounded=grounded, reference_length_mm=ref,
                      reference_length_typed=bool(ref),
                      air_region=int(air.get("answer") or 0) == 0 if isinstance(air, dict) else None)
    record.update(patches=out["patches"], confirmed_at=_time.time())
    return out


__all__ = ["FLOW", "OPENING", "PLAN_OF_OTHER", "REPLAN_KIND", "REPLAN_TEXT", "SET_OPENINGS", "SET_UNIT", "UNIT", "around_of",
           "UNIT_ALONE", "default_rows", "flow_direction", "is_part", "lacks", "live_rows", "mesher_of", "openings_of", "part_moved",
           "part_of", "part_rows", "part_said", "part_size", "patches_of", "run_of", "set_on_record", "settle_record", "stage_edits", "stage_of"]
