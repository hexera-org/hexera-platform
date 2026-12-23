# Responsibility: Verify that snappyHexMesh builds the layer heights asked (the whole stack, the first layer, both) and
#   that a layers row or a wall size it did not carry out is never said as done.
# Boundaries: the route's command code and the case text; nothing is meshed.
from __future__ import annotations

import re

import pytest

from meshpipeline.engineer.routes import foam_cfd as F
from meshpipeline.engines.snappy.snappy_runner import set_layer_heights

SCENE = {"faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}], "edges": [], "parts": [{"id": "P1"}]}
CASE = ("addLayersControls { relativeSizes true; layers { wall { nSurfaceLayers 4; } }\n"
        "  expansionRatio 1.5; finalLayerThickness 0.35; minThickness 0.05; nGrow 0; }\n"
        "meshQualityControls { minVol 1e-13; minDeterminant 0.001; relaxed { maxNonOrtho 75; } }")


def _ask(monkeypatch, *controls):
    import meshpipeline.cad.analysis as A
    monkeypatch.setattr(A, "recommend_refinement", lambda *a, **k: {"base_cell": 0.016, "afford_level": 2})
    route, applied = F.SnappyCfd.__new__(F.SnappyCfd), []
    got = route.strategy([{"op": "layers", "where": ["all"], **c} for c in controls], SCENE, {}, applied, [])
    return route, got, applied


def _num(text, key):
    return float(re.search(rf"\b{key}\s+([-+0-9.eE]+);", text)[1])


def test_the_total_height_is_written_in_metres_and_needs_no_wall_size(monkeypatch):
    _r, s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "growth": 1.5, "total_mm": 2.0})
    assert s["stack_m"] == pytest.approx(2e-3) and "first_layer_m" not in s and "2 mm in all" in rows[0]["note"]
    d = set_layer_heights(CASE, n_layers=4, growth=1.5, wall_cell_m=2e-3, stack_m=s["stack_m"])
    assert "relativeSizes false;" in d and _num(d, "thickness") == pytest.approx(2e-3) and "finalLayer" not in d


def test_thin_layers_get_the_bars_they_can_pass_and_no_height_leaves_the_case_alone():
    d = set_layer_heights(CASE, n_layers=4, growth=1.2, wall_cell_m=2e-3, first_m=1e-5)
    assert _num(d, "firstLayerThickness") == pytest.approx(1e-5)
    assert _num(d, "minVol") < 1e-13 and "relaxed { minDeterminant" in d
    assert set_layer_heights(CASE, n_layers=4, growth=1.2, wall_cell_m=2e-3) == CASE
    assert set_layer_heights(CASE, n_layers=0, growth=1.2, wall_cell_m=2e-3, stack_m=1e-3) == CASE


def test_a_first_layer_and_a_total_set_the_growth_between_them(monkeypatch):
    _r, s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "first_mm": 0.1, "total_mm": 0.8})
    g = s["expansion_ratio"]
    assert sum(1e-4 * g ** k for k in range(4)) == pytest.approx(8e-4, rel=1e-6) and rows[0]["done"]


@pytest.mark.parametrize("ask", [{"growth": 1.2, "total_mm": 5.0}, {"total_mm": 0.2}])
def test_heights_that_cannot_all_hold_are_not_said_as_done(monkeypatch, ask):
    _r, s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "first_mm": 0.1, **ask})
    assert s["first_layer_m"] == pytest.approx(1e-4)
    assert not rows[0]["done"] and "the first layer was kept" in rows[0]["note"]


def test_the_row_carries_what_was_asked_for_the_finished_mesh_to_answer(monkeypatch):
    """(what stands on the wall is said from the mesh itself, for every mesher: engines/test_layer_walls)"""
    route, _s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "total_mm": 2.0})
    route.built_rows({}, rows)
    assert rows[0]["done"] and rows[0]["asked"] == {"layers": 4, "height_mm": 2.0} and "built" not in rows[0]


def test_the_row_says_where_the_layers_fell_short(monkeypatch, tmp_path):
    import numpy as np

    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engines import layer_walls as LW
    from meshpipeline.engines.bodyfit import polymesh_surface as PS
    here, there = [[k, 0, 0] for k in range(5)], [[500, k, 0] for k in range(3)]
    C = np.array(here + there + [[k, 90, 0] for k in range(92)], float)
    np.savez(tmp_path / LW.FACES_FILE, ids=np.arange(100), count=np.r_[[0] * 5, [2] * 3, [4] * 92], area=np.ones(100))
    monkeypatch.setattr(PS, "read_boundary_patches", lambda _pm: [{"name": "wall", "start_face": 0, "n_faces": 100}])
    _r, _s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "total_mm": 2.0})
    rows[0]["asked"] = {"layers": 4}
    FC._layers_short(rows, tmp_path, ["wall"], 4, C)
    assert rows[0]["short"] == {"faces": 8, "of": 100, "with_none": 5, "places": 2, "most_at": [
        {"at_mm": [2.0, 0.0, 0.0], "how_many": 5, "across_mm": 4.0}, {"at_mm": [500.0, 1.0, 0.0], "how_many": 3, "across_mm": 2.0}]}
    del rows[0]["short"]
    FC._layers_short(rows, tmp_path, ["wall"], 2, C[:7])                       # (another mesh's count is not this wall's)
    assert "short" not in rows[0]


def test_each_cad_face_is_told_the_layers_it_got_itself(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import numpy as np

    from meshpipeline.engineer.acceptance import measure
    from meshpipeline.engineer.routes import built_sizes as BS
    from meshpipeline.engineer.routes import foam_cfd as FC
    from meshpipeline.engines import layer_walls as LW
    from meshpipeline.engines.bodyfit import polymesh_surface as PS
    # one wall patch over three CAD faces: F1 lost a corner (two of ten bare, two at 3 of 6), F2 has them all on faces ten times
    # as large, F3 has none at all; the middle of the wall has all 6
    area = np.r_[np.full(10, 1.0), np.full(10, 10.0), np.full(5, 2.0)]
    np.savez(tmp_path / LW.FACES_FILE, ids=np.arange(7, 32), count=np.r_[0, 0, 3, 3, np.full(16, 7), np.zeros(5, int)], area=area)
    monkeypatch.setattr(PS, "read_boundary_patches", lambda _pm: [{"name": "far", "start_face": 0, "n_faces": 7},
                                                                  {"name": "wall", "start_face": 7, "n_faces": 25}])
    owner, asked = np.repeat([1, 2, 3], [10, 10, 5]), {"layers_requested": 6}
    scene = {"faces": [{"id": f"F{k}"} for k in (1, 2, 3)], "parts": [{"id": "P1"}, {"id": "P2"}]}
    got = BS.by_cad_face(tmp_path, asked, ["wall"], owner, scene)
    assert got == {"F1": {"layers": 4.2, "of": 6, "fewer_pct": 20.0, "none_pct": 20.0, "area": 10.0, "each": {0: 20.0, 3: 20.0, 6: 60.0}},
                   "F2": {"layers": 6.0, "of": 6, "fewer_pct": 0.0, "none_pct": 0.0, "area": 100.0, "each": {6: 100.0}},
                   "F3": {"layers": 0.0, "of": 6, "fewer_pct": 0.0, "none_pct": 100.0, "area": 10.0, "each": {0: 100.0}}}
    facts = {"part_faces": {"P1": ["F1", "F2"], "P2": ["F3"]}}
    assert BS.layers_onto(facts, 6.0, got, scene) is got
    assert facts["layers"] == {"all": 6.0, "P1": 5.84, "P2": 0.0, "F1": 4.2, "F2": 6.0, "F3": 0.0}
    assert facts["layer_cover"] == {"F1": 80.0, "F2": 100.0, "F3": 0.0} and facts["layer_shares"]["F3"] == {0: 100.0}
    rows = [{"op": "layers", "built": {"layers": 5.1}, "note": "6 layers"}]
    FC._by_wall(got, rows)
    assert rows[0]["note"] == "6 layers; wall by wall: F3 0 of 6, F1 4.2 of 6, all of them on the other 1"
    assert rows[0]["walls"][1] == {"face": "F1", "layers": 4.2, "of": 6, "fewer_pct": 20.0, "none_pct": 20.0}
    # a wall that was not counted, or another mesh's count: no face is given the whole wall's number, and none is read as measured
    assert LW.by_face(tmp_path, ["ground"]) is None and BS.by_cad_face(tmp_path, asked, ["wall", "far"], owner, scene) == {}
    BS.layers_onto(facts, 6.0, {}, scene)
    assert facts["layers"] == {"all": 6.0}
    said = lambda *at: measure({"measure": {"what": "layer_count", "where": list(at)}}, SimpleNamespace(facts=facts), "bodyfit")      # noqa: E731
    assert said("all") == 6.0 and said("F3") is None and said("all", "F3") is None


def test_only_the_last_layers_command_is_said_as_done(monkeypatch):
    _r, s, rows = _ask(monkeypatch, {"id": "a", "count": 4, "total_mm": 2.0}, {"id": "b", "count": 3})
    assert s["n_layers"] == 3 and "stack_m" not in s and [r["done"] for r in rows] == [False, True]


def test_layers_asked_on_one_face_are_not_said_as_done(monkeypatch):
    assert not _ask(monkeypatch, {"id": "l", "count": 3, "where": ["F1"]})[2][0]["done"]


@pytest.mark.parametrize(("level", "done"), [(3, True), (5, False), (1, False)])
def test_a_wall_size_the_case_was_not_written_with_is_not_done(monkeypatch, level, done):
    route, _s, rows = _ask(monkeypatch, {"id": "s", "op": "size", "size_mm": 2.0})
    route.configured_rows({"surface_level": [level, level], "divisions": [10] * 3, "domain_min": [0] * 3,
                           "domain_max": [0.16] * 3}, rows)
    assert rows[0]["done"] is done


def test_through_a_part_the_total_height_is_written_in_metres_too(tmp_path):
    from meshpipeline.engines.snappy.snappy_runner import render_internal_case
    (tmp_path / "system").mkdir()
    render_internal_case(tmp_path, names={"wall": "wall", "inlet": "inlet"}, features={"wall": "wall.eMesh", "inlet": "inlet.eMesh"}, interior_point=(0.05, 0.0, 0.0),
                         bbox_min=[0.0, -0.01, -0.01], bbox_max=[0.1, 0.01, 0.01], base_cell=0.008, surface_level=2,
                         feature_level=3, n_layers=4, expansion_ratio=1.3, stack_m=8e-4)
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    assert "relativeSizes false;" in d and _num(d, "thickness") == pytest.approx(8e-4) and "finalLayer" not in d
