# Responsibility: the nearest place on a surface of triangles, exact whatever their shapes.
# Owns: nearest (each point's distance and its triangle).
# Boundaries: geometry only; no file, no gmsh.
# Collaborates with: engineer/cad_gap.py (the gap to the CAD), engines/snappy/stages.py (which CAD face a wall face is on).
from __future__ import annotations

from typing import Any

import numpy as np


def nearest(points: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each point's distance to the nearest place on the triangles (m, 3, 3) and which triangle that is, exact whatever
    their shapes: a CAD kernel's triangles are long strips beside tiny ones, so the triangle nearest a point is often
    not among those whose centres are."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    from vtkmodules.vtkCommonCore import reference as ref
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkGenericCell, vtkPolyData, vtkStaticCellLocator

    X, at = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
    T = at.reshape(-1, 3).astype(np.int64)
    nodes, cells, surface = vtkPoints(), vtkCellArray(), vtkPolyData()
    nodes.SetDataTypeToDouble()
    nodes.SetData(numpy_to_vtk(X, deep=True))
    cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(T) + 1, 3, dtype=np.int64), deep=True),
                  numpy_to_vtkIdTypeArray(T.ravel(), deep=True))
    surface.SetPoints(nodes)
    surface.SetPolys(cells)
    find: Any = vtkStaticCellLocator()
    find.SetDataSet(surface)
    find.BuildLocator()
    # (a corner is on six triangles, an edge middle on two: each place is measured once)
    places, back = np.unique(points, axis=0, return_inverse=True)
    near, cell = [0.0, 0.0, 0.0], vtkGenericCell()
    cid: Any = ref(0)
    sub: Any = ref(0)
    d2: Any = ref(0.0)
    out, which = np.empty(len(places)), np.empty(len(places), np.int64)
    for k, p in enumerate(places.tolist()):
        find.FindClosestPoint(p, near, cell, cid, sub, d2)
        out[k], which[k] = float(d2), int(cid)
    back = back.reshape(-1)
    return np.sqrt(out)[back], which[back]


__all__ = ["nearest"]
