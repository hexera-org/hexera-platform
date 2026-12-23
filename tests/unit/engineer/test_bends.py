"""engineer/bends: a round face's sizes follow its bend where it bends, and a hole's wall stays round."""
from __future__ import annotations

import math

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import bends as BENDS  # noqa: E402
from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh.model.occ
    gmsh.finalize()


def _built(controls=(), *, size: float):
    gmsh.model.occ.synchronize()
    facts, _arrays = GF.scene_facts(gmsh)
    gmsh.model.mesh.clear()
    points = len(gmsh.model.getEntities(0))
    sizer = SIZES.Sizer(gmsh, facts)
    field = sizer.run([{"id": "C1", "op": "size", "where": ["all"], "size_mm": size}, *controls])
    SIZES.set_background(gmsh, field)
    assert len(gmsh.model.getEntities(0)) == points          # (the points the sizes were laid from are gone again)
    gmsh.model.mesh.generate(2)
    return facts, sizer


def _triangles(face: dict) -> np.ndarray:
    n, x, _u = gmsh.model.mesh.getNodes()
    X = np.zeros((int(max(n)) + 1, 3))
    X[np.asarray(n, dtype=int)] = np.asarray(x).reshape(-1, 3)
    return X[np.asarray(gmsh.model.mesh.getElementsByType(2, face["tag"])[1], dtype=int).reshape(-1, 3)]


def _edge(P: np.ndarray) -> np.ndarray:
    return np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2).mean(axis=1)


def _area(P: np.ndarray) -> float:
    return float(0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1).sum())


def test_a_small_hole_in_a_big_plate_stays_round(model):
    # (22 Dec: its wall took a tenth of the part's size, 4.5 mm, between rims of 7 points, and fell flat)
    model.cut([(3, model.addBox(0, 0, 0, 800, 400, 25))], [(3, model.addCylinder(300, 200, 0, 0, 0, 25, 1.6))])
    facts, sizer = _built(size=45.0)
    wall = next(f for f in facts["faces"] if f["kind"] == "Cylinder")
    assert _area(_triangles(wall)) > 0.95 * wall["area_mm2"]
    assert {r["face"]: r["size_mm"] for r in sizer.auto_rows}[wall["id"]] == pytest.approx(2 * math.pi * 1.6 / 7, rel=1e-3)


def test_the_users_own_size_on_a_hole_still_wins(model):
    model.cut([(3, model.addBox(0, 0, 0, 100, 60, 10))], [(3, model.addCylinder(30, 30, 0, 0, 0, 10, 8))])
    model.synchronize()
    hole = next(s for _d, s in gmsh.model.getEntities(2) if gmsh.model.getType(2, s) == "Cylinder")
    _facts, sizer = _built([{"id": "C2", "op": "size", "where": [f"F{hole}"], "size_mm": 7.0}], size=12.0)
    assert f"F{hole}" not in {r["face"] for r in [*sizer.auto_rows, *sizer.bent_rows]}
    assert "as asked, over automatic refinement's own 4.19 mm" in next(r["note"] for r in sizer.applied if r["id"] == "C2")


def test_a_face_is_fine_where_it_bends_and_not_from_end_to_end(model):
    # an elliptical bar, 100 by 10: 0.5 mm round at its ends, 500 on its flats; its parameters' middle is an end
    model.extrude([(2, model.addPlaneSurface([model.addCurveLoop([model.addEllipse(0, 0, 0, 50, 5)])]))], 0, 0, 40)
    facts, sizer = _built(size=6.0)
    side = next(f for f in facts["faces"] if f["kind"] != "Plane")
    P = _triangles(side)
    at, h = np.abs(P.mean(axis=1)[:, 0]), _edge(P)
    # (its nose bends at 0.5 mm: 2 pi 0.5 / 12 is 0.26, and the least size is a tenth of the part's)
    assert np.median(h[at > 49.7]) < 0.9 and np.median(h[at < 25]) > 3.0
    assert side["id"] in {r["face"] for r in sizer.bent_rows}
    assert min(r["size_mm"] for r in sizer.bent_rows) == pytest.approx(0.6, rel=0.02)
    note = next(r["note"] for r in sizer.applied if "bend tighter" in str(r["note"]))
    assert side["id"] in note and "down to" in note


def test_a_bend_the_middle_of_the_face_does_not_show_is_found(model):
    # a cone from 30 to 1 mm: 17 mm round at its middle, 1 at its small end
    model.addCone(0, 0, 0, 0, 0, 60, 30, 1.0)
    facts, sizer = _built(size=6.0)
    side = next(f for f in facts["faces"] if f["kind"] == "Cone")
    P = _triangles(side)
    z, h = P.mean(axis=1)[:, 2], _edge(P)
    assert np.median(h[z > 58]) < 1.1 and np.median(h[z < 20]) > 3.0
    sizes = [r["size_mm"] for r in sizer.bent_rows]
    assert min(sizes) < 0.75 and max(sizes) > 2.0 and len(set(sizes)) > 4      # (step by step, not one size)


def test_a_wide_face_with_a_small_hole_in_it_keeps_its_own_size(model):
    model.cut([(3, model.addCylinder(0, 0, 0, 0, 0, 300, 100))], [(3, model.addCylinder(0, 0, 150, 200, 0, 0, 4))])
    _facts, _sizer = _built(size=20.0)
    assert BENDS.keeps(gmsh, 1, 100.0, 5.0) == 5.0
    wide, small = sorted((s for _d, s in gmsh.model.getEntities(2) if gmsh.model.getType(2, s) == "Cylinder"),
                         key=lambda s: -gmsh.model.occ.getMass(2, s))
    assert BENDS.read(gmsh, wide, "Cylinder", 100.0, under=20.0, floor=2.0, turns=12) is None
    assert BENDS.read(gmsh, small, "Cylinder", 4.0, under=20.0, floor=2.0, turns=12).size == pytest.approx(2 * math.pi * 4 / 12)


def test_a_builds_facts_keep_the_tight_places_and_not_the_whole_face():
    at = np.stack([np.linspace(0, 100, 201), np.zeros(201), np.zeros(201)], axis=1)
    got = BENDS.boxes(at, 0.5)
    assert len(got) == 8 and got[0]["box"][0] == pytest.approx(-0.25) and got[-1]["box"][3] == pytest.approx(100.25)
    assert all(b["box"][3] - b["box"][0] < 14 for b in got)


def test_the_points_a_distance_is_read_from_leave_nothing_behind(model):
    model.addBox(0, 0, 0, 10, 10, 10)
    model.synchronize()
    had = gmsh.model.getEntities()
    field = BENDS.distance(gmsh, np.array([[1.0, 2.0, z] for z in range(5)]))
    gmsh.model.geo.synchronize()                       # (as anything drawn in gmsh's own geometry later does)
    assert gmsh.model.getEntities() == had
    assert SIZES.field_at(gmsh, field, np.array([[1.0, 5.0, 0.0]]))[0] == pytest.approx(3.0)
