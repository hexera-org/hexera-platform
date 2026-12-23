# Responsibility: OPUS SETS THE FLOW PART CHECK'S OTHER INPUTS (older-routes clean-out, 20 Dec, console R1): on a part
#   Opus owns the flow panel takes nothing - every input on it is said in the chat - so what the panel used to take
#   by hand is Opus's to set from the user's words: the openings (a name, a role, one taken away, one added on a hole
#   the check found, a diameter), what the file is, the reference length, closing the leaks and up to what size, the
#   perforated plate's answer and the air-region answer. Also says the stage as it stands in every turn (turn_facts),
#   so Opus knows the opening numbers and holes it can name.
#   THE USER'S OWN CHANGES ON THE PART (Areen, 22 Dec: the stickers) are kept in the same place by `user_openings`: they
#   stand over the check's reading, and what Opus sets later from the user's words stands over them - the last one said
#   wins - and Opus is told of them at the start of its next turn.
# Owns: the set_stage_openings and set_stage_inputs tools, the stage_inputs turn_facts hook, the turn_context hook of the
#   user's changes, `user_openings` (api/v1/geometry.confirm_check), and `apply` (what was set, applied to the stage's
#   proposal: application/geometry_check._upright calls it on Opus's part).
# Boundaries: writes only what Opus set, beside the check (application/geometry_check.OPUS_STAGE, under INPUTS), and
#   draws the stage again from the stored check (geometry_check.restage): no model, no measuring, no database. Any time
#   but while a run goes. The check's own roles are suggestions: an opening counts once a role was set for it.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), engineer/ws_tools/stage_flow.py (the flow, which way
#   is up, the direction, the ground), application/geometry_check.py (read_check, read_opus_stage, keep_opus_stage,
#   restage), application/plan_record.py (the flow these belong to), application/card_rule.py (quoted),
#   application/card_part.py (the card's rows of what this sets).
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

#: the last of the user's changes Opus was told, in the session's record
TOLD = "openings_told"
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
#: who set an opening last, when it was the user, on the part itself
USER = "user"
#: said to Opus when its own reading would change what the user set on the part
USERS_OWN = ("the user {what} on the part themselves: it stands until their own later words ask for something else (quote "
             "them in `said`). When you think it is wrong, say why in one line and leave it")
#: the user's changes kept to be told, the newest (each told once)
TOLD_KEPT = 40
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


def _hole_at(holes: list[dict[str, Any]], k: Any) -> dict[str, Any] | None:
    return holes[k] if isinstance(k, int) and 0 <= k < len(holes) else None


def _placed(a: dict[str, Any], scale: Any) -> dict[str, Any] | None:
    """The place an opening was added at (`place`, measured on the part), its lengths read in the proposal's unit."""
    from meshpipeline.application.geometry_check import rescaled_lengths
    place, was, now = a.get("place"), _positive(a.get("scale_to_m")), _positive(scale)
    if not isinstance(place, dict):
        return None
    return rescaled_lengths(place, now / was) if was and now and was != now else place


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
        # (one no more than twice as wide as the other: a bore's mouth shares its centre with the flat face round it)
        small, large = sorted((size(hole), size(q)))
        if 0 < 2 * small < large:
            continue
        d = math.dist([float(v) for v in c], [float(v) for v in qc])
        if d <= max(0.5 * max(size(hole), size(q)), 1e-6) and d < best_d:
            best, best_d = q, d
    return best


def apply(proposal: dict[str, Any], opus: dict[str, Any] | None, scale: Any = None) -> dict[str, Any]:
    """What Opus set (opus_stage[INPUTS]) applied to the stage's proposal, in place, and the proposal returned. A
    setting that no longer fits the proposal (an opening gone, a hole not there) is left out. `scale`: metres per unit of
    the file, as the proposal's lengths were read. Pure; never raises.
    FLOW-11: on Opus's part these are the flow panel's values; the panel itself takes no input there."""
    inputs = (opus or {}).get(INPUTS) if isinstance(opus, dict) else None
    if not isinstance(inputs, dict) or not isinstance(proposal, dict):
        inputs = {}
    if not isinstance(proposal, dict):
        return proposal
    try:
        _apply(proposal, inputs, scale)
    except Exception:  # noqa: BLE001 - the measured proposal stands; the next call of the tool says what it holds
        logger.warning("stage inputs: what Opus set was not applied", exc_info=True)
    return proposal


#: what an opening is, kept with the role it was given: a check drawn again (another unit, another reading) finds it by
#: its place, and never loses it
_GEOMETRY = ("shape", "kind", "centroid_mm", "normal", "diameter_mm", "width_mm", "height_mm", "inner_diameter_mm",
             "flow_area_mm2")


#: how large it is
_SIZES = ("diameter_mm", "width_mm", "height_mm", "inner_diameter_mm")


def place_of(o: dict[str, Any], scale_to_m: Any) -> dict[str, Any]:
    """An opening's measured geometry with the scale its millimetres were read in."""
    return {**{k: copy.deepcopy(o[k]) for k in _GEOMETRY if o.get(k) is not None}, "scale_to_m": _positive(scale_to_m),
            "across_mm": o.get("across_mm") or _across(o)}


def _across(o: dict[str, Any]) -> float:
    return max(float(o.get(k) or 0) for k in ("diameter_mm", "width_mm", "height_mm"))


def _same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """The same hole: centres closer than half the larger size, and one no more than twice as wide as the other (a bore's
    mouth shares its centre with the flat face round it)."""
    ca, cb = a.get("centroid_mm") or [], b.get("centroid_mm") or []
    small, large = sorted(float(q.get("across_mm") or _across(q)) for q in (a, b))
    return len(ca) == 3 and len(cb) == 3 and not 0 < 2 * small < large and math.dist(
        [float(v) for v in ca], [float(v) for v in cb]) <= max(0.5 * large, 1e-6)


def _found_again(openings: list[dict[str, Any]], edits: dict[str, Any], scale: float | None) -> list[dict[str, Any]]:
    """The check's openings with every one that was given a role found again by its place: under the number it was given,
    and put back from what was kept of it when the check no longer proposes it."""
    from meshpipeline.application.geometry_check import rescaled_lengths
    out = list(openings)
    for key, e in edits.items():
        at = e.get("at") if isinstance(e, dict) and not e.get("gone") else None
        if not isinstance(at, dict) or not str(key).isdigit():
            continue
        was = _positive(at.get("scale_to_m"))
        at = {k: v for k, v in at.items() if k != "scale_to_m"}
        if was and scale and abs(scale / was - 1.0) > 1e-9:
            at = rescaled_lengths(at, scale / was)
        oid = int(key)
        mine = next((o for o in out if o.get("id") == oid), None)
        if mine is not None and _same_place(mine, at):
            continue
        found = next((o for o in out if o is not mine and _same_place(o, at)), None)
        if mine is not None:      # (another opening carries this number now)
            mine["id"] = max(int(o.get("id") or 0) for o in [*out, {"id": oid}]) + 1
        if found is not None:
            found["id"] = oid
        else:
            out.append({**at, "id": oid, "name": f"opening_{oid}", "role": e.get("role"), "added": True})
    return out


def _apply(p: dict[str, Any], inputs: dict[str, Any], scale: Any = None) -> None:
    if inputs.get("input_kind") in INPUT_KINDS:
        p["input_kind"] = inputs["input_kind"]
    perf = p.get("perforated") if isinstance(p.get("perforated"), dict) else None
    if perf and inputs.get("holes_answer") in HOLES.values():
        p["perforated_answer"] = int(inputs["holes_answer"])
        if p["perforated_answer"] == 1:
            p["openings"] = [dict(o) for o in perf.get("holes_openings") or []]
    openings = [dict(o) for o in p.get("openings") or [] if isinstance(o, dict)]
    holes = [h for h in p.get("holes") or [] if isinstance(h, dict)]
    edits = inputs.get("openings") or {}
    scale = _positive(scale) or _positive(p.get("scale_to_m"))
    openings = _found_again(openings, edits, scale)
    for a in inputs.get("added") or []:
        if any(o.get("id") == a.get("id") for o in openings):       # (found again by its place)
            continue
        hole = _placed(a, scale) or _hole_at(holes, a.get("hole"))
        if not hole:
            continue
        # (the user's own click says which it is: the page brings a closed one back itself, by its number)
        back = None if a.get("by") == USER else _closed_at(openings, hole)
        if back is not None:
            back["role"] = "outlet"
            continue
        taken = {int(o.get("id") or 0) for o in openings}
        oid = int(a.get("id") or 0)
        if oid <= 0 or oid in taken:
            oid = max(taken | {0}) + 1
        openings.append(_hole_opening(hole, oid))
    for o in openings:
        e = edits.get(str(o.get("id")))
        o["set"] = isinstance(e, dict) and e.get("role") in ROLES
        if not isinstance(e, dict):
            continue
        if e.get("name"):
            o["name"] = str(e["name"])[:40]
        if e.get("role") in ROLES:
            o["role"] = e["role"]
        if e.get("by") == USER:
            o["set_by"] = USER
        if e.get("gone") and e.get("moved"):
            o["moved"] = True                   # (it is an opening elsewhere: this place is nothing to set)
        if put := _placed(e["put"], scale) if isinstance(e.get("put"), dict) else None:
            across = o.get("across_mm") or _across(o)            # (the hole's own, which it is found again by)
            if put.keys() & set(_SIZES):
                for k in (*_SIZES, "flow_area_mm2"):
                    o.pop(k, None)
                o["shape"] = "rectangle" if put.get("width_mm") else "circle"
            o.update(put, across_mm=across)
        if _positive(e.get("diameter_mm")):
            o.update(across_mm=o.get("across_mm") or _across(o), shape="circle", diameter_mm=float(e["diameter_mm"]))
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
    """The part as the check measured it, drawn for the flow that is set (application/plan_record), or None and why there
    is none now."""
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    if GC.read_opus_stage(sid) is None:
        return None, "this part is not one you set the part check for"
    record = PLAN.read(sid)
    flow = PLAN.flow(record)
    if not flow:
        return None, "no flow is set for this part: set around it or through it first (set_route)"
    check = GC.read_check(sid) or {}
    if (check.get("proposal") or {}).get("flow") != flow or check.get("opus_stage") != record:
        # (drawn for something else: another flow, a guess, a drawing that failed - drawn now for what is set)
        check = GC.restage(sid) or check
    stored = GC.served_for_opus(sid, check)
    p = stored.get("proposal")
    if not isinstance(p, dict) or p.get("flow") != flow:
        return None, "the part has not been measured yet: say so in one short line, and set it once it has"
    return p, ""


def _common(session, args: dict[str, Any], own: bool = False) -> tuple[str, str, str]:
    """(sid, said, refusal) for both tools: the user's own words (`own`: or Opus's own reading), no run going."""
    from meshpipeline.application import card_rule as CR
    sid = str(session.session_id)
    said = str(args.get("said") or "").strip()
    # (an opening is Opus's to judge from the pictures and all the user said - look_openings, Areen 22 Dec: only words
    # given as the user's are held to be theirs)
    refused = CR.quoted(session, said) if said or not own else ""
    if refused:
        return sid, said, refused
    if bool((getattr(session, "t", None) or {}).get("running")):
        return sid, said, "a run of this part is going: the part check is set before a run, not during one"
    return sid, said, ""


def _place(a: dict[str, Any]) -> dict[str, Any] | None:
    """A round opening at a place Opus gives (at_mm, diameter_mm, faces), as a hole the check found reads; None when it
    is not one."""
    at: Any = a.get("at_mm")
    n: Any = a.get("faces")
    d = _positive(a.get("diameter_mm"))
    ok = lambda v: isinstance(v, list) and len(v) == 3 and all(isinstance(x, int | float) for x in v)  # noqa: E731
    if not ok(at) or d is None:
        return None
    return {"kind": "rim", "shape": "circle", "centroid_mm": [float(v) for v in at],
            "centroid_m": [float(v) / 1000.0 for v in at], "diameter_mm": d,
            **({"normal": [float(v) for v in n]} if ok(n) else {})}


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


# ------------------------------------------------------------------------------- the user's changes on the part
def _drawn(sid: str) -> tuple[dict[str, Any] | None, float | None]:
    """The stage's proposal as the page is served it now, named or not (None while there is no check), and the scale its
    lengths were read under."""
    from meshpipeline.application import geometry_check as GC
    stored = GC.read_check(sid)
    if not stored:
        return None, None
    p = GC.served_for_opus(sid, stored).get("proposal")
    return (p if isinstance(p, dict) else None), _positive((stored.get("facts") or {}).get("scale_to_m"))


def _named(o: dict[str, Any]) -> str:
    return f"opening {o.get('id')} \"{o.get('name') or ''}\""


def _changes(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[str]:
    """What the user changed, in words: each opening added, removed, brought back, turned or renamed."""
    was = {o.get("id"): o for o in before if o.get("role") != CLOSED}
    now = {o.get("id"): o for o in after if o.get("role") != CLOSED}
    out = [f"removed {_named(o)} ({o.get('role')})" for k, o in was.items() if k not in now]
    for k, o in now.items():
        old = was.get(k)
        if old is None:
            size = f", {o['diameter_mm']} mm across" if o.get("diameter_mm") else ""
            out.append(f"added {_named(o)}: {o.get('role')}{size}, at {o.get('centroid_mm')} mm")
            continue
        if old.get("role") != o.get("role"):
            out.append(f"{_named(o)} is now the {o.get('role')} (was {old.get('role')})")
        elif old.get("name") != o.get("name"):
            out.append(f"opening {k} is now called \"{o.get('name')}\" (was \"{old.get('name')}\")")
    return out


def user_openings(sid: str, changes: list[dict[str, Any]], scale: float | None, *,
                  by: str = USER) -> list[dict[str, Any]] | None:
    """THE USER'S CHANGES ON THE PART, KEPT ({id, role?, name?, gone?, put?: its place corrected, add?: the opening placed, its lengths at `scale`}),
    and the openings the stage then has, their lengths at `scale` - the answer the run is given. None while there is no
    stage of a flow through a part. Raises RuntimeError when a change could not be kept, so the page says so. `by`: the
    user, or "" for what Opus put a run on (run_openings), which never changes what the user set themselves."""
    from meshpipeline.application import geometry_check as GC
    p, mine = _drawn(sid)
    if p is None or p.get("flow") != "internal":
        return None
    if changes:
        before = [dict(o) for o in p.get("openings") or [] if isinstance(o, dict)]
        held = _held(sid)
        edits = {str(k): dict(v) for k, v in (held.get("openings") or {}).items() if isinstance(v, dict)}
        added = [dict(a) for a in held.get("added") or [] if isinstance(a, dict)]
        ids = {int(o.get("id") or 0) for o in before} | {int(a.get("id") or 0) for a in added}
        moved: dict[int, int] = {}                    # the page's number -> the one it got (Opus added one meanwhile)
        for c in changes:
            oid = moved.get(int(c["id"]), int(c["id"]))
            place = c.get("add")
            if isinstance(place, dict):
                same = next((a for a in added if int(a.get("id") or 0) == oid
                             and (a.get("place") or {}).get("centroid_mm") == place.get("centroid_mm")), None)
                if same is None:                      # (else sent twice, or a removal undone)
                    if oid in ids:
                        moved[oid] = oid = max(ids) + 1
                    ids.add(oid)
                    added.append({"id": oid, "place": place, **({"by": by} if by else {}), **({"scale_to_m": scale} if scale else {})})
            elif oid not in ids:
                continue
            e = edits.setdefault(str(oid), {})
            if by:
                e["by"] = by
            elif e.get("by") == USER:
                continue
            e.pop("gone", None)
            if c.get("name"):
                e["name"] = str(c["name"]).strip()[:40]
            if c.get("role") in ROLES:
                e["role"] = c["role"]
            if c.get("put"):                          # (where it is and how large, corrected: still the same hole)
                e["put"] = {"place": c["put"], **({"scale_to_m": mine} if mine else {})}
                e.pop("diameter_mm", None)
            if c.get("gone"):
                e.update(role=CLOSED, gone=True, moved=bool(c.get("moved")))
        keep_places(edits, added, {str(o.get("id")): o for o in before},
                    [h for h in p.get("holes") or [] if isinstance(h, dict)], mine)
        inputs = {**held, "openings": edits, "added": added, "at": round(time.time(), 1)}
        current = GC.read_opus_stage(sid) or {}
        fresh = copy.deepcopy(p)
        fresh["openings"] = [o for o in before if not o.get("added")]
        _apply(fresh, {"openings": edits, "added": added}, mine)
        words = _changes(before, fresh["openings"]) if by == USER else []
        if words:
            told = [dict(w) for w in held.get("user_said") or []]
            n = max([int(w.get("n") or 0) for w in told], default=0)
            inputs["user_said"] = [*told, *({"n": n + i, "text": w} for i, w in enumerate(words, 1))][-TOLD_KEPT:]
        if not GC.keep_opus_stage(sid, {**current, INPUTS: inputs}):
            raise RuntimeError("the change of the openings was not kept")
        GC.restage(sid)
        p = _drawn(sid)[0] or p
    openings = [dict(o) for o in p.get("openings") or [] if isinstance(o, dict)]
    return GC.rescaled_lengths(openings, scale / mine) if scale and mine and scale != mine else openings


def run_openings(sid: str, before: list[dict[str, Any]], after: list[dict[str, Any]],
                 close: list[dict[str, Any]]) -> None:
    """THE OPENINGS OPUS PUT A RUN ON (ws_tools/openings.fix_openings: the run's patches before and after, and the holes
    it closed), KEPT ON THE PLAN: the next card shows what the mesh was made with, and the next run does not meet the same
    fault again. What the user set themselves stays as they set it."""
    p, _mine = _drawn(sid)
    if p is None or p.get("flow") != "internal":
        return
    from meshpipeline.application.card_part import openings_of
    named = {o.id: o.name for o in openings_of(p)}               # (the names the run was given)
    rows = {named[o["id"]]: o for o in p.get("openings") or [] if isinstance(o, dict) and o.get("id") in named}
    was = {str(q.get("name")): q for q in before if q.get("type") in ROLES}
    now = {str(q.get("name")): q for q in after if q.get("type") in ROLES}
    free = max([0, *(int(o.get("id") or 0) for o in rows.values()),
                *(int(a.get("id") or 0) for a in _held(sid).get("added") or [])]) + 1
    changes: list[dict[str, Any]] = []

    def place(q: dict[str, Any], at: Any) -> dict[str, Any]:
        return {"centroid_mm": [float(v) for v in at], **{k: float(q[k]) for k in _SIZES if q.get(k)}}

    def placed(q: dict[str, Any], at: Any, role: str) -> dict[str, Any]:
        return {"id": free + len(changes), "role": role, "name": q.get("name"), "add": place(q, at)}
    for name, q in was.items():
        new, row = now.get(name), rows.get(name)
        if new == q or row is None or row.get("set_by") == USER:
            continue
        oid = int(row.get("id") or 0)
        at = (new or {}).get("near_mm") or row.get("centroid_mm")
        if new is not None and _same_place(row, {"centroid_mm": at, "across_mm": row.get("across_mm") or _across(row)}):
            same = {**new, "type": ""} == {**q, "type": ""}
            changes.append({"id": oid, "role": new["type"], **({} if same else {"put": place(new, at)})})
            continue
        elsewhere = new is not None and bool(new.get("near_mm"))
        changes.append({"id": oid, "gone": True, "moved": elsewhere})
        if elsewhere and new is not None:
            changes.append(placed(new, new["near_mm"], new["type"]))
    changes += [placed(q, q["near_mm"], q["type"]) for name, q in now.items() if name not in was and q.get("near_mm")]
    changes += [placed({k: v for k, v in c.items() if k != "name"}, c["at_mm"], CLOSED) for c in close]
    if changes:
        user_openings(sid, changes, None, by="")


@REG.hook("turn_context")
def openings_changed_by_user(session: Any) -> str | None:
    """Hook turn_context: what the user changed on the part since Opus's last turn, said once."""
    sid, s = str(getattr(session, "session_id", "") or ""), getattr(session, "s", None)
    if not sid or not isinstance(s, dict) or str(getattr(session, "purpose", "") or "") != "cfd":
        return None
    lines = _held(sid).get("user_said") or []
    new = [w for w in lines if int(w.get("n") or 0) > int(s.get(TOLD) or 0)]
    if not new:
        return None
    s[TOLD] = int(new[-1]["n"])
    return ("THE USER CHANGED THE OPENINGS ON THE PART ITSELF since your last turn: " + "; ".join(w["text"] for w in new)
            + ". This is kept and is what the run uses: do not set it again, and change it only when their words ask for "
              "it. If your plan rests on an opening that changed, plan again.")


_SAID = {"type": "string", "description": "the user's own words from this message that say it"}
_WHY = {"type": "string", "description": "what you read, in a few plain words"}


@REG.tool(_tool(
    "set_stage_openings",
    "On a flow through the part: say which opening is what, from the user's words and what you see in look_openings. The "
    "part check only measures the openings and suggests a role; an opening is an inlet, an outlet or closed only once you "
    "or the user set it, and the card's Proceed waits for an inlet and an outlet. as_suggested: true takes every suggested "
    "role you give no other for. Opening numbers and the holes you can add are in THE PART AS MEASURED in the turn's "
    "facts, or in set_route's answer. `openings`: for each opening to set, its number and any of "
    "name, role (inlet, outlet, not_an_opening), diameter_mm (its size across, in the stage's millimetres) or "
    "remove (true: it is no opening; the fluid does not pass it). `add`: a hole the check found, by its hole number, "
    "made an opening, or - where the check found none - a place at_mm with its diameter_mm and the way it faces. "
    "`said` only when the user's message names the opening; leave it out for your own reading. Then test_openings.",
    {"said": _SAID, "why": _WHY,
     "openings": {"type": "array", "items": {"type": "object", "properties": {
         "id": {"type": "integer"}, "name": {"type": "string"}, "role": {"type": "string", "enum": list(ROLES)},
         "diameter_mm": {"type": "number"}, "remove": {"type": "boolean"}}, "required": ["id"]}},
     "add": {"type": "array", "items": {"type": "object", "properties": {
         "hole": {"type": "integer"}, "at_mm": {"type": "array", "items": {"type": "number"}},
         "diameter_mm": {"type": "number"}, "faces": {"type": "array", "items": {"type": "number"}},
         "name": {"type": "string"}, "role": {"type": "string", "enum": ["inlet", "outlet"]}}}},
     "as_suggested": {"type": "boolean", "description": "take the suggested role of every opening not given here"}},
    ["why"], {"said": "opening 2 is the outlet, and the small hole is the inlet",
                      "why": "opening 2 the outlet; hole 0 made the inlet", "openings": [{"id": 2, "role": "outlet"}],
                      "add": [{"hole": 0, "role": "inlet"}]}))
def set_stage_openings(session, args: dict[str, Any]) -> dict[str, Any]:
    sid, said, refused = _common(session, args, own=True)
    if refused:
        return {"refused": refused}
    p, refused = _stage(sid)
    if p is None:
        return {"refused": refused}
    if p.get("flow") != "internal":
        return {"refused": "the flow is around the part, which has no openings: if it goes through it, set that "
                           "first (set_route)"}
    held = _held(sid)
    edits = {str(k): dict(v) for k, v in (held.get("openings") or {}).items() if isinstance(v, dict)}
    added = [dict(a) for a in held.get("added") or [] if isinstance(a, dict)]
    ids = {int(o.get("id") or 0) for o in p.get("openings") or [] if isinstance(o, dict)}
    holes = [h for h in p.get("holes") or [] if isinstance(h, dict)]
    said_words: list[str] = []
    oid: Any
    # (what the user set on the part goes only by their own later words, never by Opus's own reading)
    theirs = [] if said else [o for o in p.get("openings") or [] if isinstance(o, dict) and o.get("set_by") == USER]
    theirs += [] if said else [_hole_opening(a["place"], int(a.get("id") or 0)) | {"role": CLOSED} for a in added
                               if a.get("place") and a.get("by") == USER and edits.get(str(a.get("id")), {}).get("gone")]
    for a in args.get("add") or []:
        k = a.get("hole") if isinstance(a, dict) else None
        place = _place(a) if isinstance(a, dict) and k is None else None
        if place is None and _hole_at(holes, k) is None:
            return {"refused": f"there is no hole {k}: the holes are numbered 0 to {len(holes) - 1}"
                    if holes else "the part check found no holes to add an opening on"}
        if (back := _closed_at(theirs, place or _hole_at(holes, k) or {})) is not None:
            return {"refused": USERS_OWN.format(what=f"took away the opening there (opening {back.get('id')})")}
        oid = max(ids | {int(x.get('id') or 0) for x in added} | {0}) + 1
        added.append({"place": place, "id": oid} if place else {"hole": k, "id": oid})
        ids.add(oid)
        e = {key: a[key] for key in ("name", "role") if a.get(key)}
        if e:
            edits[str(oid)] = e
        said_words.append(f"{'the place' if place else f'hole {k}'} is opening {oid}")
    for e in args.get("openings") or []:
        oid = e.get("id") if isinstance(e, dict) else None
        if not isinstance(oid, int) or oid not in ids:
            return {"refused": f"there is no opening {oid}: the openings are {', '.join(map(str, sorted(ids)))}"
                    if ids else "the part check has no openings yet: add one on a hole"}
        cur = edits.setdefault(str(oid), {})
        if not said and cur.get("by") == USER and any(cur.get(k) for k in ("name", "role")
                                                       if e.get(k) or (k == "role" and e.get("remove"))):
            return {"refused": USERS_OWN.format(what=f"set opening {oid}")}
        if said:
            cur.pop("by", None)
        cur.pop("gone", None)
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
                cur.update(gone=True, moved=False)
        said_words.append(f"opening {oid}")
    rows = {str(o.get("id")): o for o in p.get("openings") or [] if isinstance(o, dict)}
    if args.get("as_suggested") is True:
        for key, o in rows.items():
            if o.get("role") in ROLES and o["role"] != CLOSED and not (edits.get(key) or {}).get("role"):
                edits.setdefault(key, {})["role"] = o["role"]
                said_words.append(f"opening {key} is {str(o['role']).replace('_', ' ')}")
    keep_places(edits, added, rows, holes, p.get("scale_to_m"))
    if not said_words:
        return {"refused": "nothing to set: give openings to change or a hole to add"}
    out = _keep(sid, {**held, "openings": edits, "added": added}, said, str(args.get("why") or "").strip())
    if out.get("kept"):
        out["set"] = said_words
        due = openings_due(_stage(sid)[0] or {})
        if due:
            out["still_open"] = due
    return out


def keep_places(edits: dict[str, Any], added: list[dict[str, Any]], rows: dict[str, dict[str, Any]],
                holes: list[dict[str, Any]], scale: Any) -> None:
    """Every opening with a role keeps where it is (place_of), in place."""
    of_hole = {str(a.get("id")): _placed(a, scale) or _hole_at(holes, a.get("hole")) for a in added}
    for key, e in edits.items():
        o = rows.get(key) or of_hole.get(key)
        if o is not None and e.get("role") in ROLES:
            e["at"] = place_of(o, scale)


def openings_due(p: dict[str, Any]) -> str:
    """What a flow through the part still lacks, in plain words: an inlet, an outlet, or openings with no role yet; ""
    when nothing (or the flow is around it)."""
    if p.get("flow") != "internal":
        return ""
    rows = [o for o in p.get("openings") or [] if isinstance(o, dict)]
    roles = {str(o.get("role")) for o in rows if o.get("set")}
    lacks = [w for r, w in (("inlet", "an inlet"), ("outlet", "an outlet")) if r not in roles]
    left = sum(1 for o in rows if not o.get("set") and o.get("role") != CLOSED)
    if lacks:
        return " and ".join(lacks)
    return f"a role for {left} opening{'' if left == 1 else 's'}" if left else ""


@REG.tool(_tool(
    "set_stage_inputs",
    "On a flow part: set what else the user's words say about it. input_kind: what the file is (body-surface: a hollow wall with the fluid inside; "
    "fluid-domain: the fluid volume itself; solid-body; solid-assembly). reference_length_mm: the length the far "
    "field is sized in (flow around the part), in the stage's millimetres. close_leaks / leak_size_mm: whether the "
    "gaps the check found in the surface are closed for the mesh (never in the file), and up to what width. holes: "
    "the perforated plate's answer - 'yes' (the flow goes through the holes: the plate's sides are the openings) or "
    "'each_hole' (each hole is its own passage); flow around it is set_route. air_region: a file read as the air "
    "round a part - 'air_around_part' (mesh the part inside that air) or 'as_is' (mesh the file as it is). Give only "
    "what they said; what applies to this part is in THE PART AS MEASURED in the turn's facts.",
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
            return {"refused": "holes is 'yes' or 'each_hole'; flow around the plate is set_route"}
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
def _answered(given: Any, answers: Any) -> str:
    """The answer a measured question has: the one that was given, or the default it is built with while nobody gave one."""
    if given is None:
        return f"not answered by anyone yet; built as the default: {answers[0]}"
    return f"answered: {answers[min(int(given), len(answers) - 1)]}"


def _direction(p: dict[str, Any], controls: Any) -> list[str]:
    """The flow's direction and the reference length along it, as the card shows them and the run takes them
    (application/card_part), and what the direction was read from: a reason Opus is not told is one it makes up."""
    from meshpipeline.application import card_part as CARD
    from meshpipeline.application.external_setup import BY_WORDS
    own = next((str(c["direction"]) for c in reversed(list(controls)) if c.get("op") == "flow" and c.get("direction")), "")
    axis, why = own or CARD.flow_direction(p), str(p.get("flow_axis_from") or "")
    if own:
        said = "as set_flow has it"
    elif p.get("flow_axis_by") == BY_WORDS:
        said = why
    else:
        said = "nobody gave a direction, so this one is assumed" + (f", and read from this: {why}" if why else "") + \
               ". When you read another from the part, set it (set_flow) and the card changes with it"
    ref = CARD.reference_mm(p, axis)
    return [f"the flow runs along {axis} ({said})", *([f"reference length {ref:.6g} mm, along {axis}"] if ref else [])]


def stage_text(p: dict[str, Any], controls: Any = ()) -> str:
    """The flow stage as it stands, in one line for Opus: what the panel shows, with the numbers its tools take
    (`controls`: the plan's commands, whose direction stands over the measured one)."""
    parts = [f"flow {'through the part' if p.get('flow') == 'internal' else 'around the part'}",
             f"file {p.get('input_kind') or 'not said'}"]
    if p.get("flow") == "internal":
        rows = []
        for o in p.get("openings") or []:
            if not isinstance(o, dict):
                continue
            size = (f"{o.get('diameter_mm')} mm across" if o.get("shape") == "circle"
                    else f"{o.get('width_mm')} x {o.get('height_mm')} mm" if o.get("width_mm") else "size not measured")
            role = str(o.get("role") or "").replace("_", " ")
            rows.append(f"#{o.get('id')} {o.get('name') or ''} ({role if o.get('set') else 'not set; suggested: ' + role}, "
                        f"{size}, at {o.get('centroid_mm')} mm"
                        + (f", facing {[round(float(v), 2) for v in o['normal']]}" if o.get("normal") else "")
                        + (", set by the user on the part" if o.get("set_by") == USER else "") + ")")
        parts.append("openings: " + ("; ".join(rows) if rows else "none"))
        due = openings_due(p)
        if due:
            parts.append(f"STILL NEEDED before Proceed: {due} (set_stage_openings)")
        elif closed := [f"#{o['id']}" for o in p.get("openings") or [] if isinstance(o, dict) and o.get("role") == CLOSED]:
            parts.append(f"the run closes {', '.join(closed)} for the mesh, never in the file (set_stage_openings makes one "
                         "an inlet or an outlet)")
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
        parts += _direction(p, controls)
    # (Opus's part is served no answers to draw - console R1 - so the answer is named from the check's own list)
    from meshpipeline.application.geometry_check import AIR_ANSWERS, PERFORATED_ANSWERS
    pf = p.get("perforated")
    if isinstance(pf, dict) and pf.get("question"):
        held = pf.get("answers") or PERFORATED_ANSWERS
        parts.append(f"perforated: \"{pf['question']}\" {_answered(p.get('perforated_answer'), held)}")
    air = p.get("air_region")
    if isinstance(air, dict) and air.get("line"):
        answers = air.get("answers") or AIR_ANSWERS
        parts.append(f"air region: {air['line']} {_answered(air.get('answer'), answers)}")
    return "THE PART AS MEASURED, for the flow you set (set_stage_openings, set_stage_inputs and set_stage_flow change " \
           "it; the card shows it): " + "; ".join(parts)


@REG.hook("turn_facts")
async def stage_facts(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the flow stage, on a CFD part Opus set the stage for, before a run. [] otherwise."""
    sid = str(getattr(session, "session_id", "") or "")
    if not sid or str(getattr(session, "purpose", "") or "") != "cfd" \
            or bool((getattr(session, "t", None) or {}).get("running")):
        return []
    try:
        p, _ = await asyncio.to_thread(_stage, sid)
        controls = [c for c in (getattr(session, "s", None) or {}).get("controls") or [] if isinstance(c, dict)]
        return [{"key": "part_check_stage", "text": stage_text(p, controls)}] if p is not None else []
    except Exception:  # noqa: BLE001 - the turn goes on without it
        logger.warning("stage inputs: the stage was not said - session=%s", sid, exc_info=True)
        return []


__all__ = ["AIR", "HOLES", "INPUTS", "INPUT_KINDS", "ROLES", "USER", "apply", "keep_places", "openings_changed_by_user",
           "openings_due", "place_of", "set_stage_inputs", "set_stage_openings", "stage_facts", "stage_text", "user_openings"]
