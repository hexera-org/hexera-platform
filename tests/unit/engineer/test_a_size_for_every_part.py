"""A part no size was asked for takes the size the engineer is told it has, everywhere (engineer/gmsh_sizes)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _scene(radius=None):
    b = gmsh.model.getBoundingBox(-1, -1)
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    of = {v: [abs(t) for _d, t in gmsh.model.getBoundary([(3, v)], oriented=False)] for v in vols}
    return {"diag_mm": float(np.linalg.norm(np.subtract(b[3:], b[:3]))),
            "parts": [{"tag": v, "faces": [f"F{s}" for s in of[v]]} for v in vols],
            "faces": [{"tag": s, "parts": [f"P{v}" for v in vols if s in of[v]], "kind": gmsh.model.getType(2, s),
                       "radius_mm": radius} for s in sorted({s for ss in of.values() for s in ss})],
            "edges": [{"tag": t, "parts": [f"P{v}" for v in vols]} for _d, t in gmsh.model.getEntities(1)]}


def _build(controls, radius=None):
    scene = _scene(radius)
    field = SIZES.Sizer(gmsh, scene).run(controls)
    assert field is not None
    SIZES.set_background(gmsh, field)
    gmsh.model.mesh.generate(3)
    return scene


def test_a_ball_nothing_sizes_is_meshed_at_the_size_the_engineer_is_told(model):
    gmsh.model.occ.addSphere(0, 0, 0, 12)
    gmsh.model.occ.synchronize()
    _build([], radius=12.0)                 # (its own curvature size is coarser than the size around it: not refined)
    X = gmsh.model.mesh.getNodes()[1].reshape(-1, 3)
    tets = gmsh.model.mesh.getElementsByType(4)[0]
    vol = float(np.sum(gmsh.model.mesh.getElementQualities(tets, "volume")))
    assert len(tets) > 200 and np.abs(X).max() == pytest.approx(12.0, abs=1e-6)
    assert vol > 0.9 * 4 / 3 * np.pi * 12 ** 3


def test_far_from_a_fine_face_the_elements_grow_to_that_size_and_no_further(model):
    gmsh.model.occ.addBox(0, 0, 0, 100, 10, 10)
    gmsh.model.occ.synchronize()
    end = next(t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getBoundingBox(2, t)[3] < 1)
    scene = _build([{"id": "S1", "op": "size", "where": [f"F{end}"], "size_mm": 8.0}])
    base = SIZES.unset_base_mm(scene["diag_mm"])
    tags, xyz, _u = gmsh.model.mesh.getNodes()
    at = dict(zip(tags.tolist(), xyz.reshape(-1, 3), strict=True))
    ends = gmsh.model.mesh.getElementsByType(1)[1].reshape(-1, 2).tolist()
    assert max(float(np.linalg.norm(at[a] - at[b])) for a, b in ends) < 1.5 * base


def test_a_part_size_that_was_asked_is_not_touched(model):
    gmsh.model.occ.addBox(0, 0, 0, 100, 100, 100)
    gmsh.model.occ.synchronize()
    scene = _scene()
    s = SIZES.Sizer(gmsh, scene)
    s.run([{"id": "S1", "op": "size", "where": ["all"], "size_mm": 50.0}])
    f = gmsh.model.mesh.field
    assert [f.getNumber(t, "VIn") for t in f.list() if f.getType(t) == "Constant"] == [50.0]
