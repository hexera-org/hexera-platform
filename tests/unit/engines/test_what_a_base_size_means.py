# Responsibility: Verify a base size on the card is one thing on the hex core, snappyHexMesh and cfMesh: through a part it is the size of the cells everywhere in the fluid, the middle too; round a body it is the size on the body, its row says so, and the largest cell far out is a row of its own that every one of them builds.
# Boundaries: the routes' own commands and the case files the mesher starts from; no mesher runs (the lab's built middles are in the hand-over).
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from tests.engine_workspaces import FLOW_RECORD, with_flow_set
from tests.unit.engines.test_count_sets_sizes import _box_stl, _pipe

from meshpipeline.application import card_form as CF
from meshpipeline.engineer.routes import foam_cfd as F
from meshpipeline.engineer.routes import hexcore_internal as HI
from meshpipeline.engines.cfmesh import cfmesh_runner as C
from meshpipeline.engines.snappy import snappy_runner as R

SCENE = {"parts": [{"id": "P1"}], "edges": [], "faces": [{"id": "F1", "parts": ["P1"]}]}
SIZE = {"id": "S", "op": "size", "where": ["all"], "size_mm": 12.0}
FAR = {"id": "D", "op": "domain", "far_cell_mm": 90.0}


def _round(cls, tmp_path, monkeypatch, controls):
    """The case the route writes round a 1 m box, by its real writer."""
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)
    _box_stl(ws / F.SURFACE, (0, 0, 0), (1.0, 0.3, 0.2))
    route, applied = cls(ws / F.SURFACE), []
    monkeypatch.setattr(route, "_stage", lambda *a: "", raising=False)
    (tmp_path / "scene.json").write_text(json.dumps(SCENE))
    (ws / "far_field_request.json").write_text(json.dumps(FLOW_RECORD))
    got, _strategy = route._configure(tmp_path, ws, {"scene": str(tmp_path / "scene.json")}, with_flow_set(controls), applied, [])
    assert got.get("success"), got
    return ws, {r["id"]: r for r in applied}


def _background(ws: Path) -> float:
    """snappyHexMesh's background cell: the largest in the mesh (metres)."""
    text = (ws / "system" / "blockMeshDict").read_text()
    n = [int(v) for v in re.search(r"hex\s*\([^)]*\)\s*\((\d+) (\d+) (\d+)\)", text).groups()]
    pts = [[float(v) for v in p.split()] for p in re.findall(r"\(([-\d.e]+ [-\d.e]+ [-\d.e]+)\)", text.split("vertices")[1].split(";")[0])]
    return max((max(p[i] for p in pts) - min(p[i] for p in pts)) / n[i] for i in range(3))


def _cfmesh(ws: Path, key: str) -> float:
    return float(re.search(rf"\b{key}\s+([-\d.e]+)", (ws / "system" / "meshDict").read_text()).group(1))


# ------------------------------------------------------------------------------------------------- round a body
def test_round_a_body_the_far_cell_asked_is_the_largest_one_built(tmp_path, monkeypatch):
    # (both sizes given: the wall is exactly its own, and the far cell the nearest doubling of it, 12 x 8)
    ws, rows = _round(F.SnappyCfd, tmp_path / "s", monkeypatch, [SIZE, FAR])
    assert _background(ws) == pytest.approx(0.096, rel=0.05) and rows["D"]["done"] and "90 mm far out" in rows["D"]["note"]
    ws, rows = _round(F.CfMeshCfd, tmp_path / "c", monkeypatch, [SIZE, FAR])
    assert _cfmesh(ws, "maxCellSize") == pytest.approx(0.096, rel=0.05) and rows["D"]["done"]


def test_round_a_body_the_row_is_the_size_on_the_body(tmp_path, monkeypatch):
    for k, cls in enumerate((F.SnappyCfd, F.CfMeshCfd)):
        _ws, rows = _round(cls, tmp_path / str(k), monkeypatch, [SIZE])
        assert rows["S"]["done"] and "12 mm on the body" in rows["S"]["note"]
    goal = {"analysis": "cfd", "flow": "external"}
    assert CF.base_label({"goal": goal}) == "Size on the body"
    assert CF.base_label({"goal": {**goal, "flow": "internal"}}) == CF.base_label({"goal": {"analysis": "fea"}}) == CF.SETTINGS[CF.BASE][1]


# ------------------------------------------------------------------------------------------------- through a part
@pytest.mark.parametrize("size_mm", [12.0, 5.0])
def test_through_a_part_snappy_builds_the_middle_at_the_size_too(tmp_path, size_mm):
    h = size_mm * 1e-3
    got = R.configure_internal(tmp_path, {"max_cells": 20_000_000, "wall_m": h, R.WALL_SET: h}, _pipe(tmp_path))
    assert got["success"] and got["wall_cell_m"] == pytest.approx(h, rel=0.1) and got["middle_cell_m"] == pytest.approx(h, rel=0.1)
    assert _background(tmp_path) <= h * 1.1 or "distance" in (tmp_path / "system" / "snappyHexMeshDict").read_text()


def test_through_a_part_the_hex_core_has_no_cell_over_the_size():
    applied: list = []
    cmd = HI.commands([SIZE], SCENE, Path("none.npz"), applied)
    assert cmd["wall_m"] == cmd["max_m"] == pytest.approx(0.012) and "through the part, in the middle as on the wall" in applied[0]["note"]
    # cells that grow from the wall are the graded size, whose far end is a number of its own
    cmd = HI.commands([{"id": "G", "op": "graded_size", "from": ["all"], "near_mm": 3, "far_mm": 12, "over_mm": 40}], SCENE, Path("none.npz"), [])
    assert (cmd["wall_m"], cmd["max_m"]) == (pytest.approx(0.003), pytest.approx(0.012))


def test_through_a_part_cfmesh_is_given_one_size():
    route, applied = F.CfMeshInside.__new__(F.CfMeshInside), []
    rec = {"openings": {"inlet": {"area": 0.0044}, "outlet": {"area": 0.0044}}, "roles": {"inlet": "inlet", "outlet": "outlet"},
           "bbox_min": [0, 0, 0], "bbox_max": [0.2, 0.2, 0.1]}
    s = route.inside_strategy([SIZE], SCENE, rec, applied, [])
    assert s[C.EVEN] == pytest.approx(0.012) and "wall_cell" not in s and "in the middle as on the wall" in applied[0]["note"]


def test_snappy_follows_the_square_corners_of_a_part_inside_and_out(tmp_path):
    # inside a part the edge finder was given 30 where a square corner is 90 between its faces,
    # so it marked the rims of the openings only and the duct's corners were cut by up to 10 mm
    from meshpipeline.engines.snappy import snappy_runner as SR
    from meshpipeline.engines.snappy import wall_price as WP
    c = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6)]                    # a duct along z's sides, open at z
    tris = [t for q in quads for t in ((c[q[0]], c[q[1]], c[q[2]]), (c[q[0]], c[q[2]], c[q[3]]))]
    src = tmp_path / "wall_src.stl"
    with src.open("w") as fh:
        SR._write_solid(fh, "wall", tris)
    for name, prep in (("in", lambda ws: SR.prepare_surface_internal(ws, surfaces_src={"wall": str(src)})),
                       ("out", lambda ws: SR.prepare_surface(ws, geometry_file="input.stl", wall_patch="wall"))):
        ws = tmp_path / name
        ws.mkdir()
        (ws / "input.stl").write_bytes(src.read_bytes())
        prep(ws)
        angle = WP.included_angle_of(ws)
        assert WP.feature_length(src, angle) == pytest.approx(12.0), name             # its 4 corners and its 8 rim edges
