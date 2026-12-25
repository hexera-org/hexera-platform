# Responsibility: Verify the executor's gate order, short circuits, and that a crashing gate is a system failure.
from __future__ import annotations

import json
from pathlib import Path

import pytest

import meshpipeline.engines.cfmesh.flow_gates as fg  # noqa: E402
import meshpipeline.engines.contract as contract_mod  # noqa: E402
import meshpipeline.pipeline.executor as ex
import meshpipeline.settings.policy as polcfg
from meshpipeline.errors import SystemFailure  # noqa: E402


@pytest.fixture(autouse=True)
def _job_limit_at_the_standard_machine(monkeypatch):
    # RUN-18: these scenarios are written for one job's limit at the standard machine's 8 M - the size built without
    # asking is set to it, so they test a plan held at the job limit, whatever that limit is
    import meshpipeline.settings.policy as _p
    monkeypatch.setattr(_p, "CELL_BUILD_WITHOUT_ASKING", _p.CELL_HARD_LIMIT)

MANIFEST = {
    "schema_version": 1,
    "geometry": {"domain_box": [[0, 0, 0], [1, 1, 1]]},
    "patches": ["body", "farfield"],
    "patch_types": {"body": "wall", "farfield": "patch"},
    "patch_face_counts": {"body": 500, "farfield": 120},
    "validation": {"has_wall": True, "has_inflow": True, "has_outflow": True},
    # A healthy cfMesh mesh REPORTS its quality bars. `fatal: []` is a measured clean bill of
    # health, not an absent measurement - the quality_floor gate refuses the latter, because a
    # mesh nobody checked has not cleared a floor.
    "quality": {"fatal": [], "cells": 1000},
}


@pytest.fixture
def quiet(monkeypatch, solves_here):
    class _TL:
        def __init__(self, job_id): pass
        def log(self, *a, **k): pass
    monkeypatch.setattr(ex, "TrainingLogger", _TL)
    monkeypatch.setattr(polcfg, "DOMAIN_EXTENT_GATE_ENABLED", False)
    monkeypatch.setattr(polcfg, "SOLVABILITY_GATE_ENABLED", True)


def _state(ws: Path) -> dict:
    return {"openfoam_workspace": str(ws), "job_id": "t", "domain": "external aero",
            "intake_patches": [{"name": "body", "type": "wall"}], "engine": "cfmesh"}


def _arm(monkeypatch, ws: Path, *, finalize_ok=True, manifest_ok=True,
         contract_ok=True, solvable=True, on_solvability=None):
    (ws / "mesh_manifest.json").write_text(json.dumps(MANIFEST))
    # solvability is engine-owned now: the fake engine declares its own check,
    # exactly as the real cfMesh adapter forwards to engines.cfmesh.solvability.
    # `on_solvability` injects a custom check (e.g. one that raises, or asserts
    # it must not be called); otherwise it returns pass/fail per `solvable`.
    class _FakeEngine:
        name = "cfmesh"
        def finalize(self, *a, **k):
            return {"success": finalize_ok,
                    "output": "finalize-out" if finalize_ok else "[FINALIZE_FAILED]"}
        def check_solvability(self, w, metrics_out=None):
            if on_solvability is not None:
                return on_solvability(w, metrics_out)
            return (True, "") if solvable else (False, "[UNSOLVABLE] singular operator")
    monkeypatch.setattr(ex, "get_engine", lambda n="": _FakeEngine())
    monkeypatch.setattr("meshpipeline.engines.runtime.get_engine", lambda n="": _FakeEngine())
    monkeypatch.setattr(fg, "_validate_manifest",
                        lambda *a, **k: (manifest_ok, "" if manifest_ok else "bad manifest"))
    monkeypatch.setattr(contract_mod, "check_contract",
                        lambda **k: (contract_ok, "" if contract_ok else "[CONTRACT] patch mismatch"))


async def test_all_gates_pass(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path)
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is True
    assert out["solvability_failed"] is False
    assert out["mesh_manifest"]["patches"] == ["body", "farfield"]


async def test_finalize_failure_short_circuits(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path, finalize_ok=False)
    def _never(*a, **k):
        raise AssertionError("manifest gate must not run when finalize failed")
    monkeypatch.setattr(fg, "_validate_manifest", _never)
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False
    assert out["mesh_manifest"] == {}


async def test_geometry_unsuitable_reason_short_circuits_before_finalize(quiet, monkeypatch, tmp_path):
    def _boom(*a, **k):
        raise AssertionError("finalize must not run when the input was already rejected up front")
    monkeypatch.setattr(ex, "get_engine", _boom)
    reason = ("[GEOMETRY_UNSUITABLE] the input surface self-intersects - no tetrahedral fill "
              "is possible.")
    out = await ex.node_executor(dict(_state(tmp_path), engine="vmtk",
                                      geometry_unsuitable_reason=reason))
    assert out["executor_success"] is False
    assert out["executor_failed_gate"] == "geometry"
    assert out["executor_output"] == reason


async def test_manifest_rejection_flips_success(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path, manifest_ok=False)
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False
    assert "[MANIFEST_VALIDATION_FAILED]" in out["executor_output"]


async def test_contract_rejection_skips_solvability(quiet, monkeypatch, tmp_path):
    def _never(w, metrics):
        raise AssertionError("solvability must not run after a contract rejection")
    _arm(monkeypatch, tmp_path, contract_ok=False, on_solvability=_never)
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False
    assert "[CONTRACT]" in out["executor_output"]
    assert out["solvability_failed"] is False


async def test_solvability_rejection_sets_flag(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path, solvable=False)
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False
    assert out["solvability_failed"] is True
    assert "[UNSOLVABLE]" in out["executor_output"]


async def test_contract_gate_crash_raises_system_failure(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path)
    def _crash(**k):
        raise RuntimeError("gate bug")
    monkeypatch.setattr(contract_mod, "check_contract", _crash)
    with pytest.raises(SystemFailure):
        await ex.node_executor(_state(tmp_path))


@pytest.mark.parametrize("broke", [MemoryError(""), RuntimeError("the solver's library is missing")])
async def test_a_trial_solve_that_could_not_be_made_refuses_nothing_and_is_told(quiet, monkeypatch, tmp_path, broke):
    """It is a program of its own: its end says nothing about the mesh, which passed every other check."""
    def _crash(w, metrics):
        raise broke
    monkeypatch.setattr("meshpipeline.engines.one_piece.check", lambda ws, _check_mesh, metrics=None: _crash(ws, metrics))
    _arm(monkeypatch, tmp_path, on_solvability=_crash)
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is True and out["solvability_failed"] is False
    (row,) = out["requirement_caveats"]
    assert row["kind"] == "check_not_made" and (str(broke) or "out of memory") in row["words"]


async def test_our_own_part_of_the_trial_solve_breaking_is_a_system_failure(quiet, monkeypatch, tmp_path):
    from meshpipeline.pipeline import delivery_checks
    _arm(monkeypatch, tmp_path)

    def broken(*_a):
        raise OSError("disk full")
    monkeypatch.setattr(delivery_checks, "_solve_apart", broken)
    with pytest.raises(SystemFailure):
        await ex.node_executor(_state(tmp_path))


async def test_missing_workspace_is_executor_error(quiet):
    out = await ex.node_executor({"job_id": "t"})
    assert out["executor_success"] is False
    assert "[EXECUTOR_ERROR]" in out["executor_output"]


def _with_gates(monkeypatch, gates):
    """The cfMesh spec with these gates in place of its own."""
    import meshpipeline.engines.registry as reg
    real = reg.get_spec("cfmesh")

    class _Spec:
        def __init__(self, gates):
            self.gates = gates

        def __getattr__(self, name):
            return getattr(real, name)
    spec = _Spec(gates)
    monkeypatch.setattr(reg, "get_spec", lambda name="": spec)


async def test_a_note_gate_on_a_sound_mesh_is_a_caveat_not_a_failure(quiet, monkeypatch, tmp_path):
    """LAD-cfd-3: the resolution floor is a non-blocking gate - the trial solve still runs, the
    mesh is valid, and the shortfall travels as the mesh's note, kept on the run's sound list."""
    from meshpipeline.engines.gates import GateSpec, refuse
    solved = []
    _arm(monkeypatch, tmp_path, on_solvability=lambda w, m: solved.append(1) or (True, ""))
    _with_gates(monkeypatch, (
        GateSpec(key="resolution_floor", blocking=False, check=lambda ctx: (False, refuse(
            "[RESOLUTION] undermeshed: 8", "under_resolved", cells_across=8.0, needed=12.0))),))
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is True and out["executor_failed_gate"] == ""
    (note,) = out["requirement_caveats"]
    assert note["kind"] == "resolution_short" and note["cells_across"] == 8.0
    assert out["sound_attempts"][0]["workspace"] == str(tmp_path)
    assert solved, "the trial solve still runs on a mesh short of the floor"


async def test_over_the_cell_limit_the_trial_solve_is_made_too(quiet, monkeypatch, tmp_path):
    """LAD-cfd-4: a sound mesh over one job's cell limit is delivered with the note. Its trial solve is a program of its own, so
    no count of cells is a reason to leave it out."""
    from meshpipeline.engines.gates import GateSpec
    from meshpipeline.engines.resolution_policy import gate_cell_limit

    solved = []
    _arm(monkeypatch, tmp_path, on_solvability=lambda w, m: solved.append(1) or (True, ""))
    m = json.loads((tmp_path / "mesh_manifest.json").read_text())
    (tmp_path / "mesh_manifest.json").write_text(json.dumps(
        {**m, "cell_count": polcfg.CELL_HARD_LIMIT + 1}))
    _with_gates(monkeypatch, (GateSpec(key="cell_limit", blocking=False, check=gate_cell_limit),))
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is True
    assert [c["kind"] for c in out["requirement_caveats"]] == ["over_cell_limit"] and solved


# node_executor publishes through the ownership-checked port. These tests exercise the gate
# sequence, not Redis or PostgreSQL, so the port is stood in for.
@pytest.fixture(autouse=True)
def _execution_publisher(monkeypatch):
    from tests.execution_publisher_double import install

    import meshpipeline.application.execution_publisher as _ep
    import meshpipeline.pipeline.executor as _ex
    made = install(monkeypatch, _ep)
    monkeypatch.setattr(_ex, "execution_publisher", _ep.execution_publisher)
    return made


# LAD-cfd-8: a sound mesh a deliverable gate refused is kept, ranked under clean ones, with its
# concern; the refused gate's facts stay beside the attempt for the next plan

def _fidelity_q(missed):
    return {"cad_fidelity": {"surface": {"cad_to_mesh": {"cad_missed_share": missed},
                                         "mesh_to_cad": {"wall_off_share": 0.01}},
                             "verdicts": {"cad_to_mesh": "rebuild"}}}


def _refusing(key, cause, **facts):
    from meshpipeline.engines.gates import GateSpec, refuse
    return GateSpec(key=key, check=lambda ctx: (False, refuse(f"[{key.upper()}] no", cause, **facts)))


def _with_quality(tmp_path, extra):
    m = json.loads((tmp_path / "mesh_manifest.json").read_text())
    (tmp_path / "mesh_manifest.json").write_text(json.dumps(
        {**m, "quality": {**m["quality"], **extra}}))


async def test_a_sound_mesh_refused_for_fidelity_is_kept_deliverable(quiet, monkeypatch, tmp_path):
    from meshpipeline.engines.gates import GateSpec
    _arm(monkeypatch, tmp_path)
    _with_quality(tmp_path, _fidelity_q(0.146))
    _with_gates(monkeypatch, (_refusing("cad_fidelity", "patch_not_captured"),
                              GateSpec(key="after", check=lambda ctx: (True, ""))))
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False and out["executor_failed_gate"] == "cad_fidelity"
    (row,) = out["sound_attempts"]
    assert row["refused"] == "cad_fidelity" and row["workspace"] == str(tmp_path)
    assert json.loads((tmp_path / "gate_facts.json").read_text())["gate"] == "cad_fidelity"


async def test_a_mesh_that_is_not_the_part_is_kept_as_the_last_resort_alone_and_says_what_it_missed(
        quiet, monkeypatch, tmp_path):
    # LAD-cfd-tmp30 (docs/RULES.md): never a success, ranked under every other kept mesh, its miss said in the words
    _arm(monkeypatch, tmp_path)
    _with_quality(tmp_path, _fidelity_q(0.6))
    _with_gates(monkeypatch, (_refusing("cad_fidelity", "patch_not_captured"),))
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False and out["executor_failed_gate"] == "cad_fidelity"
    (row,) = out["sound_attempts"]
    assert row["refused"] == "cad_fidelity" and row["last_resort"] == "LAD-cfd-tmp30"
    (concern,) = row["requirement_caveats"]
    assert "About 60% of your CAD surface" in concern["words"] and "missing from this mesh" in concern["words"]


async def test_a_refused_mesh_a_later_gate_also_refuses_is_kept_with_both_said(quiet, monkeypatch, tmp_path):
    # NODE-1: neither check is a validity rail, so the valid mesh is kept, its first refusal said with it
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (
        _refusing("port_areas", "patch_not_captured",
                  misses=[{"name": "outlet", "delivered_m2": 2e-3, "expected_m2": 1e-3}]),
        _refusing("boundary_types", "boundary_type")))
    out = await ex.node_executor(_state(tmp_path))
    (row,) = out["sound_attempts"]
    assert row["refused"] == "port_areas"
    # the port facts are still left for the next plan
    rec = json.loads((tmp_path / "gate_facts.json").read_text())
    assert rec["gate"] == "port_areas" and rec["facts"]["misses"][0]["name"] == "outlet"


async def test_a_port_area_refusal_is_kept_with_its_concern(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (_refusing(
        "port_areas", "patch_not_captured",
        misses=[{"name": "outlet", "delivered_m2": 2e-3, "expected_m2": 1e-3}]),))
    out = await ex.node_executor(_state(tmp_path))
    (row,) = out["sound_attempts"]
    (concern,) = row["requirement_caveats"]
    assert concern["kind"] == "gate_concern" and "'outlet'" in concern["words"]


async def test_broken_cells_are_refused_as_today(quiet, monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (_refusing("quality_floor", "mesh_quality",
                                        fatal=["negative volume cells"]),))
    out = await ex.node_executor(_state(tmp_path))
    assert out["executor_success"] is False and not out.get("sound_attempts")


async def test_a_trial_solve_that_did_not_converge_on_a_valid_mesh_is_kept(quiet, monkeypatch, tmp_path):
    def _slow(w, m):
        if m is not None:
            m.update({"residual": 0.2, "iters": 400})
        return False, "[UNSOLVABLE] did not converge"
    _arm(monkeypatch, tmp_path, on_solvability=_slow)
    out = await ex.node_executor(_state(tmp_path))
    assert out["solvability_failed"] is True
    (row,) = out["sound_attempts"]
    assert row["refused"] == "solvability"
    assert "400 iterations" in row["requirement_caveats"][-1]["words"]


# THE REFUSED CHECK, ONCE (dev-areen windsor, 3 Dec: one refusal of nine checks read "2 of 10 checks failed")

def _checks(made):
    return [c for p in made for c in p.calls if c["method"] == "acheck"]


async def test_a_refused_check_is_published_once(quiet, monkeypatch, tmp_path, _execution_publisher):
    from meshpipeline.engines.gates import GateSpec
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (GateSpec(key="first", check=lambda ctx: (True, "")),
                              _refusing("quality_floor", "mesh_quality", fatal=["negative volume cells"])))
    await ex.node_executor(_state(tmp_path))
    checks = _checks(_execution_publisher)
    assert [c["ok"] for c in checks] == [True, False], checks
    assert "detail" not in checks[-1], "a refusal that is not delivered carries no delivery words"


async def test_a_check_that_measured_nothing_is_never_published_as_passed(quiet, monkeypatch, tmp_path,
                                                                        _execution_publisher):
    # wave 5 decision 3: a gate that passes with nothing to judge (engines/gates.not_judged) is no passed check
    from meshpipeline.engines.gates import GateSpec, not_judged
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (GateSpec(key="measured", check=lambda ctx: (True, "")),
                              GateSpec(key="layer_stack", check=lambda ctx: (True, not_judged("no planned stack")))))
    out = await ex.node_executor(_state(tmp_path))
    said = [c["statement"] for c in _checks(_execution_publisher)]
    assert "measured" in said and not any("layer_stack" in s for s in said), said
    assert out.get("executor_success") is not False


async def test_a_refusal_kept_deliverable_says_what_it_measured(quiet, monkeypatch, tmp_path, _execution_publisher):
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (_refusing(
        "port_areas", "patch_not_captured",
        misses=[{"name": "outlet", "delivered_m2": 2e-3, "expected_m2": 1e-3}]),))
    out = await ex.node_executor(_state(tmp_path))
    (failed,) = [c for c in _checks(_execution_publisher) if not c["ok"]]
    (concern,) = out["sound_attempts"][0]["requirement_caveats"]
    assert failed["detail"] == concern["words"] and "'outlet'" in failed["detail"]


async def test_a_flow_mesh_past_the_solver_hard_bar_is_kept_with_its_number(quiet, monkeypatch, tmp_path):
    # LAD-cfd-11 (22 Dec): a solver reads it, so it is kept to be delivered when nothing better comes, and says its number
    _arm(monkeypatch, tmp_path)
    _with_quality(tmp_path, {"max_non_ortho": 86.56})
    _with_gates(monkeypatch, (_refusing("quality_floor", "mesh_quality", checks=[
        {"key": "max_non_ortho", "measured": 86.56, "op": "<=", "threshold": 85.0}]),))
    out = await ex.node_executor(_state(tmp_path))
    (row,) = out["sound_attempts"]
    assert out["executor_success"] is False and "worst non-orthogonality 87 degrees" in row["requirement_caveats"][-1]["words"]


# WAVE 5 B (pipeline R1): ON OPUS'S RUN A CHECK'S CONCERN CARRIES ITS MEASURED WORDS ONLY - never the older routes'
# fixed way on ("check the opening on the geometry stage ... and run again", "ask ... in your notes"); the user's next
# words go to Opus. A kept run still carries it.
# Real runs, never stubbed ownership (re-audit 8 tests ROUTE 23 / 27): the kept run is a 2D external flow round a
# section on cfMesh with its upload; Opus's is the same request on a 3D hull with its upload, its owner read by
# opus_run.owner_of, Opus's build read from its delivery mark in the workspace (engines/cfd_engineer.MARK_KEY), and
# whether a check already refused this very mesh from the hand-back record (opus_run.goes_back).

_KEPT_PATCHES = [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"},
                 {"name": "frontAndBack", "type": "empty"}]


def _kept_run(ws: Path) -> dict:
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.pipeline import opus_run
    s = {**_state(ws), "purpose": "conjugate_heat_transfer", "input_kind": "body-surface", "dimensionality": "3D",
         "intake_patches": list(_KEPT_PATCHES), "geometry": {"ref": KP.upload_ref("section.ecxml")}, "retry_count": 1}
    assert opus_run.owner_of(s) == opus_run.OWNER_KEPT
    return {**s, opus_run.RUN_OWNER: opus_run.OWNER_KEPT}


def _owned_run(ws: Path, *, goes_back: bool) -> dict:
    """Opus's run whose attempt Opus built (its delivery mark beside the case), a mesh no check refused before or one."""
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.engines import cfd_engineer as CE
    from meshpipeline.pipeline import opus_run
    (ws / "mesh_quality.json").write_text(json.dumps({"cells": 1000, CE.MARK_KEY: {"made_by": "engineer", "controls": []}}))
    s = {**_state(ws), "purpose": "external_cfd", "input_kind": "body-surface", "dimensionality": "3D",
         "intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
         "geometry": {"ref": KP.upload_ref("hull.ecxml")},
         "retry_count": 1}
    if not goes_back:
        s |= {"retry_count": 2, opus_run.REFUSAL_KEY: {"gate": "port_areas", "attempt": 1,
                                                       **opus_run.refused_meshes(s, also=opus_run.built_with(ws))}}
    assert opus_run.owner_of(s) == opus_run.OWNER_OPUS
    s[opus_run.RUN_OWNER] = opus_run.OWNER_OPUS
    assert opus_run.builds(s) and opus_run.goes_back(s) is goes_back
    return s


def _port_refusal(monkeypatch, tmp_path):
    _arm(monkeypatch, tmp_path)
    _with_gates(monkeypatch, (_refusing(
        "port_areas", "patch_not_captured",
        misses=[{"name": "outlet", "delivered_m2": 2e-3, "expected_m2": 1e-3}]),))


async def test_a_kept_run_s_concern_keeps_its_way_on(quiet, monkeypatch, tmp_path):
    _port_refusal(monkeypatch, tmp_path)
    out = await ex.node_executor(_kept_run(tmp_path))
    (concern,) = out["sound_attempts"][0]["requirement_caveats"]
    assert concern.get("way_on")


async def test_the_mesh_opus_delivers_again_goes_out_with_a_concern_that_has_no_way_on(quiet, monkeypatch, tmp_path):
    _port_refusal(monkeypatch, tmp_path)
    out = await ex.node_executor(_owned_run(tmp_path, goes_back=False))
    assert out["executor_success"] is True
    (concern,) = [c for c in out["requirement_caveats"] if c.get("kind") == "gate_concern"]
    assert "'outlet'" in concern["words"] and "way_on" not in concern


async def test_on_opus_s_run_the_kept_refused_mesh_has_no_way_on(quiet, monkeypatch, tmp_path):
    _port_refusal(monkeypatch, tmp_path)
    out = await ex.node_executor(_owned_run(tmp_path, goes_back=True))
    (row,) = out["sound_attempts"]
    assert row["requirement_caveats"] and all("way_on" not in c for c in row["requirement_caveats"])
