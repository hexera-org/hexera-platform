# Responsibility: Verify that a curve's direction is read at the point asked for, not at the curve's start
# (engines/gmsh/shell_features._direction_at: gmsh hands a curve's closest parameter back unset).
# Boundaries: one arc and one line built in gmsh here.
from __future__ import annotations

import math

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines.gmsh.shell_features import _direction_at  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("direction")
    yield gmsh
    gmsh.finalize()


@pytest.mark.parametrize("deg", [5.0, 45.0, 80.0])
def test_an_arc_is_read_where_asked(model, deg):
    arc = model.model.occ.addCircle(0, 0, 0, 10.0, angle1=0.0, angle2=0.5 * math.pi)
    model.model.occ.synchronize()
    a = math.radians(deg)
    # (a point off the arc: its nearest point is at the same angle)
    d = _direction_at(model, arc, [11.0 * math.cos(a), 11.0 * math.sin(a), 0.0])
    d = d / np.linalg.norm(d)
    assert abs(float(d @ [-math.sin(a), math.cos(a), 0.0])) == pytest.approx(1.0, abs=1e-6)


def test_a_line_reads_its_own_direction(model):
    occ = model.model.occ
    line = occ.addLine(occ.addPoint(0, 0, 0), occ.addPoint(4, 3, 0))
    occ.synchronize()
    d = _direction_at(model, line, [2.0, 1.5, 1.0])
    assert abs(float(d @ [0.8, 0.6, 0.0])) == pytest.approx(float(np.linalg.norm(d)))
