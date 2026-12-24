# Responsibility: THE PART DRAWN BY THE CAD KERNEL UNDER GMSH'S OWN NUMBERS: the triangles its facts, pictures and picks stand on,
#                 which triangle of a face lies at each of its edges, and which way each face looks out of its part.
# Boundaries: draws and matches, measures nothing and decides nothing. It makes no mesh: a mesh small enough for the smallest
#             rounding, over the whole part, grows with the square of the part's size over that rounding. Lengths are the
#             model's.
# Collaborates with: engineer/gmsh_facts.py (scene_facts reads the part on this), engines/true_drawing.py (the kernel's
#                    triangles held to the faces, and cut evenly).
from __future__ import annotations

import functools
import logging
import math
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from meshpipeline.cad.fork_map import shared
from meshpipeline.engines.true_drawing import cross

logger = logging.getLogger(__name__)

#: how far a triangle may stand off its face (share of the part's diagonal), how much of a turn one spans (a sixteenth), and
#: how long a side is at most, about (share of the diagonal: a flat face has places to look at in its middle too)
SAG, TURN, LONG = 1e-3, 2.0 * math.pi / 16.0, 1.0 / 30.0
#: a face is known again by places on it and its edges, all read off the same surface twice: within this share of the diagonal
SAME = 1e-5
#: the faces one core draws at a time: some hundredths of a second
FACES = 16
#: a face of less area than this share of the diagonal, squared, is a line: it is not drawn
NO_AREA = 1e-6


@functools.cache
def _kernel() -> SimpleNamespace:
    """The kernel's own classes that are asked for at every place measured: an import inside each question took more of the time than
    the question. (Not at the top: a triangle file has no use for them.)"""
    from OCP import gp
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.IntCurvesFace import IntCurvesFace_Intersector
    from OCP.TopAbs import TopAbs_OUT
    return SimpleNamespace(gp=gp, Surface=BRepAdaptor_Surface, Border=BRepTopAdaptor_FClass2d, Rays=IntCurvesFace_Intersector, OUT=TopAbs_OUT)


@dataclass
class Drawing:
    """`X` nodes, `T` triangles, `F` the face of each. A pair is (edge, face): `beside` its triangle at the edge's middle and the
    two nodes of the side that lies on the edge, `ends` its nodes at the edge's two ends in the edge's own direction, `rim` the
    face's own normal at the edge's middle, as its surface runs, and the way the face leaves the edge there (none where the CAD
    gives none). `out`: for (part, face), 1.0 when the face's triangles are wound to look out of the part, -1.0 when into it. `room`: how far each face's
    triangles may stand off it or reach past its border (0 for a flat one with straight edges), `cad`: the kernel's own face; neither for a triangle file, whose triangles are the part."""

    X: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    T: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), dtype=np.int64))
    F: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    beside: dict[tuple[int, int], tuple[int, int, int]] = field(default_factory=dict)
    ends: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    rim: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    out: dict[tuple[int, int], float] = field(default_factory=dict)
    room: dict[int, float] = field(default_factory=dict)
    cad: dict[int, Any] = field(default_factory=dict)
    #: the kernel's own triangles, before any was halved: their nodes, the places of these on the face, and which one each of
    #: `T` is of
    corners: np.ndarray = field(default_factory=lambda: np.zeros((0, 3), dtype=np.int64))
    places: np.ndarray = field(default_factory=lambda: np.zeros((0, 3, 2)))
    of: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    _lines: dict[int, Any] = field(default_factory=dict, repr=False)
    _faces: dict[int, Any] = field(default_factory=dict, repr=False)
    _borders: dict[int, Any] = field(default_factory=dict, repr=False)

    def on(self, rows: np.ndarray, at: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The places on the CAD's own faces behind places `at` on the triangles `rows`, and the faces' normals there, as their
        surfaces run. NaN where the CAD gives none (the tip of a cone, a face of a triangle file). A triangle beside a curved edge
        reaches past it: a place there that is not on the face is the next one of `rows` that is."""
        from OCP.gp import gp_Pnt, gp_Vec
        if not len(self.of):
            return np.full((len(rows), 3), np.nan), np.full((len(rows), 3), np.nan)
        rows = np.asarray(rows)
        uv = self._on_the_face(self.F[rows], self._places(rows, np.asarray(at, dtype=float)))
        place, du, dv = (np.full((len(rows), 3), np.nan) for _ in range(3))
        p, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
        for i, (s, (u, v)) in enumerate(zip(self.F[rows].tolist(), uv.tolist(), strict=True)):
            if s in self.cad and math.isfinite(u) and math.isfinite(v):
                self.surface(s).D1(u, v, p, d1, d2)
                place[i], du[i], dv[i] = p.Coord(), d1.Coord(), d2.Coord()
        out = cross(du, dv)
        long = np.linalg.norm(out, axis=1, keepdims=True)
        out = out / np.where(long > 0, long, np.nan)
        return np.where(np.isnan(out), np.nan, place), out

    def crossed(self, t: int, at: np.ndarray, way: np.ndarray) -> bool:
        """Whether a line that meets triangle `t` at `at` crosses the CAD's face there: beside a curved edge a triangle reaches past
        its face, and a line that runs along a face (less steep than 30 degrees) may meet its triangles and never the face."""
        gp_Pnt, gp_Vec = _kernel().gp.gp_Pnt, _kernel().gp.gp_Vec
        s, uv = int(self.F[t]), self._places(np.array([t]), at[None])
        if not np.isfinite(uv).all() or self._outside(s, uv)[0]:
            return False
        p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        self.surface(s).D1(float(uv[0, 0]), float(uv[0, 1]), p, du, dv)
        n = cross(du.Coord(), dv.Coord())
        return abs(float(n @ way)) >= 0.5 * float(np.linalg.norm(n)) > 0.0

    def _places(self, rows: np.ndarray, at: np.ndarray) -> np.ndarray:
        """Where on their faces the places `at` on the triangles `rows` are, by the corners' own."""
        a, b, c = np.moveaxis(self.X[self.corners[self.of[rows]]], 1, 0)
        n = cross(b - a, c - a)
        w = np.stack([np.einsum("ij,ij->i", cross(q - p, at - p), n) for p, q in ((b, c), (c, a), (a, b))], axis=1).clip(0.0)
        total = w.sum(axis=1, keepdims=True)
        return np.einsum("ij,ijk->ik", np.where(total > 0, w, 1.0) / np.where(total > 0, total, 3.0), self.places[self.of[rows]])

    def _outside(self, face: int, uv: np.ndarray) -> np.ndarray:
        k = _kernel()
        if face not in self._borders:
            self._borders[face] = k.Border(self.cad[face], 1e-7)
        return np.array([self._borders[face].Perform(k.gp.gp_Pnt2d(u, v), True) == k.OUT for u, v in uv.tolist()])

    def _on_the_face(self, F: np.ndarray, uv: np.ndarray) -> np.ndarray:
        """`uv` with those outside their face moved to the next on it, or to a place inside it when none is."""
        from OCP.BOPTools import BOPTools_AlgoTools3D
        from OCP.gp import gp_Pnt, gp_Pnt2d
        from OCP.IntTools import IntTools_Context
        for s, own in rows_of(F).items():
            if s not in self.cad or not np.isfinite(uv[own]).all():
                continue
            out = self._outside(s, uv[own])
            if not out.any():
                continue
            if not out.all():
                good = np.flatnonzero(~out)
                uv[own[out]] = uv[own[good[np.searchsorted(good, np.flatnonzero(out)) % len(good)]]]
                continue
            within = gp_Pnt2d()
            if BOPTools_AlgoTools3D.PointInFace_s(self.cad[s], gp_Pnt(), within, IntTools_Context()) == 0:
                uv[own] = within.X(), within.Y()
        return uv

    def surface(self, face: int) -> Any:
        """The kernel's surface of a face, where the face stands."""
        if face not in self._faces:
            self._faces[face] = _kernel().Surface(self.cad[face])
        return self._faces[face]

    def meets(self, face: int, at: np.ndarray, way: np.ndarray, near: float, far: float) -> float | None:
        """How far from `at` along `way` the CAD's own face is first met, between `near` and `far`; None where it is not, and where the
        kernel cannot follow a line to this face: the drawing's own word stands there (one such face among 2,584 ended the whole
        measuring of its part)."""
        k = _kernel()
        if face not in self._lines:
            self._lines[face] = k.Rays(self.cad[face], 1e-7)
        look = self._lines[face]
        line = k.gp.gp_Lin(k.gp.gp_Pnt(*map(float, at)), k.gp.gp_Dir(*map(float, way)))
        try:
            look.Perform(line, near, far)
        except Exception:  # noqa: BLE001 - one face, one line
            return None
        met = [look.WParameter(i) for i in range(1, look.NbPnt() + 1)] if look.IsDone() else []
        return min(met) if met else None


def rows_of(F: np.ndarray) -> dict[int, np.ndarray]:
    """The triangles of each face, by one sort."""
    if not len(F):
        return {}
    order = np.argsort(F, kind="stable")
    tags, start = np.unique(F[order], return_index=True)
    return {int(s): rows for s, rows in zip(tags, np.split(order, start[1:]), strict=True)}


# ------------------------------------------------------------------------------------------- the same faces, known again
@dataclass
class Known:
    shape: Any
    faces: dict[int, Any]                               # gmsh's number: the kernel's face
    bodies: dict[int, Any]                              # gmsh's number: the kernel's body
    parts: dict[int, dict[int, float]]                  # gmsh's body: its faces, and which way each one's triangles look

    def take(self, v: int, body: Any, faces: Iterable[tuple[int, Any]]) -> None:
        """`body` is gmsh's `v`, with these faces as they are turned in it (a face's triangles are wound as `faces` has it)."""
        self.bodies[v] = body
        for s, face in faces:
            self.parts[v][s] = 1.0 if self.faces.setdefault(s, face).Orientation() == face.Orientation() else -1.0


#: where an edge is looked at (share of its own length in its own parameter; its end tells its direction)
_AT = np.array([0.25, 0.5, 1.0])


def _pairs(want: np.ndarray, have: np.ndarray, near: float) -> np.ndarray:
    """For each row of `want` the row of `have` at the same place, each taken once; -1 where none is within `near`."""
    from scipy.spatial import cKDTree
    got = np.full(len(want), -1, dtype=np.int64)
    if not len(want) or not len(have):
        return got
    far, rows = cKDTree(have).query(want, k=min(4, len(have)))
    far, rows = far.reshape(len(want), -1), rows.reshape(len(want), -1)
    taken: set[int] = set()
    for i in np.argsort(far[:, 0], kind="stable"):
        for d, r in zip(far[i], rows[i], strict=True):
            if d <= near and int(r) not in taken:
                got[i] = r
                taken.add(int(r))
                break
    return got


def _index(shape: Any, kind: Any) -> Any:
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    found = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, found)
    return found


def _read_back(gmsh) -> Any:
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape
    shape = TopoDS_Shape()
    with tempfile.TemporaryDirectory(prefix="gmsh_drawn_") as tmp:
        path = Path(tmp) / "model.brep"
        gmsh.write(str(path))
        if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
            raise RuntimeError("the CAD kernel could not read the model back")
    return shape


def known(gmsh, diag: float) -> Known:
    """The model as the CAD kernel reads it back from gmsh, its bodies and faces under gmsh's numbers. gmsh writes the bodies in
    the order of their numbers and tells a body's faces in the order the kernel finds them, so each is known by its place in the
    row, and by the middle of its surface being the same. What that leaves open is looked for by where it stands (_by_place)."""
    from OCP.TopAbs import TopAbs_FACE, TopAbs_INTERNAL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Iterator

    shape, model, near = _read_back(gmsh), gmsh.model, SAME * diag
    of = {int(v): [int(s) for s in model.getAdjacencies(3, v)[1]] for _d, v in sorted(model.getEntities(3))}
    got = Known(shape, {}, {}, {v: {} for v in of})
    solids, child = [], TopoDS_Iterator(shape)
    while child.More():
        if child.Value().ShapeType() == TopAbs_SOLID:
            solids.append(child.Value())
        child.Next()
    middle: dict[int, np.ndarray] = {}
    for (v, ours), solid in zip(of.items(), solids, strict=False) if len(solids) == len(of) else ():
        theirs, at = [], TopExp_Explorer(solid, TopAbs_FACE)
        while at.More():
            if at.Current().Orientation() != TopAbs_INTERNAL:
                theirs.append(TopoDS.Face_s(at.Current()))
            at.Next()
        if len(theirs) != len(ours):
            continue
        for s in ours:
            if s not in middle:
                middle[s] = _surface_middle(gmsh, s)
        if all(np.linalg.norm(middle[s] - _face_middle(f)) <= near for s, f in zip(ours, theirs, strict=True)):
            got.take(v, solid, zip(ours, theirs, strict=True))
    if len(got.bodies) < len(of) or len(got.faces) < len(model.getEntities(2)):
        _by_place(gmsh, got, of, near)
    return got


def _surface_middle(gmsh, s: int) -> np.ndarray:
    lo, hi = gmsh.model.getParametrizationBounds(2, s)
    return np.asarray(gmsh.model.getValue(2, s, [0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1])]))


def _face_middle(face: Any) -> np.ndarray:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.ShapeAnalysis import ShapeAnalysis
    ulo, uhi, vlo, vhi = ShapeAnalysis.GetFaceUVBounds_s(face)
    return np.array(BRepAdaptor_Surface(face, False).Value(0.5 * (ulo + uhi), 0.5 * (vlo + vhi)).Coord())


def _by_place(gmsh, got: Known, of: dict[int, list[int]], near: float) -> None:
    """The bodies and faces the order did not tell, by where they stand: a face by the middle of its surface and of its edges, a
    body by those of its faces. A face is looked for in its own body only, two bodies left apart having their touching faces twice
    at one place, and among all that are left when it is not there."""
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    model, every, solids = gmsh.model, _index(got.shape, TopAbs_FACE), _index(got.shape, TopAbs_SOLID)
    taken = {every.FindIndex(f) for f in got.faces.values()}
    held = {solids.FindIndex(b) for b in got.bodies.values()}
    curves: dict[int, np.ndarray] = {}

    def spot(middle: np.ndarray, lines: list[np.ndarray]) -> np.ndarray:
        """That of a face: of its surface, and of its edges that go anywhere (at the pole of a ball one does not)."""
        rim = [x[3:6] for x in lines if np.ptp(x.reshape(-1, 3), axis=0).max() > near]
        return np.concatenate([middle, np.mean(rim, axis=0) if rim else middle])

    @functools.cache
    def ours(s: int) -> np.ndarray:
        own = {int(c) for c in model.getAdjacencies(2, s)[1]}       # (a seam is there twice)
        curves.update({c: _on_curve(gmsh, c) for c in own if c not in curves})
        return spot(_surface_middle(gmsh, s), [curves[c] for c in own])

    @functools.cache
    def theirs(i: int) -> np.ndarray:
        face = TopoDS.Face_s(every.FindKey(i))
        return spot(_face_middle(face), [_on_edge(e) for e in _edges_of(face)])

    def alike(want: list[int], have: list[int]) -> list[tuple[int, int]]:
        rows = _pairs(np.array([ours(s) for s in want]).reshape(-1, 6), np.array([theirs(i) for i in have]).reshape(-1, 6), near)
        return [(s, have[int(r)]) for s, r in zip(want, rows, strict=True) if r >= 0]
    left = [v for v in of if v not in got.bodies]
    turned: dict[int, dict[int, Any]] = {}                          # (of each of the kernel's bodies: its faces as it has them)
    for b in range(1, solids.Extent() + 1):
        at = TopExp_Explorer(solids.FindKey(b), TopAbs_FACE)
        while b not in held and at.More():
            turned.setdefault(b, {})[every.FindIndex(at.Current())] = TopoDS.Face_s(at.Current())
            at.Next()
    own = list(turned)
    rows = _pairs(np.array([np.mean([ours(s) for s in of[v]] or [np.full(6, np.inf)], axis=0) for v in left]).reshape(-1, 6),
                  np.array([np.mean([theirs(i) for i in turned[b]], axis=0) for b in own]).reshape(-1, 6), near)
    for v, r in zip(left, rows, strict=True):
        if r >= 0:
            faces = turned[own[int(r)]]
            pairs = alike(of[v], list(faces))
            taken |= {i for _s, i in pairs}
            got.take(v, solids.FindKey(own[int(r)]), [(s, faces[i]) for s, i in pairs])
    rest = [int(s) for _d, s in model.getEntities(2) if int(s) not in got.faces]
    for s, i in alike(rest, [i for i in range(1, every.Extent() + 1) if i not in taken]):
        got.faces[s] = TopoDS.Face_s(every.FindKey(i))


def _on_curve(gmsh, c: int) -> np.ndarray:
    lo, hi = gmsh.model.getParametrizationBounds(1, c)
    return np.asarray(gmsh.model.getValue(1, c, lo[0] + _AT * (hi[0] - lo[0])))


def _on_edge(edge: Any) -> np.ndarray:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    at = BRepAdaptor_Curve(edge)
    lo, hi = at.FirstParameter(), at.LastParameter()
    return np.array([at.Value(float(t)).Coord() for t in lo + _AT * (hi - lo)]).ravel()


def _straight(edge: Any) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line
    return BRepAdaptor_Curve(edge).GetType() == GeomAbs_Line


def _edges_of(face: Any) -> list[Any]:
    """The face's edges with a length, each once."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS
    found = _index(face, TopAbs_EDGE)
    edges = [TopoDS.Edge_s(found.FindKey(i)) for i in range(1, found.Extent() + 1)]
    return [e for e in edges if not BRep_Tool.Degenerated_s(e)]


# ------------------------------------------------------------------------------------------------------- the drawing
def begin(gmsh, diag: float) -> Known:
    """The CAD model in gmsh as the kernel's own shape, drawn by the kernel once, on all cores (a second or so where the rest of
    `draw` takes ten: what is asked of it is asked face by face)."""
    from meshpipeline.engines import true_drawing as TD
    found = known(gmsh, diag)
    TD.draw(found.shape, SAG * diag, TURN)
    return found


def boxes(found: Known) -> dict[int, list[float]]:
    """The box of each drawn face, by its triangles. The kernel's envelope of a face goes round its surface's control points: a
    wheel of 624 mm was told as 592 by 473."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopLoc import TopLoc_Location
    out = {}
    for s, face in found.faces.items():
        drawn = BRep_Tool.Triangulation_s(face, TopLoc_Location())
        if drawn is not None and drawn.NbTriangles():
            box = Bnd_Box()
            BRepBndLib.Add_s(face, box, True)
            box.SetGap(0.0)
            out[s] = [float(x) for x in box.Get()]
    return out


def size_of(shape: Any, dim: int) -> tuple[float, list[float]]:
    """The area of a face (`dim` 2) or the volume of a body (3) and its middle, by one integral over its surfaces: gmsh, asked for the
    one and for the other, makes the same integral twice, and on a free-form part it is most of what the basics take."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    got = GProp_GProps()
    (BRepGProp.SurfaceProperties_s if dim == 2 else BRepGProp.VolumeProperties_s)(shape, got)
    return float(got.Mass()), list(got.CentreOfMass().Coord())


def volumes(bodies: dict[int, Any]) -> dict[int, tuple[float, list[float]]]:
    """Each body's volume and middle, as `size_of` gives them: the kernel's integral over each face, about the mean of the body's
    corners as the kernel takes it, and their sum. Face by face it is made on every core there is, one large body as well as many."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp_Domain, BRepGProp_Face, BRepGProp_Vinert
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_EXTERNAL, TopAbs_FACE, TopAbs_INTERNAL, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad.fork_map import shared

    def inside(shape: Any, kind: Any) -> list[Any]:
        out, at = [], TopExp_Explorer(shape, kind)
        while at.More():
            out.append(at.Current())
            at.Next()
        return out

    def one(piece: tuple[Any, gp_Pnt]) -> tuple[float, tuple[float, float, float]]:
        face, about = BRepGProp_Face(), piece[1]
        face.Load(piece[0])
        got = BRepGProp_Vinert(face, BRepGProp_Domain(piece[0]), about)
        return float(got.Mass()), got.CentreOfMass().Coord()
    pieces, of = [], []
    for v, body in bodies.items():
        corners = [BRep_Tool.Pnt_s(TopoDS.Vertex_s(c)).Coord() for c in inside(body, TopAbs_VERTEX)]
        about = gp_Pnt(*np.mean(corners, axis=0).tolist()) if corners else gp_Pnt()
        for f in inside(body, TopAbs_FACE):
            if f.Orientation() not in (TopAbs_INTERNAL, TopAbs_EXTERNAL):
                pieces.append((TopoDS.Face_s(f), about))
                of.append(v)
    mass = dict.fromkeys(bodies, 0.0)
    moment = {v: np.zeros(3) for v in bodies}
    for v, (m, centre) in zip(of, shared(one, pieces, "volumes", FACES), strict=True):
        mass[v] += m
        moment[v] += m * np.asarray(centre)
    return {v: (m, (moment[v] / m).tolist()) if m else size_of(bodies[v], 3) for v, m in mass.items()}


def picture(found: Known) -> dict[str, np.ndarray]:
    """The part as the kernel drew it, to look at and to point at (a scene's X, T and F): two faces share no nodes yet, and nothing
    is measured on it."""
    from OCP.TopAbs import TopAbs_REVERSED

    from meshpipeline.engines import true_drawing as TD
    P, tris, owner, n = [], [], [], 0
    for s, face in found.faces.items():
        got = TD.as_drawn(face)
        if got is not None:
            p, t = got
            P.append(p)
            tris.append((t[:, ::-1] if face.Orientation() == TopAbs_REVERSED else t) + n)
            owner.append(np.full(len(t), s, dtype=np.int64))
            n += len(p)
    return {"X": np.vstack(P), "T": np.vstack(tris), "F": np.concatenate(owner)} if n else {}


def draw(gmsh, diag: float, found: Known | None = None) -> Drawing:
    """Every face with area of the CAD model in gmsh, drawn by the kernel once, on all cores: no triangle further off its face
    than SAG (true_drawing), two faces sharing the nodes of the edge they share, no side much longer than LONG. What lies nearer
    together than that is told by the faces themselves (`Drawing.meets`), not by a finer drawing. A face the kernel cannot draw at
    all is left out, and logged. `found`: what `begin` gave, when it was asked before."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_REVERSED

    from meshpipeline.engines import true_drawing as TD

    found = begin(gmsh, diag) if found is None else found
    every = _index(found.shape, TopAbs_EDGE)
    rows = list(found.faces.items())
    P, tris, owner, where, flats, n = [], [], [], [], [], 0
    lines: list[tuple[int, np.ndarray, Any, np.ndarray]] = []       # (gmsh's face, places on the edge, its rim there, the nodes along it)
    joined: list[np.ndarray] = []
    first: dict[int, np.ndarray] = {}
    for (s, face), got in zip(rows, shared(lambda row: _one_face(row[1], diag, every), rows, "drawn faces", FACES), strict=True):
        if got is None:
            continue
        p, uv, t, flat, border = got
        for edge, sides, places, rim in border:
            lines.append((s, places, rim, sides[0] + n))
            for nodes in sides:                         # (two at a seam, where the face meets itself)
                other = first.setdefault(edge, nodes + n)
                if len(other) == len(nodes):
                    joined.append(np.stack([other, nodes + n], axis=1))
        P.append(p)
        t = t[:, ::-1] if face.Orientation() == TopAbs_REVERSED else t
        tris.append(t + n)
        flats.append(flat)
        where.append(np.full((len(t), 3, 2), np.nan) if uv is None else uv[t])
        owner.append(np.full(len(t), s, dtype=np.int64))
        n += len(p)
    drawn = {int(o[0]): 0.0 if flat else SAG * diag for o, flat in zip(owner, flats, strict=True)}
    if missing := [f"F{s}" for _d, s in gmsh.model.getEntities(2) if int(s) not in drawn]:
        logger.warning("drawing: %d of %d faces were not drawn: %s", len(missing), len(missing) + len(drawn),
                       ", ".join(missing[:12]))
    if not n:
        return Drawing()
    X, T, F = np.vstack(P), np.vstack(tris), np.concatenate(owner)
    one = _one_node(n, joined)
    X, T = X[np.unique(one, return_index=True)[1]], one[T]
    whole = (T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])
    corners = T[whole]
    X, T, of, halves = TD.evened(X, corners, math.sqrt(2.0) * LONG * diag)     # (halved where that brings it nearer to LONG)
    F = F[whole][of]
    return Drawing(X, T, F, *_at_edges(gmsh, lines, one, T, F, halves, diag), _outward(found, X, T, F, SAG * diag),
                   drawn, found.faces, corners, np.concatenate(where)[whole], of)


def _one_face(face: Any, diag: float, every: Any) -> tuple[Any, ...] | None:
    """One face as `draw` takes it: (its nodes, their places on it, its triangles, whether it is flat with straight edges, its edges:
    (the number in `every`, the nodes along each of its sides, _on_edge, _on_rim)); None for one with no triangles, or no area."""
    from OCP.BRep import BRep_Tool

    from meshpipeline.engines import true_drawing as TD
    got = TD.on_face(face, SAG * diag)
    if got is None:
        return None
    p, uv, t, _stands = got
    if 0.5 * np.linalg.norm(cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]), axis=1).sum() <= (NO_AREA * diag) ** 2:
        return None
    flat = TD.evaluator(BRep_Tool.Surface_s(face)) is None and all(_straight(e) for e in _edges_of(face))
    return p, uv, t, flat, [(every.FindIndex(e), sides, _on_edge(e), _on_rim(e, face)) for e, *sides in _border(face)]


def _border(face: Any) -> list[tuple[Any, ...]]:
    """The face's edges, each with the nodes of the face's triangles along it, and those of its other side too where the face
    meets itself."""
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    where, out = TopLoc_Location(), []
    tri = BRep_Tool.Triangulation_s(face, where)

    def along(edge: Any) -> list[np.ndarray]:
        line = BRep_Tool.PolygonOnTriangulation_s(edge, tri, where)
        nodes = [] if line is None else [line.Node(k) - 1 for k in range(1, line.NbNodes() + 1)]
        return [np.array(nodes, dtype=np.int64)] if len(nodes) > 1 else []
    for edge in _edges_of(face):
        sides = along(edge)
        if sides and BRep_Tool.IsClosed_s(edge, tri, where):
            sides += along(TopoDS.Edge_s(edge.Reversed()))
        if sides:
            out.append((edge, *sides))
    return out


def _one_node(n: int, joined: list[np.ndarray]) -> np.ndarray:
    """The number of each of `n` nodes once the joined ones are one."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if not joined:
        return np.arange(n)
    a, b = np.vstack(joined).T
    links = coo_matrix((np.ones(len(a), dtype=np.int8), (a, b)), shape=(n, n))
    return connected_components(links, directed=False)[1].astype(np.int64)


def _outward(found: Known, X: np.ndarray, T: np.ndarray, F: np.ndarray, sag: float) -> dict[tuple[int, int], float]:
    """Which way each part's faces look, by (part, face): a part whose faces close round less than nothing is inside out. By its
    triangles, or where they hold no more than they may be off (a sliver thinner than that), by the CAD's own volume."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    if not len(T):
        return {}
    at = X - X.mean(axis=0)
    across = cross(at[T[:, 1]] - at[T[:, 0]], at[T[:, 2]] - at[T[:, 0]])
    held = dict(zip(*(a.tolist() for a in _summed(F, np.einsum("ij,ij->i", at[T[:, 0]], across) / 6.0)), strict=True))
    skin = dict(zip(*(a.tolist() for a in _summed(F, 0.5 * np.linalg.norm(across, axis=1))), strict=True))
    out = {}
    for v, faces in found.parts.items():
        volume = sum(w * held.get(s, 0.0) for s, w in faces.items())
        if abs(volume) <= sag * sum(skin.get(s, 0.0) for s in faces) and v in found.bodies:
            exact = GProp_GProps()
            BRepGProp.VolumeProperties_s(found.bodies[v], exact)
            volume = float(exact.Mass())
        way = -1.0 if volume < 0 else 1.0
        out.update({(v, s): w * way for s, w in faces.items() if s in held})
    return out


def _summed(F: np.ndarray, value: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    tags, back = np.unique(F, return_inverse=True)
    return tags, np.bincount(back.reshape(-1), weights=value, minlength=len(tags))


def _code(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (np.minimum(a, b) << 32) | np.maximum(a, b)


def _at_edges(gmsh, lines: list, one: np.ndarray, T: np.ndarray, F: np.ndarray, halves: list, diag: float
              ) -> tuple[dict[tuple[int, int], tuple[int, int, int]], dict[tuple[int, int], tuple[int, int]],
                         dict[tuple[int, int], tuple[np.ndarray, np.ndarray]]]:
    """(the triangle of each face at the middle of each of its edges with its side there, the edge's nodes at its ends, the face's
    normal at the middle and the way it leaves the edge), by gmsh's numbers."""
    place = {s: 10.0 * diag * k for k, s in enumerate(dict.fromkeys(row[0] for row in lines))}
    asked = [(int(c), s) for s in place for c in gmsh.model.getAdjacencies(2, s)[1]]
    if not asked:
        return {}, {}, {}
    curves = {c: _on_curve(gmsh, c) for c in dict.fromkeys(c for c, _s in asked)}
    got = _pairs(np.array([[*curves[c], place[s]] for c, s in asked]),
                 np.array([[*places, place[s]] for s, places, _rim, _nodes in lines]), SAME * diag)
    pairs = [(pair, one[lines[int(r)][3]]) for pair, r in zip(asked, got, strict=True) if r >= 0]
    rim = {pair: lines[int(r)][2] for pair, r in zip(asked, got, strict=True) if r >= 0}
    return (beside_of(pairs, T, F, halves), {pair: (int(nodes[0]), int(nodes[-1])) for pair, nodes in pairs},
            {pair: at for pair, at in rim.items() if at is not None})


def _on_rim(edge: Any, face: Any) -> tuple[np.ndarray, np.ndarray] | None:
    """At the middle of a face's edge: the normal of the face's surface, and the way the face leaves the edge in its own plane, by
    the edge's own line on it (a face lies to the left of its edges as they run). None where the CAD gives none."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec, gp_Vec2d
    from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
    if edge.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED):
        return None
    line, uv, step = BRepAdaptor_Curve2d(edge, face), gp_Pnt2d(), gp_Vec2d()
    line.D1(0.5 * (line.FirstParameter() + line.LastParameter()), uv, step)
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    BRepAdaptor_Surface(face, False).D1(uv.X(), uv.Y(), p, du, dv)
    n = cross(du.Coord(), dv.Coord())
    into = cross(n, step.X() * np.array(du.Coord()) + step.Y() * np.array(dv.Coord()))
    if (edge.Orientation() == TopAbs_REVERSED) != (face.Orientation() == TopAbs_REVERSED):
        into = -into
    long, wide = float(np.linalg.norm(n)), float(np.linalg.norm(into))
    return (n / long, into / wide) if long > 0 and wide > 0 and math.isfinite(long * wide) else None


def beside_of(lines: list[tuple[tuple[int, int], np.ndarray]], T: np.ndarray, F: np.ndarray, halves: list | None = None
              ) -> dict[tuple[int, int], tuple[int, int, int]]:
    """For each ((edge, face), the edge's nodes in order) the face's triangle at the middle of the edge, and that side's two
    nodes. `halves`: how the sides were halved since (true_drawing.evened)."""
    if not lines or not len(T):
        return {}
    # the side at the middle: beside the middle node, or, where none is yet, the one whose own middle becomes it
    a = np.array([nodes[(len(nodes) - 1) // 2] for _p, nodes in lines], dtype=np.int64)
    b = np.array([nodes[(len(nodes) - 1) // 2 + 1] for _p, nodes in lines], dtype=np.int64)
    at_a = np.array([len(nodes) % 2 == 1 for _p, nodes in lines])
    for code, middle in halves or []:
        mine = _code(a, b)
        at = np.minimum(np.searchsorted(code, mine), len(code) - 1)
        cut = code[at] == mine
        a, b = np.where(cut & ~at_a, middle[at], a), np.where(cut, np.where(at_a, middle[at], a), b)
        at_a |= cut
    sides = _code(T.ravel(), T[:, [1, 2, 0]].ravel())
    order = np.argsort(sides, kind="stable")
    sides, mine, faces = sides[order], _code(a, b), np.array([s for (_c, s), _n in lines], dtype=np.int64)
    at, stop = np.searchsorted(sides, mine, "left"), np.searchsorted(sides, mine, "right")
    found = np.full(len(lines), -1, dtype=np.int64)
    while (look := np.flatnonzero((found < 0) & (at < stop))).size:
        tri = order[at[look]] // 3
        found[look] = np.where(F[tri] == faces[look], tri, -1)
        at[look] += 1
    return {pair: (int(t), int(i), int(j)) for (pair, _n), t, i, j in zip(lines, found, a, b, strict=True) if t >= 0}


__all__ = ["Drawing", "Known", "LONG", "SAG", "TURN", "begin", "beside_of", "boxes", "draw", "known", "picture", "rows_of"]
