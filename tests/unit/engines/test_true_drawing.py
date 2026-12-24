"""A CAD face's triangles lie on the face, whatever the kernel's mesher left (engines/true_drawing)."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import true_drawing as TD


def _grid(nu: int, nv: int, lo=(0.0, 0.0), hi=(1.0, 1.0)):
    u, v = np.meshgrid(np.linspace(lo[0], hi[0], nu), np.linspace(lo[1], hi[1], nv), indexing="ij")
    k = np.arange(nu * nv).reshape(nu, nv)
    a, b, c, d = k[:-1, :-1].ravel(), k[1:, :-1].ravel(), k[1:, 1:].ravel(), k[:-1, 1:].ravel()
    return np.stack([u.ravel(), v.ravel()], axis=1), np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])


def _border(T):
    e = np.sort(T[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    u, n = np.unique(e, axis=0, return_counts=True)
    assert n.max() <= 2
    return {tuple(x) for x in u[n == 1].tolist()}


def _area_uv(UV, T):
    a, b, c = UV[T].transpose(1, 0, 2)
    return 0.5 * ((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0])


def _bend(size):
    def at(uv):
        a = 2.0 * uv[:, 0]
        return size * np.stack([np.sin(a), np.cos(a), uv[:, 1]], axis=1)
    return at


def _off(p, t, size):
    """How far a bend's triangles stand off it, at places held_to does not look at."""
    q = np.stack([np.einsum("k,nkd->nd", w, p[t]) for w in ([0.6, 0.3, 0.1], [0.4, 0.2, 0.4], [0.1, 0.45, 0.45])])
    return np.abs(np.hypot(q[..., 0], q[..., 1]) - size).max(axis=0)


@pytest.mark.parametrize("size", [1.0, 0.02, 500.0])
def test_long_triangles_across_a_bend_are_split_until_they_lie_on_it(size):
    # a bent strip with its border drawn finely and nothing inside, as the kernel left a tube: triangles from side to side
    from scipy.spatial import Delaunay

    at = _bend(size)
    u, v = np.linspace(0, 1, 41), np.linspace(0, 1, 4)[1:-1]
    UV = np.concatenate([np.stack([u, 0 * u], 1), np.stack([u, 0 * u + 1], 1), np.stack([0 * v, v], 1), np.stack([0 * v + 1, v], 1)])
    # (a few long ones: joined askew, as a poor choice of diagonals leaves them)
    T = Delaunay(UV @ np.array([[1.0, 0.8], [0.0, 0.2]])).simplices.astype(np.int64)
    T = np.where((_area_uv(UV, T) > 0)[:, None], T, T[:, ::-1])
    T = T[np.abs(_area_uv(UV, T)) > 1e-12]
    P, sag = at(UV), 5e-4 * size
    assert _off(P, T, size).max() > 10 * sag
    p, uv, t, off = TD.held_to(at, P, UV, T, sag)
    assert np.array_equal(p[:len(P)], P) and _border(t) == _border(T) and len(t) < 40 * len(T)
    assert np.allclose(p, at(uv)) and (_area_uv(uv, t) > 0).all()
    assert _area_uv(uv, t).sum() == pytest.approx(_area_uv(UV, T).sum())
    assert off.max() <= sag and _off(p, t, size).max() <= 1.5 * sag


def test_what_a_coarse_border_leaves_is_said_and_never_split_for_ever():
    at = _bend(1.0)
    UV, T = _grid(3, 30)
    p, uv, t, off = TD.held_to(at, at(UV), UV, T, 1e-4)
    assert _border(t) == _border(T) and len(t) < 100_000
    assert (_off(p, t, 1.0) <= 1.5 * np.maximum(off, 1e-4)).all()
    assert off.max() > 0.01                                      # (a border chord of half the bend)
    v = uv[t][:, :, 1].mean(axis=1)
    assert off[(v > 0.4) & (v < 0.6)].max() <= 1e-4              # (what it leaves has faded in the middle)


def test_a_bump_inside_one_triangle_is_found_and_a_true_drawing_is_left_alone():
    UV = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    T = np.array([[0, 1, 2]])

    def bump(uv):
        return np.column_stack([uv, 5.0 * uv[:, 0] * uv[:, 1] * (1 - uv.sum(axis=1))])
    p, _uv, t, off = TD.held_to(bump, bump(UV), UV, T, 1e-3)
    assert len(t) > 50 and off.max() <= 1e-3 and p[:, 2].max() == pytest.approx(5.0 / 27.0, rel=1e-3)

    def flat(uv):
        return np.column_stack([uv, uv[:, 0]])
    UV, T = _grid(4, 5)
    p, _uv, t, off = TD.held_to(flat, flat(UV), UV, T, 1e-9)
    assert np.array_equal(t, T) and len(p) == len(UV) and off.max() < 1e-12


def _shapes():
    from OCP.BRepPrimAPI import (
        BRepPrimAPI_MakeCone,
        BRepPrimAPI_MakeCylinder,
        BRepPrimAPI_MakeSphere,
        BRepPrimAPI_MakeTorus,
    )
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    ax = gp_Ax2(gp_Pnt(3, -2, 7), gp_Dir(1, 2, 3))
    return {"cylinder": BRepPrimAPI_MakeCylinder(ax, 5, 12), "cone": BRepPrimAPI_MakeCone(ax, 6, 2, 9),
            "sphere": BRepPrimAPI_MakeSphere(ax, 4), "torus": BRepPrimAPI_MakeTorus(ax, 9, 2)}


@pytest.mark.parametrize("kind", ["cylinder", "cone", "sphere", "torus", "spline", "spline moved"])
def test_a_kernel_face_is_read_at_many_places_as_the_kernel_reads_it_one_by_one(kind):
    pytest.importorskip("OCP")
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    shape = _shapes()["torus" if "spline" in kind else kind].Shape()
    if "spline" in kind:
        shape = BRepBuilderAPI_NurbsConvert(shape).Shape()
    if "moved" in kind:
        move, turn = gp_Trsf(), gp_Trsf()
        move.SetTranslation(gp_Vec(5, 6, 7))
        turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 1)), 0.7)
        shape = shape.Moved(TopLoc_Location(move.Multiplied(turn)))
    BRepMesh_IncrementalMesh(shape, 0.01, False, 0.5, False)
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    seen = 0
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        faces.Next()
        s = BRep_Tool.Surface_s(face, TopLoc_Location())
        at = TD.evaluator(s)
        p, t, off = TD.of_face(face, 0.02)
        placed = BRep_Tool.Surface_s(face)       # (where the face stands)
        from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
        for q in p[:: max(1, len(p) // 25)]:
            assert GeomAPI_ProjectPointOnSurf(gp_Pnt(*q), placed).LowerDistance() < 1e-6
        if at is None:
            assert off.max() == 0.0
            continue
        seen += 1
        assert off.max() <= 0.03
        uv = np.random.default_rng(1).random((40, 2)) * [6.0, 1.0] if "spline" not in kind else None
        if uv is None:
            u0, u1, v0, v1 = s.Bounds()
            uv = np.array([u0, v0]) + np.random.default_rng(1).random((40, 2)) * [u1 - u0, v1 - v0]
        assert np.allclose(at(uv), [s.Value(float(a), float(b)).Coord() for a, b in uv], atol=1e-9)
    assert seen


def test_a_closed_spline_surface_is_read_at_its_seam_and_past_it():
    pytest.importorskip("OCP")
    from OCP.Geom import Geom_BSplineSurface
    from OCP.gp import gp_Pnt
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

    poles = TColgp_Array2OfPnt(1, 12, 1, 2)
    for i in range(12):
        for j in range(2):
            a = 2 * np.pi * i / 12
            poles.SetValue(i + 1, j + 1, gp_Pnt((5 + np.sin(3 * a)) * np.cos(a), 5 * np.sin(a), 4.0 * j))

    def put(kind, values):
        got = kind(1, len(values))
        for k, v in enumerate(values):
            got.SetValue(k + 1, v)
        return got
    # (a triple knot at the seam, as real files close their tubes)
    s = Geom_BSplineSurface(poles, put(TColStd_Array1OfReal, [-1.0, -0.7, -0.4, -0.2, 0.0]), put(TColStd_Array1OfReal, [0.0, 4.0]),
                            put(TColStd_Array1OfInteger, [3, 3, 3, 3, 3]), put(TColStd_Array1OfInteger, [2, 2]), 3, 1, True, False)
    at = TD.evaluator(s)
    uv = np.array([(u, v) for u in np.linspace(-1.0, 0.0, 21) for v in (0.0, 1.5, 4.0)])
    want = np.array([s.Value(float(a), float(b)).Coord() for a, b in uv])
    assert np.allclose(at(uv), want, atol=1e-12)
    assert np.allclose(at(uv + [1.0, 0.0]), want, atol=1e-12)


def test_a_face_whose_surface_is_moved_once_more_is_drawn_where_it_stands():
    # (22 Dec: the parts of an assembly are written so, and one of 14 cm3 was read as 880)
    pytest.importorskip("OCP")
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    face = TopoDS.Face_s(TopExp_Explorer(BRepPrimAPI_MakeCylinder(5.0, 20.0).Shape(), TopAbs_FACE).Current())
    BRepMesh_IncrementalMesh(face, 5e-3, False, 0.1, False)
    away, back = gp_Trsf(), gp_Trsf()
    away.SetTranslation(gp_Vec(100.0, 0.0, 0.0))
    back.SetTranslation(gp_Vec(-100.0, 0.0, 0.0))
    near = BRep_Tool.Surface_s(face)
    BRep_Builder().UpdateFace(face, near.Transformed(back), TopLoc_Location(away), 1e-7)
    for moved in (gp_Trsf(), away):
        P, T, off = TD.of_face(TopoDS.Face_s(face.Moved(TopLoc_Location(moved))), 1e-3)
        x = P[:, 0] - moved.TranslationPart().X()
        assert np.allclose(np.hypot(x, P[:, 1]), 5.0) and len(T) > 100 and off.max() <= 5e-3


def test_a_face_the_kernel_leaves_out_is_drawn_with_the_whole_part_again(monkeypatch):
    # (22 Dec: the outside of a tube, left out with no word at one sag and drawn at every other near it)
    pytest.importorskip("OCP")
    import OCP.BRepMesh as M
    from OCP.BRep import BRep_Tool
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    whole = BRepPrimAPI_MakeCylinder(5.0, 20.0).Shape()
    kept = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(whole, TopAbs_FACE, kept)
    faces = [TopoDS.Face_s(kept.FindKey(i)) for i in range(1, kept.Extent() + 1)]
    drawn = lambda f: (lambda t: 0 if t is None else t.NbTriangles())(BRep_Tool.Triangulation_s(f, TopLoc_Location()))   # noqa: E731
    asked, kernel, never = [], M.BRepMesh_IncrementalMesh, [False]

    def leaves_one_out(shape, sag, *rest):
        kernel(shape, sag, *rest)
        what = "whole" if shape.IsSame(whole) else "face" if any(shape.IsSame(f) for f in faces) else "copy"
        asked.append((what, round(sag, 6)))
        if (what == "whole" and (sag == 0.01 or never[0])) or (never[0] and sag < 0.03):
            BRepTools.Clean_s(shape if what == "copy" else faces[0])
    monkeypatch.setattr(M, "BRepMesh_IncrementalMesh", leaves_one_out)
    TD.draw(whole, 0.01, 0.1)
    # (a copy of the face says first that a finer sag helps)
    assert all(map(drawn, faces)) and asked == [("whole", 0.01), ("copy", 0.009), ("whole", 0.009)]
    # one no share helps is asked for alone, coarser and coarser, and the whole part is not drawn again for it
    asked.clear()
    never[0] = True
    BRepTools.Clean_s(whole)
    TD.draw(whole, 0.01, 0.1)
    assert all(map(drawn, faces)) and [a for a in asked if a[0] == "face"] == [("face", 0.01), ("face", 0.02), ("face", 0.04)]
    assert [a for a in asked if a[0] == "whole"] == [("whole", 0.01)]


def test_a_flat_face_of_many_holes_is_drawn_quickly_and_the_rest_as_ever(monkeypatch):
    """The usual method takes the square of what bounds a face: a wheel with 2,000 holes waited 14 s for two of its faces."""
    pytest.importorskip("OCP")
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS, TopoDS_Compound
    from OCP.TopTools import TopTools_IndexedMapOfShape

    side = int(np.ceil(np.sqrt(TD.MANY_EDGES)))
    build, holes = BRep_Builder(), TopoDS_Compound()
    build.MakeCompound(holes)
    for i in range(side * side):
        build.Add(holes, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(3.0 * (i % side) + 2, 3.0 * (i // side) + 2, -1), gp_Dir(0, 0, 1)), 1.0, 4.0).Shape())

    def drawn():
        plate = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(3.0 * side + 1, 3.0 * side + 1, 2.0).Shape(), holes).Shape()
        TD.draw(plate, 0.05, 0.4)
        faces, out = TopTools_IndexedMapOfShape(), []
        TopExp.MapShapes_s(plate, TopAbs_FACE, faces)
        for i in range(1, faces.Extent() + 1):
            t = BRep_Tool.Triangulation_s(TopoDS.Face_s(faces.FindKey(i)), TopLoc_Location())
            P = np.array([t.Node(k).Coord() for k in range(1, t.NbNodes() + 1)])
            out.append((P, P[np.array([t.Triangle(k).Get() for k in range(1, t.NbTriangles() + 1)]) - 1]))
        return out
    quick = drawn()
    monkeypatch.setattr(TD, "MANY_EDGES", 10 ** 9)
    usual = drawn()
    differ = [i for i, (a, b) in enumerate(zip(quick, usual, strict=True)) if not np.array_equal(a[1], b[1])]
    assert len(usual) == side * side + 6 and len(differ) == 2          # (the two faces the holes go through, and no other)
    for i in differ:
        (P, T), (Q, U) = quick[i], usual[i]
        assert {tuple(p) for p in P.round(9)} == {tuple(q) for q in Q.round(9)} and len(T) == len(U)
        assert np.ptp(P[:, 2]) < 1e-9
        areas = [0.5 * np.linalg.norm(np.cross(x[:, 1] - x[:, 0], x[:, 2] - x[:, 0]), axis=1).sum() for x in (T, U)]
        assert areas[0] == pytest.approx(areas[1], rel=1e-9)
