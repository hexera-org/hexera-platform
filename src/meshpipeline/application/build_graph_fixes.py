# Responsibility: THE FIXES OF THE BUILD GRAPH: under which step each one stands, what Opus said of it (its name, what was wrong
#   and where, why this one), and what came of it, with the one number that shows it; and the line of a step the build stopped at.
# Owns: where a build stopped as a step of the Pipeline (at_of: its own record, else the last thing its mesher did - never the
#   kind of command tried there), the outcomes (SOLVED, NOT_SOLVED, UNDONE, MADE) and their one sentence of measured numbers.
# Boundaries: pure over the trace's rows (engineer/build_trace). What was wrong and why is only ever Opus's own text: a run
#   from before those words were asked for shows the reason it gave at the time, and nothing where it gave none.
# Collaborates with: application/build_graph.py (the nodes), engineer/stopped.py (a stop's step), contracts/fix_words.py.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.contracts.fix_words import PROPERTIES
from meshpipeline.engineer.mesh_as import PLANE, SHEET

SOLVED, NOT_SOLVED, UNDONE, MADE = "solved", "not_solved", "undone", "made"
#: the mesh's steps in the order they stand
STEPS = ("surface", "far_field", "volume", "layers", "quality")
#: a stop's kind -> what its count counts, where that is one plain thing
COUNTED = {"crossing": "crossing triangles", "cells": "bad cells", "crash": "faces the mesher stops at"}
#: the whole line of a stop whose program died there (its record's `broke_off`), and by its step's words of one where "stopped at" that
#: step and a count say nothing
BROKE_OFF = "The meshing program broke off here{again}."
SAID_WHOLE = {"a step that came to no result": "The mesher came to no result here{again}, so it was stopped.",
              "the machine's memory": "The machine's memory ran out here{again}."}
#: the Pipeline's steps as a sentence names them
STEP_SAID = {"surface": "the surface mesh", "far_field": "the far field", "volume": "the volume mesh", "layers": "the wall layers",
             "quality": "the finished mesh's checks"}
#: a step's own words that a user reads otherwise
SAID_AS = {"the thin sheet": "the thin part"}
#: the kinds of a stop that say the part's own faces cross or do not close
FACES_OFF = ("crossing", "open", "no_solid")
#: how a part is meshed as a surface: such a mesh has no volume step
SURFACE_ONLY = (SHEET, *PLANE)


def _m(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def _num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _said(v: Any) -> str:
    """A measured value as a sentence says it."""
    if not _num(v):
        return str(v)
    return f"{v:,}" if isinstance(v, int) else f"{v:,.0f}" if abs(v) >= 100 else f"{v:.3g}"


def _number(v: Any) -> str:
    return "" if v is None else _said(v)


def surface_only(row: Mapping[str, Any]) -> bool:
    """A mesh of surfaces alone (a thin part, a 2D section): what it made says so, else how the part was asked to be meshed."""
    kinds = _m(_m(row.get("numbers")).get("kinds"))
    if kinds:
        return not set(kinds) - {"triangles", "quads"}
    asked = {c.get("as") for c in row.get("controls") or [] if isinstance(c, Mapping) and c.get("op") == "mesh_as"}
    return bool(asked) and asked <= set(SURFACE_ONLY)


def at_of(row: Mapping[str, Any], steps: Sequence[Any]) -> tuple[str, bool]:
    """(the step a build that failed stopped at, whether its record says so): `steps`, its mesher's own. A stop marked `unsure` is
    only taken to be there (build_graph._place_the_unsaid)."""
    from meshpipeline.engineer.stopped import last_of
    stop = _m(row.get("stop"))
    if at := str(stop.get("at") or ""):
        return ("surface" if at == "volume" and surface_only(row) else at), not stop.get("unsure")
    if surface_only(row):
        return "surface", True
    return (at, True) if (at := last_of(steps)) else ("volume", False)


def got_through(row: Mapping[str, Any], steps: Sequence[Any]) -> set[str]:
    """The steps a build finished: every one before the step it stopped at, whether its mesher names it as it passes or not. With
    no record of where it stopped, only the ones its mesher worked in."""
    from meshpipeline.engineer.stopped import of_step
    if row.get("ok"):
        return set(STEPS)
    if row.get("ok", True) is not False:
        return set()
    at, known = at_of(row, steps)
    been = STEPS if known else [of_step(str(s["key"])) for s in steps or [] if isinstance(s, Mapping) and s.get("key")]
    return {s for s in been if s in STEPS[:STEPS.index(at)]} if at in STEPS else set()


def _line_of(c: Mapping[str, Any]) -> dict[str, Any]:
    """A line of the checklist: {id, name, says, value, bar, built}: `says` what a row calls it, `bar` and `built` what it is held to
    and the number, as the user reads them (engineer/build_trace.held_to; a run from before that has the number alone)."""
    name = str(c.get("says") or c.get("id"))
    return {"id": f"line:{c.get('id')}", "name": name, "says": str(c.get("row") or name), "value": c.get("measured"),
            "bar": str(c.get("bar") or ""), "built": str(c.get("built") or _number(c.get("measured")))}


def in_a_row(m: Mapping[str, Any]) -> str:
    """What a row calls a product check: its limit without the measure's name, which its panel says."""
    floor = m.get("floor")
    return str(m["what"]).replace(f"(scaled Jacobian {floor:g})", f"{floor:g}") if _num(floor) else str(m["what"])


def missed(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The checks this build's mesh did not pass (_line_of's fields): the count of bad elements where the check counted them."""
    out = [_line_of(c) for c in row.get("checklist") or [] if isinstance(c, Mapping) and c.get("passed") is False]
    for m in row.get("final_check") or []:
        if isinstance(m, Mapping) and m.get("what") and not m.get("not_judged"):
            v, unit = (m["under_floor"], "") if m.get("under_floor") else (m.get("measured"), str(m.get("unit") or ""))
            out.append({"id": f"check:{m['what']}", "name": str(m["what"]), "says": in_a_row(m), "value": v, "bar": "",
                        "built": f"{_number(v)}{unit}" if _num(v) else _number(v)})
    return out


def stop_line(row: Mapping[str, Any], again: bool = False) -> str:
    """A stopped step's one line, from the build's record of it: where, and how much was wrong there. `again`: a fix's build stopped
    where the one before it had."""
    stop, more = _m(row.get("stop")), " again" if again else ""
    if whole := BROKE_OFF if stop.get("broke_off") else SAID_WHOLE.get(str(stop.get("step"))):
        return whole.format(again=more)
    if not stop.get("step"):
        return f"The build stopped here{more}."
    much = _much(stop)
    return f"Stopped at {_where(stop, '')}{more}{f': {much}' if much else ''}."


def _where(stop: Mapping[str, Any], unknown: str) -> str:
    at = str(stop.get("step") or unknown)
    return SAID_AS.get(at, at)


def _much(stop: Mapping[str, Any], n: Any = None) -> str:
    count: Any = stop.get("count") if n is None else n
    if stop.get("kind") in COUNTED and _num(count) and (count or n is not None):
        return f"{_said(int(count))} {COUNTED[str(stop['kind'])]}"
    spots = stop.get("spots")
    return f"{_said(int(spots))} place{'s' if spots != 1 else ''}" if n is None and _num(spots) and spots else ""


def words_of(row: Mapping[str, Any], decision: Mapping[str, Any] | None,
             changed: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """What Opus said of this fix ({name, wrong, why}). One that gave no reason there (a run from before it was asked for all
    three) has the one it gave with the command it set, or its decision's, or its note on the build."""
    said = {k: str(_m(row.get("fix")).get(k) or "") for k in PROPERTIES}
    if not said["why"].strip():
        notes = [str(c.get("note")) for c in changed if c.get("note") and "asked" in c]
        said["why"] = next((w for w in (*notes[-1:], str(_m(decision).get("why") or ""), str(row.get("note") or "")) if w.strip()), "")
    return {k: v for k, v in said.items() if v.strip()}


def _at_a_stop(row: Mapping[str, Any], steps: Sequence[Any], before: Mapping[str, Any], target: str) -> dict[str, Any]:
    """What came of a fix at a stop: it got through that step, or it did not."""
    was, now = _m(before.get("stop")), _m(row.get("stop"))
    much = _much(was)
    if row.get("ok") or target in got_through(row, steps):
        said = f"{much[:1].upper()}{much[1:]} before, none now." if much else "It got through this time."
        if not row.get("ok"):
            said += f" The build then stopped at {_where(now, 'a later step')}."
        return {"state": SOLVED, "says": said}
    if now.get("not_run"):
        return {"state": NOT_SOLVED, "says": "The fix itself did not work, so nothing changed there."}
    at, known = at_of(row, steps)
    if known and at != target:
        return {"state": NOT_SOLVED, "says": f"The build stopped before that, at {_where(now, STEP_SAID.get(at, 'an earlier step'))}."}
    if not now or now.get("unsure"):    # (its record does not say where; what its mesher did last may)
        return {"state": NOT_SOLVED, "says": f"Stopped at {STEP_SAID[target]} again." if known and target in STEP_SAID else "The build stopped again."}
    if _num(now.get("were")) and _num(now.get("still")):
        what = COUNTED.get(str(was.get("kind")), "places")
        return {"state": NOT_SOLVED, "says": f"{_said(int(now['were']))} {what} before, {_said(int(now['still']))} of them still there."}
    if much and was.get("kind") == now.get("kind") and (then := _much(now)) and then != much:
        return {"state": NOT_SOLVED, "says": f"{much[:1].upper()}{much[1:]} before, {then.split(' ')[0]} now."}
    return {"state": NOT_SOLVED, "says": stop_line(row, again=True)}


def _on_a_mesh(row: Mapping[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """What came of a build made after a finished mesh: its missed checks mended or not, or the mesh left as it was."""
    if row.get("ok") is False:
        at = _where(_m(row.get("stop")), "")
        return {"state": NOT_SOLVED, "says": f"The build stopped{f' at {at}' if at else ''}. The mesh before it still stands."}
    if kept := _m(row.get("not_kept")):
        worse = next((str(w) for w in kept.get("worse_on") or [] if w), "")
        return {"state": UNDONE, "says": f"It made the mesh worse{f' ({worse})' if worse else ''}, so the one before was kept."}
    tried = [a for a in row.get("applied") or [] if isinstance(a, Mapping) and a.get("op") == "rework" and a.get("id")]
    if tried and not any(a.get("done") for a in tried):
        return {"state": UNDONE, "says": "Nothing there got better, so the mesh was left as it was."}
    has = {m["id"]: m for m in missed(row)}
    lines = {f"line:{c.get('id')}": c for c in row.get("checklist") or [] if isinstance(c, Mapping)}
    had: list[tuple[dict[str, Any], bool, dict[str, Any] | None]] = []
    open_: list[tuple[dict[str, Any], bool, dict[str, Any] | None]] = []
    for m in missed(before):
        line, judged = _m(lines.get(m["id"])), m["id"] in has or not m["id"].startswith("line:")
        now = has.get(m["id"]) or (_line_of(line) if line else None)
        # (a line nobody judged on this mesh is not mended by that: the number it missed by is there still, or it only moved)
        still = m["id"] in has or (not judged and line.get("passed") is None and bool(now) and _num(line.get("measured")) and _same(m, now))
        (had if judged or still or line.get("passed") is True else open_).append((m, still, now))
    if missed(before) and not had and has:
        said = missing_line(next(iter(has.values())))
        return {"state": NOT_SOLVED, "says": f"New: {said}"}
    # (one still missed is what it did not solve; of several, one whose number moved shows most)
    for m, still, now in sorted(had, key=lambda x: (not x[1], _same(x[0], x[2]))):
        # (what this mesh misses that the one before it had right: the next fix is for that. A line nobody had judged there is not new)
        right = {f"line:{c.get('id')}" for c in before.get("checklist") or [] if isinstance(c, Mapping) and c.get("passed") is True}
        new = next((x for i, x in has.items() if i in right or (i.startswith("check:") and i not in {b["id"] for b in missed(before)})), None)
        return {"state": NOT_SOLVED if still else SOLVED, "says": _line(m, now, "" if still else "passes now") + (f" New: {missing_line(new)}" if new else "")}
    for m, _still, now in open_:
        if now and _num(now["value"]):
            return {"state": MADE, "says": _line(m, now, "")}
    a, b = before.get("elements"), row.get("elements")
    return {"state": MADE, **({"says": f"{_said(int(a))} elements before, {_said(int(b))} now."} if _num(a) and _num(b) and a and b and a != b else {})}


def _same(m: Mapping[str, Any], now: Mapping[str, Any] | None) -> bool:
    """Whether a check reads the same number as before."""
    return now is not None and _said(m["value"]) == _said(now["value"])


def off_by(m: Mapping[str, Any]) -> str:
    """How far a check is missed, as the user reads it: "asked 1.2 mm, built 0.794 mm"; the number alone where it is held to none."""
    return f"{m['bar']}, built {m['built']}" if m["bar"] and m["built"] else str(m["built"])


def missing_line(m: Mapping[str, Any]) -> str:
    much = off_by(m)
    return f"{m['says']}{f': {much}' if much else ''}."


def _line(m: Mapping[str, Any], now: Mapping[str, Any] | None, same: str) -> str:
    """One check with its number before and after; `same`: what an unmoved number says of it ("" is that it is still there), and
    one nothing measured this time. A check that is not in the later record at all found nothing: none now."""
    was, bar = str(m["built"]), f"{m['bar']}, " if m["bar"] else ""
    then = was and (f"{bar}{was} before, {now['built'] if now else 'none'} now" if not now or now["built"] and not _same(m, now)
                    else same or f"{bar}still {was}")
    return f"{m['says'][:1].upper()}{m['says'][1:]}{f': {then}' if then else ''}."


def result_of(row: Mapping[str, Any], steps: Sequence[Any], before: Mapping[str, Any], target: str, *, left: bool = False) -> dict[str, Any]:
    """{state, says}: what came of the build `row` made to mend `before` at `target`, from what both measured. `left`: the run
    handed over a mesh from before it, so whatever it changed is not in the mesh the user has."""
    if row.get("ok") is None:
        return {}
    got = _at_a_stop(row, steps, before, target) if before.get("ok") is False else _on_a_mesh(row, before)
    if left and row.get("ok") and got["state"] != UNDONE:
        got = {"state": NOT_SOLVED if got["state"] == NOT_SOLVED else UNDONE,
               "says": f"{got.get('says') or ''} An earlier mesh was handed over.".strip()}
    return got


def inside_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The fixes Opus made at stops inside this one build (a thin part's: engines/shell_spot), each {fix, result}."""
    rows = [x for x in row.get("inside") or [] if isinstance(x, Mapping)]
    out = []
    for i, x in enumerate(rows):
        failed = bool(x.get("came_back")) or x.get("changed") is False or (i == len(rows) - 1 and row.get("ok") is False)
        out.append({"fix": {k: str(x[k]) for k in PROPERTIES if x.get(k)},
                    "result": {"state": NOT_SOLVED, "says": stop_line(row, again=True) if i == len(rows) - 1 and _m(row.get("stop")).get("step")
                               else "It stopped there again."} if failed
                    else {"state": SOLVED, "says": "It got through this time."}})
    return out


__all__ = ["COUNTED", "MADE", "NOT_SOLVED", "SOLVED", "STEPS", "SURFACE_ONLY", "UNDONE", "at_of", "got_through", "in_a_row", "inside_of", "missed", "missing_line",
           "off_by", "result_of", "stop_line", "surface_only", "words_of"]
