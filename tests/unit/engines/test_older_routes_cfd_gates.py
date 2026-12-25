# Responsibility: Pin wave 6 B: a CFD gate that measured nothing is never published as passed (decision 2), the trial
# solve claims no converged solve it did not run, and the Opus-only engines' refusals carry no builder-tool advice.
# The gates run after a build, so the stage before the plan step does not apply here.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.engines import one_piece
from meshpipeline.engines.bodyfit import flow_gates as BF
from meshpipeline.engines.bodyfit import solvability as BS
from meshpipeline.engines.cfmesh import flow_gates as CF
from meshpipeline.engines.cfmesh import solvability as CS
from meshpipeline.engines.gates import GateCtx, was_judged
from meshpipeline.engines.netgen import flow_gates as NF
from meshpipeline.engines.netgen import fv_solve as NV
from meshpipeline.engines.netgen import solvability as NS
from meshpipeline.engines.region_check import gate_port_areas
from meshpipeline.engines.snapgrid import gates as SG
from meshpipeline.engines.snappy import flow_gates as SF
from meshpipeline.engines.snappy import solvability as SS
from meshpipeline.engines.snappy_multiregion import gates as MR
from meshpipeline.engines.vmtk import gates as VG

FLOW = [BF, SF, NF, CF]
FLOW_IDS = ["bodyfit", "snappy", "netgen", "cfmesh"]
PORTS = [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}, {"name": "wall", "type": "wall"}]


def _ctx(tmp_path, manifest=None, patches=None, params=None) -> GateCtx:
    return GateCtx(workspace=tmp_path, manifest=dict(manifest or {}), intake_patches=list(patches or []),
                   engine_params=dict(params or {}))


def _unjudged(result) -> bool:
    ok, fb = result
    return ok is True and not was_judged(fb)


# ---------------------------------------------------------------------------------------- R1 resolution_floor
@pytest.mark.parametrize("mod", FLOW, ids=FLOW_IDS)
def test_resolution_floor_with_no_passage_measure_is_not_judged(tmp_path, mod):
    # external hex core (Opus's default CFD route) writes no passage measure: never "every passage is spanned"
    assert _unjudged(mod._gate_resolution_floor(_ctx(tmp_path, {"quality": {"cells": 10}})))


@pytest.mark.parametrize("mod", FLOW, ids=FLOW_IDS)
def test_resolution_floor_with_a_measure_is_still_judged(tmp_path, mod):
    good = {"quality": {"passage_cells_across_local": {"p05": 40.0, "median": 50.0}}}
    ok, fb = mod._gate_resolution_floor(_ctx(tmp_path, good))
    assert ok and was_judged(fb)
    bad = {"quality": {"passage_cells_across_local": {"p05": 2.0, "median": 3.0}}}
    ok, fb = mod._gate_resolution_floor(_ctx(tmp_path, bad))
    assert not ok and "[RESOLUTION]" in fb


def test_vmtk_resolution_floor_with_no_measure_at_all_is_not_judged(tmp_path):
    assert _unjudged(VG._gate_resolution_floor(_ctx(tmp_path, {"quality": {"cells": 10}})))
    # the staged median-radius figure still decides when the local field is missing
    ok, fb = VG._gate_resolution_floor(_ctx(tmp_path, {"quality": {"passage_cells_across": 40.0}}))
    assert ok and was_judged(fb)


# ---------------------------------------------------------------------------------------- R2/R4 contract gates
@pytest.mark.parametrize("mod", FLOW, ids=FLOW_IDS)
def test_patch_contract_with_no_named_boundary_is_not_judged(tmp_path, mod):
    assert _unjudged(mod._gate_patch_contract(_ctx(tmp_path, {"patches": ["wall"]}, patches=[])))


def test_vmtk_patch_contract_with_nothing_to_compare_is_not_judged(tmp_path):
    assert _unjudged(VG._gate_vmtk_patch_contract(_ctx(tmp_path, {"patches": {}}, patches=[])))
    assert _unjudged(VG._gate_vmtk_patch_contract(_ctx(tmp_path, {"patches": {}, "patch_types": {}},
                                                       patches=PORTS)))


def test_kept_cht_contract_gates_with_no_contract_are_not_judged(tmp_path):
    assert _unjudged(SG._gate_patch_contract(_ctx(tmp_path, {"patch_types": {"a": "wall"}}, patches=[])))
    assert _unjudged(MR._gate_multiregion_patch_contract(_ctx(tmp_path, {"patch_types": {"a": "wall"}},
                                                              patches=[])))
    assert _unjudged(MR._gate_cht_region_contract(_ctx(tmp_path, {"quality": {"regions": []}})))


def test_port_areas_with_nothing_to_compare_is_not_judged(tmp_path):
    # no areas recorded on the mesh
    assert _unjudged(gate_port_areas(_ctx(tmp_path, {"quality": {}}, patches=PORTS)))
    # areas recorded, but no declared opening carries a size to hold them to
    areas = {"quality": {"patch_areas_m2": {"inlet": 1e-3, "outlet": 1e-3}}}
    assert _unjudged(gate_port_areas(_ctx(tmp_path, areas, patches=PORTS)))


def test_port_areas_that_compared_a_port_is_judged(tmp_path):
    m = {"quality": {"patch_areas_m2": {"inlet": 1e-3, "outlet": 1e-3},
                     "port_openings_m2": {"inlet": 1e-3, "outlet": 1e-3}}}
    ok, fb = gate_port_areas(_ctx(tmp_path, m, patches=PORTS))
    assert ok and was_judged(fb)


def test_a_port_refusal_states_what_was_measured_and_names_no_engine_or_tool(tmp_path):
    # wave 6 J: the refusal rides on every flow engine's (bodyfit, snappy, netgen, vmtk): a plain statement of the
    # measured areas, no gmsh spec advice and no "run_mesh again"
    m = {"quality": {"patch_areas_m2": {"inlet": 5e-3, "outlet": 1e-3},
                     "port_openings_m2": {"inlet": 1e-3, "outlet": 1e-3}}}
    ok, fb = gate_port_areas(_ctx(tmp_path, m, patches=PORTS))
    text = str(fb)
    assert not ok and "inlet" in text and "5,000 mm2 against 1,000 mm2" in text
    for word in ("gmsh", "run_mesh", "then run", "Bind each port"):
        assert word not in text


# ---------------------------------------------------------------------------------------- R3 solvability
@pytest.mark.parametrize("mod", [CS, NV], ids=["cfmesh", "netgen"])
def test_a_trial_solve_with_nothing_to_solve_claims_nothing(mod):
    # None is "no solvability stage" to the executor: no "a solver run on this mesh converges" line
    assert mod._solve_fv_laplacian(np.array([0]), np.array([0]), 1, {}) is None
    assert mod._solve_fv_laplacian(np.array([-1]), np.array([-1]), 5, {}) is None


def _owner_only(tmp_path):
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    (pm / "owner").write_text("binary")
    return pm


@pytest.mark.parametrize("mod, exec_mod", [(BS, "bodyfit"), (CS, "cfmesh"), (SS, "snappy")],
                         ids=["bodyfit", "cfmesh", "snappy"])
def test_unreadable_connectivity_is_no_solve_claimed(tmp_path, monkeypatch, mod, exec_mod):
    import importlib
    _owner_only(tmp_path)
    fe = importlib.import_module(f"meshpipeline.engines.{exec_mod}.foam_exec")
    monkeypatch.setattr(fe, "check_mesh", lambda ws: {"fatal": []})
    monkeypatch.setattr(mod if mod is CS else one_piece, "_read_foam_labels" if mod is CS else "read_foam_labels", lambda p: None)
    metrics: dict = {}
    assert mod.check_solvability(tmp_path, metrics) is None
    assert metrics.get("iters") is None and "regions" not in metrics


def test_netgen_unreadable_connectivity_is_no_solve_claimed(tmp_path, monkeypatch):
    from meshpipeline.engines.netgen import foam_exec
    _owner_only(tmp_path)
    monkeypatch.setattr(foam_exec, "check_mesh", lambda ws: {"fatal": []})
    monkeypatch.setattr(NV, "_read_foam_labels", lambda p: None)
    assert NS.check_solvability(tmp_path, {}) is None


def test_a_real_solve_still_passes_and_fails():
    o, n = np.arange(0, 49), np.arange(1, 50)
    ok, _ = CS._solve_fv_laplacian(o, n, 50, {})
    assert ok
    o2 = np.concatenate([np.arange(0, 24), np.arange(25, 49)])
    n2 = np.concatenate([np.arange(1, 25), np.arange(26, 50)])
    ok, diag = CS._solve_fv_laplacian(o2, n2, 50, {})
    assert not ok and "[UNSOLVABLE]" in diag


# ---------------------------------------------------------------------------------------- D4 builder advice
_BUILDER = ("run_mesh", "meshDict", "re-run", "run again")


@pytest.mark.parametrize("mod", [BF, NF, SF], ids=["bodyfit", "netgen", "snappy"])
def test_opus_only_flow_refusals_name_no_builder_tool(tmp_path, mod):
    bad = {"quality": {"passage_cells_across_local": {"p05": 2.0, "median": 3.0}}, "cell_count": 1000}
    ok, fb = mod._gate_resolution_floor(_ctx(tmp_path, bad))
    assert not ok and not any(w in fb for w in _BUILDER)
    assert fb.facts["cells_across"] == 2.0 and fb.facts["needed"] > 2.0
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    for f in ("owner", "neighbour", "points", "faces"):
        (pm / f).write_text("x")
    ok, why = mod._polymesh_is_complete(pm, "the mesher")
    assert not ok and not any(w in why for w in _BUILDER)
    (pm / "boundary").write_text("")
    ok, why = mod._polymesh_is_complete(pm, "the mesher")
    assert not ok and not any(w in why for w in _BUILDER)


def test_vmtk_refusals_name_no_builder_tool(tmp_path):
    (tmp_path / "mesh_manifest.json").write_text(json.dumps(
        {"schema_version": 1, "geometry": {}, "patches": {}, "validation": {}, "quality": {"cells": 0}}))
    (tmp_path / "mesh.vtu").write_text("x")
    for result in (VG._gate_vmtk_manifest_valid(_ctx(tmp_path)),
                   VG._gate_tet_quality_floor(_ctx(tmp_path, {"quality": {}})),
                   VG._gate_tet_quality_floor(_ctx(tmp_path, {"quality": {"min_quality": 0.0}})),
                   VG._gate_resolution_floor(_ctx(tmp_path, {"quality": {"passage_cells_across": 1.0}}))):
        ok, fb = result
        assert not ok and not any(w in fb for w in _BUILDER)
