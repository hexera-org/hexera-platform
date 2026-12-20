# Responsibility: Verify A TYPED snappyHexMesh OR cfMesh THROUGH A PART IS OPUS'S (clean-out wave 2, B1): the run and the
#   session before the plan step both say Opus owns it, its job is the inside job on that mesher's own route, the
#   engineer's commands become that mesher's internal settings or a plain not-done row, and a 2D CFD run is never
#   Opus's (lead decision 2: 2D keeps its own route).
# Boundaries: engines/cfd_engineer, pipeline/opus_run.owns, application/engineer_chat.owns, engineer/routes/foam_cfd
#   inside strategies (no mesher run, no staging), engines/snappy/snappy_runner plan readers; fakes only.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.engines import cfd_engineer as CE

INT = {"purpose": "internal_cfd"}
EXT = {"purpose": "external_cfd"}


# ------------------------------------------------------------------------------------------------- whose run it is
@pytest.mark.parametrize("engine", ["snappy", "cfmesh"])
def test_a_typed_engine_through_a_part_is_opus_s_on_its_own_route(engine, monkeypatch, tmp_path):
    from meshpipeline.engineer.routes import foam_cfd as FC
    assert {"bodyfit", "snappy", "cfmesh"} <= set(CE.THROUGH_A_PART)
    monkeypatch.setitem(FC.INSIDE_ROUTES, engine, lambda *a, **k: ("built on", engine))
    st = {**INT, "engine": engine}
    assert CE.start_engine("internal_cfd", None, engine, "user_direct") == (engine, CE.typed_line(engine))
    assert CE.driver_for(st) is CE.drive
    job = CE.job_for(st)
    assert isinstance(job, CE.InternalCfdJob) and job.route_name == engine
    assert job.route(tmp_path / "p.step", 1.0, ws=tmp_path, state=st, job_id="j") == ("built on", engine)
    assert not hasattr(job, "no_mesh")              # (no cause guessed per kind: engineer/session.no_mesh_words)


def test_the_hex_core_stays_the_inside_job_nobody_typed(monkeypatch, tmp_path):
    from meshpipeline.engineer.routes import hexcore_internal as HI
    monkeypatch.setattr(HI, "HexCoreInternal", lambda *a, **k: SimpleNamespace(is_="the hex core",
                                                                             also_builds=("snappy",)))
    job = CE.job_for({**INT, "engine": "bodyfit"})
    assert isinstance(job, CE.InternalCfdJob)
    route = job.route(tmp_path / "p.step", 1.0, ws=tmp_path, state=INT, job_id="j")
    # the run's own route builds only itself; the chat's route settles the others (decision 5)
    assert route.is_ == "the hex core" and route.also_builds == ()


@pytest.mark.parametrize("purpose", ["internal_cfd", "external_cfd"])
def test_a_2d_cfd_run_is_never_opus_s(purpose):
    from meshpipeline.pipeline import opus_run
    st = {"purpose": purpose, "dimensionality": "2D", "engine": "snappy"}
    assert not CE.applies(st) and not opus_run.owns(st)
    assert CE.start_engine(purpose, None, "snappy", "user_direct", dimensionality="2D") is None
    assert CE.driver_for(st) is None
    # the same run in 3D is Opus's
    assert opus_run.owns({**st, "dimensionality": "3D"})


# ------------------------------------------------------------------------------- the stage before the plan step
def _session(dimensionality=""):
    from tests._geometry_support import source_ref, source_row
    step = source_ref(owner_id="alice", filename="elbow.step", source_id="22222222-2222-4222-8222-222222222222")
    return SimpleNamespace(id="33333333-3333-4333-8333-333333333333", owner_id="alice", job_id=None,
                           purpose="internal_cfd", geometry_source=source_row(step),
                           intake_patches=[{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}],
                           dimensionality=dimensionality, user_notes=[], request_txt=None,
                           messages=[{"role": "user", "content": "Flow through this elbow, use snappyHexMesh"}],
                           intake_gate={"mesh_engine": "snappy", "engine_source": "user_direct"})


def test_a_typed_engine_through_a_part_before_the_plan_step_is_opus_s():
    from meshpipeline.application import engineer_chat as EC
    assert EC.cfd_path(_session()) and EC.owns(_session())


def test_a_2d_session_is_not_opus_s_before_the_plan_step_either():
    from meshpipeline.application import engineer_chat as EC
    assert not EC.cfd_path(_session("2D"))


# ------------------------------------------------------------------------------ the commands -> the inside settings
SCENE = {"parts": [{"id": "P1"}, {"id": "P2"}]}
AREA = 3.14159265 * 0.0375 ** 2                     # a 75 mm bore
REC = {"openings": {"inlet": {"area": AREA}, "outlet": {"area": AREA}}, "roles": {"inlet": "inlet",
                                                                                  "outlet": "outlet"},
       "bbox_min": [0, 0, 0], "bbox_max": [0.2, 0.2, 0.1]}


def _inside(cls, controls, monkeypatch):
    import meshpipeline.cad.analysis as A
    monkeypatch.setattr(A, "recommend_refinement", lambda analysis, max_cells=0: {"base_cell": 0.016})
    applied: list = []
    notes: list = []
    route = cls.__new__(cls)
    s = route.inside_strategy(controls, SCENE, REC, applied, notes)
    return s, {r["id"]: r for r in applied}, notes


def test_snappy_inside_defaults_to_the_bore_over_its_cells_across(monkeypatch):
    import meshpipeline.settings.policy as polcfg
    from meshpipeline.engineer.routes.foam_cfd import SnappyInside
    from meshpipeline.engines.snappy import snappy_runner as R
    s, rows, notes = _inside(SnappyInside, [], monkeypatch)
    assert s["wall_m"] == pytest.approx(0.075 / R.INTERNAL_CELLS_ACROSS / 2.0, rel=1e-3)
    assert s["max_cells"] == int(polcfg.CELL_HARD_LIMIT) and s["n_layers"] == R.INTERNAL_LAYERS
    assert not rows and "own size inside a part" in notes[0]


def test_snappy_inside_sets_what_it_has_a_setting_for_and_says_the_rest(monkeypatch):
    from meshpipeline.engineer.routes.foam_cfd import SnappyInside
    s, rows, notes = _inside(SnappyInside, [
        {"id": "C1", "op": "size", "size_mm": 2.5, "where": ["all"]},
        {"id": "C2", "op": "size", "size_mm": 1.25, "where": [{"box": [0, 0, 0, 10, 10, 10]}]},
        {"id": "C3", "op": "size", "size_mm": 1.0, "where": ["P1"]},
        {"id": "C4", "op": "layers", "count": 4, "first_mm": 0.2, "growth": 1.15, "where": ["all"]},
        {"id": "C5", "op": "layers", "count": 2, "where": ["P1"]},
        {"id": "C6", "op": "count_target", "elements": 3_000_000},
        {"id": "C7", "op": "quality_limits", "max_skewness": 4},
        {"id": "C8", "op": "flow", "direction": [1, 0, 0]}], monkeypatch)
    assert s["wall_m"] == pytest.approx(2.5e-3) and not notes
    assert s["boxes"] == [{"min": [0.0, 0.0, 0.0], "max": [0.01, 0.01, 0.01], "level_bump": 2}]
    assert (s["n_layers"], s["expansion"]) == (4, 1.15)
    assert s["last_layer_rel"] == round(0.2e-3 * 1.15 ** 3 / 2.5e-3, 4)
    assert s["max_cells"] == 3_000_000 and s["quality"] == "strict"
    assert all(rows[k]["done"] for k in ("C1", "C2", "C4", "C6", "C7"))
    assert not rows["C3"]["done"] and not rows["C5"]["done"]          # single faces: said, not set
    assert "whole wetted wall" in rows["C5"]["note"]


def test_cfmesh_inside_keeps_its_own_rules_and_says_chosen_face_layers(monkeypatch):
    from meshpipeline.engineer.routes.foam_cfd import CfMeshInside
    s, rows, _ = _inside(CfMeshInside, [
        {"id": "C1", "op": "size", "size_mm": 3.0, "where": ["P1", "P2"]},
        {"id": "C2", "op": "layers", "count": 3, "growth": 1.2, "where": ["all"]},
        {"id": "C3", "op": "layers", "count": 2, "where": ["P1"]},
        {"id": "C4", "op": "count_target", "elements": 500_000}], monkeypatch)
    assert s["wall_cell"] == pytest.approx(3e-3) and s["n_layers"] == 3 and s["_cells"] == 500_000
    assert rows["C1"]["done"] and rows["C2"]["done"] and rows["C4"]["done"]
    assert not rows["C3"]["done"] and "whole wetted wall" in rows["C3"]["note"]


def test_the_inside_routes_name_no_far_field_and_build_no_other_engine():
    from meshpipeline.engineer.routes.foam_cfd import CfMeshInside, SnappyInside
    for cls in (SnappyInside, CfMeshInside):
        r = cls.__new__(cls)
        assert r.flow == "internal" and r.also_builds == ()
        assert "no far-field box" in r.job_words()


# ------------------------------------------------------------------------------------- the plan's number readers
@pytest.mark.parametrize("v,want", [(3, 3), ("4", 4), ([1, 5], 5), (2.6, 3), (True, 7), (None, 7), ("x", 7),
                                    (float("nan"), 7), ([], 7)])
def test_plan_int_reads_a_usable_number_or_the_default(v, want):
    from meshpipeline.engines.snappy.snappy_runner import plan_int
    assert plan_int({"k": v}, "k", 7) == want
    assert plan_int(None, "k", 7) == 7


@pytest.mark.parametrize("v,want", [(0.5, 0.5), ("0.25", 0.25), (False, 1.0), (float("inf"), 1.0), ({}, 1.0)])
def test_plan_float_reads_a_finite_number_or_the_default(v, want):
    from meshpipeline.engines.snappy.snappy_runner import plan_float
    assert plan_float({"k": v}, "k", 1.0) == want
