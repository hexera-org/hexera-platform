# Responsibility: WHICH OF CHECKMESH'S FAILED CHECKS STOP A BUILD, one answer for every OpenFOAM mesher: every one it fails, and
#   a check that did not come to its end. Opus reads them with their places and says what is done; keeping the mesh as it is is
#   one of its answers.
# Owns: the list of the failed checks (each one's line, how many, the set checkMesh wrote, where), the record of a check that
#   died, and the words, count and places of the stop.
# Boundaries: it judges nothing by a number of ours and changes no mesh. What is invalid is engines/checkmesh_validity's list,
#   where it is and how much of it engines/fatal_places'.
# Collaborates with: engines/{cfmesh,netgen}/foam_exec.check_mesh (they write the records), engineer/surface_fix.stopped (reads them).
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.engines.checkmesh_validity import BY_DESIGN, defects_of, faults

#: checkMesh's own words for a set it wrote: "<<Writing 2 zero area faces to set zeroAreaFaces"
_SET = re.compile(r"<<\s*Writing\s+(\d+)\s+(.*?)\s*to\s+(?:set\s+)?(\w+)\s*$", re.I)
#: how many a failed check's own line counts, in the ways checkMesh writes it
_MANY = (re.compile(r"(\d+)\s+(?:highly\s+)?(?:skew\s+)?(?:faces|cells|points)\b", re.I),
         re.compile(r"\bnumber\s+[a-z \-()<>.0-9]*?[a-z)]:?\s+(\d+)\b", re.I))
_SKEW = re.compile(r"max skewness\s*=\s*([\d.eE+-]+)", re.I)
_LONG = re.compile(r"max aspect ratio:?\s*([\d.eE+-]+)", re.I)
_KIND = {"cell": "cellSet", "face": "faceSet", "point": "pointSet"}
SKEWED = "skewFaces"


def count_in(said: str) -> int | None:
    """How many faces, cells or points a failed check's own line counts; None when it says no number of them."""
    return next((int(m.group(1)) for p in _MANY if (m := p.search(said))), None)


def failed_checks(out: str) -> list[dict[str, Any]]:
    """Every check checkMesh failed ("***" lines), in its order: {said, invalid, count, set, kind}."""
    rows: list[dict[str, Any]] = []
    for ln in (out or "").splitlines():
        t = re.sub(r"\s+", " ", ln.strip())
        if t.startswith("***"):
            said = t.lstrip("* ")
            rows.append({"said": said, "invalid": bool(defects_of(said)), "count": count_in(said), "set": None, "kind": None})
        elif rows and rows[-1]["set"] is None and (m := _SET.search(t)):
            kind = next((k for w, k in _KIND.items() if w in f"{m.group(2)} {m.group(3)}".lower()), None)
            rows[-1].update(set=m.group(3), kind=kind, count=int(m.group(1)) if rows[-1]["count"] is None else rows[-1]["count"])
        elif rows and t and not t.startswith("<<"):
            rows[-1]["set"] = rows[-1]["set"] or ""                # (its set, if it has one, is written straight after it)
    return [{k: v for k, v in r.items() if v not in (None, "")} for r in rows]


def tell(q: dict[str, Any], ws: str | Path, out: str, *, bashrc: str) -> None:
    """Onto the record `q` of a finished check (`out`: what it printed): every check it failed, and where."""
    from meshpipeline.engines import fatal_places as FP
    rows = failed_checks(out)
    q["failed_checks"] = len(rows)
    if q.get("fatal"):
        FP.tell(q, ws, out, bashrc=bashrc)
    for r in rows:
        if not r.get("kind") or any(d in FP.LOCATED for d in defects_of(r["said"])):
            continue
        at, why = FP.places_of(ws, [(r["kind"], r["set"])], bashrc=bashrc)
        if r["invalid"]:                    # (a line nobody listed: the set it wrote says where, as for the faults that are)
            _placed(q, r, at, why)
            continue
        if why:
            r["no_place"] = why
        if at:
            r["points"] = at
            if r["set"] == SKEWED:
                q["skew_points"] = at
    if rows:
        q.update(failed=rows, failed_check_names=[re.split(r"[,:=]", r["said"], maxsplit=1)[0].strip() for r in rows])


def _placed(q: dict[str, Any], r: Mapping[str, Any], at: list[Any], why: str) -> None:
    """The places of a fault known by its own line alone, beside those of the listed ones on the record `q`."""
    left = dict(q.get("fatal_unplaced") or {})
    left.pop(r["said"], None)
    if at:
        q["fatal_points"] = [*(q.get("fatal_points") or []), *at]
    else:
        left[r["said"]] = why or "checkMesh wrote no list of them"
    n = int(r.get("count") or len(at))
    if n:
        q["fatal_counts"] = {**(q.get("fatal_counts") or {}), r["said"]: n}
        q["fatal_count"] = int(q.get("fatal_count") or 0) + n
    q["fatal_unplaced"] = left
    if not left:
        del q["fatal_unplaced"]


def unfinished(words: str) -> dict[str, Any]:
    """The quality record of a mesh whose check did not come to its end: nothing is known of it, so nothing passes it."""
    return {"mesh_ok": False, "fatal": [words], "check_unmeasured": True, "check_words": words, "failed_checks": 1,
            "failed_check_names": ["the mesh check did not finish"], "skew_faces": 0, "skew_fraction": 0.0}


@dataclass
class Stop:
    """What checkMesh stopped a build for."""
    words: str                                                  # all of it, in a sentence
    count: int = 0                                              # faces, cells and points in all
    at: list[list[float]] = field(default_factory=list)         # their places, m
    valid: bool = False                                         # a solver runs on it: only a bar of quality is missed
    unmeasured: bool = False                                    # the check itself did not come to its end
    checks: list[dict[str, Any]] = field(default_factory=list)  # each check it failed, as Opus reads it


def shape_rows(q: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The checks this record failed that are about shape alone, each with its line, its count and its places."""
    rows = [dict(r) for r in q.get("failed") or []]
    if not rows and int(q.get("skew_faces") or 0):
        n = int(q["skew_faces"])
        rows = [{"said": f"Max skewness = {float(q.get('max_skewness') or 0):g}, {n} highly skew faces detected", "count": n,
                 "points": q.get("skew_points") or []}]
    return [r for r in rows if not defects_of(str(r.get("said") or ""))]


def told_with_it(q: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Of these, what is told with a mesh beside its skewness, which has a line of its own, and the long cells a wall layer has by
    design."""
    return [r for r in shape_rows(q) if not _SKEW.search(str(r["said"])) and BY_DESIGN not in str(r["said"]).lower()]


def words(r: Mapping[str, Any]) -> str:
    said, n = str(r.get("said") or ""), r.get("count")
    if m := _SKEW.search(said):
        return f"{f'{n:,}' if n else 'some'} faces more skewed than it allows (the worst {float(m.group(1)):.3g})"
    if m := _LONG.search(said):
        return f"{f'{n:,}' if n else 'some'} cells longer than it allows (the worst {float(m.group(1)):,.0f} times as long as high)"
    return said


def stops(q: Mapping[str, Any]) -> Stop | None:
    """What a mesh stops for by its quality record (check_mesh's answer, mesh_quality.json); None when checkMesh passed it.
    Read alike whichever mesher made the mesh. A record without the list of its checks has the fatal and the skewed ones."""
    if q.get("check_unmeasured"):
        return Stop(words=str(q.get("check_words") or "checkMesh did not finish"), unmeasured=True)
    rows = [dict(r) for r in q.get("failed") or []]
    counts = {str(k): int(v) for k, v in dict(q.get("fatal_counts") or {}).items()}
    for r in rows:
        for label in defects_of(str(r["said"])) if r.get("count") else ():
            counts.setdefault(label, int(r["count"]))
    # (a fault known by checkMesh's own line alone has its number in that line)
    own = {str(r["said"]) for r in rows}
    checks = [{"check": f, "invalid": True, **({"how_many": counts[f]} if f in counts else {})} for f in faults(q)]
    said = [f"{counts[c['check']]:,} {c['check']}" if c["check"] in counts and c["check"] not in own else str(c["check"]) for c in checks]
    for i, (c, why) in enumerate((c, dict(q.get("fatal_unplaced") or {}).get(c["check"])) for c in checks):
        if why:
            c["no_place"], said[i] = why, f"{said[i]} (no place is known of them: {why})"
    at = [list(p) for p in q.get("fatal_points") or []]
    count = int(q.get("fatal_count") or 0) or max(len(at), sum(int(str(c.get("how_many") or 1)) for c in checks))
    for r in shape_rows(q):
        checks.append({"check": str(r["said"]), "invalid": False, **({"how_many": int(r["count"])} if r.get("count") else {})})
        said.append(words(r) + (f" (no place is known of them: {r['no_place']})" if r.get("no_place") else ""))
        at += [list(p) for p in r.get("points") or []]
        count += int(r.get("count") or 1)
    if not checks:
        return None
    return Stop(words="checkMesh found " + "; ".join(said), count=count, at=[[float(v) for v in p[:3]] for p in at],
                valid=not any(c["invalid"] for c in checks), checks=checks)


__all__ = ["Stop", "count_in", "failed_checks", "shape_rows", "stops", "tell", "told_with_it", "unfinished", "words"]
