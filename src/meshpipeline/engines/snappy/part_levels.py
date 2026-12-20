# Responsibility: The flow route's labelled surface of a staged upload's named parts, as cad/part_words reads it, and the consumer name and purpose the parts checklist asks under (application/part_matches, its CFD route).
# Boundaries: pure - turns named solids into a labelled surface; reads no words and writes nothing. The per-part snappyHexMesh levels the old rules route made from the notes (PLAN-cfd-4) are gone: on a 3D flow part Opus sizes the mesh (engineer/routes/foam_cfd).
# Collaborates with: application/geometry_check.py (the parts kept for the checklist), application/part_matches.py (the consumer it asks under), cad/part_words.py (the labelled-surface shape).
from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace

CONSUMER = "snappy_part_levels"
PURPOSE = "CFD: a snappyHexMesh flow mesh around and through the parts (cells cut from a background grid)"


def surface_of(solids: Mapping[str, list]) -> tuple[SimpleNamespace, dict, dict]:
    """The staged surface's named solids (metres) as the labelled surface part_words reads (millimetres): Part_k is
    the k-th solid in the file's order, named by the solid. Returns (surface, record, {Part_k: solid name})."""
    import numpy as np

    xyz, tris, label, names, by_id, bases = [], [], [], [], {}, []
    base = 0
    for k, (name, tri) in enumerate(((n, t) for n, t in solids.items() if t), start=1):
        pts = np.asarray(tri, dtype=float).reshape(-1, 3) * 1000.0
        xyz.append(pts)
        tris.append(np.arange(base, base + len(pts)).reshape(-1, 3))
        label.append(np.full(len(pts) // 3, k - 1, dtype=np.int64))
        names.append(f"Part_{k}_Face_1")
        by_id[f"Part_{k}"] = str(name)
        bases.append({"id": f"Part_{k}", "name": str(name)})
        base += len(pts)
    if not xyz:
        return SimpleNamespace(xyz=np.zeros((0, 3)), tris=np.zeros((0, 3), dtype=np.int64),
                               label=np.zeros(0, dtype=np.int64), names=[]), {"part_bases": []}, {}
    surface = SimpleNamespace(xyz=np.vstack(xyz), tris=np.vstack(tris), label=np.concatenate(label), names=names)
    return surface, {"part_bases": bases}, by_id


__all__ = ["CONSUMER", "PURPOSE", "surface_of"]
