# Responsibility: ONE STOP, ONE TOOL, ONE LOOP, WHATEVER STEP OF WHATEVER MESHER FAILED (Areen, 22 Dec): the build stops, Opus
#   is told the place, the reason and what was kept in one shape, answers with fix_spot, and the build goes on.
# Owns: the stop as Opus reads it (told), the tool (TOOL), the words of a way that means the same everywhere (SAME), what is
#   checked of an answer whatever the step (wrong), and whether a fix left the same failure (same_stop). NO NUMBER OF TRIES
#   (Areen, 22 Dec): a way not tried yet is never held back; only the very try that changed nothing is not made again.
# Boundaries: it knows no mesher and no step. Each step's own code says which ways work at its stop (`ways(stop)`: {name:
#   Way}) and turns the answer into its own command (`own(a, stop)`), so a new step or mesher needs no new tool.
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
        "only the spot changes, then build. how: one of failed_at.ways, which says what each does here and what it takes. "
        "Not counted as a rebuild.")
PROPERTIES: dict[str, Any] = {
    "how": {"type": "string", "description": "a name in failed_at.ways"},
    "faces": _LIST, "parts": _LIST,
    "at_mm": {"type": "array", "items": {"type": "array", "items": _NUM}, "description": "left out: the stop's places"},
    "reach_mm": {**_NUM, "description": "how far round each place; left out: the step's own"},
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
    choices of `by`, and what must come with it ("a|b": one of them)."""
    says: str = ""
    by: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()

    def words(self, how: str) -> str:
        return " - ".join(x for x in (SAME.get(how, ""), self.says) if x) \
            + (f". by: {', '.join(self.by)}" if self.by else "") \
            + (f". Needs {', '.join(n.replace('|', ' or ') for n in self.needs)}" if self.needs else "")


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


def told(raw: Mapping[str, Any], step: str, ways: Mapping[str, Way], tried: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """THE STOP AS OPUS READS IT, the same names whatever stopped; what only this step measured follows them."""
    at = list(raw.get("at_mm") or [])
    places = list(raw.get("places") or [{"at_mm": p} for p in at])
    kept = raw.get("kept") if isinstance(raw.get("kept"), list) else None
    one = {"step": step, "reason": _once(raw.get("why")), "kind": raw.get("kind"), "how_much": int(raw.get("count") or 0),
           "faces": list(raw.get("faces") or []), "parts": list(raw.get("parts") or []),
           "places": places[:TOLD],
           "kept": kept if kept is not None else [*(["the surface"] if raw.get("surface_kept") else []),
                                                  *(raw.get("stages_kept") or [])],
           "tried": list(tried), "ways": {n: w.words(n) for n, w in ways.items()}}
    said = {"why", "kind", "count", "faces", "parts", "at_mm", "places", "kept", "surface_kept", "stages_kept", "stage", "places_in_all",
            *NOT_TOLD}
    return {**one, **({"places_in_all": max(len(places), int(raw.get("places_in_all") or 0)), "places_told": "the first of them; a fix with no places given is made at all"}
                      if max(len(places), int(raw.get("places_in_all") or 0)) > len(places[:TOLD]) else {}),
            **({"place": "none is known"} if not one["places"] and not one["faces"] else {}),
            **{k: v for k, v in raw.items() if k not in said and v not in (None, [], {}, "")}}


def _above(a: Mapping[str, Any], k: str, low: float = 0.0, *, on: bool = False) -> bool:
    v = a.get(k)
    return isinstance(v, int | float) and not isinstance(v, bool) and (v >= low if on else v > low)


def wrong(a: Mapping[str, Any], ways: Mapping[str, Way]) -> str:
    """What is wrong with an answer, "" when the step can be asked for it."""
    how = str(a.get("how") or "")
    if how not in ways:
        return f"how: here one of {', '.join(ways)}"
    if extra := [k for k in a if k not in PROPERTIES]:
        return f"{', '.join(extra)}: not part of a fix, so nothing was set; it takes {', '.join(PROPERTIES)}"
    w = ways[how]
    given = {**dict(a.get("more") or {}), **a}
    for need in w.needs:
        if not any(given.get(k) not in (None, "", []) for k in need.split("|")):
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
            isinstance(p, list | tuple) and len(p) == 3 and all(isinstance(v, int | float) for v in p) for p in at)):
        return "at_mm: points [x, y, z] in mm"
    return "" if str(a.get("why") or "").strip() else "why: the reason, told to the user"


#: what makes two answers the same try
_TRY = ("how", "faces", "parts", "at_mm", "reach_mm", "size_mm", "by", "count", "height", "code", "more")


def same_try(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return all((a.get(k) or None) == (b.get(k) or None) for k in _TRY)


def answer(a: Mapping[str, Any]) -> dict[str, Any]:
    return {k: a[k] for k in (*_TRY, "why") if a.get(k) is not None}


def same_stop(was: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """The same failure at the same place, with no less of it."""
    return all((was.get(k) or "") == (now.get(k) or "") for k in ("kind", "stage")) \
        and all(set(was.get(k) or []) == set(now.get(k) or []) for k in ("faces", "parts")) \
        and int(now.get("count") or 0) >= int(was.get("count") or 0)
