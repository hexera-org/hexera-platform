"""CFDREQ-28 (rulebook 94): an external body's planned layer stack kept on under the layer row's share of the wall is
refused on cfMesh (the kept 2D plan) and the mesh stays deliverable; of two refused meshes the one whose wall is nearer
the bar is delivered. snappyHexMesh and the hex core no longer carry the check (every build there is Opus's, with no
plan file to judge), and a cfMesh check with nothing to judge is never shown as passed."""
from __future__ import annotations

import json

import pytest

from meshpipeline.engines import cfd_requirements as CR
from meshpipeline.engines.gates import was_judged
from meshpipeline.engines.snappy import flow_gates as FG
from meshpipeline.pipeline import engine_fallback as EF


def _ws(ws, *, flow="external", layers=10, treatment="resolved"):
    p = ws / CR.PLAN_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"engine": "snappy", "rows": {"c1": {"field": "layers:y_plus", "treatment": treatment,
                                                                 "first_m": 9.3e-6, "layers": layers,
                                                                 "bl_delta_m": 0.0022}}}))
    (ws / "flow_topology").write_text(flow)
    return ws


class _Ctx:
    def __init__(self, ws, q):
        self.workspace, self._q = ws, q

    def manifest_or_load(self):
        return {"quality": self._q}


def test_the_bar_is_the_layer_rows_own():
    assert CR.STACK_KEPT_PCT == 80.0
    assert CR._layers_row({"layers": {"count": 10}}, {"layer_coverage_pct": 79.9}, "")["met"] is False


def test_a_stack_kept_on_too_little_of_an_external_wall_is_found(tmp_path):
    _ws(tmp_path)
    # abc 00000645_001 (batch 7): 10 laminar layers planned, kept on 61.8% of the body
    got = CR.stack_lost(tmp_path, {"layer_coverage_pct": 61.8116})
    assert got == {"coverage_pct": 61.8, "layers": 10, "treatment": "resolved", "first_m": 9.3e-6}
    # wall functions too: abc 00015899_000 kept its 6-layer stack on 63.1%
    _ws(tmp_path, layers=6, treatment="functions")
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": 63.1})["treatment"] == "functions"


def test_kept_internal_unmeasured_or_no_stack_is_not_judged(tmp_path):
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": 10.0}) is None          # no plan
    _ws(tmp_path)
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": 80.0}) is None          # at the bar
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": 97.5}) is None
    assert CR.stack_lost(tmp_path, {}) is None                                    # not measured
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": True}) is None
    _ws(tmp_path, layers=0)
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": 10.0}) is None          # no stack planned
    _ws(tmp_path, flow="internal")
    assert CR.stack_lost(tmp_path, {"layer_coverage_pct": 10.0}) is None          # internal: CFDREQ-27's


def test_snappy_and_the_hex_core_list_no_layer_stack_check(tmp_path):
    # wave 5 (cfd D6/D7): their builds are Opus's alone, whose plan file is never written, so the check measured nothing
    from meshpipeline.engines.bodyfit import flow_gates as BG
    for gates in (FG.FLOW_GATES, BG.FLOW_GATES):
        assert not {"layer_stack", "wall_function_layer"} & {g.key for g in gates}


def test_cfmesh_judges_the_kept_plans_stack_before_the_cad_check(tmp_path):
    from meshpipeline.engines.cfmesh import flow_gates as CG
    _ws(tmp_path)
    ok, why = CG._gate_layer_stack(_Ctx(tmp_path, {"layer_coverage_pct": 41.0}))
    assert not ok and "41.0% of the wall" in why
    assert getattr(why, "facts", {}).get("coverage_pct") == 41.0
    ok, why = CG._gate_layer_stack(_Ctx(tmp_path, {"layer_coverage_pct": 99.3}))
    assert ok and was_judged(why)
    keys = [g.key for g in CG.FLOW_GATES]
    assert keys.index("layer_stack") < keys.index("cad_fidelity") and "wall_function_layer" not in keys


def test_cfmesh_stack_check_with_nothing_to_judge_is_not_a_pass(tmp_path):
    # an Opus cfMesh 3D build: no plan file, so nothing measured - never listed as a passed check (decision 3)
    from meshpipeline.engines.cfmesh import flow_gates as CG
    (tmp_path / "flow_topology").write_text("external")
    ok, why = CG._gate_layer_stack(_Ctx(tmp_path, {"layer_coverage_pct": 41.0}))
    assert ok and not was_judged(why)
    _ws(tmp_path)
    ok, why = CG._gate_layer_stack(_Ctx(tmp_path, {}))                           # coverage not measured
    assert ok and not was_judged(why)
    assert not CR.stack_judged(tmp_path, {}) and CR.stack_judged(tmp_path, {"layer_coverage_pct": 99.0})


def test_no_lever_on_either_engine_the_mesh_stays_deliverable_and_the_nearer_wall_wins():
    # cfMesh on the kept 2D flow route has no lever for it (snappyHexMesh's runs are Opus's: no rule table speaks there)
    assert not EF.lever_bears("layer_stack", "cfmesh")
    assert EF.refusal_without_lever({"executor_success": False, "executor_failed_gate": "layer_stack",
                                     "engine": "cfmesh"})
    c = EF.deliverable_refusal("layer_stack", {}, {"coverage_pct": 61.8, "layers": 10})
    assert c is not None and c["gate"] == "layer_stack" and "62% of the wall" in c["words"] and "10-layer" in c["words"]
    assert EF.deliverable_refusal("layer_stack", {}, {})["rule"] == EF.RULE_VALID_IS_DELIVERED     # NODE-1
    near = EF.gate_distance("layer_stack", {}, {"coverage_pct": 77.0})
    far = EF.gate_distance("layer_stack", {}, {"coverage_pct": 41.0})
    assert near == 3.0 and far == 39.0
    assert EF.gate_distance("layer_stack", {}, {}) is None


def test_cfmesh_external_case_writes_the_shared_wake_boxes(tmp_path):
    from meshpipeline.engines.cfmesh import cfmesh_runner as CM
    from meshpipeline.engines.wake_region import WakeRequest
    body = ([0.0, 0.0, 0.0], [0.1, 0.04, 0.03])
    dmin, dmax = [-0.5, -0.4, -0.4], [1.1, 0.44, 0.43]
    out = CM.render_cfmesh_case(tmp_path, surface_file="constant/triSurface/case.fms", wall_patch="body",
                                patches=[{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
                                body_bbox=body, L=0.1, domain_min=dmin, domain_max=dmax,
                                strategy={"wall_cell": 0.002}, cell_budget=4_000_000, wall_area=0.02,
                                wake=WakeRequest(flow_axis="+x"))
    rec = out.get("wake_refinement")
    assert rec and rec["enabled"] and rec["tiers"]
    md = (tmp_path / "system" / "meshDict").read_text()
    assert "objectRefinements" in md and "wake0" in md
    assert json.loads((tmp_path / "wake_refinement.json").read_text())["enabled"] is True
    # no wake asked (an internal case): nothing written
    out2 = CM.render_cfmesh_case(tmp_path / "int", surface_file="constant/triSurface/case.fms", wall_patch="body",
                                 patches=[{"name": "body", "type": "wall"}], body_bbox=body, L=0.1,
                                 domain_min=dmin, domain_max=dmax, strategy={"wall_cell": 0.002},
                                 cell_budget=4_000_000, wall_area=0.02)
    assert "wake_refinement" not in out2


def test_cfmesh_run_plan_carries_the_wake_cells_the_size_brake_measures(tmp_path):
    # a protected near wake can cost more than the body: the plan the brake reads must include it, or
    # cartesianMesh is stopped as oversize on cells it was asked to make (v0.2.10 native metre-scale)
    from meshpipeline.engines.cfmesh import cfmesh_runner as CM
    from meshpipeline.engines.wake_region import WakeRequest
    body = ([0.0, 0.0, 0.0], [0.1, 0.04, 0.03])
    dmin, dmax = [-0.5, -0.4, -0.4], [1.1, 0.44, 0.43]
    kw = {"surface_file": "constant/triSurface/case.fms", "wall_patch": "body",
          "patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
          "body_bbox": body, "L": 0.1, "domain_min": dmin, "domain_max": dmax,
          "strategy": {"wall_cell": 0.002}, "cell_budget": 4_000_000, "wall_area": 0.02}
    (tmp_path / "bare").mkdir()
    (tmp_path / "wake").mkdir()
    bare = CM.render_cfmesh_case(tmp_path / "bare", **kw)
    out = CM.render_cfmesh_case(tmp_path / "wake", wake=WakeRequest(flow_axis="+x"), **kw)
    wake_cells = out["wake_refinement"]["est_cells"]
    assert wake_cells > 0
    est = json.loads((tmp_path / "wake" / CM.RUN_PLAN_FILE).read_text())["estimated_cells"]
    assert est == pytest.approx(bare["run_plan"]["estimated_cells"] + wake_cells, abs=1)
    assert out["run_plan"]["estimated_cells"] == est


def test_cfmesh_wake_boxes_sit_on_their_octree_level_not_one_finer(tmp_path):
    # cfMesh refines while a cell is larger than the size asked: an exact max_cell / 2^n wake box went one level
    # finer (8x its cells), so the octree read 1.85 M on a 0.42 M plan and the size brake stopped it (v0.2.11)
    import re

    from meshpipeline.engines.cfmesh import cfmesh_runner as CM
    from meshpipeline.engines.wake_region import WakeRequest
    kw = {"surface_file": "constant/triSurface/case.fms", "wall_patch": "body",
          "patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
          "body_bbox": ([0.0, 0.0, 0.0], [0.1, 0.04, 0.03]), "L": 0.1,
          "domain_min": [-0.5, -0.4, -0.4], "domain_max": [1.1, 0.44, 0.43],
          "strategy": {"wall_cell": 0.002}, "cell_budget": 4_000_000, "wall_area": 0.02}
    out = CM.render_cfmesh_case(tmp_path, wake=WakeRequest(flow_axis="+x"), **kw)
    tiers = out["wake_refinement"]["tiers"]
    assert tiers
    asked = [float(c) for c in re.findall(r"wake\d+ \{ type box; cellSize ([0-9.eE+-]+);",
                                           (tmp_path / "system" / "meshDict").read_text())]
    assert len(asked) == len(tiers)
    for cell, tier in zip(asked, tiers):
        assert tier["cell_m"] < cell < 1.01 * tier["cell_m"]
