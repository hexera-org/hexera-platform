# Responsibility: A MODEL SPEC CHANGED (NOTE-spec3, spec6, NOTE-56): one field set by its path, the brief's rows folded into
#   the typed fields the routes act on, the user's edits on top of the reading, and which edits newer words overtook.
# Boundaries: pure over plain data; what comes out is checked again as a whole (contracts/spec_fields.clean).
# Collaborates with: contracts/model_spec.py (which re-exports it), application/model_spec.py (stores the edits),
#   agents/intake/model_spec_reader.py (folds the brief it read).
from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.contracts.spec_fields import (
    OPTION_ACTIONS,
    WEIGHTS,
    _num,
    _path,
    clean,
    empty,
)

#: the typed fields a brief folds into (everything else in a spec is kept as it is)
FOLDED = ("analysis", "bodies", "faces", "shell_elements", "connections", "constraints", "loads", "options")


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


#: NOTE-56: a whole-mesh size said AFTER a body's size replaces it - latest said is applied
RULE_LATEST_SIZE = "NOTE-56"
_ELSE_WORDS = re.compile(r"\b(?:else|elsewhere|rest|others?|remaining|everything\s+but)\b", re.I)
LATER_WHOLE_WHY = "replaced by the size you gave the whole mesh later ({mm} mm)"


def latest_whole_size(rows: list[dict]) -> list[dict]:
    """NOTE-56: THE LATER SENTENCE WINS. A body's size from one sentence ("3 mm on the bracket") and a whole-mesh
    size from a LATER one ("use 2 mm on the whole part") were both kept, and the body's stood on both routes (the run
    holds a body's own size before the whole mesh's): the user's later words did nothing on that body. A row that sets
    the whole mesh's size (options.global_size_mm, words not "everything else") takes the body sizes of the rows before
    it off them; a row left with no setting says why ("noted", replaced). A body size said after the whole size, or
    words for "the rest", stand. Rows in the order the user said them; in place, returns them."""
    for j, later in enumerate(rows):
        whole = next((s.get("value") for s in later.get("set") or [] if isinstance(s, Mapping)
                      and s.get("path") == "options.global_size_mm" and _num(s.get("value")) is not None), None)
        if whole is None or _ELSE_WORDS.search(str(later.get("quote") or "")):
            continue
        for r in rows[:j]:
            sets = [s for s in r.get("set") or [] if isinstance(s, Mapping)]
            kept = [s for s in sets if not (_path(str(s.get("path") or ""))[:1] == ["bodies"]
                                            and _path(str(s.get("path") or ""))[2:] == ["size_mm"])]
            if len(kept) == len(sets):
                continue
            r["set"] = kept
            if not kept:
                r["status"], r["why"] = "noted", LATER_WHOLE_WHY.format(mm=f"{float(whole):g}")
                r["rule"] = RULE_LATEST_SIZE
    return rows


def fold(rows: Iterable[Mapping], *, bodies: Iterable[str] | None = None) -> dict:
    """NOTE-spec6: the typed fields the brief's settings make - lists joined (an analysis, a load, a connection, a
    constraint each once), a single field set by the row that weighs most (stressed over stated over passing; the later
    of two equal ones)."""
    spec = empty()
    rank = {w: i for i, w in enumerate(reversed(WEIGHTS))}       # passing 0, stated 1, stressed 2
    for r in sorted((r for r in rows if isinstance(r, Mapping)), key=lambda r: rank.get(str(r.get("weight")), 1)):
        for s in r.get("set") or []:
            p, v = _path(str(s.get("path") or "")), copy.deepcopy(s.get("value"))
            if p and p[0] in ("analysis", "connections", "constraints", "loads") and len(p) == 1:
                for x in v if isinstance(v, list) else [v]:
                    if x is not None and not any(_same(x, y) for y in spec[p[0]]):
                        spec[p[0]].append(x)
                continue
            set_at(spec, str(s["path"]), v)
    return clean(spec, bodies=bodies)


def set_at(spec: dict, path: str, value: Any) -> bool:
    """Set one field by its dotted path ("bodies.Part_2.treatment", "analysis", "connections.0.element",
    "faces.Part_1_Face_3.size_mm", "loads", "shell_elements"). A None value on a list row removes the row; on a body or
    face field it clears it (Auto). False when the path names nothing settable."""
    p = _path(path)
    if not p:
        return False
    top = p[0]
    if top in ("analysis", "connections", "constraints", "loads") and len(p) == 1:
        spec[top] = list(value) if isinstance(value, (list, tuple)) else []
        return True
    if top == "shell_elements" and len(p) == 1:
        spec[top] = value
        return True
    if top == "options" and len(p) == 2 and p[1] in OPTION_ACTIONS:
        opts = spec.setdefault("options", {})
        if value is None:
            opts.pop(p[1], None)
        else:
            opts[p[1]] = value
        return True
    if top in ("bodies", "faces") and len(p) in (2, 3):
        rows = spec.setdefault(top, {})
        if len(p) == 2:
            if value is None:
                return rows.pop(p[1], None) is not None
            rows[p[1]] = dict(value) if isinstance(value, Mapping) else {}
            return True
        row = rows.setdefault(p[1], {})
        row[p[2]] = value
        return True
    if top in ("connections", "constraints", "loads") and len(p) in (2, 3) and p[1].isdigit():
        rows = spec.setdefault(top, [])
        i = int(p[1])
        if i >= len(rows):
            return False
        if len(p) == 2:
            if value is None:
                rows.pop(i)
            else:
                rows[i] = dict(value) if isinstance(value, Mapping) else rows[i]
            return True
        rows[i][p[2]] = value
        return True
    return False


def get_at(spec: Mapping, path: str) -> Any:
    cur: Any = spec
    for k in _path(path):
        if isinstance(cur, Mapping):
            cur = cur.get(k)
        elif isinstance(cur, list) and k.isdigit() and int(k) < len(cur):
            cur = cur[int(k)]
        else:
            return None
    return cur


def with_edits(read: Mapping | None, edits: Iterable[Mapping], *, bodies: Iterable[str] | None = None,
               faces: Iterable[str] | None = None) -> dict:
    """NOTE-spec3: the spec the user sees - the reading of their words with each of their panel edits on top, in the
    order made, checked again as a whole. An edit that names nothing settable is skipped. A brief's row removed
    ("brief.<id>": None) takes its settings with it: the typed fields are folded again from the rows left (NOTE-spec6)."""
    spec = copy.deepcopy(dict(read or empty()))
    edits = [e for e in edits or () if isinstance(e, Mapping) and e.get("path")]
    gone = {_path(str(e["path"]))[1] for e in edits if _path(str(e["path"]))[:1] == ["brief"]
            and len(_path(str(e["path"]))) == 2 and e.get("value") is None}
    if gone and spec.get("brief"):
        spec["brief"] = [r for r in spec["brief"] if not (isinstance(r, Mapping) and r.get("id") in gone)]
        spec.update({k: v for k, v in fold(spec["brief"], bodies=bodies).items() if k in FOLDED})
    for e in edits:
        if _path(str(e["path"]))[:1] != ["brief"]:
            set_at(spec, str(e["path"]), copy.deepcopy(e.get("value")))
    return clean(spec, bodies=bodies, faces=faces)


def edits_overtaken(edits: Iterable[Mapping], before: Mapping | None, after: Mapping | None) -> list[dict]:
    """NOTE-spec3: newer words win over an older edit of the same field - the edits whose field the new reading of the
    words changed (from `before` to `after`) are dropped; the rest stand."""
    kept = []
    for e in edits or ():
        if not isinstance(e, Mapping) or not e.get("path"):
            continue
        p = str(e["path"])
        if before is not None and get_at(before, p) != get_at(after or {}, p):
            continue
        kept.append(dict(e))
    return kept


__all__ = ["FOLDED", "RULE_LATEST_SIZE", "LATER_WHOLE_WHY", "latest_whole_size", "fold", "set_at", "get_at",
           "with_edits", "edits_overtaken"]
