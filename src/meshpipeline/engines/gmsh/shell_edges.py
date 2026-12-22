# Responsibility: SHMESH-mh1 - THE MID-SURFACE IS READ INTO GMSH WITH ITS EDGES FAR UNDER THE MESH FLOOR MERGED: an
#   edge a few microns long (a CAD writer's split beside a seam, a boss skin's trace on a tube's mid-face) is shorter
#   than any element the mesh can make, and gmsh's 2D boundary recovery loops on it ("Impossible to recover edge 43
#   43") until the face is given up. Measured per part: the cut-off is the smaller of a share of the mesh floor and a
#   share of the part's diagonal; nothing is done when no edge is under it. Self-checking: the faces read must be as
#   many and of the same total area, else the mid-surface is read again as it was.
# Boundaries: gmsh's own import healing (Geometry.OCCFixSmallEdges at Geometry.Tolerance), on the mesher's copy of the
#   mid-surface only; no CAD repair, nothing written. Never raises past a plain read.
# Collaborates with: engines/gmsh/shell_adapter._mesh_once_core (reads the mid-surface through read(), says what was
#   merged in the mesh's notes).
from __future__ import annotations

import logging
import math
from pathlib import Path

logger = logging.getLogger(__name__)

#: an edge is under the mesh when shorter than this share of the mesh floor (the smallest element edge the plan
#: allows): the research brief's A2 cut-off (0.05 of the smallest size), far below what any element can follow
FLOOR_SHARE = 0.05
#: ... and shorter than this share of the part's diagonal (the model anchor, 1e-4 L, as gmsh_prep and Pointwise use):
#: a part meshed far finer than its size never loses an edge it could resolve
DIAG_SHARE = 1e-4
#: the read with the short edges merged is kept only when the faces' total area moved less than this share
AREA_SHARE = 1e-4

#: the one line told when edges were merged ({n}: how many, {mm}: the cut-off)
WORDS = ("{n} mid-surface edge(s) shorter than {mm:.3g} mm (far under the smallest element) were merged into the "
         "edges beside them before meshing (SHMESH-mh1).")


def cut_off(floor: float, diag: float) -> float:
    """The length (model units) under which an edge is merged: the smaller of FLOOR_SHARE of the mesh floor and
    DIAG_SHARE of the diagonal; 0 when either is not a positive number."""
    if not (floor > 0 and diag > 0 and math.isfinite(floor) and math.isfinite(diag)):
        return 0.0
    return min(FLOOR_SHARE * floor, DIAG_SHARE * diag)


def _diag(gmsh) -> float:
    x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
    return math.dist((x0, y0, z0), (x1, y1, z1))


def _lengths(gmsh) -> list[float]:
    """Every edge's length, shortest first (a closed-up one of no length is none)."""
    return sorted(x for x in (float(gmsh.model.occ.getMass(1, c)) for _d, c in gmsh.model.getEntities(1)) if x > 0.0)


def _faces(gmsh) -> tuple[int, float]:
    tags = [t for _d, t in gmsh.model.getEntities(2)]
    return len(tags), float(sum(gmsh.model.occ.getMass(2, t) for t in tags))


def _plain(gmsh, brep: Path, name: str) -> None:
    gmsh.model.remove()
    gmsh.model.add(name)
    gmsh.model.occ.importShapes(str(brep), highestDimOnly=False)
    gmsh.model.occ.synchronize()


def _merged(gmsh, brep: Path, name: str, tol: float) -> tuple[int, float, list[float]] | None:
    """The surface read again with every edge under `tol` merged: (its faces, their area, its edges' lengths); None when
    gmsh cannot read it so (a narrow face whose outline no longer closes: "Could not fix wire")."""
    was = {k: gmsh.option.getNumber(k) for k in ("Geometry.OCCFixSmallEdges", "Geometry.Tolerance")}
    gmsh.model.remove()
    gmsh.model.add(name)
    try:
        gmsh.option.setNumber("Geometry.OCCFixSmallEdges", 1)
        gmsh.option.setNumber("Geometry.Tolerance", tol)
        gmsh.model.occ.importShapes(str(brep), highestDimOnly=False)
        gmsh.model.occ.synchronize()
        return (*_faces(gmsh), _lengths(gmsh))
    except Exception as exc:  # noqa: BLE001 - not at this length
        logger.info("shell mesh: not read with its edges under %.3g merged (%s)", tol, str(exc)[:200])
        return None
    finally:
        for k, v in was.items():
            gmsh.option.setNumber(k, v)


def read(gmsh, brep: Path | str, floor: float, *, under: float = 0.0) -> dict | None:
    """Import `brep` into the current gmsh model (as importShapes(highestDimOnly=False) + synchronize). When an edge
    is shorter than cut_off(floor, diagonal) - `floor` in model units - it is read again with gmsh's small-edge fix
    at that cut-off, kept only when the faces are as many and their area moved under AREA_SHARE. Where they are not - one
    narrow face whose outline the merge opens is enough - the shorter half of those edges is merged instead, and so on
    down; with none merged the surface is read again whole as it is. Returns {"edges": merged, "cut_off": model units}
    when edges were merged, else None (the plain read stands). `under` (model units): merge every edge shorter than this
    instead, as Opus asked at a spot (engines/shell_spot)."""
    brep = Path(brep)
    gmsh.model.occ.importShapes(str(brep), highestDimOnly=False)
    gmsh.model.occ.synchronize()
    tol = float(under) or cut_off(float(floor), _diag(gmsh))
    short = [x for x in _lengths(gmsh) if x < tol] if tol > 0 else []
    if not short:
        return None
    faces0, area0 = _faces(gmsh)
    name = gmsh.model.getCurrent()
    while short:
        got = _merged(gmsh, brep, name, tol)
        if got is not None:
            faces1, area1, left = got
            n1 = sum(1 for x in left if x < tol)
            if faces1 == faces0 and abs(area1 - area0) <= AREA_SHARE * max(area0, 1e-300) and n1 < len(short):
                return {"edges": len(short) - n1, "cut_off": tol}
            logger.info("shell mesh: short mid-surface edges under %.3g not merged (faces %d -> %d, area moved %.2g, "
                        "short edges %d -> %d)", tol, faces0, faces1, abs(area1 - area0) / max(area0, 1e-300),
                        len(short), n1)
        half = len(short) // 2
        tol = 0.5 * (short[half - 1] + short[half]) if half else 0.0
        short = [x for x in short if x < tol]
    _plain(gmsh, brep, name)
    return None


__all__ = ["AREA_SHARE", "DIAG_SHARE", "FLOOR_SHARE", "WORDS", "cut_off", "read"]
