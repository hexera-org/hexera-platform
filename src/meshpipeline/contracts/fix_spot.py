# Responsibility: ONE STOP, ONE TOOL, ONE LOOP, WHATEVER STEP OF WHATEVER MESHER FAILED (Areen, 22 Dec): the build stops, Opus
#   is told the place, the reason and what was kept in one shape, answers with fix_spot, and the build goes on.
# Owns: the stop as Opus reads it (told), the tool (TOOL), the words of a way that means the same everywhere (SAME), what is
#   checked of an answer whatever the step (wrong, lost), and whether a fix left the same failure (same_stop). EVERY ARGUMENT
#   IS CARRIED OUT AS GIVEN OR REFUSED WITH THE REASON (22 Dec, live on a fan: a box and a radius were dropped without a
#   word and 97% of the wall was lowered for "only at these spots"): each way says what it takes. NO NUMBER OF TRIES
#   (Areen, 22 Dec): a way not tried yet is never held back; only the very try that changed nothing is not made again.
#   EVERY TOOL AT EVERY STOP (Areen, 22 Dec): a step names all it has at each of its stops, script always among those that can
#   run, and the tools of the steps before it. What we think will not help is said beside a tool and never leaves it out; one
#   that cannot run there as a matter of fact is named with that fact (Way.cannot).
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

OP, FILE = "fix_spot", "spot.json"
#: the ways that mean the same at every step that has them. A way only one step has is worded by that step alone
SAME = {
    "size": "cells or triangles of size_mm there, finer or coarser",
    "again": "meshed again by another mesher (by)",
    "apart": "these parts filled on their own, the rest together",
    "layers": "fewer or lower layers there: count (0 for none), or height, the share of the full stack's (0 to 1)",
    "merge": "edges shorter than size_mm merged into their neighbours, the shape kept",
    "leave_out": "left out: a hole stays, and the user is told",
    "repair": "the CAD itself is wrong there (open, loose or crossing faces): the run ends and the card comes back with "
              "Repair CAD first chosen",
    "script": "your own python, locked down",
}
#: a failure no code foresaw: any step's own `ways` must take this kind, and script is always one of them
UNFORESEEN = "unforeseen"
#: what of a record is for a script, or for the front itself, and not told
NOT_TOLD = ("all_mm", "wall_faces", "ways", "go_on_from", "drop", "key", "can_use")

#: places written out for Opus; every one stays in the record, and is what a fix works on
TOLD = 40

_NUM, _LIST = {"type": "number"}, {"type": "array", "items": {"type": "string"}}
SAYS = ("A BUILD THAT STOPPED (its failed_at) IS FIXED THERE, whatever step and mesher it was: what was made before is kept, "
        "only the spot changes, then build. how: any of failed_at.ways, which says what each does here and what it takes, or, with "
        "step, any of that step's in failed_at.earlier_steps: the build then goes back to it and keeps what does not hang on it. "
        "Which is right is yours to judge; script is there at every stop. "
        "What you give is carried out as given or refused at once with the reason; it_reaches says how much of the part it takes in "
        "before you build (too much: give a smaller place), and the build's fixes_measured what it really did. "
        "Not counted as a rebuild.")
PROPERTIES: dict[str, Any] = {
    "how": {"type": "string", "description": "a name in failed_at.ways, or in earlier_steps with its step"},
    "step": {"type": "string", "description": "a name in failed_at.earlier_steps; left out: the step that failed"},
    "faces": _LIST, "parts": _LIST,
    "at_mm": {"type": "array", "items": {"type": "array", "items": _NUM}, "description": "left out: the stop's places"},
    "reach_mm": {**_NUM, "description": "how far round each place; left out: the step's own"},
    "where": {"type": "array", "description": "places by their extent, mm, beside at_mm or alone", "items": {"type": "object", "properties": {
        "box": {"type": "array", "items": _NUM, "description": "[x0, y0, z0, x1, y1, z1]"},
        "point": {"type": "array", "items": _NUM, "description": "[x, y, z], with radius_mm"}, "radius_mm": _NUM}}},
    "size_mm": _NUM, "by": {"type": "string"}, "count": {"type": "integer"}, "height": _NUM,
    "code": {"type": "string"},
    "more": {"type": "object", "description": "what else a way takes, by the names its line gives"},
    "why": {"type": "string", "description": "for the user: what is wrong there and what this does about it"}}
REQUIRED = ["how", "why"]
EXAMPLE = {"how": "layers", "count": 2, "why": "the layers of two walls meet there before they are full"}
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
    return said if len(said) <= most else f"{said[:most // 2]} ... {said[-most // 2:]}"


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
         earlier: Mapping[str, Mapping[str, Way]] | None = None) -> dict[str, Any]:
    """THE STOP AS OPUS READS IT, the same names whatever stopped; what only this step measured follows them. `earlier`:
    the ways of the steps before the one that failed, by the step's name."""
    at = list(raw.get("at_mm") or [])
    places = list(raw.get("places") or [{"at_mm": p} for p in at])
    kept = raw.get("kept") if isinstance(raw.get("kept"), list) else None
    one = {"step": step, "reason": _once(raw.get("why")), "kind": raw.get("kind"), "how_much": int(raw.get("count") or 0),
           "faces": list(raw.get("faces") or []), "parts": list(raw.get("parts") or []),
           "places": places[:TOLD],
           "kept": kept if kept is not None else [*(["the surface"] if raw.get("surface_kept") else []),
                                                  *(raw.get("stages_kept") or [])],
           "tried": list(tried), **_ways_told(ways),
           **({"earlier_steps": {n: _ways_told(w) for n, w in earlier.items()}} if earlier else {})}
    said = {"why", "kind", "count", "faces", "parts", "at_mm", "places", "kept", "surface_kept", "stages_kept", "stage", "places_in_all",
            *NOT_TOLD}
    return {**one, **({"places_in_all": max(len(places), int(raw.get("places_in_all") or 0)), "places_told": "the first of them; a fix with no places given is made at all"}
                      if max(len(places), int(raw.get("places_in_all") or 0)) > len(places[:TOLD]) else {}),
            **({"place": "none is known"} if not one["places"] and not one["faces"] else {}),
            **{k: v for k, v in raw.items() if k not in said and v not in (None, [], {}, "")}}


def _above(a: Mapping[str, Any], k: str, low: float = 0.0, *, on: bool = False) -> bool:
    v = a.get(k)
    return isinstance(v, int | float) and not isinstance(v, bool) and (v >= low if on else v > low)


def given(v: Any) -> bool:
    """Whether an argument was given at all (0 is given)."""
    return v is not None and v not in ("", [], {})


def _unused(a: Mapping[str, Any], how: str, w: Way) -> str:
    """The arguments this way would not carry out, by name, with what it does take ("" when there are none)."""
    uses = w.uses()
    odd = {k: v for k, v in a.items() if k not in ("how", "why", "more", "step", *uses) and given(v)}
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
    there = {one(v) for v in command.values()}
    gave = {**{k: v for k, v in a.items() if k not in ("how", "why", "more", "step")}, **{f"more.{k}": v for k, v in dict(a.get("more") or {}).items()}}
    gone = [k for k, v in gave.items() if given(v) and one(v) not in there]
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
    if a.get("by") is not None and str(a["by"]) not in w.by:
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
    return "" if str(a.get("why") or "").strip() else "why: the reason, told to the user"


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
