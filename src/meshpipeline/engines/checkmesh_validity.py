# Responsibility: Say which of checkMesh's own failed checks make an OpenFOAM mesh invalid - one reading for every OpenFOAM-family engine.
# Boundaries: pure text reading of checkMesh's output; it runs nothing and judges no quality bar (skewness, aspect ratio and the like stay quality).
# Collaborates with: engines/{snappy,cfmesh,netgen,snappy_multiregion}/foam_exec.check_mesh and engines/snapgrid/native.parse_check_mesh (each reads a finished check with read_whole and sets q["fatal"] from it).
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
range, broken topology. Skewness, aspect ratio, determinants, weights, warped or concave faces stay
quality: they are measured and told, never "invalid".
"""
from __future__ import annotations

import re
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


#: the one check a mesh misses by design: checkMesh flags cells over 1000 times as long as high, and a wall layer asked for a
#: thin first cell is made of them (0.0002 mm on 1.25 mm of wall: 3,886)
BY_DESIGN = "aspect ratio"


def missed(q: Any) -> int:
    """How many of checkMesh's checks the mesh of this record misses, the long cells of its layers not counted (they are told)."""
    n = int(q.get("failed_checks") or (0 if q.get("mesh_ok", True) else 1))
    return max(0, n - sum(BY_DESIGN in str(x).lower() for x in q.get("failed_check_names") or []))


class CheckUnfinished(RuntimeError):
    """checkMesh ended before its last line (it crashed, was killed, stopped, or never started): what it printed until
    then judges nothing."""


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
    raise CheckUnfinished(ended_words(proc))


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


def fatal_defects(out: str) -> list[str]:
    """The validity defects checkMesh's output names, in words, each once ([] for a valid mesh)."""
    low = (out or "").lower()
    found = [label for marker, label in CHECKMESH_FATAL if marker in low]
    stars = failed_lines(out)
    for pattern, label in STARRED_FATAL:
        if label not in found and any(pattern.search(s) for s in stars):
            found.append(label)
    return found


__all__ = ["BY_DESIGN", "CHECKMESH_FATAL", "CheckUnfinished", "STARRED_FATAL", "failed_lines", "fatal_defects", "missed", "read_whole",
           "stopped_words"]
