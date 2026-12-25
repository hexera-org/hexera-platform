# Responsibility: Say which of checkMesh's own failed checks make an OpenFOAM mesh invalid - one reading for every OpenFOAM-family engine.
# Boundaries: pure text reading of checkMesh's output; it runs nothing and judges no quality bar (skewness, aspect ratio and the like stay quality).
# Collaborates with: engines/{bodyfit,snappy,cfmesh,netgen,snappy_multiregion}/foam_exec.check_mesh and engines/snapgrid/native.parse_check_mesh
#   (each reads a finished check with read_whole and sets q["fatal"] from it); engines/check_stops, engines/bodyfit/spot_fill,
#   engineer/routes/foam_cfd and engines/cfd_engineer.final_check (faults: what holds the mesh of a record back).
"""WHAT CHECKMESH CALLS INVALID IS INVALID HERE (docs/RULES.md VER-1, SW-1).

Every gate, the fallback ladder and the delivery read a mesh's validity from one
list, `quality["fatal"]`. Each OpenFOAM engine filled it from its own copy of four markers -
negative volumes, open cells, wrongly oriented faces, empty patches on a 3D mesh - and nothing else.
checkMesh v2412 fails a mesh on more than that. Two of its failures were missed and the meshes were
delivered (board batches 2 to 4, 21 Nov 2026; checkMesh v2412 re-run on the delivered archives):

  - a cfMesh cooling pipe (7.2 M cells): " ***Zero or negative face area detected.  Minimum area: 0"
    (5 faces) and " ***Number of non-orthogonality errors: 5." (worst 112.9 degrees);
  - a cfMesh manifold (1.06 M cells): 2 zero-area faces and 2 non-orthogonality errors (118.7 degrees);
    its rescue even KEPT that mesh as "no fatal defect" over two that were plainly broken;
  - three more of the same on the board (two cfMesh, one snappyHexMesh coronary model).

A zero-area face is a wall triangle with two corners on the same point (read off the manifold's own
points: an edge of length 0); a non-orthogonality error is a face at 90 degrees or more, where the
line between the two cell centres runs backwards through it. No finite-volume scheme is defined there.

So the validity list is checkMesh's own: the four markers as before, plus every failed check
("***" line) of the kind the board's cross-check counts as validity - zero or negative face area,
non-orthogonality errors, faces out of upper-triangular order, unused points, duplicates, points out of
range, broken topology.

WHAT IS LISTED IS WHAT DOES NO HARM, NEVER WHAT DOES. The checks known to be about shape alone (SHAPE_ONLY:
skewness, long cells, small determinants, concave cells, small weights and volume ratios) are measured and told, never
"invalid". Every other line checkMesh fails holds the mesh back, one nobody has read before too: it goes on in
checkMesh's own words, as does a check it counts as failed and gives no line for (UNNAMED).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

#: (marker in the lower-cased output, the defect in words). Kept as markers over the whole output for the
#: four checks the engines have always read; every new marker is read on checkMesh's "***" lines only (an
#: "... OK." line names the same check, e.g. "Upper triangular ordering OK.").
CHECKMESH_FATAL: tuple[tuple[str, str], ...] = (
    ("negative volume", "negative-volume cells"),
    ("open cell", "open cells"),
    ("incorrectly oriented", "incorrectly oriented faces"),
    # "Total number of faces on empty patches is not divisible by the number of cells in the mesh. Hence
    # this mesh is not 1D or 2D." An `empty` patch on a 3D mesh makes every solver refuse the case.
    ("not 1d or 2d", "empty patches on a 3D mesh"),
)

#: checkMesh's failed checks ("***" lines) that make a mesh unusable by any solver, with the defect in words.
STARRED_FATAL: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"zero or negative face area", re.I), "zero-area faces"),
    (re.compile(r"non-orthogonality errors", re.I), "faces 90 degrees or more out of square"),
    (re.compile(r"zero or negative cell volume|negative (cell )?volume", re.I), "negative-volume cells"),
    (re.compile(r"face pyramids", re.I), "incorrectly oriented faces"),
    (re.compile(r"upper triangular", re.I), "faces out of upper-triangular order"),
    (re.compile(r"unused points", re.I), "unused points"),
    (re.compile(r"duplicate", re.I), "duplicate faces or points"),
    (re.compile(r"out of range|illegal", re.I), "faces that name points the mesh does not have"),
    (re.compile(r"not closed|topolog", re.I), "broken mesh topology"),
)


#: THE FAILED CHECKS THAT ARE ABOUT SHAPE ALONE, by how checkMesh's own line begins: every cell is closed and holds a volume, so a
#: solver runs on the mesh, less exact at those places. (with `checkMesh -constant`, as every mesher runs it, only the first two
#: are made; the others are its -allGeometry checks)
SHAPE_ONLY = ("max skewness", "high aspect ratio cells found", "cells with small determinant", "concave cells",
              "faces with small interpolation weight", "faces with small volume ratio")
#: a check it counts as failed, with no line that says which
UNNAMED = "a failed check that has no name"
#: checkMesh's own bars for the two figures its records always hold: past the first it fails the mesh, past the second it warns
SKEWNESS_BAR, NON_ORTHO_BAR = 4.0, 70.0


#: the one check a mesh misses by design: checkMesh flags cells over 1000 times as long as high, and a wall layer asked for a
#: thin first cell is made of them (0.0002 mm on 1.25 mm of wall: 3,886)
BY_DESIGN = "aspect ratio"


def missed(q: Any) -> int:
    """How many of checkMesh's checks the mesh of this record misses, the long cells of its layers not counted (they are told)."""
    n = int(q.get("failed_checks") or (0 if q.get("mesh_ok", True) else 1))
    return max(0, n - sum(BY_DESIGN in str(x).lower() for x in q.get("failed_check_names") or []))


class CheckUnfinished(RuntimeError):
    """checkMesh ended before its last line (it crashed, was killed, stopped, or never started): what it printed until
    then judges nothing. `out_of_memory`: this machine had not enough for it, whether our own guard stopped it or the system did."""
    out_of_memory = False
    used_gib = limit_gib = 0.0


#: checkMesh ends on one of these two lines, whatever it found
_ENDS = re.compile(r"^\s*(?:Mesh OK|Failed\s+\d+\s+mesh\s+check)", re.M)


def _unfinished(how: str, out: str, tool: str) -> str:
    from meshpipeline.contracts.own_words import own_words
    lines = [ln.strip() for ln in own_words(out).splitlines() if ln.strip()]
    # (OpenFOAM's own error, when it wrote one: what comes after it is only how it left)
    at = next((i for i, ln in enumerate(lines) if "FOAM FATAL" in ln), None)
    own = " ".join(ln for ln in lines[at:at + 6] if not ln.startswith(("FOAM exiting", "FOAM aborting"))) if at is not None else ""
    return f"{tool} did not finish: {how}; " + (own[:500] or (f"the last it wrote: {lines[-1][:300]}" if lines else "it wrote nothing"))


def ended_words(proc: Any, tool: str = "checkMesh") -> str:
    """How a `tool` that did not do its work ended, in words, with the last it wrote."""
    from meshpipeline.sandbox.safe_exec import signal_name
    rc = int(proc.returncode or 0)
    killed = -rc if rc < 0 else rc - 128 if rc > 128 else 0          # (through a shell, signal N comes back as 128 + N)
    return _unfinished(f"it was killed ({signal_name(-killed)})" if killed else f"it ended with exit code {rc}",
                       (proc.stdout or "") + (proc.stderr or ""), tool)


def read_whole(proc: Any) -> str:
    """What a finished checkMesh printed. CheckUnfinished, with how it ended and its last words, when it never came to its
    end: half a check names no fault, and a mesh is not sound because its check died."""
    out = (proc.stdout or "") + (proc.stderr or "")
    if _ENDS.search(out):
        return out
    exc = CheckUnfinished(ended_words(proc))
    rc = int(proc.returncode or 0)
    if rc in (-9, 137) or "std::bad_alloc" in out:
        # (nothing of ours sends that signal and leaves it at that: a step we stop is told as stopped. It is the system's, for memory)
        from meshpipeline.sandbox.liveness import memory_in_use
        exc.out_of_memory = True
        exc.used_gib = exc.limit_gib = round((memory_in_use() or (0, 0))[1] / 2 ** 30, 2)
    raise exc


def stopped_words(exc: BaseException, out: str = "", tool: str = "checkMesh") -> str:
    """The same words for a tool our own watch stopped (sandbox/safe_exec: no sign of life, or the machine's memory)."""
    said = out or getattr(exc, "output", None) or ""
    if getattr(exc, "out_of_memory", False):
        how = f"it was stopped before the machine ran out of memory ({getattr(exc, 'used_gib', 0.0):.3g} of {getattr(exc, 'limit_gib', 0.0):.3g} GiB in use)"
    else:
        how = f"it gave no sign of life for {max(1, round(float(getattr(exc, 'silence_s', None) or 0.0) / 60))} min, so it was stopped"
    return _unfinished(how, said if isinstance(said, str) else said.decode("utf-8", errors="replace"), tool)


def failed_lines(out: str) -> list[str]:
    """checkMesh's failed-check lines ("***..."), whitespace squeezed."""
    return [re.sub(r"\s+", " ", ln.strip()) for ln in (out or "").splitlines() if ln.strip().startswith("***")]


def own_words_of(line: str) -> str:
    """One failed line as checkMesh words it, without its stars."""
    return re.sub(r"\s+", " ", str(line)).strip().lstrip("*").strip()


def defects_of(line: str) -> list[str]:
    """WHAT ONE FAILED LINE MAKES OF THE MESH, the one answer for every mesher and every reader: nothing where the check is about
    shape alone (SHAPE_ONLY); the defects it is known to name; else the line itself, which holds the mesh back as it reads."""
    said = own_words_of(line)
    low = said.lower()
    known = [label for marker, label in CHECKMESH_FATAL if marker in low] + [label for p, label in STARRED_FATAL if p.search(said)]
    if known:
        return list(dict.fromkeys(known))
    return [] if low.startswith(SHAPE_ONLY) else [said or UNNAMED]


def in_words(found: Iterable[str]) -> str:
    """These faults in a sentence: the defects known by name, and what else checkMesh fails the mesh for in its own words."""
    listed = {label for _m, label in CHECKMESH_FATAL} | {label for _p, label in STARRED_FATAL}
    rows = list(found)
    named, own = [f for f in rows if f in listed], [f.rstrip(". ") for f in rows if f not in listed]
    return "; and ".join([*(["the mesh has " + ", ".join(named)] if named else []),
                          *(["OpenFOAM's check fails the mesh for: " + "; ".join(own)] if own else [])])


def fatal_defects(out: str) -> list[str]:
    """What holds a mesh back by checkMesh's output, each once ([] for a valid mesh): the defects it names, then every failed line
    nobody listed in its own words, then a check it counts as failed without a line."""
    low, stars = (out or "").lower(), failed_lines(out)
    of = [d for s in stars for d in defects_of(s)]
    known = [label for marker, label in CHECKMESH_FATAL if marker in low] + [label for _p, label in STARRED_FATAL if label in of]
    counted = re.search(r"Failed\s+(\d+)\s+mesh\s+check", out or "")
    return list(dict.fromkeys([*known, *of, *([UNNAMED] if counted and int(counted.group(1)) > len(stars) else [])]))


def lines_of(q: Mapping[str, Any]) -> list[str]:
    """The failed lines a mesh's record holds, as whole as it holds them: with their places (engines/check_stops), as the facts of
    a build carry them, or their names alone."""
    rows = [str(r["said"]) for r in q.get("failed") or [] if isinstance(r, Mapping) and r.get("said")]
    return rows or [str(x) for x in q.get("checkmesh_failed") or q.get("failed_check_names") or []]


def faults(q: Mapping[str, Any]) -> list[str]:
    """WHAT HOLDS THE MESH OF A RECORD BACK ([]: a solver runs on it). Its fatal list and every failed line it holds that is not known
    to be about shape alone, so that a record written before that line was known is read as one written now. Where it failed more
    checks than it holds lines for, that is one too: only a skewness (or, with no count, an angle) past checkMesh's own bar tells
    which check it was."""
    found = [str(x) for x in q.get("fatal") or []]
    if q.get("check_unmeasured"):
        return found
    lines = lines_of(q)
    for d in (d for ln in lines for d in defects_of(ln)):
        if not any(f.startswith(d) for f in found):          # (a line's name is how the whole line begins)
            found.append(d)
    counted = q.get("failed_checks")
    failed = int(counted or 0) or int(q.get("mesh_ok") is False)
    told = len(lines) or int(_past(q.get("max_skewness"), SKEWNESS_BAR) or bool(q.get("skew_faces")) or (
        counted is None and _past(q.get("max_non_ortho"), NON_ORTHO_BAR)))
    return found if found or failed <= told else [UNNAMED]


def _past(v: Any, bar: float) -> bool:
    try:
        return float(v or 0.0) > bar
    except (TypeError, ValueError):
        return False


def with_faults(q: dict[str, Any]) -> dict[str, Any]:
    """A record as it is read from beside its mesh: the same one, its fatal list holding every fault of it."""
    held = faults(q)
    return q if held == [str(x) for x in q.get("fatal") or []] else {**q, "fatal": held}


__all__ = ["BY_DESIGN", "CHECKMESH_FATAL", "CheckUnfinished", "NON_ORTHO_BAR", "SHAPE_ONLY", "SKEWNESS_BAR", "STARRED_FATAL", "UNNAMED",
           "defects_of", "failed_lines", "fatal_defects", "faults", "in_words", "lines_of", "missed", "own_words_of", "read_whole", "stopped_words",
           "with_faults"]
