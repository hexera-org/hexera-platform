# Responsibility: Verify the fallback ladder walks the engines in the MEASURED order for the run's geometry - the
# order the recommendation ranked them in - after the engine the user picked, and, when nothing could be
# measured, in the same rules' order over the whole flow - never a fixed list.
# Boundaries: pipeline/engine_fallback.py and pipeline/engine_select.py over a real STEP solid built here and a
# synthetic fitness table; no mesher runs.
# KEPT-ROUTE STATES (clean-out wave 3, 20 Dec, lead decisions 7 and 9): the ladder's measured order is seeded only on a
# kept route's run - here a REAL kept 2D internal flow (the 'empty' front/back patch a 2D intake declares, the owner the
# run's start records, never a forged one). On Opus's run (every 3D flow) no order is measured and no ladder is logged
# (pipeline/engine_select._measured_ladder, _ladder_facts: pipeline R2), pinned below at the run's start.
from __future__ import annotations

import asyncio

import pytest

try:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
except Exception:  # noqa: BLE001
    pytest.skip("OCP not available", allow_module_level=True)

from tests._geometry_support import interpretation_ref, source_ref

import meshpipeline.pipeline.engine_select as select_mod
from meshpipeline.cad.shape_traits import TRAITS_VERSION
from meshpipeline.contracts.geometry_source import MaterializedGeometry
from meshpipeline.engines import fitness as F
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline import opus_run

INTERNAL = [{"name": "inlet", "type": "inlet", "diameter_mm": 20.0},
            {"name": "outlet", "type": "outlet", "diameter_mm": 20.0},
            {"name": "wall", "type": "wall"}, {"name": "frontAndBack", "type": "empty"}]
TUBE = {"flow": "internal", "form": "cad", "input_kind": "fluid-domain", "n_triangles": 100,
        "closed": True, "genus": 0, "ports": 2, "gap_vs_port": 1.0, "slenderness": 9.0}


def _tube_state(tmp_path, **kw) -> dict:
    shape = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), 10.0, 200.0).Shape()
    path = tmp_path / "tube.step"
    w = STEPControl_Writer()
    w.Transfer(shape, STEPControl_AsIs)
    w.Write(str(path))
    ref = source_ref(local_file=path, filename="tube.step")
    mg = MaterializedGeometry(ref=ref, interpretation=interpretation_ref(geometry_source_id=ref.source_id),
                              local_path=path)
    s = {"job_id": "j", "engine": "", "engine_source": lad.SOURCE_SYSTEM, "purpose": "internal_cfd",
         "input_kind": "fluid-domain", "dimensionality": "2D", "geometry": mg.to_state(),
         "intake_patches": [dict(p) for p in INTERNAL], "engine_params": {},
         "request_txt": "Internal flow of water through a pipe section.", "review_brief_txt": "",
         "retry_count": 0, "engine_ladder": {}}
    s.update(kw)
    # the owner the run's start records for this state (opus_run.owner_of), read - never set by hand
    return {**s, opus_run.RUN_OWNER: opus_run.owner_of(s)}


@pytest.fixture
def gmsh_best(monkeypatch):
    """A table in which Gmsh passed every one of 25 tubes and the others failed most - VMTK, the
    home engine for tubes, 2 of its 5: Gmsh's record clearly beats the home engine's (fitness
    ENG-3), so the measured order for a tube is Gmsh first, against the declared cfMesh-first order."""
    rows = []
    for i in range(25):
        for engine, ok in (("gmsh", True), ("snappy", i < 15), ("cfmesh", i < 5), ("vmtk", i < 2)):
            if engine == "vmtk" and i >= 5:
                continue
            rows.append({"shape": f"t{i}", "case": f"t{i}", "engine": engine, "format": "step",
                         "status": "pass" if ok else "fail", "traits": TUBE})
    table = F.table_from({"version": "test", "traits_version": TRAITS_VERSION, "rows": rows})
    monkeypatch.setattr(F, "committed_table", lambda: table)
    return table


def test_without_a_measured_order_the_flow_ranking_stands():
    assert lad.fallback_order("internal") == lad.fallback_order("internal", {"engine_ladder": {}})
    assert lad.fallback_order("internal") == F.flow_ranking("internal")
    assert lad.measured_ranking({}) == []


def test_the_measured_order_leads_and_engines_it_did_not_rank_keep_their_flow_ranked_place():
    st = {"engine_ladder": {"order": ["vmtk", "snappy"]}}
    rest = [e for e in F.flow_ranking("internal") if e not in ("vmtk", "snappy")]
    assert lad.fallback_order("internal", st) == ("vmtk", "snappy", *rest)


def test_the_run_measures_its_geometry_and_ranks_the_engines_that_can_build_it(tmp_path, gmsh_best):
    info = lad.measure_order(_tube_state(tmp_path))
    assert info["order_source"] == "measured"
    assert info["order"][0] == "gmsh" and info["order_recommended"] == "gmsh"
    assert set(info["order"]) == set(lad.able_engines(_tube_state(tmp_path)))
    assert info["order_shape"] == "a long passage about as wide as its openings"
    assert info["order_reasons"]["gmsh"].startswith("passed 25 of 25 similar shapes")
    assert info["order_table"] == "test"


def test_a_run_with_no_geometry_or_no_flow_gets_no_order(tmp_path, gmsh_best):
    assert lad.measure_order({"purpose": "internal_cfd"}) == {}
    assert lad.measure_order({**_tube_state(tmp_path), "purpose": ""}) == {}


def test_the_tube_is_a_kept_run_in_2d_and_opus_s_in_3d(tmp_path):
    assert _tube_state(tmp_path)[opus_run.RUN_OWNER] == opus_run.OWNER_KEPT
    assert _tube_state(tmp_path, dimensionality="3D")[opus_run.RUN_OWNER] == opus_run.OWNER_OPUS


def test_opus_s_run_starts_on_the_default_with_no_measured_order_and_no_ladder_logged(tmp_path, gmsh_best,
                                                                                    monkeypatch):
    # THE STAGE BEFORE THE PLAN STEP'S RUN: a 3D tube nobody pinned an engine for is Opus's. It starts on the catalog
    # default, said; no ladder walks there, so its geometry is not measured for one (R5 / cfd R11) and the corpus is
    # not told it had rungs (pipeline R2: the ladder's layer reading is a regex over the request's words)
    events = []

    async def _pub(job_id, text, op_id):
        return None

    monkeypatch.setattr(select_mod, "_publish", _pub)
    monkeypatch.setattr(select_mod, "_log_selection", lambda j, p, op_id="engine-select": events.append(p))

    read: list[str] = []

    def _no_ladder(*a, **k):                                 # (the selection swallows a raise: record the call)
        read.append("ladder")
        return []

    monkeypatch.setattr(lad, "ladder", _no_ladder)
    monkeypatch.setattr(lad, "layer_request", _no_ladder)
    st = _tube_state(tmp_path, dimensionality="3D")
    out = asyncio.run(select_mod.node_engine_select(st))
    assert out["engine"] == "bodyfit" and "engine_ladder" not in out
    assert events[0]["source"] == "default" and events[0]["chosen"] == "bodyfit"
    assert "ladder" not in events[0] and events[0]["engine_source"] == lad.SOURCE_SYSTEM
    assert select_mod._ladder_facts(st, "gmsh") == {"engine_source": lad.SOURCE_SYSTEM}
    assert read == [], "the ladder was computed on Opus's run"


def test_a_kept_run_logs_its_ladder_at_the_start(tmp_path, gmsh_best, monkeypatch):
    # the kept 2D run's start still tells the corpus who chose the engine and the rungs it could fall back to
    events = []
    monkeypatch.setattr(select_mod, "_log_selection", lambda j, p, op_id="engine-select": events.append(p))
    st = _tube_state(tmp_path, engine="gmsh", engine_source=lad.SOURCE_USER)
    asyncio.run(select_mod.node_engine_select(st))
    assert events[0]["engine_source"] == lad.SOURCE_USER
    assert [r["engine"] for r in events[0]["ladder"]] == ["gmsh"]


def test_the_users_engine_stays_first_and_the_measured_order_follows_it(tmp_path, gmsh_best, monkeypatch):
    monkeypatch.setattr(select_mod, "_log_selection", lambda *a, **k: None)
    st = _tube_state(tmp_path, engine="gmsh", engine_source=lad.SOURCE_USER)
    out = asyncio.run(select_mod.node_engine_select(st))
    assert "engine" not in out                                   # the pin is never changed
    assert out["engine_ladder"]["order"][0] == "gmsh"           # the order measured for the kept run
    st = {**st, **out}
    rungs = [r.engine for r in lad.ladder(st)]
    assert rungs[0] == "gmsh"
    assert rungs[1:] == [e for e in out["engine_ladder"]["order"] if e != "gmsh" and e in rungs]


def test_an_order_already_on_the_record_is_not_measured_again(tmp_path, gmsh_best):
    st = _tube_state(tmp_path, engine_ladder={"order": ["cfmesh"]})
    assert asyncio.run(lad.seed_measured_order(st)) == {}


def test_a_measurement_that_does_not_finish_in_time_leaves_the_declared_order(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(lad, "measure_order", lambda state: time.sleep(0.5) or {"order": ["gmsh"]})
    assert asyncio.run(lad.seed_measured_order(_tube_state(tmp_path), timeout_s=0.05)) == {}
