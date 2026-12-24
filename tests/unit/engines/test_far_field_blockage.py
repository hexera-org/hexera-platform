# Responsibility: Verify how much of the far field's section a body blocks is measured on the body, and that the extent gate takes more room than asked.
# Boundaries: pure over plain boxes and triangles; no mesher is run.
from __future__ import annotations

import pytest

from meshpipeline.engines import far_field as FF
from meshpipeline.engines.domain_extent_gate import check_domain_extents


def _disc(d: float, t: float) -> list:
    """A square plate d x d facing +x, t thick (two big faces, four thin ones): frontal area d^2 along x."""
    x0, x1, h = 0.0, t, d / 2
    q = [((x0, -h, -h), (x0, h, -h), (x0, h, h)), ((x0, -h, -h), (x0, h, h), (x0, -h, h)),
         ((x1, -h, -h), (x1, h, h), (x1, h, -h)), ((x1, -h, -h), (x1, -h, h), (x1, h, h))]
    return q


def test_projected_areas_are_half_the_summed_projection():
    a = FF.projected_areas(_disc(0.3, 0.06))
    assert a[0] == pytest.approx(0.09) and a[1] == pytest.approx(0.0) and a[2] == pytest.approx(0.0)


def test_the_prose_extent_gate_takes_more_room_to_the_side():
    geom = {"geometry": {"domain_box": {"xmin": -5, "xmax": 11, "ymin": -9, "ymax": 10, "zmin": -9, "zmax": 10},
                         "body_box": {"xmin": 0, "xmax": 1, "ymin": 0, "ymax": 1, "zmin": 0, "zmax": 1},
                         "reference_length": 1.0}}
    ok, why = check_domain_extents({"upstream": 5, "downstream": 10, "lateral": 5}, geom)
    assert ok, why
    geom["geometry"]["domain_box"]["ymin"] = -3                # less room than asked is still a miss
    assert not check_domain_extents({"upstream": 5, "downstream": 10, "lateral": 5}, geom)[0]
