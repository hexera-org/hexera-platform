# Responsibility: A CAD's triangles held to the CAD: a face the kernel's mesher left out is asked for again, and where it left
#                 a triangle standing off the face by more than the sag it was asked for, it is split until it lies on the
#                 face, and what is left is told.
# Boundaries: the kernel makes the triangles; here a face's own are read (nodes, their places on the face, triangles) with
#             its surface, no node is ever moved, and the face's border stays as it is, so faces still meet.
# Collaborates with: engineer/routes/gmsh_fea (the fine drawing a mesh is measured against), engineer/gmsh_facts (the
#                    triangles a surface is made from when gmsh cannot mesh the faces), engines/cad_fidelity (the check's own
#                    drawing).
"""THE KERNEL'S SAG IS A WISH, NOT A PROMISE (22 Dec, a tube of B-spline faces): asked to stay within 0.002 mm, BRepMesh
left triangles 22 mm long across a bend, 0.73 mm off the face, and a sound mesh was called wrong against them. Its own
settings do not cure it. So every inner edge and every triangle's middle is measured on the surface, and split there."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

#: a place on a face is halved at most as often as a number has digits (float64's 52): past that no split moves anything
MOST_HALVINGS = 52
#: what a coarse border edge leaves fades by this from one triangle to the next. A triangle on it has another side at least
#: half as long, so a quarter as far off, however often it is cut: asked for less than that it would be cut for ever, and
#: asked for half, the first cut that lands in the middle half of it is enough
FADES = 0.5
#: the times the sag asked of the kernel at which one of its triangles is cut. On freeform faces the kernel misses what it
#: is asked by about 6 times nearly everywhere: held to 1 a part it draws in 3 s took 24 s more and five times the
#: triangles, held to 4 it took 2 s and a sixth more (22 Dec). What is left is measured, and allowed for in every reading
HELD = 4.0
_EDGES = ((0, 1), (1, 2), (2, 0))


def held_to(at: Callable[[np.ndarray], np.ndarray], P: np.ndarray, UV: np.ndarray, T: np.ndarray, sag: float
            ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The triangles `T` (nodes `P`, their places `UV`) split until none stands more than `sag` off the surface `at` gives
    (places to points), and how far each one still does: more than `sag` only beside a border edge that does, which is not
    split."""
    P, UV, T = np.asarray(P, float), np.asarray(UV, float), np.asarray(T, np.int64)
    bow = np.full((len(T), 3), np.nan)          # (each edge's; NaN: not measured yet)
    mid = np.full(len(T), np.nan)
    age = np.zeros(len(P), np.int64)            # (how often a node's place was halved)
    while True:
        ends, back, count = _edges(T)
        bow = _bows(at, P, UV, bow, ends, back)
        inner = (count[back] == 2).reshape(-1, 3)
        # (one shorter than the sag it is to keep is folded, not bent)
        cut = ~_held(bow, inner, back.reshape(-1, 3), len(ends), sag) & (age[ends].max(axis=1) < MOST_HALVINGS) & (
            np.linalg.norm(P[ends[:, 1]] - P[ends[:, 0]], axis=1) > sag)
        if cut.any():
            a, b = ends[cut].T
            new = np.full(len(ends), -1, np.int64)
            new[cut] = len(P) + np.arange(len(a))
            uv = 0.5 * (UV[a] + UV[b])
            P, UV, age = np.vstack([P, at(uv)]), np.vstack([UV, uv]), np.concatenate([age, np.maximum(age[a], age[b]) + 1])
            T, bow, mid, _was = _cut(T, bow, mid, new[back].reshape(-1, 3))
            continue
        # every inner edge lies on the face: a triangle whose middle does not, by more than its border leaves, gets a node
        todo = np.isnan(mid)
        if todo.any():
            mid[todo] = _off_plane(P[T[todo]], at(UV[T[todo]].mean(axis=1)))
        far = np.flatnonzero((mid > np.maximum(sag, bow.max(axis=1))) & (age[T].max(axis=1) < MOST_HALVINGS))
        if not len(far):
            return P, UV, T, np.maximum(bow.max(axis=1, initial=0.0), mid)
        uv = UV[T[far]].mean(axis=1)
        new = len(P) + np.arange(len(far))
        P, UV, age = np.vstack([P, at(uv)]), np.vstack([UV, uv]), np.concatenate([age, age[T[far]].max(axis=1) + 1])
        T, bow, mid = _middled(T, bow, mid, far, new)


def cross(a: Any, b: Any) -> np.ndarray:
    """np.cross of rows of three, to the last digit; asked for one face at a time, np.cross spends its time on moving axes."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    out = np.empty(np.broadcast_shapes(a.shape, b.shape))
    for i, j, k in ((0, 1, 2), (1, 2, 0), (2, 0, 1)):
        out[..., i] = a[..., j] * b[..., k] - a[..., k] * b[..., j]
    return out


def _edges(T: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each edge once, by its two nodes (k, 2); which one each triangle's three are; how many triangles have it."""
    e = np.sort(T[:, _EDGES].reshape(-1, 2), axis=1)
    n = int(T.max(initial=0)) + 1
    _code, first, back, count = np.unique(e[:, 0] * n + e[:, 1], return_index=True, return_inverse=True, return_counts=True)
    return e[first], back.reshape(-1), count


def _bows(at, P, UV, bow, ends, back) -> np.ndarray:
    """How far the surface stands off each edge not measured yet, at a quarter, half and three quarters of its way."""
    want = np.unique(back[np.isnan(bow).reshape(-1)])
    if not len(want):
        return bow
    a, b = ends[want].T
    d = P[b] - P[a]
    long2 = np.maximum(np.einsum("ij,ij->i", d, d), 1e-300)
    worst = np.zeros(len(want))
    for s in (0.5, 0.25, 0.75):
        q = at(UV[a] + s * (UV[b] - UV[a])) - P[a]
        q -= np.clip(np.einsum("ij,ij->i", q, d) / long2, 0.0, 1.0)[:, None] * d
        worst = np.maximum(worst, np.linalg.norm(q, axis=1))
    every = np.full(len(ends), np.nan)
    every[want] = worst
    return np.where(np.isnan(bow), every[back].reshape(-1, 3), bow)


def _held(bow: np.ndarray, inner: np.ndarray, back: np.ndarray, edges: int, sag: float) -> np.ndarray:
    """The edges that stay whole: the border's, those within the sag, and those at most FADES as far off as one beside
    them that stays whole."""
    whole = np.zeros(edges, bool)
    whole[back[~inner | (bow <= sag)]] = True
    most = np.zeros(edges)
    np.maximum.at(most, back.reshape(-1), bow.reshape(-1))
    while True:
        beside = np.where(whole[back], bow, 0.0).max(axis=1)
        limit = np.zeros(edges)
        np.maximum.at(limit, back.reshape(-1), np.repeat(beside, 3))
        more = ~whole & (most <= FADES * limit)
        if not more.any():
            return whole
        whole |= more


#: how a triangle (a, b, c) is cut with one, two and three of its edges halved: each piece's corners (3, 4, 5: the new
#: nodes on ab, bc, ca) and which of the old edges each piece's own three are (-1: a new one)
_CUTS = {1: (((0, 3, 2), (-1, -1, 2)), ((3, 1, 2), (-1, 1, -1))),
         2: (((3, 1, 4), (-1, -1, -1)), ((0, 3, 4), (-1, -1, -1)), ((0, 4, 2), (-1, -1, 2))),
         3: (((0, 3, 5), (-1, -1, -1)), ((3, 1, 4), (-1, -1, -1)), ((5, 4, 2), (-1, -1, -1)), ((3, 4, 5), (-1, -1, -1)))}


def _cut(T: np.ndarray, bow: np.ndarray, mid: np.ndarray, new: np.ndarray
         ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The triangles cut at the nodes on their edges, `new` (m, 3; -1: that edge is whole), and which of `T` each was."""
    halved = new >= 0
    much = halved.sum(axis=1)
    # (turned so that the first edge is the one halved, or the last the one that is not)
    turn = np.where(much == 1, halved.argmax(axis=1), np.where(much == 2, (halved.argmin(axis=1) + 1) % 3, 0))
    k = (np.arange(3) + turn[:, None]) % 3
    six = np.concatenate([np.take_along_axis(T, k, 1), np.take_along_axis(new, k, 1)], axis=1)
    old = np.concatenate([np.take_along_axis(bow, k, 1), np.full((len(T), 1), np.nan)], axis=1)
    t, b, m, came = [T[much == 0]], [bow[much == 0]], [mid[much == 0]], [np.flatnonzero(much == 0)]
    for n, pieces in _CUTS.items():
        rows = much == n
        for corners, edges in pieces:
            t.append(six[rows][:, corners])
            b.append(old[rows][:, edges])
            m.append(np.full(int(rows.sum()), np.nan))
            came.append(np.flatnonzero(rows))
    return np.vstack(t), np.vstack(b), np.concatenate(m), np.concatenate(came)


def evened(P: np.ndarray, T: np.ndarray, most: float
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[tuple[np.ndarray, np.ndarray]]]:
    """(the nodes, the triangles with no side longer than `most`, the triangle of `T` each came from, and round by round the
    sides that were halved: their two nodes in one number, sorted, and their middle's node). A side is halved for all its
    triangles at once, so faces that met still meet."""
    P, T, came = np.asarray(P, float), np.asarray(T, np.int64), np.arange(len(T))
    rounds: list[tuple[np.ndarray, np.ndarray]] = []
    while True:
        ends, back, _count = _edges(T)
        cut = np.linalg.norm(P[ends[:, 1]] - P[ends[:, 0]], axis=1) > most
        if not cut.any():
            return P, T, came, rounds
        new = np.full(len(ends), -1, np.int64)
        new[cut] = len(P) + np.arange(int(cut.sum()))
        a, b = ends[cut].T
        rounds.append(((a << 32) | b, new[cut]))                # (`_edges` sorts them, the lower node first)
        P = np.vstack([P, 0.5 * (P[a] + P[b])])
        none = np.zeros((len(T), 3))
        T, _bow, _mid, rows = _cut(T, none, none[:, 0], new[back].reshape(-1, 3))
        came = came[rows]


def _middled(T, bow, mid, far, new):
    a, b, c = T[far].T
    ab, bc, ca = bow[far].T
    none = np.full(len(far), np.nan)
    T, bow, mid = np.delete(T, far, 0), np.delete(bow, far, 0), np.delete(mid, far)
    return (np.vstack([T, *(np.stack([p, q, new], axis=1) for p, q in ((a, b), (b, c), (c, a)))]),
            np.vstack([bow, *(np.stack([e, none, none], axis=1) for e in (ab, bc, ca))]), np.concatenate([mid, none, none, none]))


def _off_plane(tri: np.ndarray, p: np.ndarray) -> np.ndarray:
    n = cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    size = np.linalg.norm(n, axis=1)
    return np.where(size > 0.0, np.abs(np.einsum("ij,ij->i", n, p - tri[:, 0])) / np.maximum(size, 1e-300), 0.0)


# ------------------------------------------------------------------------------------------------- a face of the CAD kernel
#: a shape some faces of which the kernel leaves out is drawn again whole at these shares of the sag (a face asked for alone
#: no longer meets its neighbours: a fifth of the edges of a tube with its outside asked for again had nothing beside them),
#: where a copy of the face, drawn by itself first, says that it helps: a face no share helps had an assembly drawn six times
FINER = (0.9, 0.8, 0.65, 0.5)
#: ...and a face left out by all of them is asked for alone, at these many times the sag
ALONE = (1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 0.25)


#: a flat face with this many edges or more is drawn by the kernel's other method: the usual one takes about the square of what
#: bounds a face (two faces of 657 edges: 14 s, by the other about one). One of fewer is done within a second either way
MANY_EDGES = 200


def _full_planes(faces: list[Any], sag: float, angle: float) -> None:
    """The flat faces of many holes, drawn first by the kernel's quick method: the same nodes on the same edges, and any triangles
    between them lie in the plane. One it leaves out is drawn with the rest."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.IMeshTools import IMeshTools_MeshAlgoType, IMeshTools_Parameters
    from OCP.Message import Message_ProgressRange
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS_Compound
    from OCP.TopTools import TopTools_IndexedMapOfShape

    def edges(face: Any) -> int:
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(face, TopAbs_EDGE, found)
        return found.Extent()
    full = [f for f in faces if edges(f) >= MANY_EDGES and BRepAdaptor_Surface(f, False).GetType() == GeomAbs_Plane]
    if not full:
        return
    build, planes = BRep_Builder(), TopoDS_Compound()
    build.MakeCompound(planes)
    for f in full:
        build.Add(planes, f)
    how = IMeshTools_Parameters()
    how.Deflection, how.Angle, how.Relative, how.InParallel = sag, angle, False, True
    how.MeshAlgo = IMeshTools_MeshAlgoType.IMeshTools_MeshAlgoType_Delabella
    BRepMesh_IncrementalMesh(planes, how, Message_ProgressRange())


def draw(shape: Any, sag: float, angle: float) -> None:
    """The kernel's triangles for every face of the shape. It leaves a face out with no word (22 Dec: the 104,582 mm2
    outside of a tube, at a sag of 0.01029 mm and at neither 0.0100 nor 0.0110; a sound mesh was then held to a part
    without it). One it cannot draw at all is left without."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from meshpipeline.cad.occ_box import incremental_mesh

    kept = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, kept)
    faces = [TopoDS.Face_s(kept.FindKey(i)) for i in range(1, kept.Extent() + 1)]

    def without() -> list[Any]:
        got = [(f, BRep_Tool.Triangulation_s(f, TopLoc_Location())) for f in faces]
        return [f for f, t in got if t is None or not t.NbTriangles()]
    _full_planes(faces, sag, angle)
    incremental_mesh(shape, sag, angle)
    left, best, last = without(), 1.0, 1.0
    for share in FINER if left else ():
        if not any(_lets_itself(f, sag * share, angle) for f in left):
            continue
        BRepTools.Clean_s(shape)
        incremental_mesh(shape, sag * share, angle)
        now, last = without(), share
        if len(now) < len(left):
            left, best = now, share
        if not left:
            return
    if left and best != last:
        BRepTools.Clean_s(shape)
        incremental_mesh(shape, sag * best, angle)
        left = without()
    for face in left:
        for times in ALONE:
            incremental_mesh(face, sag * times, angle, parallel=False)
            t = BRep_Tool.Triangulation_s(face, TopLoc_Location())
            if t is not None and t.NbTriangles():
                break


def _lets_itself(face: Any, sag: float, angle: float) -> bool:
    """Whether the kernel draws a copy of this face at this sag."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad.occ_box import incremental_mesh

    alone = TopoDS.Face_s(BRepBuilderAPI_Copy(face, True, False).Shape())
    incremental_mesh(alone, sag, angle, parallel=False)
    t = BRep_Tool.Triangulation_s(alone, TopLoc_Location())
    return t is not None and t.NbTriangles() > 0


def of_face(face: Any, sag: float) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """A triangulated face of the CAD kernel: its nodes where the face stands, its triangles (wound as the kernel gives
    them) and how far each may still stand off the face. None when it has no triangles."""
    got = on_face(face, sag)
    return None if got is None else (got[0], got[2], got[3])


def on_face(face: Any, sag: float) -> tuple[np.ndarray, np.ndarray | None, np.ndarray, np.ndarray] | None:
    """`of_face`, with the place of each node on the face (its two parameters; None where the kernel keeps none) after the
    nodes."""
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location

    where = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, where)
    if tri is None or not tri.NbTriangles():
        return None
    P, T = _as_kept(tri)
    off, UV = np.zeros(len(T)), None
    if tri.HasUVNodes():
        stands = TopLoc_Location()
        at = evaluator(BRep_Tool.Surface_s(face, stands))
        UV = np.array([tri.UVNode(k).Coord() for k in range(1, tri.NbNodes() + 1)], dtype=float)
        if at is not None:
            # (the triangles stand where the face does, its surface may be moved once more: a part of an assembly)
            at = _moved(at, where.Inverted().Multiplied(stands))
            P, UV, T, off = held_to(at, P, UV, T, sag)
    return _moved(lambda _uv: P, where)(P), UV, T, off


def as_drawn(face: Any) -> tuple[np.ndarray, np.ndarray] | None:
    """`of_face` as the kernel left it, not held to the face: for a picture."""
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location
    where = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, where)
    if tri is None or not tri.NbTriangles():
        return None
    P, T = _as_kept(tri)
    return _moved(lambda _uv: P, where)(P), T


def _as_kept(tri: Any) -> tuple[np.ndarray, np.ndarray]:
    return (np.array([tri.Node(k).Coord() for k in range(1, tri.NbNodes() + 1)], dtype=float),
            np.array([tri.Triangle(k).Get() for k in range(1, tri.NbTriangles() + 1)], dtype=np.int64) - 1)


def _moved(at: Callable[[np.ndarray], np.ndarray], where: Any) -> Callable[[np.ndarray], np.ndarray]:
    """The same points where the location puts them."""
    if where.IsIdentity():
        return at
    move = where.Transformation()
    M = np.array([[move.Value(r, c) for c in range(1, 5)] for r in range(1, 4)])
    return lambda uv: at(uv) @ M[:, :3].T + M[:, 3]


def evaluator(surface: Any) -> Callable[[np.ndarray], np.ndarray] | None:
    """Points of a surface at many places at once; None for a plane, where every drawing is true."""
    from OCP.GeomAbs import (
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCP.GeomAdaptor import GeomAdaptor_Surface

    s = GeomAdaptor_Surface(surface)
    kind = s.GetType()
    if kind == GeomAbs_Plane:
        return None
    if kind == GeomAbs_Cylinder:
        c = s.Cylinder()
        return _round(c.Position(), lambda v: np.full(len(v), c.Radius()), lambda v: v)
    if kind == GeomAbs_Cone:
        k = s.Cone()
        r, a = k.RefRadius(), k.SemiAngle()
        return _round(k.Position(), lambda v: r + v * np.sin(a), lambda v: v * np.cos(a))
    if kind == GeomAbs_Sphere:
        b = s.Sphere()
        return _round(b.Position(), lambda v: b.Radius() * np.cos(v), lambda v: b.Radius() * np.sin(v))
    if kind == GeomAbs_Torus:
        t = s.Torus()
        return _round(t.Position(), lambda v: t.MajorRadius() + t.MinorRadius() * np.cos(v), lambda v: t.MinorRadius() * np.sin(v))
    if kind == GeomAbs_BSplineSurface:
        return _spline(s.BSpline())
    return lambda uv: np.array([s.Value(float(u), float(v)).Coord() for u, v in uv], dtype=float).reshape(-1, 3)


def _round(axes: Any, out: Callable[[np.ndarray], np.ndarray], up: Callable[[np.ndarray], np.ndarray]):
    """A surface turned about an axis: `out` from it and `up` along it, by the second parameter."""
    O, X, Y, Z = (np.array(v.Coord()) for v in (axes.Location(), axes.XDirection(), axes.YDirection(), axes.Direction()))

    def at(uv: np.ndarray) -> np.ndarray:
        u, v = uv[:, 0], uv[:, 1]
        return O + (out(v)[:, None] * (np.cos(u)[:, None] * X + np.sin(u)[:, None] * Y)) + up(v)[:, None] * Z
    return at


def _spline(b: Any):
    b = b.Copy()
    round_u, round_v = b.IsUPeriodic(), b.IsVPeriodic()
    if b.IsUPeriodic():
        b.SetUNotPeriodic()
    if b.IsVPeriodic():
        b.SetVNotPeriodic()
    n, m = b.NbUPoles(), b.NbVPoles()
    C = np.array([[(*b.Pole(i, j).Coord(), 1.0) for j in range(1, m + 1)] for i in range(1, n + 1)])
    if b.IsURational() or b.IsVRational():        # (asked of any other, the kernel's weights are what lies in memory)
        C *= np.array([[b.Weight(i, j) for j in range(1, m + 1)] for i in range(1, n + 1)])[..., None]
    knots = [np.repeat([knot(i) for i in range(1, count() + 1)], [times(i) for i in range(1, count() + 1)])
             for knot, times, count in ((b.UKnot, b.UMultiplicity, b.NbUKnots), (b.VKnot, b.VMultiplicity, b.NbVKnots))]
    degree = (b.UDegree(), b.VDegree())

    def basis(x: np.ndarray, t: np.ndarray, k: int, closed: bool) -> tuple[np.ndarray, np.ndarray]:
        """The k + 1 poles that act at each place, and how much each does (Cox and de Boor)."""
        lo, hi = t[k], t[-k - 1]
        x = lo + np.mod(x - lo, hi - lo) if closed else x
        i = np.clip(np.searchsorted(t, x, side="right") - 1, k, len(t) - k - 2)
        N = np.ones((len(x), 1))
        for d in range(1, k + 1):
            r = np.arange(1 - d, 1)
            left, right = t[i[:, None] + r], t[i[:, None] + r + d]
            share = N / (right - left)                       # (never none: the span the place is in lies between)
            N = np.zeros((len(x), d + 1))
            N[:, :-1] += share * (right - x[:, None])
            N[:, 1:] += share * (x[:, None] - left)
        return i[:, None] + np.arange(-k, 1), N

    def at(uv: np.ndarray) -> np.ndarray:
        i, wu = basis(uv[:, 0], knots[0], degree[0], round_u)
        j, wv = basis(uv[:, 1], knots[1], degree[1], round_v)
        h = np.einsum("na,nb,nabd->nd", wu, wv, C[i[:, :, None], j[:, None, :]])
        return h[:, :3] / h[:, 3:]
    return at
