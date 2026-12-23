"""The finest things the CAD draws are told before a mesh is planned (22 Dec: a hinge with edges of 0.005 mm and a corner piece
that runs out to nothing under a round face, found only after three builds)."""
import json

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer.scene import FINEST, FINEST_PLACES, Scene, finest  # noqa: E402


@pytest.fixture
def occ():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh.model.occ
    gmsh.finalize()


def told(tmp_path):
    gmsh.model.occ.synchronize()
    facts, arrays = GF.scene_facts(gmsh)
    (tmp_path / "scene.json").write_text(json.dumps(facts), encoding="utf-8")
    np.savez(tmp_path / "scene.npz", **arrays)
    return Scene(tmp_path / "scene.json")


def test_a_corner_that_runs_out_to_nothing_is_told_with_its_part(occ, tmp_path):
    # a block with a round bar lying on it: between them a corner piece, tangent to the block's top along one line
    r = 1.0
    corner = occ.addBox(-r, 0, 0, r, 5, r)
    bar = occ.addCylinder(-r, 0, r, 0, 5, 0, r)
    occ.fragment([(3, corner)], [(3, bar)])
    occ.synchronize()
    got = told(tmp_path)
    sharp = got.summary()["finest_in_the_cad"]["sharpest_corners"][0]
    place = sharp["places"][0]
    assert sharp["deg"] < 1.0 and not place.get("groove")
    edge = next(e for e in got.facts["edges"] if e["id"] == place["edge"])
    assert abs(edge["middle_mm"][2]) < 1e-6 or abs(edge["middle_mm"][0] + r) < 1e-6
    assert len(edge["parts"]) > 1 and place["part"] in edge["parts"]


def test_the_angle_is_the_cads_own_not_a_triangles(occ, tmp_path):
    occ.addCylinder(0, 0, 0, 0, 0, 4, 1.0)
    got = told(tmp_path)
    rims = [e for e in got.facts["edges"] if e["kind"] == "Circle"]
    assert rims and all(e["wedge_deg"] == pytest.approx(90.0, abs=0.01) and "groove" not in e for e in rims)


def test_a_groove_is_no_corner_and_counts_only_where_nothing_sharper_is(occ, tmp_path):
    block, cut = occ.addBox(0, 0, 0, 4, 4, 4), occ.addBox(2, -1, 2, 3, 6, 3)
    occ.cut([(3, block)], [(3, cut)])
    got = told(tmp_path)
    grooves = [e for e in got.facts["edges"] if e.get("groove")]
    assert [e["middle_mm"] for e in grooves] == [pytest.approx([2, 2, 2])]
    assert grooves[0]["wedge_deg"] == pytest.approx(90.0)


def test_the_shortest_edge_comes_first_with_its_place_and_no_limit(occ, tmp_path):
    base = occ.addBox(0, 0, 0, 10, 10, 1)
    step = occ.addBox(0, 0, 1, 5, 10, 0.004)
    occ.fuse([(3, base)], [(3, step)])
    out = told(tmp_path).summary()["finest_in_the_cad"]
    first = out["shortest_edges"][0]
    assert first["long_mm"] == pytest.approx(0.004, rel=1e-3)
    assert all(p["parts"] and len(p["at_mm"]) == 3 for p in first["places"])
    assert out["narrowest_faces"][0]["wide_mm"] == pytest.approx(2 * 10 * 0.004 / 20.008, rel=1e-2)
    assert all(len(rows) <= FINEST for rows in out.values())
    json.dumps(out)


def test_one_value_is_told_once_with_its_places(occ, tmp_path):
    occ.addBox(0, 0, 0, 10, 10, 10)
    edges = told(tmp_path).summary()["finest_in_the_cad"]["shortest_edges"]
    assert [(e["long_mm"], len(e["places"]), e["more"]) for e in edges] == [(10.0, FINEST_PLACES, 12 - FINEST_PLACES)]


def test_facts_with_nothing_to_say_say_nothing():
    assert finest({"edges": [], "faces": []}) == {}
    assert finest({"edges": [{"id": "E1", "length_mm": 1.0, "faces": []}], "faces": [{"id": "F1", "width_mm": None}]}) == {}


def test_a_face_that_runs_out_between_two_edges_is_told_with_the_place(occ, tmp_path):
    p = [occ.addPoint(*q) for q in ((0, 0, 0), (10, 0, 0), (10, 0.5, 0))]
    loop = occ.addCurveLoop([occ.addLine(p[0], p[1]), occ.addLine(p[1], p[2]), occ.addLine(p[2], p[0])])
    occ.extrude([(2, occ.addPlaneSurface([loop]))], 0, 0, 2)
    tip = told(tmp_path).summary()["finest_in_the_cad"]["sharpest_face_tips"][0]
    assert tip["deg"] == pytest.approx(2.862, abs=0.01)
    assert tip["places"][0]["at_mm"][:2] == pytest.approx([0, 0], abs=1e-6)


def test_a_corner_that_goes_into_a_face_is_no_tip_of_it(occ, tmp_path):
    # a plate with a narrow cut in from one side: the cut's end is a sharp corner of the opening, not of the plate
    p = [occ.addPoint(*q, 0) for q in ((0, 0), (10, 0), (10, 4.9), (5, 5), (10, 5.1), (10, 10), (0, 10))]
    loop = occ.addCurveLoop([occ.addLine(a, b) for a, b in zip(p, p[1:] + p[:1], strict=True)])
    occ.extrude([(2, occ.addPlaneSurface([loop]))], 0, 0, 1)
    got = told(tmp_path)
    assert min(f["sharpest_tip_deg"] for f in got.facts["faces"]) > 80
    assert got.summary()["finest_in_the_cad"]["sharpest_corners"][0]["places"][0]["groove"] is True
