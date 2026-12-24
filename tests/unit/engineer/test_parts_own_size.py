# Responsibility: the size Opus reads of a part and of a face is that of its own surface, as the whole part's is, never the box gmsh
#   gives round a curved face's control points.
# Boundaries: a plate drawn here; no mesh is built.
# Collaborates with: engineer/gmsh_facts.py (scene_facts).
from __future__ import annotations

import pytest


def test_a_round_faces_size_is_not_cut_by_the_corners_it_is_drawn_with():
    """A small disc in a long part: the triangles it is drawn with stay inside the circle, its size does not."""
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 400, 3.5)
        gmsh.model.occ.synchronize()
        facts, _arrays = GF.scene_facts(gmsh)
    finally:
        gmsh.finalize()
    for r in [*facts["parts"], *facts["faces"]]:
        x0, y0, _z0, x1, y1, _z1 = r["box_mm"]
        assert (x1 - x0, y1 - y0) == pytest.approx((7, 7), rel=1e-3), r


def test_a_curved_parts_size_is_its_own_not_its_control_points():
    """A plate whose top is a curve through a control point at 20 mm: the curve itself only reaches 10 mm."""
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        a, b, c, d = (occ.addPoint(x, y, 0) for x, y in ((0, 0), (30, 0), (30, -5), (0, -5)))
        top = occ.addBezier([a, occ.addPoint(15, 20, 0), b])
        loop = occ.addCurveLoop([top, occ.addLine(b, c), occ.addLine(c, d), occ.addLine(d, a)])
        occ.extrude([(2, occ.addPlaneSurface([loop]))], 0, 0, 4)
        occ.synchronize()
        facts, _arrays = GF.scene_facts(gmsh)
    finally:
        gmsh.finalize()
    (part,), curved = facts["parts"], [f for f in facts["faces"] if f["kind"] != "Plane"]
    assert part["box_mm"] == pytest.approx(facts["box_mm"], abs=0.05) and part["box_mm"][4] == pytest.approx(10, abs=0.2)
    assert curved and all(f["box_mm"][4] == pytest.approx(10, abs=0.2) for f in curved)
