"""THE POLE OF A BALL IS NO SMALL EDGE (22 Dec: a box with rounded corners, its wall asked at 1.5 mm, came out with a star of
0.07 mm triangles at every corner, and every check passed). A pole and a cone's tip are curves of the CAD with no length
(1e-12 mm): the rule for edges shorter than a wall cell gave each the smallest cell there is."""
from __future__ import annotations

import json

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM  # noqa: E402
from meshpipeline.engines.bodyfit import edge_sizing as ES  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh.model.occ
    gmsh.finalize()


def _rounded_corner(occ) -> int:
    v = occ.addBox(0, 0, 0, 40, 30, 20)
    occ.synchronize()
    at_corner = [t for _d, t in gmsh.model.getEntities(1)
                 if np.abs(np.asarray(gmsh.model.getBoundingBox(1, t)).reshape(2, 3)).max(axis=1).min() < 1e-3]
    occ.fillet([v], at_corner, [6.0])
    return v


def _points() -> list[int]:
    return [t for _d, t in gmsh.model.getEntities(1) if gmsh.model.occ.getMass(1, t) < 1e-9]


SHAPES = {"a box with one rounded corner": _rounded_corner,
          "a ball": lambda occ: occ.addSphere(0, 0, 0, 10),
          "a cone": lambda occ: occ.addCone(0, 0, 0, 0, 0, 25, 10, 0),
          "a spline surface with closed ends": lambda occ: occ.dilate([(3, occ.addSphere(0, 0, 0, 10))], 0, 0, 0, 2, 1, 0.6)}


@pytest.mark.parametrize("what", SHAPES)
def test_a_pole_asks_no_size(model, what):
    SHAPES[what](model)
    model.synchronize()
    assert _points(), "the shape has a curve with no length"
    assert ES.short_curve_rows(gmsh, h=1.5, floor=0.02) == []


def test_a_small_edge_of_the_part_keeps_its_cells(model):
    """A step 0.01 mm high on a 40 mm box is a feature: its edges stay sized by their own length."""
    model.cut([(3, model.addBox(0, 0, 0, 40, 30, 20))], [(3, model.addBox(39.99, 29.99, -1, 1, 1, 30))])
    model.synchronize()
    rows = ES.short_curve_rows(gmsh, h=1.5, floor=0.001)
    assert {round(r["length"], 4) for r in rows} == {0.01} and len(rows) == 4
    assert all(r["size"] == pytest.approx(0.005) for r in rows)


def test_the_wall_of_a_rounded_corner_has_no_star(tmp_path, model):
    _rounded_corner(model)
    model.synchronize()
    gmsh.write(str(tmp_path / "part.step"))
    gmsh.finalize()
    spec = {"wall_m": 1.5e-3, "min_m": 2e-5, "far_m": 0.02, "curvature_points": 48, "edge_scale": 4.0, "layers": 0, "estimated_cells": 500_000}
    rec: dict = {}
    assert BM.surface(tmp_path, spec, {"file": "part.step", "to_metres": 0.001}, rec) == 0
    gmsh.initialize(interruptible=False)
    raw = (tmp_path / "bodyfit_surface.stl").read_bytes()
    n = int(np.frombuffer(raw[80:84], "<u4")[0])
    t = np.frombuffer(raw[84:84 + 50 * n], np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))["v"].astype(float)
    side = np.linalg.norm(t - np.roll(t, 1, axis=1), axis=2).mean(axis=1)
    asks = 2 * np.pi * 6.0 / 48                                  # (the rounding's own cells: 48 round a turn of 6 mm)
    assert side.min() > 0.5 * asks, json.dumps({"least_mm": float(side.min()), "at": t[side.argmin()].tolist()})
