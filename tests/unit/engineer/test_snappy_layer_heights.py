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


@pytest.mark.parametrize(("layers", "high", "faces", "done"),
                         [(4.0, 2.0e-3, 100, True), (3.9, 1.9e-3, 100, False), (4.0, 0.7e-3, 100, False), (1.0, 1.9e-3, 100, False), (0, 0, 0, False)])
def test_the_row_says_what_was_built_and_is_done_only_when_it_is_what_was_asked(monkeypatch, layers, high, faces, done):
    route, _s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "total_mm": 2.0})
    route.built_rows({"per_patch_layers": {"wall": {"faces": faces, "layers_target": 4, "layers": layers,
                                                    "thickness_m": high}}}, rows)
    # (what stands on the wall is said in words from the finished mesh, for every mesher: engines/test_layer_walls)
    assert rows[0]["done"] is done and (faces or "none was built on the wall" in rows[0]["note"])
    if faces:
        assert rows[0]["asked"] == {"layers": 4, "height_mm": 2.0}
        assert rows[0]["built"] == {"layers": layers, "height_mm": high * 1e3}


def test_the_row_says_where_the_layers_fell_short(monkeypatch, tmp_path):
    import numpy as np

    from meshpipeline.engines.snappy.stages import SHORT
    here, there = [[k * 1e-3, 0, 0] for k in range(5)], [[0.5, k * 1e-3, 0] for k in range(3)]
    np.savez(tmp_path / SHORT, X=np.array(here + there), N=np.array([0] * 5 + [2] * 3), W=np.full(8, 4), total=100)
    route, _s, rows = _ask(monkeypatch, {"id": "l", "count": 4, "total_mm": 2.0})
    route.built_rows({"case": str(tmp_path), "per_patch_layers": {"wall": {"faces": 100, "layers_target": 4, "layers": 4.0,
                                                                           "thickness_m": 2e-3}}}, rows)
    assert rows[0]["short"] == {"faces": 8, "of": 100, "with_none": 5, "places": 2, "most_at": [
        {"at_mm": [2.0, 0.0, 0.0], "faces": 5}, {"at_mm": [500.0, 1.0, 0.0], "faces": 3}]}
    assert not rows[0]["done"]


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
