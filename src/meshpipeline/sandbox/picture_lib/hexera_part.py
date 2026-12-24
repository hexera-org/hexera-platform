"""MEASURES OF THE PART FOR OPUS'S OWN SCRIPT, on every step (sandbox/picture_child puts them in the script's room): which points
are in the metal, where the middle of the wall is, and the nearest places on the part. 22 Dec, the first seven scripts of real Opus: one asked the CAD kernel point by
point for 20 minutes and was ended, one drew a surface 0.9 mm off the middle of a 3 mm wall, two moved nodes by a thickness read off
the drawing. Thousands of points a second here, on the part's own surface as triangles, closer to it than 1/10,000 of the part."""
from __future__ import annotations

import os
from typing import Any

import numpy as np

#: how far the triangles may stand off the CAD, and how near two places are one, as shares of the part across
OFF, ONE = 1e-4, 1e-6


def _of_shape(path: str) -> np.ndarray:
    """The triangles (n, 3, 3) of a CAD file, each seen from outside its solid."""
    from occ_box import incremental_mesh  # (cad/occ_box, copied beside this file: picture_jail.LIB_FILES)
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    kind = os.path.splitext(path)[1].lower()
    if kind == ".brep":
        shape = TopoDS_Shape()
        BRepTools.Read_s(shape, path, BRep_Builder())
    else:
        from OCP.STEPControl import STEPControl_Reader
        read = STEPControl_Reader()
        read.ReadFile(path)
        read.TransferRoots()
        shape = read.OneShape()
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    incremental_mesh(shape, OFF * float(np.sqrt(box.SquareExtent())), 0.2)
    out, faces = [], TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face, at = TopoDS.Face_s(faces.Current()), TopLoc_Location()
        faces.Next()
        tri = BRep_Tool.Triangulation_s(face, at)
        if tri is None:
            continue
        to = at.Transformation()
        P = np.array([[p.X(), p.Y(), p.Z()] for p in (tri.Node(i).Transformed(to) for i in range(1, tri.NbNodes() + 1))])
        T = np.array([tri.Triangle(i).Get() for i in range(1, tri.NbTriangles() + 1)]) - 1
        out.append(P[T[:, ::-1] if face.Orientation() == TopAbs_REVERSED else T])
    return np.concatenate(out) if out else np.zeros((0, 3, 3))


def _of_stl(path: str) -> np.ndarray:
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkIOGeometry import vtkSTLReader
    read = vtkSTLReader()
    read.SetFileName(path)
    read.Update()
    got = read.GetOutput()
    return vtk_to_numpy(got.GetPoints().GetData()).astype(float)[vtk_to_numpy(got.GetPolys().GetConnectivityArray()).reshape(-1, 3)]


class Part:
    """The part as its script reads it (read at the first question)."""

    def __init__(self, path: str | None, to_mm: float = 1.0, triangles: np.ndarray | None = None):
        self.path, self.to_mm, self.given = path, float(to_mm), triangles
        self.dist: Any = None

    def _open(self) -> None:
        from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
        from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkStaticCellLocator
        from vtkmodules.vtkFiltersCore import vtkImplicitPolyDataDistance
        if self.dist is not None:
            return
        X = self.given
        if X is None:
            if not self.path:
                raise ValueError("inside, wall and on_part need the part, and this step has no file of it")
            X = (_of_stl if self.path.lower().endswith(".stl") else _of_shape)(self.path) * self.to_mm
        if not len(X):
            raise ValueError("inside, wall and on_part found no surface in the part's file")
        self.across = float(np.linalg.norm(np.ptp(X.reshape(-1, 3), axis=0)))
        near = self.across * ONE
        _u, first, at = np.unique(np.round(X.reshape(-1, 3) / near).astype(np.int64), axis=0, return_index=True, return_inverse=True)
        P, T = X.reshape(-1, 3)[first], np.asarray(at).reshape(-1, 3).astype(np.int64)
        T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 2] != T[:, 0])]
        for _turn in range(2):
            nodes, cells, skin = vtkPoints(), vtkCellArray(), vtkPolyData()
            nodes.SetDataTypeToDouble()
            nodes.SetData(numpy_to_vtk(P, deep=True))
            cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(T) + 1, 3, dtype=np.int64), deep=True),
                          numpy_to_vtkIdTypeArray(T.ravel(), deep=True))
            skin.SetPoints(nodes)
            skin.SetPolys(cells)
            dist: Any = vtkImplicitPolyDataDistance()
            dist.SetInput(skin)
            if dist.EvaluateFunction((P.max(axis=0) + self.across).tolist()) > 0:
                break
            T = T[:, ::-1].copy()               # (triangles that look inwards)
        n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        size = np.linalg.norm(n, axis=1, keepdims=True)
        self.normal = n / np.where(size > 0, size, 1.0)
        self.ray: Any = vtkStaticCellLocator()
        self.ray.SetDataSet(skin)
        self.ray.BuildLocator()
        self.dist, self.skin, self.points, self.cells = dist, skin, vtkPoints(), vtkIdList()

    def depth(self, points: Any) -> np.ndarray:
        """How deep in the metal each point is, mm; below 0 outside it."""
        from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
        from vtkmodules.vtkCommonCore import vtkDoubleArray
        self._open()
        X = np.ascontiguousarray(np.asarray(points, float).reshape(-1, 3))
        out = vtkDoubleArray()
        self.dist.FunctionValue(numpy_to_vtk(X, deep=True), out)
        return -vtk_to_numpy(out).astype(float).reshape(-1)

    def inside(self, points: Any) -> np.ndarray:
        """Which of these points (n, 3), mm, are in the metal."""
        return self.depth(points) > 0

    def on_part(self, points: Any) -> tuple[np.ndarray, np.ndarray]:
        """(the nearest place on the part's own surface to each point (n, 3), how far it is (n)), mm. The CAD kernel's own nearest
        point is on the surface a face was cut from, which goes on past the face's edges."""
        from vtkmodules import vtkCommonCore
        ref: Any = vtkCommonCore.reference
        self._open()
        X = np.asarray(points, float).reshape(-1, 3)
        at, q, cell, sub, d2 = np.empty(X.shape), [0.0] * 3, ref(0), ref(0), ref(0.0)
        for i, p in enumerate(X.tolist()):
            self.ray.FindClosestPoint(p, q, cell, sub, d2)
            at[i] = q
        return at, np.linalg.norm(at - X, axis=1)

    def _next(self, p: np.ndarray, d: np.ndarray) -> float:
        """How far the metal goes on from p along d: to the first skin that is left there (nan: none). A skin that is entered, or
        that lies along d (an end face seen on edge), ends no wall."""
        self.points.Reset()
        self.cells.Reset()
        self.ray.IntersectWithLine((p - d * self.across * ONE).tolist(), (p + d * 2 * self.across).tolist(), self.across * ONE * 10,
                                   self.points, self.cells)
        n = self.cells.GetNumberOfIds()
        far = [float((np.asarray(self.points.GetPoint(k)) - p) @ d) for k in range(n)
               if float(self.normal[self.cells.GetId(k)] @ d) > 1e-3]
        return min((x for x in far if x > self.across * ONE), default=float("nan"))

    def wall(self, points: Any, along: Any = None) -> tuple[np.ndarray, np.ndarray]:
        """(the middle of the wall at each point (n, 3), its thickness (n)), mm: points in the metal or on its skin, across the wall
        from the skin nearest each, or along the directions given (n, 3). nan where there is no wall."""
        from vtkmodules import vtkCommonCore
        ref: Any = vtkCommonCore.reference
        self._open()
        X = np.asarray(points, float).reshape(-1, 3)
        N = None if along is None else np.broadcast_to(np.asarray(along, float).reshape(-1, 3), X.shape)
        mid, thick, near = np.full(X.shape, np.nan), np.full(len(X), np.nan), 3 * OFF * self.across
        deep = self.depth(X)
        for i, p in enumerate(X):
            q, cell, sub = [0.0] * 3, ref(0), ref(0)
            d2: Any = ref(0.0)
            self.ray.FindClosestPoint(p.tolist(), q, cell, sub, d2)
            skin, off = np.asarray(q), float(np.sqrt(d2.get()))
            if deep[i] < 0 and off > near:
                continue
            on = off <= near
            if N is None:
                d = -self.normal[int(cell.get())] if on else (p - skin) / off
            else:
                d = N[i] / max(float(np.linalg.norm(N[i])), 1e-300)
            if N is not None and not on:
                ahead, behind = self._next(p, d), self._next(p, -d)
                mid[i], thick[i] = p + d * (ahead - behind) / 2, ahead + behind
                continue
            # from the skin, along the way that runs through metal; both do for a point on the wall's rim, and the wall is the two together
            runs = [(way, across) for way in ((d, -d) if N is not None else (d,)) for across in (self._next(skin, way),)
                    if np.isfinite(across) and self.dist.EvaluateFunction((skin + way * across / 2).tolist()) < near]
            if runs:
                mid[i], thick[i] = skin + sum(way * across for way, across in runs) / 2, sum(across for _, across in runs)
        return mid, thick


def of_room(room: dict[str, Any]) -> dict[str, Any]:
    """The names a script finds in its room."""
    tri = room.pop("_SKIN", None)
    part = Part(room.get("PART"), float(room.get("PART_TO_MM") or 1.0), tri)
    return {"inside": part.inside, "wall": part.wall, "on_part": part.on_part}
