# Responsibility: Verify a size on edges, on faces or in a region is built by snappyHexMesh round a body and through a part: each place at a level of its own whose cells are the size asked, the background chosen so that it is one of its halvings where the wall's size is ours, and each row says what was written where that is not the size asked.
# Boundaries: the routes' own commands and the case files the mesher starts from, on small scenes; no mesher runs (the lab's built sizes are in the hand-over).
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pytest
from tests.engine_workspaces import with_flow_set
from tests.unit.engines.test_count_sets_sizes import _box_stl, _pipe

from meshpipeline.cad.stl_io import read_stl_triangles
from meshpipeline.engineer import settable as ST
from meshpipeline.engineer.routes import foam_cfd as F
from meshpipeline.engineer.routes.hexcore import flow_round
from meshpipeline.engines.snappy import sized_places as SP
from meshpipeline.engines.snappy import snappy_runner as R

#: a box 1 x 0.3 x 0.2 m: its end (F1), two of its long edges
SCENE = {"parts": [{"id": "P1", "faces": ["F1", "F2"]}], "edges": [{"id": "E1"}, {"id": "E2"}],
         "faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}]}
WALL = {"id": "S", "op": "size", "where": ["all"], "size_mm": 16.0}


def _scene(folder: Path) -> Path:
    """The scene's drawn surface and edges, in mm, as the engineer keeps them."""
    end = [[0, 0, 0], [0, 300, 0], [0, 300, 200], [0, 0, 200]]
    np.savez(folder / "scene.npz", X=np.array(end, float), T=np.array([[0, 2, 1], [0, 3, 2]]), F=np.array([1, 1]),
             L=np.array([[0, 0, 0], [400, 0, 0], [1000, 0, 0], [0, 300, 0], [1000, 300, 0]], float), Lc=np.array([1, 1, 1, 2, 2]))
    (folder / "scene.json").write_text(json.dumps(SCENE))
    return folder / "scene.json"


def _round(tmp_path, monkeypatch, controls):
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)
    _box_stl(ws / F.SURFACE, (0, 0, 0), (1.0, 0.3, 0.2))
    route, applied = F.SnappyCfd(ws / F.SURFACE), []
    monkeypatch.setattr(route, "_stage", lambda *a: "", raising=False)
    controls = with_flow_set(controls)
    flow_round(ws, {}, controls)
    got, _plan = route._configure(tmp_path, ws, {"scene": str(_scene(tmp_path))}, controls, applied, [])
    if got.get("success"):
        route.configured_rows(got, applied)
    return ws, got, {r["id"]: r for r in applied}


def _levels(ws: Path) -> dict[str, tuple[str, float, int]]:
    """Each refinement of the case: (its mode, its distance, its level)."""
    text = (ws / "system" / "snappyHexMeshDict").read_text().split("refinementRegions")[1].split("locationInMesh")[0]
    return {n: (m, float(d), int(lv)) for n, m, d, lv in
            re.findall(r"(\w+)\s*\{\s*mode (\w+); levels \(\(([-\d.e]+) (\d+)\)", text)}


def _cell(got: dict, level: int) -> float:
    return got["wall_cell_m"] * 2.0 ** (got["surface_level"][0] - level)


def test_round_a_body_an_edge_and_a_face_get_the_size_asked_and_the_wall_keeps_its_own(tmp_path, monkeypatch):
    ws, got, rows = _round(tmp_path, monkeypatch, [
        WALL, {"id": "E", "op": "size", "where": ["E1", "E2"], "size_mm": 4.0}, {"id": "F", "op": "size", "where": ["F1"], "size_mm": 8.0}])
    assert got["success"] and got["wall_cell_m"] == pytest.approx(0.016, rel=0.05)
    lv = _levels(ws)
    assert _cell(got, lv["sized_0"][2]) == pytest.approx(0.004, rel=0.05) and _cell(got, lv["sized_1"][2]) == pytest.approx(0.008, rel=0.05)
    assert lv["sized_0"][:2] == ("distance", pytest.approx(3 * 0.004, rel=0.05))
    assert rows["E"]["done"] and rows["F"]["done"] and "4 mm along E1, E2" in rows["E"]["note"] and "written" not in rows["E"]["note"]
    # the edges are a strip along them, never a line to snap to; the wall's own sharp edges are what they were
    strip = np.asarray(read_stl_triangles(ws / "constant" / "triSurface" / SP.FOLDER / "sized_0.stl"), float).reshape(-1, 3, 3)
    assert np.ptp(strip[..., 0]) == pytest.approx(1.0) and set(np.round(strip[..., 1].ravel(), 2)) == {0.0, 0.3}
    text = (ws / "system" / "snappyHexMeshDict").read_text()
    assert text.count(".eMesh") == 1 and 'file "refine/sized_0.stl"' in text


def test_a_size_only_at_an_edge_is_one_of_the_halvings_of_our_own_wall_cell(tmp_path, monkeypatch):
    _ws, own, _ = _round(tmp_path / "a", monkeypatch, []) if (tmp_path / "a").mkdir() is None else None
    (tmp_path / "b").mkdir()
    ws, got, rows = _round(tmp_path / "b", monkeypatch, [{"id": "E", "op": "size", "where": ["E1"], "size_mm": 0.7}])
    assert _cell(got, _levels(ws)["sized_0"][2]) == pytest.approx(0.0007, rel=0.05) and rows["E"]["done"]
    # (never much finer than our own: a small size at one edge does not refine the whole wall)
    assert 0.7 < got["wall_cell_m"] / own["wall_cell_m"] < 2.9


def test_a_size_that_is_no_halving_of_the_walls_gets_the_first_under_it_and_a_coarser_one_is_said(tmp_path, monkeypatch):
    _ws, _got, rows = _round(tmp_path, monkeypatch, [
        WALL, {"id": "E", "op": "size", "where": ["E1"], "size_mm": 5.0}, {"id": "F", "op": "size", "where": ["F1"], "size_mm": 40.0}])
    assert rows["E"]["done"] and "written at 4.0" in rows["E"]["note"]
    assert not rows["F"]["done"] and "wall's own 16.1" in rows["F"]["note"]


@pytest.mark.parametrize(("region", "kind", "share"), [
    ({"box": [1200, 0, 0, 1400, 200, 200]}, "searchableBox", 1.0), ({"sphere": [1500, 0, 0, 100]}, "searchableSphere", math.pi / 6),
    ({"point": [1500, 0, 0], "radius_mm": 100}, "searchableSphere", math.pi / 6),
    ({"cylinder": [1500, 0, 0, 1700, 0, 0, 100]}, "searchableCylinder", None), ({"cone": [1500, 0, 0, 1700, 0, 0, 100, 40]}, "searchableCone", None)])
def test_a_region_in_the_air_keeps_its_shape_and_its_size(tmp_path, monkeypatch, region, kind, share):
    (tmp_path / "without").mkdir()
    _w, plain, _r = _round(tmp_path / "without", monkeypatch, [WALL])
    ws, got, rows = _round(tmp_path, monkeypatch, [WALL, {"id": "R", "op": "size", "where": [region], "size_mm": 8.0}])
    assert rows["R"]["done"] and kind in (ws / "system" / "snappyHexMeshDict").read_text()
    assert _levels(ws)["region_0"][0] == "inside" and _cell(got, _levels(ws)["region_0"][2]) == pytest.approx(0.008, rel=0.05)
    if share:
        assert got["estimated_cells"] - plain["estimated_cells"] == pytest.approx(share * 0.2 ** 3 / 0.008 ** 3, rel=0.15)


def test_through_a_part_an_edge_gets_the_size_asked_and_the_rest_stays_even(tmp_path):
    case = _pipe(tmp_path)
    case["places"] = SP.write(tmp_path, _scene(tmp_path).with_suffix(".npz"), [{"id": "E", "size_m": 0.0025, "faces": [], "edges": ["E1"]}])
    got = R.configure_internal(tmp_path, {"max_cells": 20_000_000, "wall_m": 0.01, R.WALL_SET: 0.01}, case)
    assert got["success"] and got["wall_cell_m"] == pytest.approx(0.01, rel=0.05)
    assert got["places"][0]["cell_m"] == pytest.approx(0.0025, rel=0.05) and got["estimated_cells"] > 40_000


def test_the_places_cells_are_paid_for_and_too_many_are_told_before_the_build(tmp_path, monkeypatch):
    (tmp_path / "ok").mkdir()
    ws, got, _ = _round(tmp_path / "ok", monkeypatch, [WALL, {"id": "F", "op": "size", "where": ["F1"], "size_mm": 0.25}])
    cap = int((ws / "system" / "snappyHexMeshDict").read_text().split("maxGlobalCells")[1].split(";")[0])
    assert got["success"] and cap >= got["estimated_cells"] > 5_000_000
    _ws, bad, _ = _round(tmp_path, monkeypatch, [WALL, {"id": "F", "op": "size", "where": ["F1"], "size_mm": 0.02}])
    assert not bad["success"] and "at the places with a size of their own" in bad["error"]


def test_a_place_the_part_does_not_have_is_said(tmp_path, monkeypatch):
    _ws, got, rows = _round(tmp_path, monkeypatch, [WALL, {"id": "E", "op": "size", "where": ["E9"], "size_mm": 4.0}])
    assert got["success"] and "places" not in got and not rows["E"]["done"] and "E9" in rows["E"]["note"]


def test_the_card_knows_snappy_takes_a_size_anywhere():
    for flow in (ST.EXTERNAL, ST.INTERNAL):
        table = ST.of("snappy", flow)
        assert "size.local" in table.rows and all(table.takes_place("size", k) for k in (ST.WALL, ST.FACES, ST.REGION))
