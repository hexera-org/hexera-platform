# Responsibility: OPUS SEES, TESTS AND CORRECTS THE OPENINGS of a part the fluid flows through (Areen, 22 Dec): look_openings
#   (the part from several sides and cut open, each candidate coloured and numbered), test_openings (lids on, is the space
#   inside sealed and does an inlet reach an outlet, with the place when not), fix_openings (in a run: add, remove or
#   correct one and go on), repair_first (before a run: the hole is the CAD's, not an opening).
# Owns: the four tools, their prompt, the marks (which number is which candidate).
# Boundaries: finds nothing itself (the check's measured openings and holes) and rules on nothing: Opus does. Before a run
#   openings are set by set_stage_openings (stage_inputs.py); nothing here starts a run.
# Collaborates with: engineer/opening_pictures.py, cad/openings_test.py, engines/openings_set.py,
#   engineer/ws_tools/stage_inputs.py (_stage: the check's stage as it stands), application/card_rule.py (repair).
from __future__ import annotations

import asyncio
import json
import logging
import math
import tempfile
from pathlib import Path
from typing import Any

from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.tools import _tool

logger = logging.getLogger(__name__)

PORTS = ("inlet", "outlet")
KEYS = ("diameter_mm", "width_mm", "height_mm", "inner_diameter_mm", "area_mm2")
#: holes drawn and listed (the widest first; the rest are counted)
HOLES_SHOWN = 24
#: what the run's note is kept under
REMARK = "openings_set"

REG.prompt(
    "FLOW THROUGH A PART: THE OPENINGS ARE YOURS TO GET RIGHT. Code only proposes them. Before you plan, look_openings: "
    "the part from several sides and cut open, every candidate coloured and numbered. Decide from what the user said "
    "and what you see which is an inlet, an outlet, or no opening (a bolt hole, a blind pocket), set it "
    "(set_stage_openings; leave `said` out for your own reading), then test_openings: the lids go on and it says whether "
    "the space inside is sealed and an inlet reaches an outlet. When it does not, it gives the place: look there, and "
    "add the opening you missed, take a wrong one away, or - a hole the part should not have - repair_first. Ask the "
    "user only when the part and their words leave two honest answers (which end the flow enters by). IN A RUN, a "
    "fluid not found at the openings is yours too: look_openings, fix_openings, and carry on; say in the report what "
    "you changed and why.", roles=("lead",))


# --------------------------------------------------------------------------------------------- what there is
def _run_route(session) -> Any:
    """The run's route through the part, None outside a run."""
    if str((getattr(session, "t", None) or {}).get("mode") or "") != "build":
        return None
    r = session._route()
    return r if r is not None and getattr(r, "base", None) and isinstance(getattr(r, "state", None), dict) else None


def _patches_of(p: dict[str, Any]) -> list[dict[str, Any]]:
    """The openings as the card gives them to the run: only those with a role set."""
    from meshpipeline.application.card_part import patches_of
    return patches_of(p)


def _gather(session, need_tris: bool = True) -> dict[str, Any]:
    """{"tris" (m), "openings", "holes", "patches", "input_kind", "close"} of the run, or of the check's stage before
    one; {"refused"} when there is no such part."""
    from meshpipeline.engineer.ws_tools.stage_inputs import _stage
    p, why = _stage(str(session.session_id))
    holes = [h for h in (p or {}).get("holes") or [] if isinstance(h, dict) and h.get("centroid_mm")]
    route = _run_route(session)
    if route is not None:
        from meshpipeline.cad.staged_surface import drawn, staged
        from meshpipeline.cad.stl_io import read_stl_triangles
        from meshpipeline.engines.workspace_facts import read_leak_closing
        ws, state = Path(route.base), route.state
        patches = [dict(q) for q in state.get("intake_patches") or [] if isinstance(q, dict)]
        if not any(q.get("type") in PORTS for q in patches):
            return {"refused": "this run's flow is not through the part: it has no openings"}
        from meshpipeline.application.card_part import openings_of
        named = {o.id: o.name for o in openings_of(p or {})}
        by_name = {named.get(int(o.get("id") or 0), ""): o for o in (p or {}).get("openings") or [] if isinstance(o, dict)}
        rows = [{**{k: v for k, v in by_name.get(str(q["name"]), {}).items() if k in ("normal", "loop_m")},
                 **q, "id": i, "role": q["type"], "centroid_mm": q.get("near_mm")}
                for i, q in enumerate([q for q in patches if q.get("type") in PORTS], 1)]
        if not staged(ws):
            return {"refused": "this run keeps no surface of the part to look at"}
        return {"tris": read_stl_triangles(drawn(ws)) if need_tris else None, "openings": rows, "holes": holes,
                "patches": patches, "input_kind": str(state.get("input_kind") or ""), "close": read_leak_closing(ws)}
    if p is None or p.get("flow") != "internal":
        return {"refused": why or "the flow is around the part, which has no openings"}
    tris = None
    if need_tris:
        from meshpipeline.application import geometry_check as GC
        from meshpipeline.application.engineer_part import _check_skin
        from meshpipeline.cad.stl_io import read_stl_triangles
        with tempfile.TemporaryDirectory(prefix="openings_") as d:
            f = _check_skin(GC.read_check(str(session.session_id)), Path(d))
            tris = None if f is None else read_stl_triangles(f)
        if tris is None:
            return {"refused": "the part check kept no surface of the part to look at"}
    lk = p.get("leaks") if isinstance(p.get("leaks"), dict) else {}
    close = 0.0 if lk.get("off") else float(lk.get("close_up_to_mm") or 0.0) / 1000.0
    return {"tris": tris, "openings": [o for o in p.get("openings") or [] if o.get("centroid_mm")], "holes": holes,
            "patches": _patches_of(p), "input_kind": str(p.get("input_kind") or ""), "close": close}


def _size(o: dict[str, Any]) -> float:
    return max([float(o.get(k) or 0) for k in ("diameter_mm", "width_mm", "height_mm")] or [0.0])


def _mark(o: dict[str, Any], label: str, kind: str) -> dict[str, Any]:
    loop = o.get("loop_m")
    return {"label": label, "kind": kind, "at_mm": o["centroid_mm"], "normal": o.get("normal"),
            **{k: o[k] for k in ("diameter_mm", "width_mm", "height_mm") if o.get(k)},
            **({"loop_mm": [[1000.0 * float(v) for v in q] for q in loop]} if loop else {})}


def _marks(g: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """(the marks, one row per mark, holes not shown). A hole an opening stands on is that opening."""
    marks, rows = [], []

    def add(o, label, kind) -> None:
        marks.append(_mark(o, label, kind))
        rows.append({"number": label, "is": kind, **({"name": o["name"]} if o.get("name") else {}),
                     "at_mm": [round(float(v), 2) for v in o["centroid_mm"]],
                     **({"faces": [round(float(v), 2) for v in o["normal"]]} if o.get("normal") else {}),
                     **{k: round(float(o[k]), 3) for k in ("diameter_mm", "width_mm", "height_mm") if o.get(k)}})
    def same(h, o) -> bool:
        return math.dist(h["centroid_mm"], o["centroid_mm"]) <= 0.25 * max(_size(h), _size(o))
    for o in g["openings"]:
        # (its measured edge, when the check kept it on the hole it stands on)
        h = next((h for h in g["holes"] if h.get("loop_m") and same(h, o)), None)
        add(o if o.get("loop_m") or h is None else {**o, "loop_m": h["loop_m"]}, str(o.get("id")), o.get("role") if o.get("role") in (*PORTS, "not_an_opening") else "not_an_opening")
    free = [(k, h) for k, h in enumerate(g["holes"]) if not any(same(h, o) for o in g["openings"])]
    free.sort(key=lambda kh: -_size(kh[1]))
    for k, h in free[:HOLES_SHOWN]:
        add(h, f"H{k}", "hole")
    return marks, rows, max(0, len(free) - HOLES_SHOWN)


def _pictured(g: dict[str, Any], marks, *, cut=None, sides=True) -> tuple[list[dict[str, Any]], list[str]]:
    import numpy as np

    from meshpipeline.engineer.opening_pictures import pictures
    from meshpipeline.engineer.pictures import data_url
    imgs, info = pictures(np.asarray(g["tris"], float) * 1000.0, marks, cut=cut, sides=sides)
    return info, [data_url(i) for i in imgs]


def _at_picture(g, got: dict[str, Any]) -> list[str]:
    """The part cut open at the place the fluid gets out, marked X; [] when none is known or it cannot be drawn."""
    if not got.get("at_mm"):
        return []
    try:
        import numpy as np
        marks, _rows, _n = _marks(g)
        X = np.asarray(g["tris"], float).reshape(-1, 3) * 1000.0
        k = int(np.argmin(np.ptp(X, axis=0)))
        x = {"label": "X", "kind": "leak", "at_mm": got["at_mm"], "normal": list(np.eye(3)[k]),
             "diameter_mm": got.get("gap_mm") or 0}
        return _pictured(g, [*[m for m in marks if m["kind"] in PORTS], x],
                         cut={"axis": "xyz"[k], "at_mm": got["at_mm"][k]})[1]
    except Exception:  # noqa: BLE001 - the words and the place stand without it
        logger.warning("openings: the place was not drawn", exc_info=True)
        return []


# ---------------------------------------------------------------------------------------------------- the tools
@REG.tool(_tool(
    "look_openings",
    "A part the fluid flows through: pictures of it from the sides that show its openings, and cut open through them. "
    "Every candidate is filled in its colour and numbered: inlet blue, outlet orange, said not to be an opening grey, "
    "yellow H0, H1... holes that could be one. In the cut, brown is the inside of the part's material. With each one's "
    "place, size and the way it faces. cut: another plane.",
    {"cut": {"type": "object", "properties": {"axis": {"type": "string", "enum": ["x", "y", "z"]},
                                              "at_mm": {"type": "number"}}}}, [], {}),
    lists=("look", "talk", "running"))
async def look_openings(session, args: dict[str, Any]) -> Any:
    g = await asyncio.to_thread(_gather, session)
    if g.get("refused"):
        return g
    marks, rows, more = _marks(g)
    cut = args.get("cut") if isinstance(args.get("cut"), dict) and args["cut"].get("axis") else None
    info, urls = await asyncio.to_thread(_pictured, g, marks, cut=cut)
    seen = {n for i in info for n in i["shows"]}
    hidden = [r["number"] for r in rows if r["number"] not in seen]
    return {"look": session._look_id("look_openings", args), "candidates": rows, "pictures": info,
            **({"smaller_holes_not_shown": more} if more else {}),
            **({"behind_something_in_every_picture": hidden} if hidden else {})}, urls


@REG.tool(_tool(
    "test_openings",
    "Test the openings as they are set now: each gets a lid, every other hole is closed, and it says whether the space "
    "inside is sealed and whether an inlet reaches an outlet, the space's volume, and the mouths that were closed as wall "
    "because nobody named them (a wide one is an opening you may have missed). When the fluid gets out: the place, in "
    "words, numbers and a picture (X). Nothing is changed.", {}, [], {}), lists=("look", "talk", "running"))
async def test_openings(session, args: dict[str, Any]) -> Any:
    from meshpipeline.cad.openings_test import test
    g = await asyncio.to_thread(_gather, session)
    if g.get("refused"):
        return g
    if {p.get("type") for p in g["patches"]} & set(PORTS) != set(PORTS):
        return {"ok": False, "why": "it takes at least one inlet and one outlet: set them first"}
    got = await asyncio.to_thread(test, g["tris"], g["patches"], input_kind=g["input_kind"],
                                  close_leaks=g["close"] or None)
    return got, await asyncio.to_thread(_at_picture, g, got)


test_openings.__test__ = False       # type: ignore[attr-defined]  # (not one of pytest's)


def changed(g: dict[str, Any], args: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], str]:
    """(the run's openings with Opus's changes, the holes it closes, what changed in words, the refusal)."""
    patches, close, words = [dict(p) for p in g["patches"]], [], []
    names = {str(p.get("name")) for p in patches}

    def sized(e: dict, p: dict) -> dict:
        got = {k: float(e[k]) for k in KEYS if isinstance(e.get(k), int | float) and e[k] > 0}
        return {**({k: v for k, v in p.items() if k not in KEYS} if got else p), **got}
    for e in args.get("change") or []:
        p = next((p for p in patches if str(p.get("name")) == str(e.get("name")) and p.get("type") in PORTS), None)
        if p is None:
            return [], [], [], f"there is no opening named {e.get('name')}: they are " + ", ".join(
                str(p["name"]) for p in patches if p.get("type") in PORTS)
        if e.get("remove"):
            patches.remove(p)
            # (the staging closes every mouth nobody named into the wall; `close` is for one it could not)
            words.append(f"{p['name']} is no opening: closed")
            continue
        new = sized(e, p)
        new.update({"type": e["role"]} if e.get("role") in PORTS else {},
                   **({"near_mm": [float(v) for v in e["at_mm"]]} if e.get("at_mm") else {}))
        if new != p:
            patches[patches.index(p)] = new
            words.append(f"{p['name']} corrected")
    for e in args.get("add") or []:
        h: dict[str, Any] = {}
        if e.get("hole") is not None:
            try:
                h = g["holes"][int(str(e["hole"]).lstrip("Hh"))]
            except (ValueError, IndexError):
                return [], [], [], f"there is no hole {e['hole']}"
        at = e.get("at_mm") or h.get("centroid_mm")
        role = e.get("role")
        if not at or role not in PORTS:
            return [], [], [], "an opening to add takes a role (inlet, outlet) and a hole or its place at_mm"
        base = str(e.get("name") or role)
        name, n = base, 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.add(name)
        size = {"width_mm": h["width_mm"], "height_mm": h["height_mm"]} if h.get("width_mm") and h.get("height_mm") \
            else {k: h[k] for k in ("diameter_mm", "inner_diameter_mm") if h.get(k)}
        p = sized(e, {"name": name, "type": role, **size, "near_mm": [float(v) for v in at]})
        patches.insert(0, p)
        words.append(f"{name} added at {[round(float(v), 1) for v in at]} mm")
    for e in args.get("close") or []:
        if not e.get("at_mm") or not e.get("diameter_mm"):
            return [], [], [], "a hole to close takes its place at_mm and its diameter_mm"
        close.append(e)
        words.append(f"the hole at {[round(float(v), 1) for v in e['at_mm']]} mm closed")
    if not words:
        return [], [], [], "nothing to change: give change, add or close"
    if {p.get("type") for p in patches} & set(PORTS) != set(PORTS):
        return [], [], [], "at least one inlet and one outlet must be left"
    return patches, close, words, ""


_PLACE = {"type": "array", "items": {"type": "number"}, "description": "[x, y, z] in the part's mm"}
_SIZES = {k: {"type": "number"} for k in ("diameter_mm", "width_mm", "height_mm")}


@REG.tool(_tool(
    "fix_openings",
    "In a run of flow through a part, when the fluid was not found or gets out at the openings, or the wrong space was "
    "found: correct them and the fluid is found again, for this run. change: an opening by its name (role, at_mm, its "
    "size, or remove: it is closed as wall). add: a hole by its number (H2) or a place, with its role. close: a hole that "
    "is no opening and that the fluid still gets out by (every other one is closed anyway). When the fluid stands the run goes on from it - plan and build; when it does not you get the "
    "place, and the openings stay as they were. A hole the CAD should not have, too wide to close here: tell the user "
    "where it is and that Repair CAD first on the card fixes it.",
    {"change": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "role": {"type": "string", "enum": list(PORTS)}, "at_mm": _PLACE, **_SIZES,
        "remove": {"type": "boolean"}}, "required": ["name"]}},
     "add": {"type": "array", "items": {"type": "object", "properties": {
         "hole": {"type": "string"}, "at_mm": _PLACE, "name": {"type": "string"},
         "role": {"type": "string", "enum": list(PORTS)}, **_SIZES}, "required": ["role"]}},
     "close": {"type": "array", "items": {"type": "object", "properties": {
         "at_mm": _PLACE, "diameter_mm": {"type": "number"}}, "required": ["at_mm", "diameter_mm"]}},
     "why": {"type": "string", "description": "what you saw, in one plain line the user will read"}},
    ["why"], {"add": [{"hole": "H2", "role": "outlet"}], "why": "the third branch was not marked as an outlet"}),
    lists=("act",))
async def fix_openings(session, args: dict[str, Any]) -> Any:
    from meshpipeline.engines import openings_set as SET
    route = _run_route(session)
    if route is None:
        return {"refused": "this run has no openings: its flow is not through the part"}
    if not str(args.get("why") or "").strip():
        return {"refused": "why: what you saw, in one plain line"}
    g = await asyncio.to_thread(_gather, session)
    if g.get("refused"):
        return g
    patches, close, words, refused = changed(g, args)
    if refused:
        return {"refused": refused}
    # (the same openings give the same answer: a try is made once)
    key = json.dumps([sorted(patches, key=lambda p: str(p.get("name"))), close], sort_keys=True, default=str)
    tried = session.t.setdefault("openings_tried", {})
    if key in tried:
        return {"refused": f"these very openings were tried and failed: {tried[key]}"}
    got = await SET.move(route.base, getattr(route, "run_state", None) or route.state, patches, close=close, engine=str(route.state.get("engine") or ""),
                         job_id=str(getattr(route, "job_id", "") or ""),
                         staged_record=str(getattr(route, "staged_record", "") or ""))
    if not got["ok"]:
        tried[key] = got["why"]
        return {**got, "openings": "as they were: the run is unchanged"}, \
            await asyncio.to_thread(_at_picture, {**g, "patches": patches}, got)
    route.state = {**route.state, "intake_patches": patches}
    from meshpipeline.engineer.ws_tools.stage_inputs import run_openings
    try:
        await asyncio.to_thread(run_openings, str(session.session_id), g["patches"], patches, close)
    except Exception:  # noqa: BLE001 - the run goes on; its next card shows the openings it started with
        logger.warning("openings: the run's were not kept on the plan - session=%s", session.session_id, exc_info=True)
    from meshpipeline.contracts.user_notes import record_remark
    from meshpipeline.engines.bodyfit.internal import staged_facts
    record_remark(route.base, f"The openings were changed during the run: {'; '.join(words)}. "
                              f"{str(args['why']).strip()}", by=REMARK)
    return {"ok": True, "changed": words, "fluid": staged_facts(Path(route.base)) or {"openings": [
                {"name": p["name"], "role": p["type"]} for p in patches if p.get("type") in PORTS]},
            "next": "plan from this fluid and build; say in the report what you changed"}


@REG.tool(_tool(
    "repair_first",
    "Before a run: test_openings found the fluid getting out by a hole that is no opening (a gap in the CAD). Puts "
    "Repair CAD first on the card, with the place; the user still presses Proceed.",
    {"at_mm": _PLACE, "why": {"type": "string", "description": "the hole, in one short plain line for the card"}},
    ["at_mm", "why"], {"at_mm": [12.0, 0.0, 40.5], "why": "a 3 mm gap in the wall beside the inlet"}))
def repair_first(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    at, why = args.get("at_mm"), str(args.get("why") or "").strip()
    if not why or not isinstance(at, list) or len(at) != 3:
        return {"refused": "it takes the hole's place at_mm and why"}
    said = f"{why} (at {', '.join(f'{float(v):.1f}' for v in at)} mm)"
    got, row = CR.set_repair(str(session.session_id), None, None, CR.REPAIR, why=said, by="opus")
    if got == CR.OK:
        return {"set": "repair", "says": "the card shows it now: tell the user in one short line; Proceed starts it"}
    if got == CR.LOCKED:
        return {"refused": CR.REPAIR_LOCKED.get(str((row or {}).get("kind")), "this card's repair is fixed")}
    return {"refused": "no plan card waits yet: put the plan on the card first, then call this again"
            if got == CR.NONE else "the card is starting or has changed: nothing was set"}


__all__ = ["changed", "fix_openings", "look_openings", "repair_first", "test_openings"]
