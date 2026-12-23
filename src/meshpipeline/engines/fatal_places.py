# Responsibility: WHERE a mesh is invalid, and how many of its cells, faces and points are: read off the sets checkMesh wrote.
# Boundaries: every OpenFOAM mesher's own check asks it (cfMesh, Netgen, snappyHexMesh); evidence, never a verdict.
# Collaborates with: engines/checkmesh_validity (the faults' words), engines/cfd_cell_measures (the faces past 90 degrees).
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import NamedTuple

import numpy as np

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.contracts.native_time import STALL_WINDOW_S
from meshpipeline.engines.checkmesh_validity import ended_words, stopped_words
from meshpipeline.sandbox.safe_exec import run_guarded, scrubbed_subprocess_env

PAST_90 = "faces 90 degrees or more out of square"
#: the set checkMesh writes for each fault that makes a mesh invalid (checkmesh_validity's words): its kind and name
LOCATED = {"incorrectly oriented faces": ("faceSet", "wrongOrientedFaces"),
           "negative-volume cells": ("cellSet", "zeroVolumeCells"),
           "open cells": ("cellSet", "nonClosedCells"),
           "zero-area faces": ("faceSet", "zeroAreaFaces"),
           PAST_90: ("faceSet", "nonOrthoFaces"),
           "faces out of upper-triangular order": ("faceSet", "upperTriangularFace"),
           "unused points": ("pointSet", "unusedPoints")}

_PAST_90_COUNT = re.compile(r"non-orthogonality errors:\s*(\d+)", re.I)
TOOL = "writeMeshObj"
NOT_WRITTEN = "checkMesh wrote no list of them"
Place = list[float]


def _obj_face_centres(text: str) -> list[Place]:
    """The centre of every face record (`f i j k ...`, 1-based) in a writeMeshObj OBJ file; the
    vertices themselves when the file holds no faces."""
    verts: list[tuple[float, float, float]] = []
    centres: list[Place] = []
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


def labels_of(file: Path) -> np.ndarray:
    """The labels in one of checkMesh's sets, written as text or binary."""
    raw = file.read_bytes()
    head = raw.index(b"}", raw.index(b"FoamFile")) + 1 if b"FoamFile" in raw else 0
    m = re.compile(rb"\s*(?://[^\n]*\n\s*)*(\d+)\s*\(").match(raw, head)
    if m is None:
        raise ValueError(f"{file.name} holds no list")
    n = int(m.group(1))
    if re.search(rb"format\s+binary", raw[:head]):
        return np.frombuffer(raw, "<i4", n, m.end()).astype(np.int64)
    return np.array(raw[m.end():raw.index(b")", m.end())].split(), dtype=np.int64)


def _past_90(ws: Path, faces: np.ndarray) -> np.ndarray:
    """Of the faces checkMesh wrote as steep (past 70 degrees), those at 90 or more: the line between its two cells' centres
    runs backwards through the face."""
    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.read(ws)
    if m is None:
        raise RuntimeError("the mesh could not be read")
    centres = CM.volumes_and_centres(m)[1]
    f = faces[faces < len(m["neighbour"])]
    across = centres[m["neighbour"][f]] - centres[m["owner"][f]]
    return f[np.einsum("ij,ij->i", across, CM._faces(m)[1][f]) <= 0.0]


def _thinned(rows: list, most: int) -> list:
    return rows if len(rows) <= most else [rows[int(i * len(rows) / most)] for i in range(most)]


def _centres(ws: Path, kind: str, labels: list[int], bashrc: str) -> list[Place]:
    """The middles of these faces, cells or points, by OpenFOAM's writeMeshObj."""
    name = "placesToTell"
    file = ws / "constant" / "polyMesh" / "sets" / name
    file.write_text(f"FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {kind};\n"
                    f"    location \"constant/polyMesh/sets\";\n    object {name};\n}}\n"
                    f"{len(labels)}\n(\n" + "\n".join(map(str, labels)) + "\n)\n")
    before = set(ws.glob("*.obj"))
    points: list[Place] = []
    try:
        ran = run_guarded(["bash", "-lc", f"source {bashrc} >/dev/null 2>&1 && writeMeshObj -constant -{kind} {name}"],
                          cwd=str(ws), env=scrubbed_subprocess_env(), capture_output=True, text=True, stall_s=STALL_WINDOW_S)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(stopped_words(exc, tool=TOOL)) from exc
    finally:
        file.unlink(missing_ok=True)
        for obj in sorted(set(ws.glob("*.obj")) - before):
            points += _obj_face_centres(obj.read_text(errors="replace"))
            obj.unlink()
    if not points:
        raise RuntimeError(ended_words(ran, TOOL))
    return points


class _Set(NamedTuple):
    """What one of checkMesh's sets holds, where that is (mesh coordinates), and why no place is known."""
    holds: np.ndarray
    places: list[Place]
    why: str


def _read(ws: Path, named: list[tuple[str, str]], *, bashrc: str) -> list[_Set]:
    """Each of these sets of checkMesh's. A place is evidence, never a verdict: one that can't be had never ends the check,
    and `why` goes with the fault to the stop."""
    held: list[tuple[np.ndarray, str]] = []
    for _kind, name in named:
        file, got, why = ws / "constant" / "polyMesh" / "sets" / name, np.zeros(0, np.int64), ""
        try:
            if file.is_file():
                got = labels_of(file)
                got = _past_90(ws, got) if name == LOCATED[PAST_90][1] and len(got) else got
            why = "" if len(got) else NOT_WRITTEN
        except Exception as exc:  # noqa: BLE001 - told with the fault
            got, why = np.zeros(0, np.int64), f"checkMesh's list of them could not be read ({type(exc).__name__}: {exc})"
        held.append((got, why))
    out: list[_Set] = []
    for (kind, _name), (got, why) in zip(named, held, strict=True):
        at: list[Place] = []
        try:
            # (a cell may come back as its corners: as many places as there are faults, spread evenly over them)
            at = _thinned(_centres(ws, kind, got.tolist(), bashrc), len(got)) if len(got) else []
        except Exception as exc:  # noqa: BLE001 - told with the fault
            why = f"where they are could not be worked out ({exc})"
        out.append(_Set(got, [[round(float(c), 6) for c in p] for p in at], why))
    return out


def places_of(workspace, named: list[tuple[str, str]], *, bashrc: str = rtcfg.OPENFOAM_BASHRC) -> tuple[list[Place], str]:
    """(where the faces, cells or points in these sets of checkMesh's are, why some have no place): `named` as (kind, name)."""
    got = _read(Path(workspace), named, bashrc=bashrc)
    return [p for s in got for p in s.places], "; ".join(dict.fromkeys(s.why for s in got if s.why and s.why != NOT_WRITTEN))


def tell(q: dict, workspace, out: str = "", *, bashrc: str = rtcfg.OPENFOAM_BASHRC) -> None:
    """Onto the record `q` of a check that found the mesh invalid (`out`: what checkMesh printed): where the faults are
    (`fatal_points`, every one), how many of each and in all (`fatal_counts`, `fatal_count`), and why no
    place is known of a fault (`fatal_unplaced`: fault -> why; unplaced_words)."""
    faults = [x for x in q.get("fatal") or [] if x in LOCATED]
    sets = _read(Path(workspace), [LOCATED[x] for x in faults], bashrc=bashrc)
    counts = {x: len(s.holds) for x, s in zip(faults, sets, strict=True)}
    # (one face may be wrong in two ways: it is one face)
    kinds = [LOCATED[x][0] for x in faults]
    total = sum(len(np.unique(np.concatenate([s.holds for k, s in zip(kinds, sets, strict=True) if k == kind]))) for kind in set(kinds))
    if PAST_90 in counts and not counts[PAST_90] and (m := _PAST_90_COUNT.search(out)):
        counts[PAST_90] = int(m.group(1))                       # (the set was not read: checkMesh's own count of them)
        total = max(total, counts[PAST_90])
    if points := list({tuple(p): p for s in sets for p in s.places}.values()):
        q["fatal_points"] = points
    if total:
        q["fatal_counts"], q["fatal_count"] = {k: n for k, n in counts.items() if n}, total
    of = dict(zip(faults, sets, strict=True))
    if unplaced := {x: of[x].why if x in of else NOT_WRITTEN for x in q.get("fatal") or [] if x not in of or not of[x].places}:
        q["fatal_unplaced"] = unplaced


def unplaced_words(q: dict) -> str:
    """For the stop: the faults the mesh has though no place is known of them, how many, and why. "" when each has one."""
    counts = dict(q.get("fatal_counts") or {})
    return "; ".join(f"the mesh also has {f'{int(counts[x]):,} ' if counts.get(x) else ''}{x} with no place known: {why}"
                     for x, why in dict(q.get("fatal_unplaced") or {}).items())


__all__ = ["LOCATED", "PAST_90", "labels_of", "places_of", "tell", "unplaced_words"]
