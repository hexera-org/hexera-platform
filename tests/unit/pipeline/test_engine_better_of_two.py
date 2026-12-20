"""CFDREQ-28, amended: a run the layer-stack gate moved to a second engine ends on the BETTER of its two meshes by the
product's own measured verdict (pass beats concerns; of two with concerns, fewer missed rows, then the worst row
missed by less; a tie keeps the first, cheaper mesh), the mesh not chosen is said in one line, and a kept mesh is
always handed back when the next engine runs out of time (abc 00025560, CFD board batch 8 external: cfMesh ran into
the wall clock and the kept snappyHexMesh mesh was lost). That story was a 3D flow run, now Opus's (it switches no
engine): the same rule is shown on the kept route it still serves (re-audit 3 tests R16), a 2D flow round a section
whose run the layer-stack gate moved from cfMesh to gmsh (the 2D same-contract pair)."""
from __future__ import annotations

import json
import time

from meshpipeline.contracts import native_time as NT
from meshpipeline.engines import cfd_requirements as CR
from meshpipeline.engines import resolution_policy as RP
from meshpipeline.engines import verdict_limits as VL
from meshpipeline.pipeline import engine_fallback as EF


def _mesh(ws, engine, **q):
    ws.mkdir(parents=True, exist_ok=True)
    quality = {"max_non_ortho": 66.0, "skew_fraction": 0.0, "regions": 1, "layers_requested": 2,
               "layers_in_meshdict": 2, **q}
    (ws / "mesh_manifest.json").write_text(json.dumps({"mesh_mode": engine, "quality": quality}))
    return str(ws)


def _stack_concern(cover):
    return EF.deliverable_refusal("layer_stack", {}, {"coverage_pct": cover, "layers": 2})


def _state(tmp_path, *, cfmesh_cover=79.2, gmsh_q=None, cfmesh_refused=True):
    """The kept 2D run: cfMesh's mesh (attempt 1) refused by its layer-stack gate, the run moved to gmsh (attempt 2,
    whose verdict judges no layer row)."""
    from meshpipeline.pipeline import opus_run
    c_ws = _mesh(tmp_path / "a1", "cfmesh", layer_coverage_pct=cfmesh_cover)
    g_ws = _mesh(tmp_path / "a2", "gmsh", **(gmsh_q or {"max_non_ortho": 75.07}))
    cfmesh = {"attempt": 1, "workspace": c_ws, "engine": "cfmesh", "engine_params": {},
              "requirement_caveats": [_stack_concern(cfmesh_cover)] if cfmesh_refused else []}
    if cfmesh_refused:
        cfmesh.update(refused="layer_stack", refused_distance=max(0.0, 80.0 - cfmesh_cover))
    gmsh = {"attempt": 2, "workspace": g_ws, "engine": "gmsh", "engine_params": {}, "requirement_caveats": []}
    state = {"job_id": "t", "purpose": "external_cfd", "dimensionality": "2D", "engine": "gmsh", "retry_count": 2,
             "executor_success": True, "requirement_caveats": [], "openfoam_workspace": g_ws,
             RP.SOUND_KEY: [cfmesh, gmsh]}
    assert not opus_run.owns(state)
    return state


def test_the_gate_and_the_verdict_hold_one_bar():
    bar = next(lim.limit for lim in VL.PRODUCTION_LIMITS if lim.key == "layer_coverage_pct")
    assert CR.STACK_KEPT_PCT == bar


def test_a_layer_stack_refusal_is_the_layer_row_not_a_second_missed_requirement():
    from meshpipeline.application.final_result import _near_misses
    concern = _stack_concern(79.2)
    assert RP.near_misses([concern]) == 0 and _near_misses([concern]) == 0
    assert RP.near_misses([{"kind": "requirement", "gate": ""}, concern]) == 1


def test_a_concerns_mesh_missing_by_less_is_kept_over_the_other_engines(tmp_path):
    # (batch 8, abc 00045950, on 3D then) the first mesh's stack on 79.2% (one row, 1% short) against the second's
    # worst face 75 degrees over the 70 limit (one row, 7% over): the first mesh is the better by the verdict
    state = _state(tmp_path)
    best = RP.deliverable_sound(state)
    assert best["engine"] == "cfmesh"
    choice = RP.engine_choice(state)
    assert choice["best"]["engine"] == "cfmesh" and choice["rule"] == RP.ENGINE_BETTER_OF_TWO
    assert "mesh of attempt 2 (" in choice["line"] and "was not chosen" in choice["line"]
    assert "75.1 against 70" in choice["line"]


def test_a_passing_mesh_beats_a_concerns_one_whichever_engine(tmp_path):
    state = _state(tmp_path, gmsh_q={"max_non_ortho": 60.0})
    assert RP.deliverable_sound(state)["engine"] == "gmsh"
    assert "mesh of attempt 1 (even-layer cube mesh) was not chosen" in RP.engine_choice(state)["line"]


def test_fewer_missed_rows_wins_and_a_tie_keeps_the_first_mesh(tmp_path):
    # gmsh misses two rows (worst face and a second region) against cfMesh's one
    two = _state(tmp_path / "x", gmsh_q={"max_non_ortho": 71.0, "regions": 2})
    assert RP.deliverable_sound(two)["engine"] == "cfmesh"
    # the same miss on each, within the tie (cfMesh 79.5% cover; gmsh's worst face 70.2): the first, cheaper mesh
    tie = _state(tmp_path / "y", cfmesh_cover=79.5, gmsh_q={"max_non_ortho": 70.2})
    assert RP.deliverable_sound(tie)["engine"] == "cfmesh"
    assert "measures the same and was built first" in RP.engine_choice(tie)["line"]


def test_one_engines_meshes_go_by_the_same_verdict(tmp_path):
    # LAD-cfd-3 amended (rulebook 139): one engine's two meshes are ordered as two engines' are - the refused stack on
    # 79.2% (1% short) beats a worst face of 75 degrees (7% over), as it does across engines
    state = _state(tmp_path)
    for row in state[RP.SOUND_KEY]:
        row["engine"] = "cfmesh"
    state["engine"] = "cfmesh"
    assert RP.engine_choice(state) is None
    assert RP.deliverable_sound(state)["attempt"] == 1


def _one_engine(tmp_path, q1, q2):
    w1 = _mesh(tmp_path / "attempt_1", "cfmesh", **q1)
    w2 = _mesh(tmp_path / "attempt_2", "cfmesh", **q2)
    rows = [{"attempt": n, "workspace": w, "engine": "cfmesh", "engine_params": {}, "requirement_caveats": []}
            for n, w in ((1, w1), (2, w2))]
    return {"job_id": "t", "purpose": "external_cfd", "dimensionality": "2D", "engine": "cfmesh", "retry_count": 2,
            "executor_success": True, "requirement_caveats": [{"kind": "requirement", "gate": ""}],
            "openfoam_workspace": w2, RP.SOUND_KEY: rows}


def test_one_engine_the_later_mesh_is_delivered_when_it_measures_better(tmp_path):
    state = _one_engine(tmp_path, {"layer_coverage_pct": 10.0}, {"layer_coverage_pct": 79.0})
    assert RP.deliverable_sound(state)["attempt"] == 2
    assert RP.better_earlier_sound(state) is None and RP.attempt_choice(state) is None


def test_one_engine_two_meshes_that_measure_alike_deliver_the_newer(tmp_path):
    state = _one_engine(tmp_path, {"layer_coverage_pct": 79.5}, {"layer_coverage_pct": 79.5})
    assert RP.deliverable_sound(state)["attempt"] == 2
    assert RP.better_earlier_sound(state) is None


def test_a_held_run_ends_by_the_hand_back_time_and_is_not_moved_off_the_wall(tmp_path):
    assert NT.wall_for(tmp_path) == NT.CLOUD_RUN_WALL_S
    NT.hold_for_handback(tmp_path, time.time() + 3000)
    assert 2990 <= NT.wall_for(tmp_path) <= 3000 and NT.held_short_of_the_wall(tmp_path)
    caps = []

    def once(cap):
        caps.append(cap)
        return {"timed_out": True, "rc": 124}
    assert NT.run_off_the_wall(tmp_path, once, engine="cfmesh")["timed_out"] and len(caps) == 1
    NT.hold_for_handback(tmp_path, None)
    assert NT.handback_cap(tmp_path) is None and NT.wall_for(tmp_path) == NT.CLOUD_RUN_WALL_S


def test_the_builder_holds_an_attempt_that_follows_a_kept_mesh(tmp_path):
    from meshpipeline.agents.builder.agent import _hold_for_handback
    state = _state(tmp_path)
    state["pipeline_deadline_epoch"] = time.time() + 10_000
    ws = tmp_path / "a3"
    ws.mkdir()
    _hold_for_handback(ws, state)
    assert NT.handback_cap(ws) <= 10_000 - NT.HANDBACK_RESERVE_S
    state[RP.SOUND_KEY] = []
    _hold_for_handback(ws, state)
    assert NT.handback_cap(ws) is None
