# Responsibility: Verify that a size in a cylinder or a cone region (and a box, sphere or point) is carried out by gmsh: the region's own field holds the size inside it and grows to the size outside past its side and its ends, on the gmsh routes' wall sizing and the gmsh flow route's air.
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer.gmsh_sizes import REGION_KINDS, _ref_kind  # noqa: E402
from meshpipeline.engines.region_size import axis_region_expr, region_field  # noqa: E402


def _edges_near(ref: dict, inside: float, outside: float, thickness: float, points) -> list[float]:
    """Mesh a 120 mm box with one region field as the background and give the mean tetrahedron edge near each point."""
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("regions")
        gmsh.model.occ.addBox(0, 0, 0, 120, 120, 120)
        gmsh.model.occ.synchronize()
        f = region_field(gmsh.model.mesh.field, ref, inside, outside, thickness)
        gmsh.model.mesh.field.setAsBackgroundMesh(f)
        for opt in ("Mesh.MeshSizeExtendFromBoundary", "Mesh.MeshSizeFromPoints", "Mesh.MeshSizeFromCurvature"):
            gmsh.option.setNumber(opt, 0)
        gmsh.model.mesh.generate(3)
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        X = np.asarray(xyz).reshape(-1, 3)
        idx = {int(t): i for i, t in enumerate(tags)}
        _types, en = gmsh.model.mesh.getElementsByType(4)
        T = np.array([idx[int(v)] for v in en]).reshape(-1, 4)
    finally:
        gmsh.finalize()
    C = X[T].mean(axis=1)
    e = np.mean([np.linalg.norm(X[T[:, i]] - X[T[:, j]], axis=1) for i, j in ((0, 1), (1, 2), (2, 3), (0, 3))], axis=0)
    out = []
    for p in points:
        near = np.linalg.norm(C - np.asarray(p, float), axis=1) < 5.0
        out.append(float(e[near].mean()))
    return out


def test_every_region_kind_is_a_region_to_the_sizer():
    for ref in ({"box": [0, 0, 0, 1, 1, 1]}, {"sphere": [0, 0, 0, 1]}, {"point": [0, 0, 0], "radius_mm": 1},
                {"cylinder": [0, 0, 0, 1, 0, 0, 1]}, {"cone": [0, 0, 0, 1, 0, 0, 1, 0]}):
        assert _ref_kind(ref)[0] in REGION_KINDS and _ref_kind(ref)[0] == next(iter(ref))


def test_a_cone_region_holds_its_size_inside_and_grows_out_past_its_side_and_ends():
    """A cone from (30, 60, 60) r 20 to (90, 60, 60) r 6 at 3 mm, 12 mm elsewhere, a 10 mm ramp: fine inside at both
    ends, coarse well past its side and past its tip on the axis (gmsh's Frustum field meshed nothing; 18 Dec)."""
    cone = {"cone": [30, 60, 60, 90, 60, 60, 20, 6]}
    got = _edges_near(cone, 3.0, 12.0, 10.0, [[38, 60, 60], [84, 60, 60], [60, 60, 60 + 13 + 14], [110, 60, 60]])
    assert got[0] < 4.5 and got[1] < 4.5, got
    assert got[2] > 8.0 and got[3] > 8.0, got


def test_a_cylinder_on_a_slanted_axis_is_measured_along_its_own_axis():
    cyl = {"cylinder": [20, 20, 20, 100, 100, 100, 8]}
    got = _edges_near(cyl, 3.0, 12.0, 6.0, [[60, 60, 60], [60, 60, 60 + 30], [110, 110, 110]])
    assert got[0] < 4.5 and got[1] > 8.0 and got[2] > 8.0, got


def test_the_expression_reads_negative_places_without_a_double_minus():
    expr = axis_region_expr({"cone": [-50, 0, 0, 50, 0, 0, 5, 1]}, 2.0, 10.0, 4.0)
    assert "--" not in expr and "e-" not in expr and "e+" not in expr


def _cells():
    """A 1 mm lattice of cell centres over a 40 mm cube: 5 mm cells in x < 20, 6 mm beyond."""
    g = np.arange(0.5, 40, 1.0)
    C = np.array(np.meshgrid(g, g, g, indexing="ij")).reshape(3, -1).T
    return C, np.where(C[:, 0] < 20, 5.0, 6.0)


def test_a_solid_part_is_measured_outside_the_regions_asked_finer_and_faces_on_their_own_elements():
    """The body's 6 mm is measured by volume without the 5 mm box, a face by area on its own elements; coarser than asked
    makes a command not done."""
    from meshpipeline.engineer.asked_places import finer
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.engineer.size_rows import solid_rows
    C, H = _cells()
    O = np.ones(len(H), dtype=np.int64)
    box = {"box": [0, 0, 0, 19.9, 40, 40]}
    controls = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0},
                {"id": "C2", "op": "size", "where": [box, "F3"], "size_mm": 5.0}]
    applied = [{"id": "C1", "op": "size", "done": True, "note": "every part at 6 mm"},
               {"id": "C2", "op": "size", "done": True,
                "note": "the box region at 5 mm; F3 at 5 mm (finer than the 6 mm around it)"}]
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F3", "parts": ["P1"]}]}

    def built(ctl):
        return MeshFacts({"parts": {"P1": {}}, "finer": finer(ctl, scene, 0.3)},
                         {"C": C, "H": H, "O": O, "SC": np.array([[40.0, 20, 20]]), "SH": np.array([5.6]), "SW": np.ones(1),
                          "SO": np.array([3])})
    solid_rows(controls, applied, built(controls))
    assert applied[0]["note"].startswith("every part measured 6 mm against the 6 mm asked (the middle size by volume; "
                                         "measured on the "), applied
    assert applied[1]["note"].startswith("the box region measured 5 mm against the 5 mm asked"), applied
    assert "F3 measured 5.6 mm, 12% coarser than the 5 mm asked" in applied[1]["note"], applied
    assert applied[0]["done"] is True and applied[1]["done"] is False
    applied = [{"id": "C1", "op": "size", "done": True, "note": "every part at 8 mm"}]
    one = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 8.0}]
    solid_rows(one, applied, built(one))
    assert "finer than the 8 mm asked" in applied[0]["note"]
    assert applied[0]["done"] is True


def test_a_size_the_mesher_itself_misses_says_why_either_way():
    """Split hexahedra (and frontal on thick parts) land only near the size: a row that misses says that, coarser or
    finer, beside any other reason; one that lands says nothing more. Within 10% coarser the command is still done."""
    from meshpipeline.engineer.routes.gmsh_fea import SPLIT_WHY
    from meshpipeline.engineer.size_rows import words
    w, done = words("every part", 1.855, 2.0, why_off=SPLIT_WHY)
    assert w == f"every part measured 1.85 mm, 7% finer than the 2 mm asked (the middle size by volume; {SPLIT_WHY})"
    assert done
    w, done = words("every part", 2.12, 2.0, why_off=SPLIT_WHY)
    assert "6% coarser" in w and SPLIT_WHY in w and done
    w, done = words("every part", 2.41, 3.0, why_off=SPLIT_WHY, where="measured on the 80% of it")
    assert w.endswith(f"(the middle size by volume; {SPLIT_WHY}; measured on the 80% of it)") and done
    assert words("every part", 3.96, 4.0, why_off=SPLIT_WHY)[0] == \
        "every part measured 3.96 mm against the 4 mm asked (the middle size by volume)"
    assert words("every part", 2.3, 2.0, why_off=SPLIT_WHY)[1] is False          # 15% coarser: not done
