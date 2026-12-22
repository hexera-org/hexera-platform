# Responsibility: THE COMMANDS FOLLOW THEIR FACES when the CAD is read another way (engineer/session read_cad_again): the
#   part's faces, edges and parts are numbered afresh, and each command's place is moved to the entity standing there now.
# Boundaries: pure over the two readings' facts (scene.json); a place with no match is left out and named.
from __future__ import annotations

import math
from typing import Any

#: the same face, edge or part: its middle this close, as a share of the part's size, and its size this alike
PLACE, SIZE = 2e-3, 2e-2
_KINDS = (("faces", "area_mm2"), ("edges", "length_mm"), ("parts", "volume_mm3"))
#: a command's words and numbers, never places
_NOT_PLACES = ("id", "op", "sources", "note", "warnings", "code", "name")


def _middle(row: dict[str, Any]) -> Any:
    return row.get("centre_mm") or row.get("middle_mm")


def ids(old: dict[str, Any], new: dict[str, Any]) -> dict[str, str]:
    """{the old id: the new id} for every face, edge and part that stands in both readings."""
    diag = float(old.get("diag_mm") or 1.0)
    out: dict[str, str] = {}
    for kind, size in _KINDS:
        rows = [(_middle(r), r) for r in new.get(kind) or [] if _middle(r)]
        for o in old.get(kind) or []:
            at = _middle(o)
            if not at:
                continue
            near = [(math.dist(at, m), n["id"]) for m, n in rows
                    if abs(float(n.get(size) or 0) - float(o.get(size) or 0)) <= SIZE * float(o.get(size) or 0) + 1e-9]
            if near and min(near)[0] <= PLACE * diag:
                out[str(o["id"])] = str(min(near)[1])
    return out


def _is_id(v: Any) -> bool:
    return isinstance(v, str) and v[:1] in "FEP" and v[1:].isdigit()


def moved(controls: list[dict[str, Any]], old: dict[str, Any],
          new: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """(the commands on the new numbers, the places that have no match)."""
    to, lost = ids(old, new), []

    def walk(v: Any) -> Any:
        if _is_id(v):
            if v not in to and v not in lost:
                lost.append(v)
            return to.get(v)
        if isinstance(v, list):
            return [w for w in (walk(x) for x in v) if w is not None]
        if isinstance(v, dict):
            return {k: (x if k in _NOT_PLACES else walk(x)) for k, x in v.items()}
        return v

    out = []
    for c in controls:
        got = walk(c)
        # (a command none of whose places is left would act on the whole part, or on nothing: left out)
        if any(c.get(k) and not got.get(k) for k in ("where", "faces", "parts")):
            continue
        out.append(got)
    return out, lost
