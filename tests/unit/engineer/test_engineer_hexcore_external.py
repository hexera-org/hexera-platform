# Responsibility: The hex core's external-flow settings the engineer can command: the far-field box (each side, in mm or body lengths, the far cells, its own inlet and outlet), the ground under the body, the y+ first layer, several refinement regions (box, sphere, cylinder, cone) measured in the air, layer growth per face group, and the sharp-edge / thin-edge refinement switched off.
# Boundaries: the real hex core planner on a staged synthetic wing (no meshing); pure mapping and drawing elsewhere.
# Collaborates with: meshpipeline.engineer.routes.hexcore, meshpipeline.engines.bodyfit (driver, hexcore, hexcore_block, edge_sizing), meshpipeline.engineer.mesh_facts.
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer import synthetic_parts as SP  # noqa: E402
from tests.unit.engineer.test_engineer_cfd import _surface_in_metres  # noqa: E402

from meshpipeline.engineer.routes import hexcore as HC  # noqa: E402
from meshpipeline.engines.bodyfit.staging import CAD_RECORD  # noqa: E402

D = {"from": "derived", "how": "the test's own numbers"}


def _plan(tmp_path: Path, controls: list[dict], state: dict | None = None) -> tuple[dict, dict]:
    """The wing (100 mm chord along x, 200 mm span along y) planned by the hex core with these commands."""
    base = tmp_path / "base"
    if not base.exists():
        base.mkdir()
        wing = SP.wing(tmp_path, chord=100, span=200)
        (base / "bodyfit_input.brep").write_bytes(wing.read_bytes())
        (base / CAD_RECORD).write_text(json.dumps({"file": "bodyfit_input.brep", "to_metres": 0.001}))
        _surface_in_metres(wing, base / "input.stl")
        (base / "far_field_request.json").write_text(json.dumps({"flow_axis": "+x"}))   # (the run's own flow)
    route = HC.HexCore(base / "bodyfit_input.brep", 1.0, base=base,
                       state=state or {"flow_topology": "external", "up_axis": "+z"})
    run = tmp_path / "run"
    if not (run / "scene" / "scene.json").exists():
        route.scene(run)
    out = run / "builds" / f"b{len(list((run / 'builds').glob('b*'))) + 1 if (run / 'builds').exists() else 1}"
    HC.write_json(out / "job.json", {"cad": route.cad, "unit_to_mm": 1.0, "out": str(out), "controls": controls,
                                     "scene": str(run / "scene" / "scene.json"), "base": str(base),
                                     "state": route.state})
    assert HC.main(["hexcore", "plan", str(out / "job.json")]) == 0
    res = json.loads((out / "result.json").read_text())
    assert res["planned"], res
    return json.loads((out / "plan.json").read_text()), {r["id"]: r for r in res["applied"]}


FLOW = {"id": "C0", "op": "flow", "direction": "+x", "sources": {"direction": D}}
#: how far the box reaches, as every plan sets it (nothing assumes it)
FAR = {"id": "C9", "op": "domain", "unit": "lengths", "upstream": 5, "downstream": 10, "sides": 5, "top": 5, "sources": {}}


def test_the_far_field_box_takes_each_side_and_the_far_cells_asked(tmp_path):
    plan, rows = _plan(tmp_path, [FLOW, {"id": "C1", "op": "domain", "unit": "mm", "upstream": 300, "downstream": 1000,
                                          "sides": 250, "top": 250, "far_cell_mm": 40, "sources": {}}])
    bmin, bmax = np.array(plan["body_min"]) * 1e3, np.array(plan["body_max"]) * 1e3
    dmin, dmax = np.array(plan["domain_min"]) * 1e3, np.array(plan["domain_max"]) * 1e3
    assert abs((bmin[0] - dmin[0]) - 300) < 1 and abs((dmax[0] - bmax[0]) - 1000) < 1
    assert min(bmin[1] - dmin[1], dmax[1] - bmax[1]) >= 249 and abs((dmax[2] - bmax[2]) - 250) < 1
    assert abs(plan["far_m"] - 0.040) < 1e-9
    assert rows["C1"]["done"] and "300 mm upstream, 1000 mm downstream" in rows["C1"]["note"]


def test_the_cells_behind_the_body_are_the_ones_asked_finer_than_the_wall_too(tmp_path):
    plan, _rows = _plan(tmp_path, [FLOW, FAR])
    wall = plan["wall_m"] * 1e3
    for asked, cube in ((1.7 * wall, wall), (0.4 * wall, 0.25 * wall)):
        got, rows = _plan(tmp_path, [FLOW, {**FAR, "id": "C1", "wake_cell_mm": asked}])
        assert abs(got["wake_m"] * 1e3 - asked) < 1e-6 and rows["C1"]["done"], rows["C1"]
        assert f"cubes of {cube:.4g} mm" in rows["C1"]["note"]


def test_a_box_in_body_lengths_is_kept_in_the_length_along_the_flow(tmp_path):
    plan, rows = _plan(tmp_path, [FLOW, {**FAR, "id": "C1", "upstream": 3}])
    assert abs((plan["body_min"][0] - plan["domain_min"][0]) * 1e3 - 3 * plan["ruler_m"] * 1e3) < 1


def test_a_ground_lays_the_floor_under_the_body_and_splits_the_box_when_asked(tmp_path):
    plan, rows = _plan(tmp_path, [FLOW, {"id": "C1", "op": "ground", "up": "+z", "on": True, "sources": {"up": D}},
                                  {**FAR, "id": "C2", "split_box": True}])
    assert plan["ground"]["axis"] == 2 and plan["ground"]["side"] == "min"
    assert abs(plan["domain_min"][2] - plan["ground"]["at_m"]) < 1e-9
    assert plan.get("inlet_name") == "inlet" and plan.get("outlet_name") == "outlet" and plan.get("box_patches")
    assert rows["C1"]["done"] and "stands on the ground" in rows["C1"]["note"]


@pytest.mark.parametrize(("controls", "says"), [
    ([{"id": "C0", "op": "flow", "direction": "+z", "sources": {"direction": D}},
      {"id": "C1", "op": "ground", "up": "+z", "on": True, "sources": {"up": D}}, FAR], ["into the ground"]),
    ([{"id": "C0", "op": "flow", "direction": "+z", "sources": {"direction": D}}], ["which way is up", "set_ground"]),
    ([{"id": "C1", "op": "ground", "up": "+z", "on": False, "sources": {"up": D}}], ["the way the flow runs", "set_flow"]),
    ([{"id": "C0", "op": "flow", "direction": "+x", "sources": {"direction": D}},
      {"id": "C1", "op": "ground", "up": "+z", "on": False, "sources": {"up": D}},
      {**FAR, "sides": None, "top": None}], ["how far the far field reaches", "set_domain: sides, top"])])
def test_a_flow_into_the_ground_or_not_set_is_a_stop_with_its_reason_and_nothing_is_taken_for_it(tmp_path, controls, says):
    _plan(tmp_path, [FLOW, FAR, {"id": "C1", "op": "ground", "up": "+z", "on": False, "sources": {"up": D}}])       # (its scene and base)
    base, run = tmp_path / "base", tmp_path / "run"
    (base / "far_field_request.json").unlink()
    out = run / "builds" / "open"
    HC.write_json(out / "job.json", {"cad": str(base / "bodyfit_input.brep"), "unit_to_mm": 1.0, "out": str(out), "controls": controls,
                                     "scene": str(run / "scene" / "scene.json"), "base": str(base), "state": {"flow_topology": "external"}})
    HC.main(["hexcore", "plan", str(out / "job.json")])
    res = json.loads((out / "result.json").read_text())
    assert not res["planned"] and all(w in res["error"] for w in says), res["error"]


def test_the_y_plus_look_uses_the_platforms_flat_plate_estimate():
    from meshpipeline.engineer.session import EngineerSession
    fake = SimpleNamespace(_look_id=lambda name, a: "L9")
    got = EngineerSession._t_look_y_plus(fake, {"y_plus": 1, "speed_m_s": 30, "length_mm": 1000, "fluid": "air"},
                                         None)
    assert got["look"] == "L9" and 0.005 < got["first_layer_mm"] < 0.05 and "flat plate" in got["how"]
    pipe = EngineerSession._t_look_y_plus(fake, {"y_plus": 30, "speed_m_s": 2, "length_mm": 50, "fluid": "water",
                                                "flow": "internal"}, None)
    assert "smooth pipe" in pipe["how"]
    assert "refused" in EngineerSession._t_look_y_plus(fake, {"y_plus": 1, "length_mm": 1000}, None)


def test_several_regions_each_refine_the_cubes_and_the_tetrahedra():
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import hexcore_block as HB
    applied: list = []
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}], "edges": []}
    plan = HC.plan_overrides({"wall_m": 0.002, "far_m": 0.128, "min_m": 1e-4, "layers": 0, "first_m": 0.0},
                             [{"id": "C1", "op": "size", "size_mm": 8.0, "where": [
                                 {"box": [0, 0, 0, 100, 50, 20]}, {"sphere": [50, 0, 0, 30]},
                                 {"cylinder": [0, 0, 0, 200, 0, 0, 15]}, {"point": [10, 10, 10], "radius_mm": 5}]}],
                             scene, applied)
    assert [list(r)[0] for r in plan["regions"]] == ["box", "sphere", "cylinder", "sphere"]
    assert all(abs(r["m"] - 0.008) < 1e-12 for r in plan["regions"]) and applied[0]["done"]
    spec = {**plan, "domain_min": [-1, -1, -1], "domain_max": [2, 1, 1], "growth_rate": 0.3}
    core = HX.plan_core(spec)
    assert core["region_levels"] == [4, 4, 4, 4]                           # 128 mm cubes halved 4 times: 8 mm
    far = np.zeros((1, 3, 3)) + [[-0.9, -0.9, -0.9], [-0.89, -0.9, -0.9], [-0.9, -0.89, -0.9]]      # a wall out of the way
    size = np.array([3.0, 2.0, 2.0]) / core["block_counts"]
    top, smaller = HB.cube_steps(spec, {**core, "distance_levels": [], "levels": 0}, far, size)
    P = np.array([[0.05, 0.02, 0.01], [0.05, 0.0, 0.029], [0.19, 0.0, 0.014], [0.01, 0.01, 0.006], [0.5, 0.5, 0.5],
                  [0.21, 0.0, 0.0]])
    assert top == 4 and smaller(3, P, np.full(len(P), 1.0)).tolist() == [True] * 4 + [False] * 2
    assert not smaller(4, P, np.full(len(P), 1.0)).any()
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit.bodyfit_mesh import region_fields
    gmsh.initialize()
    try:
        ids = region_fields(gmsh.model.mesh.field, spec, 128.0)
        assert [gmsh.model.mesh.field.getType(i) for i in ids] == ["Box", "Ball", "MathEval", "Ball"]
    finally:
        gmsh.finalize()


def test_a_region_is_measured_in_the_air_cells_when_the_route_gave_them(tmp_path):
    from meshpipeline.engineer.mesh_facts import MeshFacts
    (tmp_path / "f.json").write_text(json.dumps({"elements": 4, "cfd": {}}))
    np.savez(tmp_path / "f.npz", C=np.zeros((1, 3)), H=np.array([0.5]), O=np.array([1]),
             VC=np.array([[0, 0, 0], [5, 0, 0], [50, 0, 0], [100, 0, 0]], float), VH=np.array([1.0, 2.0, 8.0, 9.0]), VW=np.array([1.0, 8.0, 512.0, 729.0]))
    mf = MeshFacts(tmp_path / "f.json")
    assert mf.size_of({"cylinder": [-1, 0, 0, 10, 0, 0, 2]})["median"] == 2.0         # (by volume: most of it is of 2 mm cells)
    assert mf.size_of({"box": [40, -1, -1, 110, 1, 1]})["count"] == 2


def test_each_layer_group_keeps_its_own_growth(tmp_path):
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}],
             "edges": []}
    applied: list = []
    plan = HC.plan_overrides({"wall_m": 0.006, "far_m": 0.2, "min_m": 1e-4, "layers": 0, "first_m": 0.0,
                              "layer_growth": 1.2},
                             [{"id": "C1", "op": "layers", "where": ["F1"], "count": 5, "first_mm": 0.1, "growth": 1.1},
                              {"id": "C2", "op": "layers", "where": ["F2"], "count": 3, "first_mm": 0.2,
                               "growth": 1.3}], scene, applied)
    assert plan["layer_growth"] == 1.3                                     # the stack holds the fastest asked
    assert [g["growth"] for g in plan["layer_groups"]] == [1.1, 1.3]
    assert all(r["done"] for r in applied) and not any("one rate" in r["note"] for r in applied)


def test_sharp_edge_and_thin_refinement_switch_off():
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    rows = [{"curve": 1, "deg": 90, "width": 0.6}]
    assert ES.switched(rows, {"sharp_edges": False}) == []
    assert ES.switched(rows, {"thin_edges": False})[0]["width"] is None
    assert ES.switched(rows, {}) == rows
    applied: list = []
    plan = HC.plan_overrides({"wall_m": 0.006, "far_m": 0.2, "min_m": 1e-4}, [
        {"id": "C1", "op": "auto_refinement", "on": False, "what": ["sharp_edges", "thin"]}],
        {"parts": [], "faces": [], "edges": []}, applied)
    assert plan["sharp_edges"] is False and plan["thin_edges"] is False and "curvature_points" not in plan
    assert applied[0]["done"] and "sharp edges, thin edges" in applied[0]["note"]


def test_a_cone_region_refines_the_cubes_and_the_tetrahedra_inside_it():
    """A cone round a nose or a jet: the command check takes [x1, y1, z1, x2, y2, z2, r1, r2]; the hex core makes it a
    region (the cubes whose middle it holds, cylinder slices for the tetrahedra); its volume, its words,
    how deep a point is in it and which cells it holds are the cone's."""
    from meshpipeline.engineer.controls import _region_problem
    from meshpipeline.engineer.mesh_facts import inside_region
    from meshpipeline.engineer.routes.hexcore import _depth_inside, cone_volume
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import hexcore_block as HB

    assert _region_problem({"cone": [0, 0, 0, 100, 0, 0, 20, 0]}) == ""
    assert "a cone is" in _region_problem({"cone": [0, 0, 0, 100, 0, 0, 0, 0]})
    assert "a cone is" in _region_problem({"cone": [5, 5, 5, 5, 5, 5, 2, 1]})
    assert "a cone is" in _region_problem({"cone": [0, 0, 0, 100, 0, 0, 20]})
    applied: list = []
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}], "edges": []}
    plan = HC.plan_overrides({"wall_m": 0.002, "far_m": 0.128, "min_m": 1e-4, "layers": 0, "first_m": 0.0},
                             [{"id": "C1", "op": "size", "size_mm": 8.0,
                               "where": [{"cone": [0, 0, 0, 200, 0, 0, 30, 5]}]}], scene, applied)
    assert [list(r)[0] for r in plan["regions"]] == ["cone"] and applied[0]["done"]
    assert "the cone from 30 mm radius" in applied[0]["note"] and "to 5 mm" in applied[0]["note"]
    assert plan["regions"][0]["cone"] == pytest.approx([0, 0, 0, 0.2, 0, 0, 0.03, 0.005])
    # pi L (r1^2 + r1 r2 + r2^2) / 3
    assert cone_volume([0, 0, 0, 200, 0, 0, 30, 5]) == pytest.approx(3.141592653589793 * 200 * 1075 / 3)
    assert cone_volume([0, 0, 0, 10, 0, 0, 2, 2]) == pytest.approx(3.141592653589793 * 4 * 10)
    spec = {**plan, "domain_min": [-1, -1, -1], "domain_max": [2, 1, 1], "growth_rate": 0.3}
    core = HX.plan_core(spec)
    assert core["region_levels"] == [4]
    held = HB.region_holds(spec["regions"][0], np.array([[0.01, 0.028, 0], [0.19, 0.028, 0], [0.19, 0.005, 0], [-0.01, 0, 0]]))
    assert held.tolist() == [True, False, True, False]
    # depth inside (mm): on the axis at the middle the radius is 17.5; half way out it is 8.75 radially, less along
    # the slanted side's normal
    C = np.array([[100.0, 0, 0], [100.0, 8.75, 0], [100.0, 30.0, 0], [-1.0, 0, 0]])
    d = _depth_inside({"cone": [0, 0, 0, 200, 0, 0, 30, 5]}, C)
    assert d[0] == pytest.approx(17.5 * 200 / np.hypot(200, 25)) and 0 < d[1] < 8.75 and d[2] < 0 and d[3] < 0
    inside = inside_region({"cone": [0, 0, 0, 200, 0, 0, 30, 5]}, np.array([[10, 25, 0], [190, 25, 0], [100, 0, 0.]]))
    assert inside.tolist() == [True, False, True]
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit.bodyfit_mesh import region_fields
    gmsh.initialize()
    try:
        ids = region_fields(gmsh.model.mesh.field, spec, 128.0)
        assert [gmsh.model.mesh.field.getType(i) for i in ids] == ["MathEval"]
    finally:
        gmsh.finalize()


def test_a_cube_at_the_asked_size_is_not_coarser_than_asked(tmp_path, monkeypatch):
    """The cubes are fitted to the domain: a 4 mm level builds 4.003 mm cubes. Those hold the ask (18 Dec, a 4 mm
    cone said "38.78% coarser" when every one of them was a 4.003 mm cube); a third too coarse they do not."""
    from tests.cell_shapes import cubes

    from meshpipeline.engineer.routes.hexcore import _air_cells, _deep, region_built_words
    from meshpipeline.engines import cfd_cell_measures as CM

    h = 4.003e-3
    mesh = cubes([[h * i, h, h] for i in range(8)] + [[0.05, 0.05, 0.05]], [h] * 8 + [9e-3])
    monkeypatch.setattr(CM, "read", lambda ws: mesh)
    plan = {"wall_m": 0.002, "body_min": [0, 0, 0], "body_max": [0.001, 0.001, 0.001],
            "regions": [{"cone": [0, 0.006, 0.006, 0.033, 0.006, 0.006, 0.004, 0.004], "m": 0.004, "id": "C2"}]}
    reg = _air_cells(tmp_path, plan)[1]["regions"][0]
    assert reg["built"]["count"] == 8 and reg["over_asked_pct"] == 0 and reg["held"], reg
    assert "built in the air: 4 mm in the middle by volume against 4 mm asked" in region_built_words(reg)
    plan["regions"][0]["m"] = 0.003
    reg = _air_cells(tmp_path, plan)[1]["regions"][0]
    assert reg["over_asked_pct"] == 0 and reg["built"]["median"] == 4.003 and not reg["held"]
    plan["regions"][0]["m"] = 0.0025          # (nearer twice the ask than the ask: cells of the size beside it)
    assert _air_cells(tmp_path, plan)[1]["regions"][0]["over_asked_pct"] == 100.0
    # the half of the fluid farthest from the wall's cells: here the one cell of 9 mm
    air = _air_cells(tmp_path, plan)[0]
    deep = _deep(air["VC"], air["VH"], air["VW"], np.array([[4.0, 4.0, 4.0]]))
    assert deep["off_wall_mm"] > 60 and deep["size_mm"] == pytest.approx(9.0, rel=1e-3)
