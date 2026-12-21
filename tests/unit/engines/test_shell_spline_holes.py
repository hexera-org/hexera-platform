"""SHMESH-142 (gone, wave 9: an always-off switch): a round hole drawn as a few spline pieces in a flat face - near a
circle but not one exactly - takes no round washer; its ring follows its rim (SHMESH-145)."""
from __future__ import annotations

import math

import pytest

from meshpipeline.engines.gmsh import shell_structured as ST


@pytest.fixture
def gm():
    import gmsh

    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("shell")
    yield gmsh
    gmsh.finalize()


def _plate_with_spline_hole(gmsh, r: float = 5.0, wobble: float = 0.004, pieces: int = 4) -> int:
    """A 100 x 80 plate with a hole of radius r drawn as `pieces` B-splines through points a little off the circle
    (radius times 1 +- wobble)."""
    occ = gmsh.model.occ
    n = 12 * pieces
    pts = []
    for i in range(n):
        a = 2 * math.pi * i / n
        rr = r * (1 + wobble * math.cos(3 * a))
        pts.append(occ.addPoint(50 + rr * math.cos(a), 40 + rr * math.sin(a), 0))
    step = n // pieces
    curves = [occ.addBSpline([pts[(k * step + j) % n] for j in range(step + 1)]) for k in range(pieces)]
    hole = occ.addCurveLoop(curves)
    p = [occ.addPoint(x, y, 0) for x, y in ((0, 0), (100, 0), (100, 80), (0, 80))]
    outer = occ.addCurveLoop([occ.addLine(p[i], p[(i + 1) % 4]) for i in range(4)])
    t = occ.addPlaneSurface([outer, hole])
    occ.synchronize()
    return t


def test_a_spline_circle_takes_no_round_washer(gm):
    t = _plate_with_spline_hole(gm)
    ws, skipped, _lines = ST.plan_washers(gm, {t: 0}, {t: 4.0}, lambda r_mm, k: 3.0, 1.0)
    assert all(w.loop is not None for w in ws)              # (no round washer: a ring that follows its rim, SHMESH-145)
