"""engines/gmsh/on_face: the borders drawn in a face's parameters say what the kernel says, and far sooner."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines.gmsh import on_face as O  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh.model.occ
    gmsh.finalize()


def _grid(s: int, n: int = 25) -> np.ndarray:
    lo, hi = gmsh.model.getParametrizationBounds(2, s)
    at = [lo[i] + (np.arange(n) + 0.5) * (hi[i] - lo[i]) / n for i in (0, 1)]
    return np.stack(np.meshgrid(*at, indexing="ij"), axis=-1).reshape(-1, 2)


def _shapes(o):
    ball = o.addSphere(0, 0, 0, 20)
    o.cut([(3, ball)], [(3, o.addCylinder(-30, 0, 0, 60, 0, 0, 6))])          # (a ball bored through)
    cone = o.addCone(60, 0, 0, 0, 0, 40, 20, 4)
    o.cut([(3, cone)], [(3, o.addBox(60, -30, 10, 40, 60, 12))])               # (a notched cone)
    ring = o.addTorus(130, 0, 0, 20, 6)
    o.cut([(3, ring)], [(3, o.addBox(130, 0, -10, 40, 40, 20))])               # (three quarters of a ring)
    pipe = o.addCylinder(200, 0, 0, 0, 0, 60, 10)
    o.cut([(3, pipe)], [(3, o.addCylinder(200, 0, 30, 30, 0, 0, 5))])          # (a pipe with a side hole)
    o.synchronize()


def test_the_drawn_borders_say_what_the_kernel_says(model):
    _shapes(model)
    seen = 0
    for _d, s in gmsh.model.getEntities(2):
        uv = _grid(s)
        told = np.array([gmsh.model.isInside(2, s, p.tolist(), True) > 0 for p in uv])
        assert (O.on_face(gmsh, s, uv) != told).mean() < 0.02, gmsh.model.getType(2, s)
        seen += 0 < told.sum() < len(told)
    assert seen >= 5


def test_a_face_whose_borders_are_drawn_wrong_is_asked_of_the_kernel(model, monkeypatch):
    _shapes(model)
    s = next(s for _d, s in gmsh.model.getEntities(2) if gmsh.model.getType(2, s) == "Torus")
    uv, right = _grid(s), None
    right = np.array([gmsh.model.isInside(2, s, p.tolist(), True) > 0 for p in uv])
    monkeypatch.setattr(O, "_within", lambda p, a, b: np.zeros(len(p), bool))
    assert (O.on_face(gmsh, s, uv) == right).all()

    def lost(*_a):
        raise RuntimeError("no")
    monkeypatch.setattr(O, "_borders", lost)
    assert (O.on_face(gmsh, s, uv) == right).all()


def test_the_kernel_is_asked_a_few_times_only(model, monkeypatch):
    model.addCone(0, 0, 0, 0, 0, 40, 20, 4)
    model.synchronize()
    s = next(s for _d, s in gmsh.model.getEntities(2) if gmsh.model.getType(2, s) == "Cone")
    real, asked = gmsh.model.isInside, []
    monkeypatch.setattr(gmsh.model, "isInside", lambda *a: asked.append(1) or real(*a))
    assert O.on_face(gmsh, s, _grid(s, 64)).all() and len(asked) == O.CHECKED
