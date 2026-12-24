# Responsibility: Verify internal CFD and CFD from triangle files run on the engineer's route: the fluid found once a run and told to Opus, Opus's commands mapped onto the internal planner (done, or what is closest and why), the staged fluid copied into each build, the one inside-wrap try, the local fixes told, and the run stopping in plain words when no fluid can be found.
# Boundaries: synthetic walls and stand-ins only; no OpenFOAM and no Opus call.
# Collaborates with: engineer/routes/hexcore_internal.py, engines/cfd_engineer.py, engines/bodyfit/internal.py, engines/fea_engineer.py.
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engineer.routes import hexcore_internal as HI
from meshpipeline.engines import cfd_engineer as CE
from meshpipeline.engines import region_size as RS
from meshpipeline.engines.bodyfit import internal as I

SCENE = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}]}


def _cmd(controls):
    applied: list[dict] = []
    return HI.commands(controls, SCENE, Path("no.npz"), applied), {a["op"]: a for a in applied}


def test_the_wall_size_layers_growth_and_count_are_the_planners_inputs():
    cmd, rows = _cmd([{"id": "c1", "op": "size", "where": ["all"], "size_mm": 2.0},
                      {"id": "c2", "op": "layers", "where": ["P1"], "count": 6, "first_mm": 0.05, "growth": 1.15},
                      {"id": "c3", "op": "growth", "rate": 1.1},
                      {"id": "c4", "op": "count_target", "elements": 3_000_000}])
    assert cmd["wall_m"] == pytest.approx(0.002) and cmd["min_m"] == pytest.approx(0.002)
    assert cmd["layers"] == {"count": 6, "first_m": pytest.approx(5e-5), "total_m": None, "growth": 1.15}
    assert cmd["size_growth"] == pytest.approx(1.1) and cmd["target"] == 3_000_000
    assert all(r["done"] for r in rows.values())
    assert "6 layers on the whole wetted wall" in rows["layers"]["note"]


def test_what_a_part_has_no_setting_for_comes_back_not_done_in_plain_words():
    cmd, rows = _cmd([{"id": "c1", "op": "layers", "where": ["F1"], "count": 4},
                      {"id": "c2", "op": "domain", "upstream": 3}])
    assert "layers" not in cmd
    assert not rows["layers"]["done"] and "whole wetted wall" in rows["layers"]["note"]
    assert not rows["domain"]["done"] and "no far-field box" in rows["domain"]["note"]
    cmd, rows = _cmd([{"id": "c3", "op": "layers", "where": ["all"], "count": 0}])
    assert cmd["layers"]["count"] == 0 and rows["layers"]["done"] and rows["layers"]["note"] == "no layers on the wall"


def test_a_size_in_a_region_of_the_fluid_is_a_region_of_the_plan():
    cmd, rows = _cmd([{"id": "c1", "op": "size", "where": [{"sphere": [0, 0, 50, 5]}, {"nothing": 1}], "size_mm": 1.0}])
    (reg,) = cmd["regions"]
    assert reg["sphere"] == pytest.approx([0, 0, 0.05, 0.005]) and reg["m"] == pytest.approx(0.001)
    assert cmd["finest_m"] == pytest.approx(0.001) and "min_m" not in cmd and not cmd.get("spots") and rows["size"]["done"]
    assert "growing back evenly" in rows["size"]["note"]


def test_the_planner_takes_the_engineers_commands(tmp_path, monkeypatch):
    from tests.unit.engines.test_bodyfit_internal import _field

    from meshpipeline.engines import passage as PA
    from meshpipeline.engines.bodyfit import internal_plan as IP
    P, F, R = _field()
    monkeypatch.setattr(PA, "staged_passage_field", lambda *a, **kw: (P, F, R))
    monkeypatch.setattr(I, "_boundary_triangles", lambda ws: np.asarray(P)[np.asarray(F)])
    rec, fluid = {"source": "", "roles": {}}, {"triangle_wall": True, "volume_m3": 3e-5}
    own = I.plan_case(tmp_path, {"intake_patches": []}, rec, fluid)
    assert own is not None and own["layers"] > 0
    said = I.plan_case(tmp_path, {"intake_patches": []}, rec, fluid,
                       {"wall_m": 0.5 * own["wall_m"], "min_m": 0.5 * own["wall_m"],
                        "layers": {"count": 3, "first_m": 2e-5, "total_m": None, "growth": 1.3},
                        "size_growth": 1.08, "sharp": False,
                        "regions": [{"sphere": [0, 0, 0, 0.001], "m": 1e-4}],
                        "spots": [{"points": [P[0].tolist()], "m": 1e-4}]})
    assert said["wall_m"] < own["wall_m"] and said["estimated_cells"] > own["estimated_cells"]
    assert (said["layers"], said["first_m"], said["layer_growth"]) == (3, pytest.approx(2e-5), 1.3)
    assert said["layer_treatment"] == "engineer" and said["size_growth"] == pytest.approx(1.08)
    sizes = np.loadtxt(tmp_path / IP.SIZE_FILE, skiprows=1, ndmin=2)
    assert sizes.shape[0] >= len(P) and float(sizes[:, 3].min()) > 1e-4          # (the wall's own points only)
    assert said["regions"] == [{"sphere": [0, 0, 0, 0.001], "m": 1e-4}]
    assert np.load(tmp_path / RS.FILE)["m"].tolist() == [1e-4]
    # a face sized by name: its points as the route reads them off the part, its size on the wall there, coarser too
    np.savez(tmp_path / "s.npz", X=np.asarray(P) * 1e3, T=np.asarray(F), F=np.full(len(F), 1))
    named = I.plan_case(tmp_path, {"intake_patches": []}, rec, fluid, {"wall_m": own["wall_m"], "spots": [
        {**HI._on_faces(["F1"], tmp_path / "s.npz", 3.0 * own["wall_m"]), "on_wall": True}]})
    sizes = np.loadtxt(tmp_path / IP.SIZE_FILE, skiprows=1, ndmin=2)
    assert named["wall_m"] == pytest.approx(own["wall_m"]) and np.allclose(sizes[:, 3], 3.0 * own["wall_m"], rtol=1e-3)
    none = I.plan_case(tmp_path, {"intake_patches": []}, rec, fluid,
                       {"layers": {"count": 0, "first_m": None, "total_m": None, "growth": None}})
    assert none["layers"] == 0 and none["layer_words"] == "no boundary layers"


def test_the_first_layer_the_plan_says_has_room_in_the_passage(tmp_path, monkeypatch):
    # 22 Dec, lab: cells of 8 mm in bores of 10 and 15 mm radius planned 11.5 mm of layers from 1.54; the wall got 0.80
    from tests.unit.engines.test_bodyfit_internal import _field

    from meshpipeline.engines import passage as PA
    from meshpipeline.engines.bodyfit import internal_plan as IP
    from meshpipeline.engines.bodyfit import plan as PLAN
    from meshpipeline.engines.bodyfit.prism_layers import CONVERGE_SHARE
    P, F, R = _field()
    monkeypatch.setattr(PA, "staged_passage_field", lambda *a, **kw: (P, F, R))
    monkeypatch.setattr(I, "_boundary_triangles", lambda ws: np.asarray(P)[np.asarray(F)])
    rec, fluid = {"source": "", "roles": {}}, {"triangle_wall": True, "volume_m3": 3e-5}
    room = CONVERGE_SHARE * IP.area_percentile(R, IP.point_areas(P, F), 50.0)

    def plan(**cmd):
        got = I.plan_case(tmp_path, {"intake_patches": []}, rec, fluid, cmd)
        return got, PLAN.stack_height(got["first_m"], got["layer_growth"], got["layers"])
    own, tall = plan()
    assert own["first_m"] == pytest.approx(PLAN.default_stack(own["wall_m"])[1]) and tall < room   # (its own cells leave room)
    cell = 1.2 * float(np.median(R))
    coarse, tall = plan(wall_m=cell, min_m=cell)
    assert tall == pytest.approx(room) and coarse["first_m"] < PLAN.default_stack(coarse["wall_m"])[1]
    three, tall = plan(wall_m=cell, min_m=cell, layers={"count": 3, "first_m": None, "total_m": None, "growth": 1.3})
    assert three["layers"] == 3 and tall == pytest.approx(room)
    asked, _ = plan(wall_m=cell, min_m=cell, layers={"count": 5, "first_m": 0.5 * cell, "total_m": None, "growth": 1.2})
    assert asked["first_m"] == pytest.approx(0.5 * cell)                                      # (an asked one is planned as asked)


def test_a_size_in_a_region_reaches_the_wall_inside_it_too(tmp_path, monkeypatch):
    # 19 Dec, lab (T-pipe send-back): the junction's cells were refined inside the fluid only, so 3 mm layer prisms
    # met 1 mm cells there; the wall inside the region takes the region's size as well
    from tests.unit.engines.test_bodyfit_internal import _field

    from meshpipeline.engines import passage as PA
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    P, F, R = _field()
    P = np.asarray(P, float)
    monkeypatch.setattr(PA, "staged_passage_field", lambda *a, **kw: (P, F, R))
    monkeypatch.setattr(I, "_boundary_triangles", lambda ws: P[np.asarray(F)])
    rec, fluid = {"source": "", "roles": {}}, {"triangle_wall": True, "volume_m3": 3e-5}
    r = 0.25 * float(np.ptp(P, axis=0).max())
    plan = I.plan_case(tmp_path, {"intake_patches": []}, rec, fluid, {"regions": [{"sphere": [*P[0].tolist(), r], "m": 1e-5}]})
    law = IM.size_law(tmp_path, plan)
    d = np.linalg.norm(P - P[0], axis=1)
    h = law.many(P * 1e3) * 1e-3
    assert (d < r).sum() > 1 and np.allclose(h[d < r], 1e-5) and (h[d > 1.5 * r] > 1e-5).all()


def test_each_build_copies_the_staged_fluid_and_nothing_of_another_build(tmp_path):
    base = tmp_path / "attempt_1"
    (base / "_internal_stls").mkdir(parents=True)
    (base / "_internal_stls" / "wall.stl").write_text("solid w\nendsolid w\n")
    (base / "bodyfit_staging.json").write_text("{}")
    (base / "old_mesh").mkdir()
    I.keep_staged(base, {"roles": {"inlet": "inlet", "outlet": "outlet"}}, {"ok": True}, {}, ["_internal_stls"])
    ws = tmp_path / "build"
    ws.mkdir()
    HI.copy_staged(base, ws)
    assert (ws / "bodyfit_staging.json").exists() and (ws / "_internal_stls" / "wall.stl").exists()
    assert not (ws / "old_mesh").exists() and I.read_staged(ws) is not None


def test_a_wall_not_meshed_or_not_filled_is_the_walls_stop(tmp_path):
    out = tmp_path / "b1"
    (out / "case").mkdir(parents=True)
    assert not HI.wall_not_meshed(out)
    (out / "native.json").write_text(json.dumps({"rc": 1, "bodyfit": {"surface": {"ok": False, "why": "gmsh"}}}))
    assert HI.wall_not_meshed(out)
    (out / "case" / "bodyfit_staging.json").write_text(json.dumps({"source": "inside_wrap"}))
    assert HI.wall_not_meshed(out)                                        # a wrapped wall stops the same way
    (out / "native.json").write_text(json.dumps({"rc": 1, "bodyfit": {"surface": {"ok": True}}}))
    assert not HI.wall_not_meshed(out)                                    # the wall meshed: another fault
    # 19 Dec, lab (Y manifold): the wall meshed, but no method gave a mesh from it
    (out / "native.json").write_text(json.dumps({"rc": 1, "bodyfit": {"surface": {"ok": True},
                                                                      "pick": {"route": None, "why": "no method"}}}))
    assert HI.wall_not_meshed(out)
    (out / "native.json").write_text(json.dumps({"rc": 1, "bodyfit": {"surface": {"ok": True},
                                                                      "routes": [{"route": "iP", "cells": 0}]}}))
    assert HI.wall_not_meshed(out)


def test_opus_reads_the_openings_and_the_fluid_by_the_runs_names(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "staged_facts", lambda ws: {
        "wall_name": "wall", "openings": [{"name": "in_1", "role": "inlet", "area_mm2": 78.5}],
        "fluid_built_as": "one closed CAD solid", "fluid_volume_cm3": 12.0})
    route = HI.HexCoreInternal.__new__(HI.HexCoreInternal)
    route.base, route.state = str(tmp_path), {"intake_patches": [
        {"name": "in_1", "type": "inlet"}, {"name": "out_1", "type": "outlet"}, {"name": "wall", "type": "wall"}]}
    rows = {r["name"]: r for r in route.named()}
    assert set(rows) == {"wall", "in_1", "out_1", "(the fluid)"}
    assert rows["in_1"]["area_mm2"] == 78.5 and "enters" in rows["in_1"]["is"] and "leaves" in rows["out_1"]["is"]
    assert rows["(the fluid)"]["fluid_volume_cm3"] == 12.0
    assert "INTERNAL flow" in route.job_words() and "no far-field box" in route.job_words()
    monkeypatch.setattr(I, "staged_facts", lambda ws: {})
    route.state["intake_patches"][0]["diameter_mm"] = 52.0
    rows = {r["name"]: r for r in route.named()}
    assert rows["in_1"]["diameter_mm"] == 52.0 and "when the run starts" in rows["(the fluid)"]["is"]
    assert "not_inside_a_part" in route.defaults(None)


def test_the_fluid_is_found_once_and_a_part_with_none_stops_in_plain_words(tmp_path, monkeypatch):
    job = CE.InternalCfdJob()

    async def found(ws, state, **kw):
        return {"ok": True}

    async def none(ws, state, **kw):
        return {"ok": False, "words": "Inlet does not reach outlet. Nothing was meshed."}
    monkeypatch.setattr(I, "stage_fluid", found)
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")) == ""
    monkeypatch.setattr(I, "stage_fluid", none)
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")).endswith("Nothing was meshed.")
    monkeypatch.setattr(I, "staged_facts", lambda ws: {"openings": [{"name": "inlet"}]})
    facts = job.turn_facts(tmp_path)
    assert facts.startswith("[The fluid inside the part was found") and '"inlet"' in facts
    monkeypatch.setattr(I, "staged_facts", lambda ws: {})
    assert job.turn_facts(tmp_path) == ""
    from meshpipeline.engines.fea_engineer import EngineerJob
    assert asyncio.run(EngineerJob().find(tmp_path, {}, publish=None, job_id="j")) == ""
    assert EngineerJob().turn_facts(tmp_path) == ""


def test_the_talks_route_is_the_internal_one_for_a_flow_through_a_part(tmp_path):
    from types import SimpleNamespace

    from meshpipeline.application import engineer_part as EP
    from meshpipeline.engineer.routes.hexcore import HexCore
    part = SimpleNamespace(path=tmp_path / "duct.step", unit_to_mm=1.0, job=lambda: {})
    flow = {"flow_topology": "internal", "intake_patches": [{"name": "inlet", "type": "inlet"}]}
    make, name, check = EP._route_for(tmp_path, "s1", "u1", None, "cfd", flow=flow)
    route = make(part)
    assert type(route) is HI.HexCoreInternal and name == "bodyfit" and check is CE.final_check
    assert route.state["intake_patches"] == flow["intake_patches"]
    make, _n, _c = EP._route_for(tmp_path, "s1", "u1", None, "cfd")
    assert type(make(part)) is HexCore


def test_hexahedra_stand_inside_a_part_with_nothing_to_switch(tmp_path):
    # 19 Dec, lab: Opus promised a hexahedral core inside the T-pipe; the fill was all tetrahedra. A manifold
    # with room for them got none, for nobody had asked. The hex core makes them wherever they fit (INT-tmp22 + 23)
    applied: list = []
    cmd = HI.commands([{"id": "e1", "op": "elements", "kind": "hexahedra"}], {}, tmp_path / "none.npz", applied)
    assert "cubes" not in cmd and applied[-1]["done"] and "4 hexahedra across" in applied[-1]["note"]
    applied = []
    cmd = HI.commands([{"id": "e3", "op": "elements", "kind": "tetrahedra"}], {}, tmp_path / "none.npz", applied)
    assert "cubes" not in cmd and applied[-1]["done"] is False and "Another engine" in applied[-1]["note"]
    applied = []
    cmd = HI.commands([{"id": "e2", "op": "elements", "kind": "polyhedra"}], {}, tmp_path / "none.npz", applied)
    assert "cubes" not in cmd and applied[-1]["done"] is False
    route = HI.HexCoreInternal.__new__(HI.HexCoreInternal)
    assert "always, nothing to set" in route.job_words() and "how much of the volume is hexahedra" in route.job_words()


def test_a_failed_checkmesh_names_its_check_to_opus(tmp_path):
    from meshpipeline.engineer.routes import hexcore as H
    log = tmp_path / "log.checkMesh"
    # (past its own bar checkMesh writes this line alone, no "Max aspect ratio = ")
    log.write_text("Checking geometry...\n"
                   " ***High aspect ratio cells found, Max aspect ratio: 1211.71, number of cells 2\n"
                   "Failed 1 mesh checks.\n")
    got = H._checkmesh_failed(log)
    assert got["max_aspect_ratio"] == 1211.71
    assert got["checkmesh_failed"] == ["High aspect ratio cells found, Max aspect ratio: 1211.71, number of cells 2"]
    assert H._checkmesh_failed(tmp_path / "missing") == {}


def test_a_local_size_lowers_the_plans_floor_so_gmsh_can_reach_it(tmp_path):
    # 19 Dec, lab (T-pipe send-back): 1.5 mm asked in a sphere, the floor stayed the wall's 3 mm, the wall stayed 3 mm
    applied: list = []
    cmd = HI.commands([{"id": "w", "op": "size", "where": ["all"], "size_mm": 3.0},
                       {"id": "r", "op": "size", "where": [{"sphere": [0, 22, 0, 25]}], "size_mm": 1.5}],
                      {"faces": [], "parts": []}, tmp_path / "none.npz", applied)
    assert cmd["wall_m"] == pytest.approx(3e-3) and cmd["finest_m"] == pytest.approx(1.5e-3)
    # (the plan's smallest cell goes down to it: a place's size is never the floor of the rest of the wall)
    assert cmd["min_m"] == pytest.approx(3e-3)


def test_an_opening_asked_for_by_its_patch_name_is_shown_at_its_measured_centre():
    # r8 tpipe_stl: the review asked for 'inlet', 'outlet_x', 'outlet_y', was told not_found, and failed the openings
    # line the measured openings met
    from types import SimpleNamespace

    from meshpipeline.engineer import picture_set as PS
    mesh = SimpleNamespace(facts={"cfd": {"fluid": {"openings": [
        {"name": "inlet", "centre_mm": [-150.0, 0.0, 0.0], "hydraulic_diameter_mm": 51.78, "area_mm2": 2105.9}]},
        "openings": [{"name": "outlet_y", "faces": 176, "area_mm2": 999.4}]}})
    got = PS.opening_view(mesh, "inlet")
    assert got["at_mm"] == [-150.0, 0.0, 0.0] and got["radius_mm"] == 51.78 and got["kind"] == "chosen"
    assert PS.opening_view(mesh, "outlet_y") is None          # no centre measured: not guessed
    assert PS.opening_view(mesh, "F12") is None and PS.opening_view(SimpleNamespace(facts={}), "inlet") is None
    items, unknown = PS.resolve(SimpleNamespace(diag=400.0), mesh, ["inlet"], [], None)
    assert items == [got] and unknown == []


def test_the_engineer_switches_the_walls_curvature_cells_inside_a_part():
    """19 Dec lab, pipe family: a 20 mm bore meshed at its curvature cells (16 a turn, about 3.9 mm) whatever size was
    set, so the coarse (5.2 mm) and medium (4 mm) levels were the same mesh; Opus's auto_refinement off did nothing."""
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    from meshpipeline.engines.bodyfit.edge_sizing import AS_THE_WALL
    cmd, said = _cmd([{"id": "a", "op": "auto_refinement", "on": False, "what": ["curvature"]}])
    assert cmd["curvature_points"] == 0 and "sharp" not in cmd and said["auto_refinement"]["done"]
    cmd, said = _cmd([{"id": "a", "op": "auto_refinement", "on": False}])
    assert cmd["curvature_points"] == 0 and cmd["sharp"] is False
    cmd, said = _cmd([{"id": "a", "op": "auto_refinement", "on": False, "what": ["thin"]}])
    assert "curvature_points" not in cmd and not said["auto_refinement"]["done"]
    cmd, _said = _cmd([{"id": "a", "op": "auto_refinement", "on": True, "points_per_circle": 24}])
    assert cmd["curvature_points"] == 24
    on = {"id": "a", "op": "auto_refinement", "on": True}
    cmd, said = _cmd([{**on, "on": False}, {**on, "what": ["sharp_edges"]}])
    assert cmd["curvature_points"] == 0 and "sharp" not in cmd and "no finer cells on curved faces" in said["auto_refinement"]["note"]
    cmd, _said = _cmd([{**on, "what": ["curvature"]}])
    assert cmd["curvature_points"] == IM.CURVATURE_POINTS and cmd["edge_scale"] == AS_THE_WALL
    # a wall size set is no floor for the finer cells asked at the curves (lab, 22 Dec: 47 round a bore built the 8 mm wall)
    size = {"id": "s", "op": "size", "where": ["all"], "size_mm": 8.0}
    turn = {"id": "a", "op": "auto_refinement", "on": True, "points_per_circle": 48}
    bore = {**SCENE, "faces": [{"id": "F1", "parts": ["P1"], "kind": "Cylinder", "radius_mm": 10.0},
                               {"id": "F2", "parts": ["P1"], "kind": "Plane"}]}
    for plan, finest in (([size, turn], 2e-3 * math.pi * 10.0 / 48), ([turn, size], 2e-3 * math.pi * 10.0 / 48), ([size], 0.008)):
        cmd = HI.commands(plan, bore, Path("no.npz"), [])
        assert cmd["wall_m"] == pytest.approx(0.008) and cmd["min_m"] == pytest.approx(finest)
    assert IM.curvature_points({}) == IM.CURVATURE_POINTS == HI.internal_defaults()["curved_faces"]["cells_a_turn"]
    assert IM.curvature_points({"curvature_points": 0}) == 0


@pytest.mark.parametrize("order", [1, -1])
def test_a_graded_size_inside_a_part_is_not_held_up_by_a_wall_size_set_beside_it(order):
    plan = [{"id": "s", "op": "size", "where": ["all"], "size_mm": 6.0},
            {"id": "g", "op": "graded_size", "from": ["all"], "near_mm": 1.1, "far_mm": 6.0, "over_mm": 30.0}][::order]
    cmd, rows = _cmd(plan)
    assert cmd["min_m"] == pytest.approx(1.1e-3) and rows["graded_size"]["done"]


def test_opus_reads_how_much_of_the_volume_is_hexahedra_and_why_there_are_none():
    from meshpipeline.engineer.routes import hexcore as H
    got = H.fill_facts({"cell_census_volume_pct": {"hexahedra": 28.8, "prisms": 30.0},
                        "bodyfit": {"filler": {"sentence": "Cubes fill the middle of the wide passages."}}})
    assert got == {"by_volume_pct": {"hexahedra": 28.8, "prisms": 30.0}, "words": "Cubes fill the middle of the wide passages."}
    assert H.fill_facts({"cells": 3}) == {}
    assert "no hexahedra" in HI.internal_defaults()["layer_builders"]


def test_a_wall_size_that_is_set_says_what_the_curves_would_have_been(tmp_path):
    scene = tmp_path / "scene.json"
    scene.write_text(json.dumps({"faces": [{"id": "F1", "kind": "Cylinder", "radius_mm": 5.0}, {"id": "F2", "kind": "Plane"},
                                           {"id": "F3", "kind": "Cylinder", "radius_mm": 40.0}]}))
    wall = {"op": "size", "id": "a", "where": ["all"], "size_mm": 8.0}

    def told(controls, plan=None, faces=("F1", "F2")):
        rows = [{"id": c["id"], "op": c["op"], "done": True, "note": "wall cells"} for c in controls]
        return HI.curves_told(rows, {"controls": controls, "scene": str(scene)}, plan or {}, faces), rows[0]["note"]
    said, note = told([wall])
    assert said and "F1 as asked, over the hex core's own 1.96 mm" in note and "F3" not in note        # (F3 is the part's outside)
    assert not told([wall], {"curvature_points": 16})[0]                      # the cells round a turn were asked, or taken off
    assert not told([{**wall, "size_mm": 1.5}])[0]                            # finer than they would have been
    assert not told([wall, {"op": "size", "id": "b", "where": ["F1"], "size_mm": 3.0}])[0]             # (its own row says it)
