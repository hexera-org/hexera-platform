# Responsibility: ONE STOP, ONE TOOL, ONE LOOP, WHATEVER STEP OF WHATEVER MESHER FAILED (Areen, 22 Dec): the build stops, Opus
#   is told the place, the reason and what was kept in one shape, answers with fix_spot, and the build goes on.
# Owns: the stop as Opus reads it (told), the tool (TOOL), the words of a way that means the same everywhere (SAME), what is
#   checked of an answer whatever the step (wrong, lost), and whether a fix left the same failure (same_stop). EVERY ARGUMENT
#   IS CARRIED OUT AS GIVEN OR REFUSED WITH THE REASON (a box and a radius were once dropped without a
#   word and nearly all of the wall was lowered for "only at these spots"): each way says what it takes. NO NUMBER OF TRIES
#   (Areen, 22 Dec): a way not tried yet is never held back; only the very try that changed nothing is not made again.
#   EVERY TOOL AT EVERY STOP (Areen, 22 Dec): a step names all it has at each of its stops, script always among those that can
#   run, and the tools of the steps before it. What we think will not help is said beside a tool and never leaves it out; one
#   that cannot run there as a matter of fact is named with that fact (Way.cannot), those of the steps not reached yet too.
# Boundaries: it knows no mesher and no step. Each step's own code says what it can do at its stop (`ways(stop)`: {name:
#   Way}), turns the answer into its own command (`own(a, stop)`), and names the steps before it whose tools serve there too
#   (`earlier(stop)`: {the step's name: (its code, the stop as that step reads it)}), so a new step or mesher needs no new tool.
# Collaborates with: engineer/spot.py, foam_spot.py, surface_fix.py, cfd_wall.py, routes/hexcore_spot.py,
#   engines/shell_spot.py (the steps), engineer/session.py and shell_spot.ask (the two places Opus is asked from).
from __future__ import annotations

import itertools
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from meshpipeline.contracts import fix_words as WORDS
from meshpipeline.contracts import stop_places as PLACES

OP, FILE = "fix_spot", "spot.json"
#: the ways that mean the same at every step that has them. A way only one step has is worded by that step alone
SAME = {
    "size": "cells or triangles of size_mm there, finer or coarser",
    "again": "meshed again by another mesher (by)",
    "apart": "these parts filled on their own, the rest together",
    "layers": "fewer or lower layers there: count (0 for none), or height, the share of the full stack's (0 to 1)",
    "merge": "edges shorter than size_mm merged into their neighbours, the shape kept",
    "leave_out": "left out: a hole stays, and the user is told",
    "repair": "the CAD goes to Repair: nothing is fixed here, the card comes back with Repair CAD first chosen after the run, "
              "and until then the run goes on with the part as it is",
    "script": "your own python, locked down. inside(points) says which points are in the metal, wall(points, along) gives (the "
              "middle of the wall there, its thickness), mm, thousands of points a second. Nothing is meshed for a script: where it is to leave a mesh, gmsh.model.mesh.generate is its own call. A script may only look: one that runs to "
              "its end and leaves no mesh changes nothing, is no failed fix, and all it printed comes back",
}
#: a failure no code foresaw: any step's own `ways` must take this kind, and script is always one of them
UNFORESEEN = "unforeseen"
#: what of a record is for a script, or for the front itself, and not told
#: (pairs: the crossings by their two faces, which the places say)
NOT_TOLD = ("all_mm", "all_misses", "pairs", "wall_faces", "ways", "go_on_from", "drop", "key", "can_use", "in_place", "broke_off")

#: VER-whole1: on a stop whose mesh is whole: it only misses checks a solver runs with. Such a mesh is a build that came through, finished and
#: measured like any other and ready for the user, and the stop is told beside it; it is no failed build
STANDS = "mesh_stands"
STANDS_SAID = ("this mesh is whole, finished and measured: a solver runs on it, less exact at these places. It is ready for the user as "
               "it is (deliver hands it over, with these places told), and it stays while something is mended there in a new build")

_NUM, _LIST = {"type": "number"}, {"type": "array", "items": {"type": "string"}}
SAYS = ("A BUILD THAT STOPPED (its failed_at) IS FIXED THERE, whatever step and mesher it was: the change is at the spot alone, and "
        "failed_at says what is kept and what is made again with it; then build. how: any of failed_at.ways, which says what each does here and what it takes, or, with "
        "step, any of that step's in failed_at.earlier_steps: the build then goes back to it and keeps what does not hang on it. "
        "Which is right is yours to judge; script is there at every stop. "
        "What you give is carried out as given or refused at once with the reason; it_reaches says how much of the part it takes in "
        "before you build (too much: give a smaller place), and the build's fixes_measured what it really did. "
        "Not counted as a rebuild. A FINISHED MESH IS FIXED WHERE IT IS BAD THE SAME WAY: how is one of its build's fix_there.ways, "
        "only those places change, and what does not fit is not put in: the reason comes back, and the mesh is as it was.")
PROPERTIES: dict[str, Any] = {
    "how": {"type": "string", "description": "a name in failed_at.ways, in earlier_steps with its step, or in fix_there.ways"},
    "step": {"type": "string", "description": "a name in failed_at.earlier_steps, or 'the finished mesh' for the best one there "
                                              "is; left out: the step that failed, or the mesh just built"},
    "faces": _LIST, "parts": _LIST,
    "at_mm": {"type": "array", "items": {"type": "array", "items": _NUM}, "description": "left out: the stop's places"},
    "reach_mm": {**_NUM, "description": "how far round each place; left out: the step's own"},
    "where": {"type": "array", "description": "places by their extent, mm, beside at_mm or alone", "items": {"type": "object", "properties": {
        "box": {"type": "array", "items": _NUM, "description": "[x0, y0, z0, x1, y1, z1]"},
        "point": {"type": "array", "items": _NUM, "description": "[x, y, z], with radius_mm"}, "radius_mm": _NUM}}},
    "size_mm": _NUM, "by": {"type": "string"}, "count": {"type": "integer"}, "height": _NUM,
    "code": {"type": "string"},
    "more": {"type": "object", "description": "what else a way takes, by the names its line gives"},
    **WORDS.PROPERTIES}
REQUIRED = ["how", *WORDS.PROPERTIES]
EXAMPLE = {"how": "layers", "count": 2, "name": "Two layers in the narrow gap", "wrong": "The layers of two walls meet in the gap behind the flange, before they are full.",
           "why": "Two layers there leave room between them; every other wall keeps all of its own."}
TOOL: dict[str, Any] = {"type": "function", "function": {"name": OP, "description": SAYS, "parameters": {
    "type": "object", "properties": PROPERTIES, "required": REQUIRED}}}


@dataclass(frozen=True)
class Way:
    """One way on from a stop: what it does at this step (after the shared words, or alone for a way of its own), the
    choices of `by`, what must come with it ("a|b": one of them), what else it takes, and the names it knows in `more`.
    `cannot`: the plain fact why it cannot run at this stop, and what would make it possible; it is then told in one line."""
    says: str = ""
    by: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    takes: tuple[str, ...] = ()
    more: tuple[str, ...] = ()
    cannot: str = ""

    def uses(self) -> list[str]:
        """Every argument this way carries out: any other is refused."""
        named = [k for n in self.needs for k in n.split("|")]
        return list(dict.fromkeys([*(k for k in named if k in PROPERTIES), *(["by"] if self.by else []), *self.takes,
                                   *(["more"] if self.more else [])]))

    def words(self, how: str) -> str:
        also = [k for k in self.takes if not any(k in n.split("|") for n in self.needs)]
        return " - ".join(x for x in (SAME.get(how, ""), self.says) if x) \
            + (f". by: {', '.join(self.by)}" if self.by else "") \
            + (f". Needs {', '.join(n.replace('|', ' or ') for n in self.needs)}" if self.needs else "") \
            + (f". May take {', '.join(also)}" if also else "")


def read(folder: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def stands(raw: Mapping[str, Any] | None) -> bool:
    """Whether the mesh of this stop is whole, and so a finished build (STANDS)."""
    return raw is not None and raw.get(STANDS) is True


def unforeseen(folder: Path, why: str, **more: Any) -> dict[str, Any]:
    """A build that failed and stopped at no spot: the stop is written for it, so that it still reaches Opus."""
    rec = {"why": why, "kind": UNFORESEEN, "count": 0, "faces": [], "parts": [], "at_mm": [], "places": [], "kept": [], **more}
    return write(folder, rec)


def write(folder: Path, rec: dict[str, Any]) -> dict[str, Any]:
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / FILE).write_text(json.dumps(rec, default=float), encoding="utf-8")
    return rec


def _once(text: Any) -> str:
    """A line the mesher said over and over, said once and counted."""
    rows = [(k, len(list(g))) for k, g in itertools.groupby(line.strip() for line in str(text or "").splitlines())]
    return "\n".join(k + (f" (said {n} times)" if n > 1 and k else "") for k, n in rows)


def ends(text: Any, most: int = 600) -> str:
    """A long reason by its first and last words: what failed is said first, an error's own line is the last."""
    said = _once(text)
    if len(said) <= most:
        return said
    # (whole words at both ends: a piece of one reads as a name nobody knows)
    first, last = said[:most // 2], said[-(most // 2):]
    return f"{first.rsplit(' ', 1)[0]} ... {last.split(' ', 1)[-1]}"


def _ways_told(ways: Mapping[str, Way]) -> dict[str, dict[str, str]]:
    """The ways that can run here with what each does, then those that cannot, with why."""
    can, not_now = {n: w.words(n) for n, w in ways.items() if not w.cannot}, {n: w.cannot for n, w in ways.items() if w.cannot}
    return {"ways": can, **({"ways_not_now": not_now} if not_now else {})}


def steps_before(step: Any, raw: Mapping[str, Any]) -> dict[str, tuple[Any, Mapping[str, Any]]]:
    """{an earlier step's name: (its code, the stop as that step reads it)}, as the failed step's own code names them."""
    before = getattr(step, "earlier", None)
    return dict(before(raw)) if before is not None else {}


def chosen(a: Mapping[str, Any], step: Any, raw: Mapping[str, Any]) -> tuple[Any, Mapping[str, Any], str]:
    """(the code of the step an answer is for, the stop as it reads it, what is wrong with the step named)."""
    name, before = str(a.get("step") or ""), steps_before(step, raw)
    if not name or name == step.step(raw):
        return step, raw, ""
    if name not in before:
        return step, raw, f"step: {step.step(raw)}" + (f", or one of {', '.join(before)}" if before else ", which has no step before it")
    return (*before[name], "")


def told(raw: Mapping[str, Any], step: str, ways: Mapping[str, Way], tried: Sequence[Mapping[str, Any]] = (),
         earlier: Mapping[str, Mapping[str, Way]] | None = None, later: Mapping[str, Mapping[str, Way]] | None = None) -> dict[str, Any]:
    """THE STOP AS OPUS READS IT, the same names whatever stopped; what only this step measured follows them. The record
    holds every place; here are the ones that hold most of it and what the rest comes to (contracts/stop_places). `earlier`:
    the ways of the steps before the one that failed, by the step's name; `later`: those of the steps the build did not reach."""
    at = list(raw.get("at_mm") or [])
    places = list(raw.get("places") or [{"at_mm": p} for p in at])
    rows, rest = PLACES.told(places)
    kept = raw.get("kept") if isinstance(raw.get("kept"), list) else None
    one = {"step": step, "reason": _once(raw.get("why")) or "unknown: the step ended without a word", "kind": raw.get("kind"), "how_much": int(raw.get("count") or 0),
           **{k: PLACES.names(list(raw.get(k) or []), PLACES.by_name(places, k)) for k in ("faces", "parts")},
           "places": rows, **({"places_in_all": len(places), "the_rest": rest} if rest else
                              {"places_in_all": len(places)} if len(rows) < len(places) else {}),
           "kept": kept if kept is not None else [*(["the surface"] if raw.get("surface_kept") else []),
                                                  *(raw.get("stages_kept") or [])],
           "tried": list(tried), **_ways_told(ways),
           **({"earlier_steps": {n: _ways_told(w) for n, w in earlier.items()}} if earlier else {}),
           # (script and repair are the same words at every step: they stand among this stop's own ways)
           **({"later_steps": {n: {"ways_not_now": {h: f"the build stopped at {step}, so there is no mesh yet for this to work on"
                                                    for h in w if h not in ("script", "repair")}} for n, w in later.items()}} if later else {})}
    said = {"why", "kind", "count", "faces", "parts", "at_mm", "places", "kept", "surface_kept", "stages_kept", "stage", "places_in_all",
            STANDS, *NOT_TOLD}
    return {**one, **({"place": "none is known"} if not rows and not one["faces"] else {}), **({STANDS: STANDS_SAID} if stands(raw) else {}),
            **{k: PLACES.short(v) for k, v in raw.items() if k not in said and v not in (None, [], {}, "")}}


def _above(a: Mapping[str, Any], k: str, low: float = 0.0, *, on: bool = False) -> bool:
    v = a.get(k)
    return isinstance(v, int | float) and not isinstance(v, bool) and (v >= low if on else v > low)


def given(v: Any) -> bool:
    """Whether an argument was given at all (0 is given)."""
    return v is not None and v not in ("", [], {})


def _unused(a: Mapping[str, Any], how: str, w: Way) -> str:
    """The arguments this way would not carry out, by name, with what it does take ("" when there are none)."""
    uses = w.uses()
    odd = {k: v for k, v in a.items() if k not in ("how", "more", "step", *WORDS.PROPERTIES, *uses) and given(v)}
    odd.update({f"more.{k}": v for k, v in dict(a.get("more") or {}).items() if k not in w.more and given(v)})
    if not odd:
        return ""
    def short(v: Any) -> str:
        said = str(v)
        return said if len(said) <= 60 else said[:57] + "..."
    said = ", ".join(f"{k} (you gave {short(v)})" for k, v in odd.items())
    return (f"{how} here does not use {said}, so nothing was set. It takes "
            + (", ".join([k for k in uses if k != "more"] + [f"more.{k}" for k in w.more]) or "nothing but why")
            + (". A box, or a point with its own radius, goes in where" if "where" in uses and {"box", "radius", "radius_mm", "point", "sphere"} & set(odd)
               else "") + ": leave the rest out, or choose the way that uses it")


def lost(a: Mapping[str, Any], command: Mapping[str, Any]) -> str:
    """THE LAST LOOK AT AN ANSWER: every value given is in the command that goes to the step, or the answer is refused. It
    holds whatever a step's own code does with an argument beside another one, and for steps not written yet."""
    def one(v: Any) -> str:
        return json.dumps(v, sort_keys=True, default=str)

    def every(v: Any) -> set[str]:
        inside = v.values() if isinstance(v, Mapping) else v if isinstance(v, list) else ()
        return {one(v), *(x for w in inside for x in every(w))}
    there = set().union(*(every(v) for v in command.values()))
    gave = {**{k: v for k, v in a.items() if k not in ("how", "more", "step", *WORDS.PROPERTIES)}, **{f"more.{k}": v for k, v in dict(a.get("more") or {}).items()}}
    gone = [k for k, v in gave.items() if given(v) and one(v) not in there
            and not (isinstance(v, list) and all(one(x) in there for x in v))]
    return (f"{', '.join(gone)}: {a.get('how')} cannot carry {'it' if len(gone) == 1 else 'them'} out together with the rest you gave, so "
            "nothing was set: leave it out, or give it alone") if gone else ""


def _places_wrong(where: Any) -> str:
    """What is wrong with `where`, "" when every place in it has its own extent."""
    ok = isinstance(where, list) and bool(where)
    for w in where if ok else []:
        box, at = (w.get("box"), w.get("point")) if isinstance(w, dict) else (None, None)
        ok = ok and isinstance(w, dict) and set(w) <= {"box", "point", "radius_mm"} and (box is None) != (at is None) and (
            _numbers(box, 6) and w.get("radius_mm") is None if at is None else _numbers(at, 3) and _above(w, "radius_mm"))
    return "" if ok else "where: each a box [x0, y0, z0, x1, y1, z1], or a point [x, y, z] with its radius_mm, in mm"


def _numbers(v: Any, n: int) -> bool:
    return isinstance(v, list | tuple) and len(v) == n and all(isinstance(x, int | float) and not isinstance(x, bool) for x in v)


def wrong(a: Mapping[str, Any], ways: Mapping[str, Way]) -> str:
    """What is wrong with an answer, "" when the step can be asked for it."""
    how = str(a.get("how") or "")
    if how not in ways:
        return f"how: here one of {', '.join(n for n, w in ways.items() if not w.cannot)}"
    w = ways[how]
    if w.cannot:
        return f"{how} cannot run at this stop: {w.cannot}"
    if a.get("more") is not None and not isinstance(a["more"], Mapping):
        return "more: names and values"
    if said := _unused(a, how, w):
        return said
    have = {**dict(a.get("more") or {}), **a}
    for need in w.needs:
        if not any(given(have.get(k)) for k in need.split("|")):
            return f"{how} here needs {need.replace('|', ' or ')}: {w.words(how)}"
    if given(a.get("by")) and str(a["by"]) not in w.by:
        return f"by: here one of {', '.join(w.by)}" if w.by else f"{how} takes no by here"
    for k in ("size_mm", "reach_mm"):
        if a.get(k) is not None and not _above(a, k):
            return f"{k}: above 0"
    if a.get("count") is not None and not (_above(a, "count", on=True) and float(a["count"]).is_integer()):
        return "count: a whole number, 0 or more"
    if a.get("height") is not None and not (_above(a, "height", on=True) and a["height"] <= 1):
        return "height: 0 to 1"
    if a.get("count") is not None and a.get("height") is not None:
        return "count or height, not both"
    for k, letters in (("faces", "FWM"), ("parts", "P")):
        if any(str(x)[:1] not in letters for x in a.get(k) or []):
            return f"{k}: names as the stop gives them"
    at = a.get("at_mm")
    if at is not None and not (isinstance(at, list) and at and all(
            _numbers(p, 3) for p in at)):
        return "at_mm: points [x, y, z] in mm"
    if given(a.get("where")) and (said := _places_wrong(a["where"])):
        return said
    return ""           # (its words to the user are asked for apart: contracts/fix_words.ask_once)


#: what makes two answers the same try
_TRY = ("how", "step", "faces", "parts", "at_mm", "reach_mm", "where", "size_mm", "by", "count", "height", "code", "more")


def same_try(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return all((a.get(k) if given(a.get(k)) else None) == (b.get(k) if given(b.get(k)) else None) for k in _TRY)


def answer(a: Mapping[str, Any]) -> dict[str, Any]:
    return {k: a[k] for k in (*_TRY, "why") if a.get(k) is not None}


def same_stop(was: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """The same failure at the same place, with no less of it."""
    return all((was.get(k) or "") == (now.get(k) or "") for k in ("kind", "stage")) \
        and all(set(was.get(k) or []) == set(now.get(k) or []) for k in ("faces", "parts")) \
        and int(now.get("count") or 0) >= int(was.get("count") or 0)
