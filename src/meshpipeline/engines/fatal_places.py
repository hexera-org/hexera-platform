# Responsibility: WHERE a mesh is invalid: the places of the cells and faces checkMesh put in its fatal sets, or any other.
# Boundaries: every OpenFOAM mesher's own check asks it (cfMesh, Netgen, snappyHexMesh); evidence, never a verdict.
from __future__ import annotations

import logging
from pathlib import Path

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.sandbox.safe_exec import run_guarded, scrubbed_subprocess_env

logger = logging.getLogger(__name__)

#: The fatal verdicts checkMesh also writes a set for, and the set each one lands in. These are the
#: two that folding prism layers produce.
LOCATED = {"incorrectly oriented faces": ("faceSet", "wrongOrientedFaces"),
                  "negative-volume cells": ("cellSet", "zeroVolumeCells")}

#: At most this many spots are reported. A few dozen is the shape of a local fold; past this the
#: mesh is broken everywhere and a sample says so just as well.
MAX_FATAL_POINTS = 500


def _obj_face_centres(text: str) -> list[list[float]]:
    """The centre of every face record (`f i j k ...`, 1-based) in a writeMeshObj OBJ file; the
    vertices themselves when the file holds no faces."""
    verts: list[tuple[float, float, float]] = []
    centres: list[list[float]] = []
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v" and len(parts) >= 4:
            verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif parts[0] == "f" and len(parts) >= 3:
            ids = sorted({int(p.split("/")[0]) - 1 for p in parts[1:]})
            ids = [i for i in ids if 0 <= i < len(verts)]
            if ids:
                centres.append([sum(verts[i][k] for i in ids) / len(ids) for k in range(3)])
    if not centres:
        centres = [list(v) for v in verts]
    return centres


def fatal_points(workspace, *, bashrc: str = rtcfg.OPENFOAM_BASHRC, timeout: int = 600,
                 limit: int = MAX_FATAL_POINTS) -> list[list[float]]:
    """Centres of the faces and cells checkMesh just wrote to its fatal sets, in mesh coordinates.

    checkMesh names the invalid faces and cells in constant/polyMesh/sets; writeMeshObj turns a
    set into geometry. Empty when no set was written (a mesh checkMesh did not condemn) or the
    tool is unavailable - the caller then knows only THAT the mesh is invalid, as before."""
    return located(workspace, list(LOCATED.values()), bashrc=bashrc, timeout=timeout, limit=limit)


def located(workspace, named: list[tuple[str, str]], *, bashrc: str = rtcfg.OPENFOAM_BASHRC, timeout: int = 600,
            limit: int = MAX_FATAL_POINTS) -> list[list[float]]:
    """The same for any of checkMesh's sets, `named` as (its kind, its name)."""
    ws = Path(workspace)
    sets = ws / "constant" / "polyMesh" / "sets"
    points: list[list[float]] = []
    for kind, name in named:
        if not (sets / name).is_file():
            continue
        before = set(ws.glob("*.obj"))
        cmd = (f"source {bashrc} >/dev/null 2>&1 && "
               f"writeMeshObj -constant -{kind} {name}")
        try:
            run_guarded(["bash", "-lc", cmd], cwd=str(ws), env=scrubbed_subprocess_env(),
                        capture_output=True, text=True, timeout=timeout)
        except Exception:  # noqa: BLE001 - a location is evidence, never a verdict
            logger.warning("fatal_points: writeMeshObj failed for %s", name, exc_info=True)
            continue
        for obj in sorted(set(ws.glob("*.obj")) - before):
            try:
                points.extend(_obj_face_centres(obj.read_text(errors="replace")))
            finally:
                obj.unlink(missing_ok=True)
    if len(points) > limit:
        step = len(points) / float(limit)
        points = [points[int(i * step)] for i in range(limit)]
    return [[round(float(c), 6) for c in p] for p in points]
