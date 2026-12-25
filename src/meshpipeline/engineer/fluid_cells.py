# Responsibility: THE CELLS OF A FLOW MESH AS BUILT, for its facts: each one's centre, size and volume, and the worst of them with where they are, whatever mesher made them, kept apart from the wall's faces.
# Boundaries: reads a case's polyMesh; the size itself is engines/cell_size's. It judges nothing.
# Collaborates with: engineer/routes/hexcore.py, foam_cfd.py and vmtk_cfd.py (each keeps them with its facts), engineer/mesh_facts.py (the "fluid", and a region in it).
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT, SKEWNESS_LIMIT
from meshpipeline.engines import cell_size as CS

logger = logging.getLogger(__name__)

#: the worst cells listed per measure, worst first
LISTED = 60
#: each kind of cell (cfd_cell_measures.kind_of_cells, in its order)
KINDS = ("hexahedron", "prism", "tetrahedron", "pyramid", "polyhedron")


def read(case: Path) -> tuple[dict[str, Any], np.ndarray, np.ndarray] | None:
    """(the mesh as engines/cfd_cell_measures reads it, every cell's volume and centre, metres), or None."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.child_says import say
    say("measuring", "Reading the finished mesh")
    try:
        mesh = CM.read(case)
        return None if mesh is None else (mesh, *CM.volumes_and_centres(mesh))
    except MemoryError:
        raise                       # (no figure left out in silence: the mesh stands, and was not measured)
    except Exception:  # noqa: BLE001 - the cells' sizes are a measure less; the build stands
        logger.warning("the cells of %s were not measured", case, exc_info=True)
        return None


def arrays(got: tuple[dict[str, Any], np.ndarray, np.ndarray], *, flat: int | None = None) -> dict[str, np.ndarray]:
    """{VC, VH, VW}: every cell's centre, size and volume (mm). `flat`: the axis a 2D mesh is one cell deep along: a cell is
    its face on the front of it."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.child_says import say
    mesh, V, C = got
    say("measuring", "Measuring the size of every cell")
    if flat is None:
        H = CS.of_cells(mesh, V, CM.kind_of_cells(mesh))
    else:
        _at, area = CM._faces(mesh)
        big = np.linalg.norm(area, axis=1)
        front = np.flatnonzero((np.abs(area[:, flat]) > 0.9 * big) & (np.arange(len(big)) >= len(mesh["neighbour"])))
        its = CS.of_faces(mesh["points"], mesh["verts"], mesh["start"][front], mesh["size"][front], big[front])
        own = mesh["owner"][front]
        H = np.bincount(own, its, len(V)) / np.maximum(np.bincount(own, minlength=len(V)), 1)
    return {"VC": (np.asarray(C, float) * 1e3).astype(np.float32), "VH": (H * 1e3).astype(np.float32),
            "VW": (np.abs(np.asarray(V, float)) * 1e9).astype(np.float32)}


def _highest(vals: np.ndarray, n: int) -> np.ndarray:
    """The rows of the `n` highest, highest first; equal ones in the mesh's own order. (All 20 million were put in order for 60.)"""
    some = np.arange(len(vals)) if len(vals) <= n else np.flatnonzero(vals >= np.partition(vals, len(vals) - n)[len(vals) - n])
    return some[np.argsort(-vals[some], kind="stable")][:n]


def past_limits(non_ortho: np.ndarray, skewness: np.ndarray, volume: np.ndarray) -> np.ndarray:
    """Which cells checkMesh flags."""
    return (non_ortho > NON_ORTHO_LIMIT) | (skewness > SKEWNESS_LIMIT) | (np.asarray(volume, float) <= 0)


def worst(got: tuple[dict[str, Any], np.ndarray, np.ndarray], H: np.ndarray, kinds: tuple[str, ...] = KINDS,
          held: dict[str, np.ndarray] | None = None) -> dict[str, Any]:
    """THE WORST CELLS of a flow mesh, whatever made it, so Opus can look at them, fix them where they are and say where they
    are (Areen, 16 Dec: the AI decides what to look at - bad cells, bad areas): the cells with the highest
    non-orthogonality and skewness (checkMesh's measures, engines/cfd_cell_measures), each with its centre (mm), its kind
    and its size (`H`, mm), and how many pass checkMesh's flags. `held` gets the centre, size and measures of every one that does
    (BC, BH, BQ_..: engineer/finished_spot)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    mesh, V, C = got
    meas, kind = CM._measure(mesh, (V, C), only=("non_orthogonality", "skewness")), CM.kind_of_cells(mesh)
    no, sk = np.asarray(meas["non_orthogonality"], float), np.asarray(meas["skewness"], float)
    at = np.asarray(C, float) * 1e3
    bad = past_limits(no, sk, V)
    if held is not None:
        held.update(BC=at[bad].astype(np.float32), BH=np.asarray(H, float)[bad].astype(np.float32),
                    BQ_non_ortho_deg=no[bad].astype(np.float32), BQ_skewness=sk[bad].astype(np.float32))

    def rows(vals: np.ndarray, other: np.ndarray, name: str, other_name: str) -> list[dict[str, Any]]:
        return [{"at_mm": [round(float(x), 4) for x in at[i]], name: round(float(vals[i]), 3),
                 other_name: round(float(other[i]), 3), "kind": kinds[int(kind[i])],
                 "size_mm": round(float(H[i]), 5)} for i in _highest(vals, LISTED)]
    return {"cfd": True, "bad_cells": int(bad.sum()), "metric": "checkMesh's non-orthogonality (degrees) and skewness, per cell; worst first",
            "max_non_ortho_by_kind": {n: round(float(no[kind == k].max()), 2) for k, n in enumerate(kinds) if (kind == k).any()},
            "over_65_deg": int((no > 65.0).sum()), "over_70_deg": int((no > NON_ORTHO_LIMIT).sum()),
            "skew_over_4": int((sk > SKEWNESS_LIMIT).sum()),
            "worst": rows(no, sk, "non_ortho_deg", "skewness"), "worst_skewness": rows(sk, no, "skewness", "non_ortho_deg")}


def onto(facts: dict[str, Any], held: dict[str, np.ndarray], case: Path, *, flat: int | None = None) -> None:
    """The cells of `case` with a build's facts (`fluid`: their sizes; `bad_elements`: the worst of them) and arrays; nothing
    when they cannot be read."""
    got = read(case)
    if got is None:
        return
    try:
        its = arrays(got, flat=flat)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - as above
        logger.warning("the cells of %s were not sized", case, exc_info=True)
        return
    held.update(its)
    facts["fluid"] = CS.spread(its["VH"], its["VW"])
    try:
        facts["bad_elements"] = worst(got, its["VH"], held=held)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - as above
        logger.warning("the worst cells of %s were not found", case, exc_info=True)


__all__ = ["arrays", "onto", "read", "worst"]
