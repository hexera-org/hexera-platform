# Responsibility: OPUS SETS THE FLOW PART CHECK'S OTHER INPUTS (older-routes clean-out, 20 Dec, console R1): on a part
#   Opus owns the flow panel takes nothing - every input on it is said in the chat - so what the panel used to take
#   by hand is Opus's to set from the user's words: the openings (a name, a role, one taken away, one added on a hole
#   the check found, a diameter), what the file is, the reference length, closing the leaks and up to what size, the
#   perforated plate's answer and the air-region answer. Also says the stage as it stands in every turn (turn_facts),
#   so Opus knows the opening numbers and holes it can name.
# Owns: the set_stage_openings and set_stage_inputs tools, the stage_inputs turn_facts hook, and `apply` (what Opus set,
#   applied to the stage's proposal: application/geometry_check._upright calls it on Opus's part).
# Boundaries: writes only what Opus set, beside the check (application/geometry_check.OPUS_STAGE, under INPUTS), and
#   draws the stage again from the stored check (geometry_check.restage): no model, no measuring, no database. Before a
#   run only. After the part check was confirmed the page sends the redrawn answer on as an amendment (viewer/
#   geometry_stage update -> amend), as it does for every change of the check; Proceed flushes it first.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), engineer/ws_tools/stage_flow.py (the flow, which way
#   is up, the direction, the ground), application/geometry_check.py (read_check, read_opus_stage, keep_opus_stage,
#   restage), application/card_rule.py (quoted), apps/console render/geometry_form.js (draws what this sets).
from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from typing import Any

from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.tools import _tool

logger = logging.getLogger(__name__)

#: where in opus_stage.json what these tools set is kept
INPUTS = "inputs"
#: an opening's roles, as the stage has them (render/geometry_form ROLES)
ROLES = ("inlet", "outlet", "not_an_opening")
CLOSED = "not_an_opening"
#: what the file is, as the stage has it (geometry_form KIND, api/v1/geometry ConfirmIn.input_kind)
INPUT_KINDS = ("body-surface", "fluid-domain", "solid-body", "solid-assembly")
#: the perforated plate's answers this tool sets (geometry_check.PERFORATED_ANSWERS 0 and 1; "around it" is a flow)
HOLES = {"yes": 0, "each_hole": 1}
#: the air-region answers (geometry_check.AIR_ANSWERS: 0 the part inside the air, 1 the file as it is)
AIR = {"air_around_part": 0, "as_is": 1}
#: the most holes said in a turn's facts (the rest are counted)
HOLES_SAID = 30


def _positive(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


# ----------------------------------------------------------------------------------------- applied to the proposal
def _hole_opening(hole: dict[str, Any], oid: int) -> dict[str, Any]:
    """A new opening on a hole the check found, as the stage's own "Add an opening" places one (geometry_stage
    addHole): its centre, size and the way it faces are the hole's, measured."""
    keep = ("shape", "kind", "centroid_m", "centroid_mm", "normal", "diameter_mm", "width_mm", "height_mm",
            "inner_diameter_mm", "flow_area_mm2")
    o = {k: copy.deepcopy(hole[k]) for k in keep if hole.get(k) is not None}
    o.update(id=oid, name=f"opening_{oid}", role="outlet", confidence=0.5, added=True, snapped=True, open_end=True)
    return o


def _closed_at(openings: list[dict[str, Any]], hole: dict[str, Any]) -> dict[str, Any] | None:
    """An opening read as not an opening on the same hole (centres closer than half the larger size), or None: adding
    the hole brings that one back, as the stage's click does (geometry_stage closedAt)."""
    c = hole.get("centroid_mm") or []
    size = lambda q: max(float(q.get(k) or 0) for k in ("diameter_mm", "width_mm", "height_mm"))  # noqa: E731
    best, best_d = None, math.inf
    for q in openings:
        qc = q.get("centroid_mm") or []
        if q.get("role") != CLOSED or len(qc) != 3 or len(c) != 3:
            continue
        d = math.dist([float(v) for v in c], [float(v) for v in qc])
        if d <= max(0.5 * max(size(hole), size(q)), 1e-6) and d < best_d:
            best, best_d = q, d
    return best


def apply(proposal: dict[str, Any], opus: dict[str, Any] | None) -> dict[str, Any]:
    """What Opus set (opus_stage[INPUTS]) applied to the stage's proposal, in place, and the proposal returned. A
    setting that no longer fits the proposal (an opening gone, a hole not there) is left out. Pure; never raises.
    FLOW-11: on Opus's part these are the flow panel's values; the panel itself takes no input there."""
    inputs = (opus or {}).get(INPUTS) if isinstance(opus, dict) else None
    if not isinstance(inputs, dict) or not inputs or not isinstance(proposal, dict):
        return proposal
    try:
        _apply(proposal, inputs)
    except Exception:  # noqa: BLE001 - the measured proposal stands; the next call of the tool says what it holds
        logger.warning("stage inputs: what Opus set was not applied", exc_info=True)
    return proposal


def _apply(p: dict[str, Any], inputs: dict[str, Any]) -> None:
    if inputs.get("input_kind") in INPUT_KINDS:
        p["input_kind"] = inputs["input_kind"]
    perf = p.get("perforated") if isinstance(p.get("perforated"), dict) else None
    if perf and inputs.get("holes_answer") in HOLES.values():
        p["perforated_answer"] = int(inputs["holes_answer"])
        if p["perforated_answer"] == 1:
            p["openings"] = [dict(o) for o in perf.get("holes_openings") or []]
    openings = [dict(o) for o in p.get("openings") or [] if isinstance(o, dict)]
    holes = [h for h in p.get("holes") or [] if isinstance(h, dict)]
    for a in inputs.get("added") or []:
        k = a.get("hole")
        if not isinstance(k, int) or not 0 <= k < len(holes):
            continue
        back = _closed_at(openings, holes[k])
        if back is not None:
            back["role"] = "outlet"
            continue
        taken = {int(o.get("id") or 0) for o in openings}
        oid = int(a.get("id") or 0)
        if oid <= 0 or oid in taken:
            oid = max(taken | {0}) + 1
        openings.append(_hole_opening(holes[k], oid))
    edits = inputs.get("openings") or {}
    for o in openings:
        e = edits.get(str(o.get("id")))
        if not isinstance(e, dict):
            continue
        if e.get("name"):
            o["name"] = str(e["name"])[:40]
        if e.get("role") in ROLES:
            o["role"] = e["role"]
        if _positive(e.get("diameter_mm")):
            o.update(shape="circle", diameter_mm=float(e["diameter_mm"]))
            for k in ("width_mm", "height_mm", "inner_diameter_mm", "flow_area_mm2"):
                o.pop(k, None)
    # an opening Opus added and then took away goes altogether (one the check found is "not an opening" above)
    p["openings"] = [o for o in openings if not (o.get("added") and (edits.get(str(o.get("id"))) or {}).get("gone"))]
    ref = _positive(inputs.get("reference_length_mm"))
    if ref:
        p.update(reference_length_mm=ref, reference_length_typed=True)
    leaks = inputs.get("leaks")
    if isinstance(leaks, dict) and isinstance(p.get("leaks"), dict):
        lk = dict(p["leaks"])
        if leaks.get("close") is False:
            lk["off"] = True
        else:
            lk.pop("off", None)
            if _positive(leaks.get("up_to_mm")):
                lk["close_up_to_mm"] = float(leaks["up_to_mm"])
        p["leaks"] = lk
    if isinstance(p.get("air_region"), dict) and inputs.get("air_region") in AIR.values():
        p["air_region"] = {**p["air_region"], "answer": int(inputs["air_region"])}


# ---------------------------------------------------------------------------------------------------- the stage
def _stage(sid: str) -> tuple[dict[str, Any] | None, str]:
    """The named flow stage's proposal (with what Opus set applied), or None and why it cannot be set now."""
    from meshpipeline.application import geometry_check as GC
    if GC.read_opus_stage(sid) is None:
        return None, "this part is not one you set the part check for"
    stored = GC.read_check(sid) or {}
    p = stored.get("proposal")
    if stored.get("status") != GC.STATUS_READY or not isinstance(p, dict) or p.get("flow") not in ("internal",
                                                                                                    "external"):
        return None, ("the part check has not read the part as a flow part yet: say so in one short line and set it "
                      "once the part check shows it")
    return p, ""


def _common(session, args: dict[str, Any]) -> tuple[str, str, str]:
    """(sid, said, refusal) for both tools: the user's own words, no run going."""
    from meshpipeline.application import card_rule as CR
    sid = str(session.session_id)
    said = str(args.get("said") or "").strip()
    refused = CR.quoted(session, said)
    if refused:
        return sid, said, refused
    if bool((getattr(session, "t", None) or {}).get("running")):
        return sid, said, "a run of this part is going: the part check is set before a run, not during one"
    return sid, said, ""


def _keep(sid: str, inputs: dict[str, Any], said: str, why: str) -> dict[str, Any]:
    from meshpipeline.application import geometry_check as GC
    current = GC.read_opus_stage(sid) or {}
    inputs = {**inputs, "said": said, "why": why, "at": round(time.time(), 1)}
    if not GC.keep_opus_stage(sid, {**current, INPUTS: inputs}):
        return {"refused": "it could not be kept just now, so nothing changed: ask the user to send the message again"}
    try:
        drawn = GC.restage(sid) is not None
    except Exception:  # noqa: BLE001 - kept; the next read of the check draws it (geometry_check.sync_opus_stage)
        logger.warning("stage inputs: the stage was not drawn again - session=%s", sid, exc_info=True)
        drawn = False
    return {"kept": True, "stage": "shown now" if drawn else "shown once the part check has drawn the part again",
            "says": "say in one short line what you set; ask about anything still open in your own words"}


def _held(sid: str) -> dict[str, Any]:
    from meshpipeline.application import geometry_check as GC
    got = (GC.read_opus_stage(sid) or {}).get(INPUTS)
    return dict(got) if isinstance(got, dict) else {}


_SAID = {"type": "string", "description": "the user's own words from this message that say it"}
_WHY = {"type": "string", "description": "what you read, in a few plain words"}


@REG.tool(_tool(
    "set_stage_openings",
    "Before a run, on a flow part: change the part check's openings as the user's words say - the panel beside the "
    "chat takes nothing by hand on this part, so this is the only way. Opening numbers and the holes you can add are "
    "in THE PART CHECK'S STAGE in the turn's facts. `openings`: for each opening to change, its number and any of "
    "name, role (inlet, outlet, not_an_opening), diameter_mm (its size across, in the stage's millimetres) or "
    "remove (true: it is no opening; the fluid does not pass it). `add`: a hole the check found, by its hole number, "
    "made an opening (with a name and role when the user said them). Give only what they said.",
    {"said": _SAID, "why": _WHY,
     "openings": {"type": "array", "items": {"type": "object", "properties": {
         "id": {"type": "integer"}, "name": {"type": "string"}, "role": {"type": "string", "enum": list(ROLES)},
         "diameter_mm": {"type": "number"}, "remove": {"type": "boolean"}}, "required": ["id"]}},
     "add": {"type": "array", "items": {"type": "object", "properties": {
         "hole": {"type": "integer"}, "name": {"type": "string"},
         "role": {"type": "string", "enum": ["inlet", "outlet"]}}, "required": ["hole"]}}},
    ["said", "why"], {"said": "opening 2 is the outlet, and the small hole is the inlet",
                      "why": "opening 2 the outlet; hole 0 made the inlet", "openings": [{"id": 2, "role": "outlet"}],
                      "add": [{"hole": 0, "role": "inlet"}]}))
def set_stage_openings(session, args: dict[str, Any]) -> dict[str, Any]:
    sid, said, refused = _common(session, args)
    if refused:
        return {"refused": refused}
    p, refused = _stage(sid)
    if p is None:
        return {"refused": refused}
    if p.get("flow") != "internal":
        return {"refused": "the flow is around the part, which has no openings: if it goes through it, set that "
                           "first (set_stage_flow, or reopen_part_check once the part check is confirmed)"}
    held = _held(sid)
    edits = {str(k): dict(v) for k, v in (held.get("openings") or {}).items() if isinstance(v, dict)}
    added = [dict(a) for a in held.get("added") or [] if isinstance(a, dict)]
    ids = {int(o.get("id") or 0) for o in p.get("openings") or [] if isinstance(o, dict)}
    holes = [h for h in p.get("holes") or [] if isinstance(h, dict)]
    said_words: list[str] = []
    for a in args.get("add") or []:
        k = a.get("hole") if isinstance(a, dict) else None
        if not isinstance(k, int) or not 0 <= k < len(holes):
            return {"refused": f"there is no hole {k}: the holes are numbered 0 to {len(holes) - 1}"
                    if holes else "the part check found no holes to add an opening on"}
        oid = max(ids | {int(x.get('id') or 0) for x in added} | {0}) + 1
        added.append({"hole": k, "id": oid})
        ids.add(oid)
        e = {key: a[key] for key in ("name", "role") if a.get(key)}
        if e:
            edits[str(oid)] = e
        said_words.append(f"hole {k} is opening {oid}")
    for e in args.get("openings") or []:
        oid = e.get("id") if isinstance(e, dict) else None
        if not isinstance(oid, int) or oid not in ids:
            return {"refused": f"there is no opening {oid}: the openings are {', '.join(map(str, sorted(ids)))}"
                    if ids else "the part check has no openings yet: add one on a hole"}
        cur = edits.setdefault(str(oid), {})
        if e.get("name"):
            cur["name"] = str(e["name"]).strip()[:40]
        if e.get("role"):
            if e["role"] not in ROLES:
                return {"refused": f"a role is one of {', '.join(ROLES)}"}
            cur["role"] = e["role"]
        if e.get("diameter_mm") is not None:
            if not _positive(e["diameter_mm"]):
                return {"refused": "a diameter is a length above zero, in millimetres"}
            cur["diameter_mm"] = float(e["diameter_mm"])
        if e.get("remove") is True:
            cur["role"] = CLOSED
            if any(int(a["id"]) == oid for a in added):
                cur["gone"] = True
        said_words.append(f"opening {oid}")
    if not said_words:
        return {"refused": "nothing to set: give openings to change or a hole to add"}
    out = _keep(sid, {**held, "openings": edits, "added": added}, said, str(args.get("why") or "").strip())
    if out.get("kept"):
        out["set"] = said_words
    return out


@REG.tool(_tool(
    "set_stage_inputs",
    "Before a run, on a flow part: set the part check's other inputs as the user's words say - the panel takes none "
    "of them by hand on this part. input_kind: what the file is (body-surface: a hollow wall with the fluid inside; "
    "fluid-domain: the fluid volume itself; solid-body; solid-assembly). reference_length_mm: the length the far "
    "field is sized in (flow around the part), in the stage's millimetres. close_leaks / leak_size_mm: whether the "
    "gaps the check found in the surface are closed for the mesh (never in the file), and up to what width. holes: "
    "the perforated plate's answer - 'yes' (the flow goes through the holes: the plate's sides are the openings) or "
    "'each_hole' (each hole is its own passage); flow around it is set_stage_flow. air_region: a file read as the air "
    "round a part - 'air_around_part' (mesh the part inside that air) or 'as_is' (mesh the file as it is). Give only "
    "what they said; what applies to this part is in THE PART CHECK'S STAGE in the turn's facts.",
    {"said": _SAID, "why": _WHY,
     "input_kind": {"type": "string", "enum": list(INPUT_KINDS)},
     "reference_length_mm": {"type": "number"},
     "close_leaks": {"type": "boolean"}, "leak_size_mm": {"type": "number"},
     "holes": {"type": "string", "enum": sorted(HOLES)},
     "air_region": {"type": "string", "enum": sorted(AIR)}},
    ["said", "why"], {"said": "it's a hollow duct, close any gaps up to 0.5 mm", "why": "a wall surface; leaks closed",
                      "input_kind": "body-surface", "close_leaks": True, "leak_size_mm": 0.5}))
def set_stage_inputs(session, args: dict[str, Any]) -> dict[str, Any]:
    sid, said, refused = _common(session, args)
    if refused:
        return {"refused": refused}
    p, refused = _stage(sid)
    if p is None:
        return {"refused": refused}
    held = _held(sid)
    setting: dict[str, Any] = {}
    words: list[str] = []
    if args.get("input_kind"):
        if args["input_kind"] not in INPUT_KINDS:
            return {"refused": f"input_kind is one of {', '.join(INPUT_KINDS)}"}
        setting["input_kind"] = args["input_kind"]
        words.append(f"the file is {args['input_kind']}")
    if args.get("reference_length_mm") is not None:
        ref = _positive(args["reference_length_mm"])
        if not ref:
            return {"refused": "a reference length is a length above zero, in millimetres"}
        if p.get("flow") != "external":
            return {"refused": "a reference length sizes the far field round a body: this flow goes through the part"}
        setting["reference_length_mm"] = ref
        words.append(f"reference length {ref:g} mm")
    if "close_leaks" in args or args.get("leak_size_mm") is not None:
        if not isinstance(p.get("leaks"), dict) or not p["leaks"].get("found"):
            return {"refused": "the part check found no leaks in this surface: there is nothing to close"}
        size = args.get("leak_size_mm")
        if size is not None and not _positive(size):
            return {"refused": "a leak size is a width above zero, in millimetres"}
        close = args.get("close_leaks") is not False
        setting["leaks"] = {"close": close, **({"up_to_mm": float(size)} if close and size is not None else {})}
        words.append("leaks left open" if not close else
                     f"leaks closed up to {float(size):g} mm" if size is not None else "leaks closed")
    if args.get("holes"):
        if args["holes"] not in HOLES:
            return {"refused": "holes is 'yes' or 'each_hole'; flow around the plate is set_stage_flow"}
        if not isinstance(p.get("perforated"), dict):
            return {"refused": "the part check did not read this part as a perforated plate or a grille"}
        setting["holes_answer"] = HOLES[args["holes"]]
        words.append("the flow goes through the holes" if args["holes"] == "yes" else "each hole is its own passage")
    if args.get("air_region"):
        if args["air_region"] not in AIR:
            return {"refused": "air_region is 'air_around_part' or 'as_is'"}
        if not isinstance(p.get("air_region"), dict):
            return {"refused": "the part check did not read this file as the air round a part"}
        setting["air_region"] = AIR[args["air_region"]]
        words.append("the part is meshed inside the air" if args["air_region"] == "air_around_part"
                     else "the file is meshed as it is")
    if not setting:
        return {"refused": "nothing to set: give input_kind, reference_length_mm, close_leaks / leak_size_mm, holes "
                           "or air_region"}
    out = _keep(sid, {**held, **setting}, said, str(args.get("why") or "").strip())
    if out.get("kept"):
        out["set"] = words
    return out


# ------------------------------------------------------------------------------------------ the stage, each turn
def stage_text(p: dict[str, Any]) -> str:
    """The flow stage as it stands, in one line for Opus: what the panel shows, with the numbers its tools take."""
    parts = [f"flow {'through the part' if p.get('flow') == 'internal' else 'around the part'}",
             f"file {p.get('input_kind') or 'not said'}"]
    if p.get("flow") == "internal":
        rows = []
        for o in p.get("openings") or []:
            if not isinstance(o, dict):
                continue
            size = (f"{o.get('diameter_mm')} mm across" if o.get("shape") == "circle"
                    else f"{o.get('width_mm')} x {o.get('height_mm')} mm" if o.get("width_mm") else "size not measured")
            rows.append(f"#{o.get('id')} {o.get('name') or ''} ({o.get('role')}, {size}, at {o.get('centroid_mm')} mm)")
        parts.append("openings: " + ("; ".join(rows) if rows else "none"))
        holes = [h for h in p.get("holes") or [] if isinstance(h, dict)]
        if holes:
            said = "; ".join(f"hole {k}: {h.get('diameter_mm')} mm across at {h.get('centroid_mm')} mm"
                             for k, h in enumerate(holes[:HOLES_SAID]))
            more = f" (and {len(holes) - HOLES_SAID} more)" if len(holes) > HOLES_SAID else ""
            parts.append(f"holes an opening can be added on: {said}{more}")
        lk = p.get("leaks")
        if isinstance(lk, dict) and lk.get("found"):
            parts.append(f"{lk.get('found')} leaks in the surface, " + (
                "left open" if lk.get("off") else f"closed up to {lk.get('close_up_to_mm')} mm"))
    else:
        parts.append(f"reference length {p.get('reference_length_mm')} mm")
    # (Opus's part is served no answers to draw - console R1 - so the answer is named from the check's own list)
    from meshpipeline.application.geometry_check import AIR_ANSWERS, PERFORATED_ANSWERS
    pf = p.get("perforated")
    if isinstance(pf, dict) and pf.get("question"):
        held = pf.get("answers") or PERFORATED_ANSWERS
        parts.append(f"perforated: \"{pf['question']}\" answered: "
                     f"{held[min(int(p.get('perforated_answer') or 0), len(held) - 1)]}")
    air = p.get("air_region")
    if isinstance(air, dict) and air.get("line"):
        answers = air.get("answers") or AIR_ANSWERS
        parts.append(f"air region: {air['line']} answered: {answers[min(int(air.get('answer') or 0), len(answers) - 1)]}")
    return "THE PART CHECK'S STAGE (what its panel shows; set it with set_stage_flow, set_stage_openings, " \
           "set_stage_inputs): " + "; ".join(parts)


@REG.hook("turn_facts")
async def stage_facts(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the flow stage, on a CFD part Opus set the stage for, before a run. [] otherwise."""
    sid = str(getattr(session, "session_id", "") or "")
    if not sid or str(getattr(session, "purpose", "") or "") != "cfd" \
            or bool((getattr(session, "t", None) or {}).get("running")):
        return []
    try:
        p, _ = await asyncio.to_thread(_stage, sid)
        return [{"key": "part_check_stage", "text": stage_text(p)}] if p is not None else []
    except Exception:  # noqa: BLE001 - the turn goes on without it
        logger.warning("stage inputs: the stage was not said - session=%s", sid, exc_info=True)
        return []


__all__ = ["AIR", "HOLES", "INPUTS", "INPUT_KINDS", "ROLES", "apply", "set_stage_inputs", "set_stage_openings",
           "stage_facts", "stage_text"]
