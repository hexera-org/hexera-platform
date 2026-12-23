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
import math
import time
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

UNIT, FILE, FLOW, REFERENCE, OPENING = "part.unit", "part.file", "part.flow", "part.reference", "part.opening"
UP, AIR, HOLES, GAPS = "part.up", "part.air", "part.holes", "part.gaps"
UNITS = (("mm", "Millimetres"), ("cm", "Centimetres"), ("m", "Metres"), ("in", "Inches"))
FILES = (("body-surface", "Hollow wall"), ("fluid-domain", "Fluid volume"),
         ("solid-body", "Solid body"), ("solid-assembly", "Assembly"))
FLOWS = (("external", "Around the part"), ("internal", "Through the part"))
ROLES = (("inlet", "Inlet"), ("outlet", "Outlet"), ("not_an_opening", "Not an opening"))
#: (engineer/ws_tools/stage_inputs.AIR and HOLES: the same answers)
AIRS = (("air_around_part", "Mesh the part inside"), ("as_is", "Mesh it as it is"))
PLATES = (("yes", "Flow through them all"), ("each_hole", "Each its own passage"))
#: the holes the run closes, one closed line on the card
CLOSED_HOLES = "Closed holes"
#: a value the part check does not have yet
CHOOSE = "Choose"
#: a value nobody set: Proceed takes it, and the user can change it
ASSUMED = "assumed"
#: ... one the mesher picks by itself: where the build may come to another number, and where only the build finds it
ABOUT, LATER = "assumed, about", "set while it builds"
#: the wall no layers command names, on a mesher that lays each on its own faces
REST = "Rest of the wall"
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


@dataclass(frozen=True)
class Held:
    """ONE REASON PROCEED IS CLOSED. `says`: in the page's words, beside the button; `row`: the card's row it is set on, when
    it has one, and `on_row`: the words where the card shows that row. `opus`: what Opus is told of it and does about it, in
    the turn it comes up (engineer/ws_tools/proceed_closed) - "" for one about that very turn of Opus's."""
    key: str
    says: str
    opus: str = ""
    row: str = ""
    on_row: str = ""


#: what Opus is told of what the part still lacks
OPUS_PLAN_OF_OTHER = ("the plan on the card is for {had}, and the part is set for {now} now: make the plan again for {now} and "
                      "give it as `plan`")
OPUS_SET_OPENINGS = ("the flow through the part has no {due} set: set it with set_stage_openings where the user's words or the "
                     "part say which it is, else ask the user which opening it is")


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
          "flow_axis_by", "grounded", "reference_length_mm", "reference_length_typed", "air_region", "leaks", "perforated_answer")
#: what the user or Opus can say about the part (the record's inputs, or a field of the record itself): one nobody said is
#: marked as assumed on its row
_SAID = {AIR: "air_region", HOLES: "holes_answer", GAPS: "leaks"}


def part_of(session_id: str) -> dict[str, Any]:
    """THE PART AS THE CARD HOLDS IT: {"analysis" (application/plan_record), "unit", "scale_to_m", "stage"} - the unit it
    is read in, and for a flow what was measured with what is set; and while no unit is set, "assumed": the check's guess of
    it that Proceed takes ({"unit", "longest_mm"}: engineer/part_input.unit_reading), None when it is not sure enough."""
    import json

    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application.engineer_part import bound_unit
    sid = str(session_id)
    from meshpipeline.engineer.ws_tools.stage_inputs import INPUTS
    stage, record = stage_of(sid), PLAN.read(sid)
    unit, inputs = bound_unit(sid) or {}, record.get(INPUTS) or {}
    held = {k: stage[k] for k in _STAGE if stage.get(k) is not None}
    if held:
        held["said"] = [*(k for k, field in _SAID.items() if inputs.get(field) is not None), *([UP] if record.get("up_axis") else [])]
        if isinstance(stage.get("perforated"), dict):
            held["perforated"] = str(stage["perforated"].get("kind") or "plate")
    got = {"analysis": PLAN.analysis(record), "unit": str(unit.get("unit") or ""),
           "scale_to_m": unit.get("scale_to_metres"), "stage": held}
    if not got["unit"]:
        got["assumed"] = _assumed_unit(sid)
    return json.loads(json.dumps(got, default=str))


def _assumed_unit(session_id: str) -> dict[str, Any] | None:
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.engineer.part_input import unit_reading
    try:
        guess = unit_reading(EP.check_facts(session_id)[1])
    except Exception:  # noqa: BLE001 - no guess: the user says the unit
        logger.warning("card part: the unit's guess was not read - session=%s", session_id, exc_info=True)
        return None
    return {"unit": guess["guess"], "longest_mm": guess["longest_mm"]} if guess.get("assumed") else None


def assumed_unit(part: dict[str, Any] | None) -> str:
    """The unit this revision of the card has as assumed; "" when one is set, or none can be."""
    return "" if (part or {}).get("unit") else str(((part or {}).get("assumed") or {}).get("unit") or "")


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
def part_rows(part: dict[str, Any], *, editable: bool = True, axis: str = "", up: str = "") -> list[dict]:
    """The rows of the part as the card holds it (part_of): its unit always (`editable`: not once it was meshed in it),
    marked while it is the check's guess; on a flow part the flow, with, of a flow around it, which way is up (`up`: as the
    plan's ground has it), its air box when the file has one and the reference length (along `axis`), or what the file is and
    the openings of a flow through it, a perforated plate's answer before them and the gaps it closes after. An opening with
    no role set says so. The holes the run closes that nobody set are one closed line (`fold`), but while the part has too
    few openings for an inlet and an outlet each is asked for."""
    from meshpipeline.application.card_form import _setting
    from meshpipeline.engineer.ws_tools.stage_inputs import CLOSED

    def choice(key: str, value: Any, options: tuple, *, can: bool = True, **kw: Any) -> dict:
        value, allowed = _choices(value, options)
        return _setting(key, value, editable=can, allowed=allowed, **kw)
    stage, guess = part.get("stage") or {}, assumed_unit(part)
    rows = [choice(UNIT, part.get("unit") or guess, UNITS, can=editable)]
    if guess:
        from meshpipeline.contracts.unit_plausibility import length_in
        long = _positive((part.get("assumed") or {}).get("longest_mm"))
        rows[0]["assumed"] = ASSUMED + (f", {length_in(long / 1000.0, _length_unit(guess))} long" if long else "")
    if not stage:
        return rows
    said = stage.get("said") or ()

    def marked(row: dict) -> dict:
        return row if row["key"] in said else {**row, "assumed": ASSUMED}
    if stage.get("flow") == "external":
        from meshpipeline.contracts.geometry_fields import UP_AXES, up_or_default
        row = choice(UP, up or up_or_default(stage.get("up_axis")), tuple((a, a.replace("-", "\u2212")) for a in UP_AXES))
        rows += [choice(FLOW, "external", FLOWS), row if up else marked(row)]
        if isinstance(stage.get("air_region"), dict):
            rows.append(marked(choice(AIR, _answer(stage["air_region"].get("answer"), AIRS), AIRS)))
        if ref := reference_mm(stage, axis):
            rows.append(_setting(REFERENCE, float(f"{ref:.6g}"), editable=True))
        return rows
    # (what the file is says which side of it the fluid is on: a flow around the part takes its outside whatever it is)
    rows += [choice(FILE, stage.get("input_kind"), FILES), choice(FLOW, stage.get("flow"), FLOWS)]
    if stage.get("perforated"):
        rows.append(marked(choice(HOLES, _answer(stage.get("perforated_answer"), PLATES), PLATES)))
    openings = [o for o in stage.get("openings") or [] if isinstance(o, dict) and o.get("id") is not None]
    short = sum(1 for o in openings if o.get("role") != CLOSED) < 2
    closed = [o for o in openings if o.get("role") == CLOSED and (o.get("moved") or not o.get("set") and not short)]
    for o in [*(o for o in openings if o not in closed), *closed]:
        row = choice(OPENING, o.get("role") if o.get("set") or o in closed else None, ROLES, where=[str(o["id"])])
        rows.append({**row, "label": str(o.get("name") or "") or f"Opening {o['id']}", **({"fold": CLOSED_HOLES} if o in closed else {})})
    leaks = stage.get("leaks")
    if isinstance(leaks, dict) and leaks.get("found"):
        rows.append(marked(_setting(GAPS, _closes(leaks), editable=True)))
    return rows


def _answer(k: Any, options: tuple) -> str:
    """The answer a stage's number stands for (the first, when none is given)."""
    return str(options[min(max(int(k or 0), 0), len(options) - 1)][0])


def _closes(leaks: dict[str, Any]) -> float:
    """The widest gap in the surface the run closes, in mm; 0: they are left open."""
    return 0.0 if leaks.get("off") else _positive(leaks.get("close_up_to_mm")) or 0.0


def _length_unit(unit: str) -> Any:
    from meshpipeline.contracts.geometry_units import LengthUnit
    return LengthUnit(unit)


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


def _way_read(stage: dict[str, Any]) -> str:
    """The mark of a direction nobody set: that it is assumed, and what the check read it from; "" when the user said it."""
    from meshpipeline.application.external_setup import BY_PICTURES, BY_SHAPE, BY_WORDS
    by = str(stage.get("flow_axis_by") or "")
    return "" if by == BY_WORDS else ASSUMED + {BY_SHAPE: ", from the shape", BY_PICTURES: ", from the pictures"}.get(by, "")


def reference_mm(stage: dict[str, Any], axis: str = "") -> float | None:
    """The reference length as the card shows it: the one typed, else the body's own for a flow along `axis`."""
    typed, size = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None, _size(stage)
    return typed or (None if size is None else _ruler(stage, size, axis or flow_direction(stage))[0])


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
        row, read = _setting("flow.direction", axis, editable=True, allowed=[_choice(d, d.replace("-", "\u2212")) for d in _FLOWS]), _way_read(stage)
        rows.append({**row, "assumed": read} if read else row)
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


def _bore_mm(stage: dict[str, Any]) -> float | None:
    """The narrowest inlet's hydraulic diameter (with no inlet the narrowest opening's), which the flow meshers size a
    passage from (engineer/routes/foam_cfd._bore_m); None while no opening is known."""
    from meshpipeline.engines.bodyfit.internal_plan import hydraulic_diameter
    ways: dict[str, list[float]] = {"inlet": [], "outlet": []}
    for o in stage.get("openings") or []:
        if isinstance(o, dict) and o.get("set") and o.get("role") in ways:
            wide, high, across = (_positive(o.get(k)) for k in ("width_mm", "height_mm", "diameter_mm"))
            area = _positive(o.get("flow_area_mm2")) or (wide * high if wide and high else math.pi * across ** 2 / 4.0 if across else None)
            if area:
                ways[str(o["role"])].append(area)
    areas = ways["inlet"] or ways["outlet"]
    return hydraulic_diameter(min(areas)) if areas else None


def own_rows(form: dict[str, Any], stage: dict[str, Any]) -> list[dict]:
    """THE WALL LAYERS AND THE WALL CELL THE MESHER PICKS BY ITSELF where the plan sets none (engineer/wall_stack: worked
    out by the code the build uses), as rows the user can change: what nobody set of each stack, and the size on the wall
    when neither it nor a cell count is set. A number only the build finds has no value and says so. Nothing on a mesher
    that lays no layers, or on a study's card whose meshes differ in these."""
    from meshpipeline.application import card_form as CF
    from meshpipeline.engineer import wall_stack as WS
    engine, _name, table = CF._mesher(form)
    if table is None or "layers.count" not in table.rows:
        return []
    from meshpipeline.application.card_builds import EACH
    differ = {*(form.get("varies") or ()), *(r["key"] for d in form.get("details") or [] if d["id"] == EACH
                                             for i in d["items"] for r in i["rows"])}
    if any(k.startswith(("size.", "layers.")) or k == f"limit.{CF.COUNT}" for k in differ):
        return []
    at = form.get("order") or []
    rows = sorted((r for r in form.get("settings") or [] if CF.SETTINGS[r["key"]][2] in ("size", "layers") and CF._num(r.get("value")) is not None),
                  key=lambda r: at.index(i) if (i := CF.setting_id(r["key"], r.get("where"))) in at else len(at))
    commands: dict[tuple[str, str], dict[str, Any]] = {}
    whole: set[str] = set()
    for r in rows:
        op, field = CF.SETTINGS[r["key"]][2:4]
        where = r.get("where") or ["all"]
        if r.get("place") == CF.WHOLE and where != ["all"]:
            whole |= {w for w in where if isinstance(w, str)}
        commands.setdefault((op, CF._where_key(where)), {"op": op, "where": where})[field] = r["value"]
    controls = [*commands.values(), *({"op": "count_target", "elements": lim["value"]} for lim in form.get("limits") or []
                                      if lim["metric"] == CF.COUNT)]
    size, bore = _size(stage), _bore_mm(stage)
    inside = (stage.get("flow") or (form.get("goal") or {}).get("flow")) == "internal"
    asked: dict[str, Any] = {"inside": inside, "controls": controls, "parts": whole, "extent_mm": max(size) if size else None}
    narrow = (form.get("about") or {}).get("narrow_mm")
    got, plain = WS.own_stacks(engine, **asked, bore_mm=bore, width_mm=narrow), WS.own_stacks(engine, **asked, bore_mm=bore)
    # (the build measures the narrowest width again on its own surface: a cell that follows it is not that exact number)
    sized = got["wall_by"] == WS.ASKED or got["wall_sure"] and got["wall_mm"] == plain["wall_mm"]
    # (in a passage the hex core's own stack may be what the passage has room for, which the build measures all along it)
    free = WS.own_stacks(engine, **asked)["stacks"] if inside and bore and engine == "bodyfit" else got["stacks"]
    have = {CF.setting_id(r["key"], r.get("where")) for r in rows}
    places = {CF._where_key(r["where"]): str(r.get("place") or "") for r in rows if r.get("where")}
    out: list[dict] = []

    def add(key: str, value: float | None, sure: bool, **kw: Any) -> None:
        if key in table.rows and CF.setting_id(key, kw.get("where")) not in have:
            row = CF._setting(key, None if value is None else float(f"{value:.3g}"), editable=True, **kw)
            out.append({**row, "assumed": LATER if value is None else ASSUMED if sure else ABOUT})
    if got["wall_by"] == WS.OWN:
        add(CF.BASE, got["wall_mm"], sized)
        for r in out:
            r["label"] = CF.base_label(form)
    for s, roomy in zip(got["stacks"], free, strict=True):
        where = s["where"]
        kw = {"where": where, "place": REST if s.get("rest") else places.get(CF._where_key(where), CF.WHOLE)}
        add("layers.count", s["count"], True, **kw)
        sure = sized and roomy["first_mm"] in (None, s["first_mm"])
        for key, name in (("layers.first", "first_mm"), ("layers.growth", "growth"), ("layers.total", "total_mm")) if s["count"] else ():
            add(key, s[name], sure or key == "layers.growth" or WS.ASKED in (s["by"]["first_mm"], s["by"]["total_mm"]), **kw)
    return out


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
        return [*part_rows(part, editable=getattr(session, "job_id", None) is None, axis=axis, up=ground_up(form)),
                *own_rows(form, stage), *default_rows(form, stage)]
    except Exception:  # noqa: BLE001 - the plan's own rows stand
        logger.warning("card part: the part's rows were not read - session=%s", getattr(session, "id", ""),
                       exc_info=True)
        return []


def lacks(form: dict[str, Any] | None, part: dict[str, Any] | None) -> list[Held]:
    """What the card still needs of the part before Proceed: a plan for the analysis the part is set for now, and an inlet
    and an outlet on a flow through it."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.ws_tools.stage_inputs import openings_due
    to = str((part or {}).get("analysis") or "")
    goal = (form or {}).get("goal") or {}
    out: list[Held] = []
    if to in PLAN.RUN_PURPOSE and goal.get("analysis"):
        had = PLAN.OF_FLOW.get(str(goal.get("flow") or ""), PLAN.CFD) if goal["analysis"] == "cfd" else PLAN.FEA
        if had != to and not (had == PLAN.CFD and to != PLAN.FEA):
            of = {"had": PLAN.WHAT[had], "now": PLAN.WHAT[to]}
            out.append(Held("plan of other", PLAN_OF_OTHER.format(**of), OPUS_PLAN_OF_OTHER.format(**of)))
    if to != PLAN.INTERNAL:
        return out
    stage = (part or {}).get("stage") or {}
    due = openings_due({**stage, "flow": "internal"})
    if due:
        out.append(Held("openings", SET_OPENINGS.format(due=due), OPUS_SET_OPENINGS.format(due=due),
                        row=OPENING if stage.get("openings") else ""))
    return out


def drawn(part: dict[str, Any] | None, form: dict[str, Any] | None) -> list[Any]:
    """WHAT THE CARD SHOWS OF THE PART it holds: what the part is meshed for, its rows, and the size its far field is drawn
    from. The check may measure more of the part than that: what changes nothing here is no change of the card."""
    part, form = part or {}, form or {}
    axis = next((str(r.get("value")) for r in form.get("settings") or [] if r.get("key") == "flow.direction"), "")
    return [str(part.get("analysis") or ""), part_rows(part, axis=axis, up=ground_up(form)),
            _size(part.get("stage") or {})]


def part_said(part: dict[str, Any] | None) -> list[list[str]]:
    """What is set about the part, a [key, label, value] each: what a line about the plan may say of it."""
    stage = (part or {}).get("stage") or {}
    typed = bool(stage.get("reference_length_typed"))            # (else it is measured, and nobody set it)
    return [[r["key"], str(r["label"]), str(r["value"] or "")] for r in part_rows(part or {})
            if (r["key"] != REFERENCE or typed) and not r.get("fold") and not (r.get("assumed") and r["key"] != UNIT)]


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
    """What checked ops set: {"unit", "flow", "up", "inputs": {input_kind, reference_length_mm, leaks, air_region,
    holes_answer}, "roles": {id: role}}."""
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
        elif key == UP:
            out["up"] = value
        elif key == AIR:
            out["inputs"][_SAID[AIR]] = [v for v, _label in AIRS].index(str(value))
        elif key == HOLES:
            out["inputs"][_SAID[HOLES]] = [v for v, _label in PLATES].index(str(value))
        elif key == GAPS:
            wide = _positive(value)
            out["inputs"][_SAID[GAPS]] = {"close": bool(wide), **({"up_to_mm": wide} if wide else {})}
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
    if edits.get("up") and not GC.keep_opus_stage(sid, {**PLAN.read(sid), "up_axis": edits["up"], "up_axis_said": said,
                                                        "at": round(time.time(), 1)}):
        return False
    if edits.get("up") and not (edits["inputs"] or edits["roles"]):
        PLAN.draw(sid)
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


def ground_up(form: dict[str, Any] | None) -> str:
    """Which way is up as the plan's ground was set with; "" with none set."""
    said = [c.get("up") for c in (form or {}).get("commands") or [] if c.get("op") == "ground" and c.get("up")]
    return str(said[-1]) if said else ""


def up_of(form: dict[str, Any] | None, stage: dict[str, Any]) -> str | None:
    """Which way is up in the file: as the ground on the card was set with, else as the part check has it."""
    return ground_up(form) or stage.get("up_axis") or None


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
                              "scale_to_m": now or was, "unit": part.get("unit") or assumed_unit(part) or None,
                              "up_axis": stage.get("up_axis") or None, "check_mode": ""}
    out: dict[str, Any] = {"analysis": to, "mesher": mesher_of(form, to), "input_kind": kind, "patches": patches_of(stage),
                           "record": record}
    if flow == "internal":
        leaks = stage.get("leaks")
        record.update(openings=[dict(vars(o)) for o in openings_of(stage)], seed_point_mm=stage.get("seed_point_mm"))
        if isinstance(leaks, dict) and leaks.get("found"):
            record["close_leaks_mm"] = _closes(leaks)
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


__all__ = ["ASSUMED", "FLOW", "Held", "OPENING", "PLAN_OF_OTHER",
           "assumed_unit", "REPLAN_KIND", "REPLAN_TEXT", "SET_OPENINGS", "SET_UNIT", "UNIT", "around_of",
           "UNIT_ALONE", "default_rows", "flow_direction", "is_part", "lacks", "live_rows", "mesher_of", "openings_of", "own_rows", "part_moved", "reference_mm",
           "part_of", "part_rows", "part_said", "part_size", "patches_of", "run_of", "set_on_record", "settle_record", "stage_edits", "stage_of"]
