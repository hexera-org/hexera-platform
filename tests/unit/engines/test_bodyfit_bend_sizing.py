# Responsibility: Verify that a narrow face bent most between its edges is meshed as finely as its bend asks, that its neighbours grow back evenly to the wall cell, and that a flat body and a face already sized by gmsh keep their cells.
# Boundaries: gmsh in process on small bodies made here.
from __future__ import annotations

import math

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import bend_sizing as BS

H, FLOOR, POINTS, RATE = 3.0, 0.1, 48, 0.3


@pytest.fixture
def model():
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _rim(gmsh, wide=4.0, tight=1.5) -> int:
    """A 40 mm long strip whose cross line is straight at both ends and bent most in the middle; its surface."""
    occ = gmsh.model.occ
    t = np.linspace(-1.0, 1.0, 21)
    z = (wide / 2) ** 2 / (2 * tight) * np.exp(-((t / 0.35) ** 2)) * 0.35 ** 2
    lines = [occ.addBSpline([occ.addPoint(x, wide / 2 * a, b) for a, b in zip(t, z, strict=True)]) for x in (0.0, 40.0)]
    occ.addThruSections([occ.addWire([c]) for c in lines], makeSolid=False, makeRuled=True)
    occ.synchronize()
    return gmsh.model.getEntities(2)[0][1]


def _mesh(gmsh, held: bool) -> None:
    o = gmsh.option.setNumber
    for k, v in {"MeshSizeFromCurvature": POINTS, "MeshSizeMax": H, "MeshSizeMin": FLOOR, "MeshSizeExtendFromBoundary": 0, "Algorithm": 6}.items():
        o("Mesh." + k, v)
    gmsh.model.mesh.clear()
    for f in gmsh.model.mesh.field.list():
        gmsh.model.mesh.field.remove(int(f))
    for f in BS.field(gmsh, BS.read(gmsh, h=H, floor=FLOOR, points=POINTS, rate=RATE) if held else None):
        gmsh.model.mesh.field.setAsBackgroundMesh(f)
    gmsh.model.mesh.generate(2)


def _off(gmsh, s: int) -> float:
    """How far the triangles' middles stand off the surface."""
    t, x, _ = gmsh.model.mesh.getNodes(2, s, True)
    X = np.zeros((int(t.max()) + 1, 3))
    X[t.astype(int)] = x.reshape(-1, 3)
    T = gmsh.model.mesh.getElementsByType(2, s)[1].reshape(-1, 3).astype(int)
    mid = np.vstack([X[T].mean(axis=1), 0.5 * (X[T] + X[np.roll(T, 1, axis=1)]).reshape(-1, 3)])
    near = np.asarray(gmsh.model.getClosestPoint(2, s, mid.ravel().tolist())[0]).reshape(-1, 3)
    return float(np.linalg.norm(near - mid, axis=1).max())


def test_a_narrow_face_bent_between_its_edges_keeps_its_shape(model):
    s = _rim(model)
    _mesh(model, held=False)
    before = _off(model, s)
    _mesh(model, held=True)
    assert _off(model, s) < before / 8


def test_the_cells_grow_from_the_bend_to_the_edges_at_the_bands_rate(model):
    s = _rim(model)
    got = BS.read(model, h=H, floor=FLOOR, points=POINTS, rate=RATE)
    assert got["faces"] == [s]
    size, at = BS.held()
    lo, hi = model.model.getParametrizationBounds(2, s)
    middle = float(model.model.getCurvature(2, s, [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2])[0])
    assert got["least"] == pytest.approx(2 * math.pi / middle / POINTS, rel=0.1)
    edge = size[np.abs(at[:, 1]) > 1.8]
    assert np.all(edge > 2 * got["least"]) and np.all(edge < got["least"] + RATE * 2.0 + 0.1)
    d = np.linalg.norm(at[:, None] - at[None], axis=2)
    assert np.all(np.abs(size[:, None] - size[None]) <= RATE * d + 1e-9)
    _mesh(model, held=True)
    longs = [c for _d, c in model.model.getEntities(1) if model.model.occ.getMass(1, c) > 20.0]
    for c in longs:
        n = len(model.model.mesh.getElementsByType(1, c)[0])
        assert got["least"] < 40.0 / n < got["least"] + RATE * 2.0 + 0.1


def test_a_flat_body_and_a_round_one_ask_nothing(model):
    model.model.occ.addBox(0, 0, 0, 10, 10, 10)
    model.model.occ.addCylinder(30, 0, 0, 0, 0, 10, 2)
    model.model.occ.addSphere(60, 0, 0, 5)
    model.model.occ.synchronize()
    assert BS.read(model, h=H, floor=FLOOR, points=POINTS, rate=RATE) is None
    assert BS.field(model, None) == [] and BS.told(None) is None and not len(BS.held()[0])


def test_no_curvature_sizing_asks_nothing(model):
    _rim(model)
    assert BS.read(model, h=H, floor=FLOOR, points=0, rate=RATE) is None


def test_a_surface_that_goes_on_past_its_face_asks_only_where_the_face_is(model):
    """A piece cut from the rim beside its bend: the bend is on the surface, not on the face."""
    occ = model.model.occ
    s = _rim(model)
    whole = BS.read(model, h=H, floor=FLOOR, points=POINTS, rate=RATE)["least"]
    keep = occ.addBox(-1, 1.6, -5, 50, 5, 10)
    occ.intersect([(2, s)], [(3, keep)])
    occ.synchronize()
    got = BS.read(model, h=H, floor=FLOOR, points=POINTS, rate=RATE)
    assert got is None or got["least"] > 3 * whole
