# Responsibility: INT-tmp26 / INT-tmp42 / INT-tmp48 - the internal plan's cell ceiling and its estimate, held to no clock.
# Boundaries: synthetic inputs; no mesher runs.
from __future__ import annotations

import numpy as np
import pytest
from tests.unit.engines.test_bodyfit_internal import _field

from meshpipeline.engines.bodyfit import internal_plan as IP


def test_the_plan_is_never_held_to_a_clock():
    # INT-tmp42 / INT-tmp48 (amends INT-tmp11): no cells-for-time - the plan's size never comes from a measured second
    assert not hasattr(IP, "cells_for_time")
    assert IP.first_mesh_rate(64) == pytest.approx(2 * IP.first_mesh_rate(16), rel=1e-6)   # the fixed rate, said only


# ---------------------------------------------------------------- INT-tmp26: the ceiling and the estimate

def test_the_estimate_counts_one_tetrahedron_per_wall_triangle_once():
    a = np.full(100, 1e-4)
    h = np.full(100, 1e-3)
    tris = IP.TRI_MADE_PER_LAW * IP.wall_triangles(a, h)
    tets = IP.estimate_sized(1e-4, a, h, 0)
    assert IP.estimate_sized(1e-4, a, h, 10) == pytest.approx(tets + 10 * tris, rel=1e-6)


def test_under_the_limit_the_plan_keeps_the_cells_across_it_was_asked_for():
    # the internal plan passes one line as both its budget and its limit: under it nothing is squeezed
    P, F, R = _field()
    kw = {"points": P, "faces": F, "radius": R, "port_diameters": [0.05, 0.05], "volume_m3": 3e-5,
          "wall_area_m2": 6e-3, "layers": 10}
    free = IP.make_sizes(cell_limit=10 ** 12, soft_budget=10 ** 12, **kw)
    assert free["cells_across"] == pytest.approx(IP.CELLS_ACROSS) and free["needed_cells"] == free["estimated_cells"]
    line = int(1.01 * free["estimated_cells"])
    same = IP.make_sizes(cell_limit=line, soft_budget=line, **kw)
    assert same["cells_across"] == pytest.approx(IP.CELLS_ACROSS) and not same["notes"]
    held = IP.make_sizes(cell_limit=int(0.5 * free["estimated_cells"]),
                         soft_budget=int(0.5 * free["estimated_cells"]), **kw)
    assert held["estimated_cells"] < free["estimated_cells"] and held["notes"]
    assert held["needed_cells"] == free["estimated_cells"]


def test_the_internal_aim_is_the_external_one():
    from meshpipeline.engines import cell_need as CN
    from meshpipeline.engines.bodyfit import plan as P
    assert P.cell_aim() <= CN.build_without_asking()
    assert CN.build_without_asking() == 20_000_000
