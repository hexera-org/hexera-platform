# Responsibility: Verify the native cfMesh run's stages, budget, teardown and failure vocabulary, judging nothing.
from __future__ import annotations

import subprocess

import pytest

import meshpipeline.engines.cfmesh.native as N
from meshpipeline.sandbox.safe_exec import NativeOutcome


class _Proc:
    def __init__(self, rc=0):
        self.returncode = rc


def _leaves_a_mesh(ws) -> None:
    """The files a mesher leaves, where the case has none yet."""
    from pathlib import Path
    mesh = Path(ws) / "constant" / "polyMesh"
    mesh.mkdir(parents=True, exist_ok=True)
    for f in ("points", "owner", "boundary"):
        if not (mesh / f).exists():
            (mesh / f).write_text("x")


@pytest.fixture
def spawns(monkeypatch):
    calls: list[dict] = []

    def _fake(argv, **kw):
        calls.append({"argv": argv, "cwd": kw.get("cwd"), "env": kw.get("env"),
                      "timeout": kw.get("timeout"), "stall_s": kw.get("stall_s")})
        _leaves_a_mesh(kw["cwd"])
        return _Proc(0)

    monkeypatch.setattr(N, "run_guarded", _fake)
    return calls


def _case(ws, *, two_d=False, create_patch=True):
    if two_d:
        (ws / N.TWO_D_MARKER).write_text("cartesian2DMesh\n")
        if create_patch:
            (ws / "system").mkdir(exist_ok=True)
            (ws / "system" / "createPatchDict").write_text("x")
    return ws


# 1-3: the lifecycle, the stage order, and the exact command
def test_a_3d_case_runs_exactly_one_stage(tmp_path, spawns):
    out = N._run_cartesian_mesh_local(tmp_path)
    assert len(spawns) == 1, f"expected one native stage, got {len(spawns)}"
    assert N.CARTESIAN_MESH in spawns[0]["argv"][-1]
    assert N.CARTESIAN_2D_MESH not in spawns[0]["argv"][-1]
    assert out["rc"] == 0 and out["outcome"] == NativeOutcome.ok.value


def test_a_2d_case_runs_the_2d_mesher_then_the_patch_merge_in_that_order(tmp_path, spawns):
    _case(tmp_path, two_d=True)
    N._run_cartesian_mesh_local(tmp_path)
    assert len(spawns) == 2, f"expected two native stages, got {len(spawns)}"
    assert N.CARTESIAN_2D_MESH in spawns[0]["argv"][-1], "the mesher did not run first"
    assert "createPatch -overwrite" in spawns[1]["argv"][-1], "the merge did not run second"


def test_the_2d_merge_is_skipped_when_the_case_declares_no_merge_dict(tmp_path, spawns):
    _case(tmp_path, two_d=True, create_patch=False)
    N._run_cartesian_mesh_local(tmp_path)
    assert len(spawns) == 1, "createPatch ran without a createPatchDict to run from"


def test_every_native_stage_reports_its_wall_time(tmp_path, spawns, monkeypatch):
    # a 13-second cartesianMesh inside an 18-minute execution was invisible until the stages
    # after the mesher (checkMesh, the passage measure) were timed (f5r99, 2026-09-12)
    import json

    from tests.foam_fixtures import write_row_of_hexes
    write_row_of_hexes(tmp_path / "constant" / "polyMesh")
    (tmp_path / "flow_topology").write_text("internal\n")
    monkeypatch.setattr(N, "check_mesh", lambda ws, **kw: {"cells": 3})
    monkeypatch.setattr(N, "export_volume_vtk", lambda ws, **kw: pytest.fail("only a 2-D mesh has a volume file"))
    monkeypatch.setattr("meshpipeline.engines.passage.passage_of_polymesh",
                        lambda ws, **kw: {"passage_cells_across_local": {"p05": 14.0}})
    out = N._run_cartesian_mesh_local(tmp_path)
    t = out["timing"]
    assert set(t) == {"cartesianMesh_s", "layer_heights_s", "checkMesh_s", "passage_measure_s", "layer_census_s", "total_s"}
    assert all(v >= 0 for v in t.values()) and t["total_s"] >= t["cartesianMesh_s"]
    assert json.loads((tmp_path / N.TIMING_FILE).read_text()) == t
    assert out["quality"]["passage_cells_across_local"]["p05"] == 14.0


def test_the_command_is_argv_with_the_environment_and_workspace_pinned(tmp_path, spawns):
    N._run_cartesian_mesh_local(tmp_path)
    call = spawns[0]
    assert call["argv"][:2] == ["bash", "-lc"], "the mesher is no longer launched as an argv"
    assert call["cwd"] == str(tmp_path), "cfMesh ran outside the workspace it was given"
    assert call["env"] is not None, "the OpenFOAM environment was not supplied"
    assert call["timeout"] == 1800, "the default mesh budget changed"


def test_the_patch_merge_is_watched_and_has_no_clock_of_its_own(tmp_path, spawns):
    from meshpipeline.contracts.native_time import STALL_WINDOW_S
    _case(tmp_path, two_d=True)
    N._run_cartesian_mesh_local(tmp_path)
    assert spawns[1]["stall_s"] == STALL_WINDOW_S and 1700 < spawns[1]["timeout"] <= 1800      # (what is left of the wall)


@pytest.mark.parametrize("how", ["exit", "killed", "silent"])
def test_a_child_after_the_mesher_that_fails_is_a_stop_that_names_it(tmp_path, monkeypatch, how):
    from meshpipeline.sandbox.safe_exec import StalledExpired
    _case(tmp_path, two_d=True)
    ran = []

    def run(argv, **kw):
        ran.append(argv[-1])
        if len(ran) == 1:
            _leaves_a_mesh(kw["cwd"])
            return _Proc(0)
        kw["stdout"].write("Create time\n--> FOAM FATAL ERROR:\nno patch named inlet\n")
        if how == "silent":
            raise StalledExpired(argv, 1800, silence_s=900, ran_s=900)
        return _Proc(1 if how == "exit" else -9)
    monkeypatch.setattr(N, "run_guarded", run)
    out = N._run_cartesian_mesh_local(tmp_path)
    assert len(ran) == 2 and "createPatch" in ran[1] and out["rc"] != 0
    assert "createPatch" in out["stop"]["step"] and "no patch named inlet" in out["stop"]["why"]
    assert bool(out.get("stalled")) is (how == "silent") and (how != "killed" or out["rc"] == -9)


def test_a_measure_that_fails_is_told_and_the_mesh_stays(tmp_path, spawns, monkeypatch):
    from tests.foam_fixtures import write_row_of_hexes
    write_row_of_hexes(tmp_path / "constant" / "polyMesh")
    (tmp_path / "flow_topology").write_text("internal\n")
    monkeypatch.setattr(N, "check_mesh", lambda ws, **kw: {"cells": 3})
    for name in ("passage.passage_of_polymesh", "layer_walls.of_case"):
        def broken(*a, _name=name, **k):
            raise ValueError(f"no {_name}")
        monkeypatch.setattr("meshpipeline.engines." + name, broken)
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["rc"] == 0 and out["quality"]["cells"] == 3
    told = " ".join(out["quality"]["told"])
    assert "narrowest place could not be measured: no passage" in told and "could not be counted: no layer_walls" in told


def test_the_caller_can_shorten_the_budget(tmp_path, spawns):
    N._run_cartesian_mesh_local(tmp_path, timeout=42)
    assert spawns[0]["timeout"] == 42


# 4-6: every way the native phase fails
@pytest.mark.parametrize("rc", [1, 2, 127])
def test_a_nonzero_exit_is_an_ordinary_failure_not_a_crash(tmp_path, monkeypatch, rc):
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: _Proc(rc))
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["rc"] == rc
    assert out["outcome"] == NativeOutcome.failed.value


def test_a_missing_executable_surfaces_as_the_shells_own_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: _Proc(127))
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["outcome"] == NativeOutcome.failed.value and out["rc"] == 127


@pytest.mark.parametrize("rc,name", [(-11, "SIGSEGV"), (-9, "SIGKILL")])
def test_a_signalled_mesher_is_reported_as_signalled_not_as_a_failure(tmp_path, monkeypatch,
                                                                     rc, name):
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: _Proc(rc))
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["outcome"] == NativeOutcome.signalled.value
    assert name in out["log_tail"], "the signal is not named in the operator record"


def test_a_timeout_is_reported_as_a_timeout_and_never_as_success(tmp_path, monkeypatch):
    def _slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))

    monkeypatch.setattr(N, "run_guarded", _slow)
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["outcome"] == NativeOutcome.timed_out.value
    assert out["rc"] != 0, "a timed-out mesh reported a successful return code"


def test_a_failed_second_stage_fails_the_run_in_its_own_name_even_though_the_mesh_built(tmp_path, monkeypatch):
    _case(tmp_path, two_d=True)
    seen = []

    def _fake(argv, **kw):
        seen.append(argv[-1])
        _leaves_a_mesh(kw["cwd"])
        return _Proc(0 if N.CARTESIAN_2D_MESH in argv[-1] else 3)

    monkeypatch.setattr(N, "run_guarded", _fake)
    out = N._run_cartesian_mesh_local(tmp_path)
    assert len(seen) == 2
    assert out["rc"] != 0 and out["outcome"] == NativeOutcome.failed.value
    assert out["stage"] == out["stop"]["step"] == "createPatch" and "exit code 3" in out["stop"]["why"]


def test_the_merge_is_not_attempted_when_the_mesher_failed(tmp_path, monkeypatch):
    _case(tmp_path, two_d=True)
    seen = []

    def _fake(argv, **kw):
        seen.append(argv[-1])
        return _Proc(1)

    monkeypatch.setattr(N, "run_guarded", _fake)
    N._run_cartesian_mesh_local(tmp_path)
    assert len(seen) == 1, "the patch merge ran on a mesh that was never built"


# 7-9: dispatch, the dict scan, and confinement
def test_a_rejected_case_is_never_handed_to_an_executor(tmp_path, monkeypatch):
    monkeypatch.setattr(N, "scan_case_dicts", lambda ws: "codeStream in system/meshDict")
    called = []
    monkeypatch.setattr("meshpipeline.contracts.mesh_execution.run_mesh",
                        lambda *a, **k: called.append(a))
    out = N.run_cartesian_mesh(tmp_path, timeout=5)
    assert called == [], "a rejected case was dispatched anyway"
    assert out["rc"] == N.RC_DICTS_REJECTED == -2
    assert "REJECTED" in out["log_tail"] and "codeStream" in out["log_tail"]
    assert out["timed_out"] is False


def test_a_clean_case_is_dispatched_and_not_run_locally(tmp_path, monkeypatch):
    monkeypatch.setattr(N, "scan_case_dicts", lambda ws: None)
    monkeypatch.setattr(N, "_run_cartesian_mesh_local",
                        lambda *a, **k: pytest.fail("the worker meshed locally"))
    seen = {}

    def _run_mesh(ws, *, engine, timeout):
        seen.update(engine=engine, timeout=timeout)
        return {"rc": 0, "log_tail": "remote"}

    monkeypatch.setattr("meshpipeline.contracts.mesh_execution.run_mesh", _run_mesh)
    out = N.run_cartesian_mesh(tmp_path, timeout=77)
    assert seen == {"engine": "cfmesh", "timeout": 77}
    assert out["log_tail"] == "remote"


def test_the_native_run_stays_inside_the_workspace_it_was_given(tmp_path, spawns):
    _case(tmp_path, two_d=True)
    N._run_cartesian_mesh_local(tmp_path)
    assert len(spawns) == 2
    for call in spawns:
        assert call["cwd"] == str(tmp_path)
        assert ".." not in call["argv"][-1], "a stage reaches outside the workspace"


def test_the_log_lands_in_the_workspace_and_is_bounded(tmp_path, monkeypatch):
    def _fake(argv, **kw):
        fh = kw.get("stdout")
        if fh is not None and hasattr(fh, "write"):
            fh.write("\n".join(f"line {i}" for i in range(200)))
        _leaves_a_mesh(kw["cwd"])
        return _Proc(0)

    monkeypatch.setattr(N, "run_guarded", _fake)
    out = N._run_cartesian_mesh_local(tmp_path)
    assert (tmp_path / "cartesianMesh.log").exists(), "the native log left the workspace"
    assert len(out["log_tail"].splitlines()) <= N.LOG_TAIL_LINES == 25


def test_stale_output_from_an_earlier_attempt_is_not_read_as_this_run(tmp_path, monkeypatch):
    (tmp_path / "cartesianMesh.log").write_text("STALE from a previous attempt\n" * 40)
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: _Proc(0))
    out = N._run_cartesian_mesh_local(tmp_path)
    assert "STALE" not in out["log_tail"], "a previous attempt's log was reported as this run's"


def test_the_native_phase_returns_facts_and_never_a_verdict(tmp_path, spawns):
    out = N._run_cartesian_mesh_local(tmp_path)
    assert "success" not in out, "the native phase declared success on its own"
    assert set(out) >= {"rc", "outcome", "log_tail"}


# 7-9: the measurement beside the mesh (HEX-6 pilot: a built mesh refused for missing evidence)
def _finished_mesh(ws):
    (ws / "constant" / "polyMesh").mkdir(parents=True)
    (ws / "constant" / "polyMesh" / "owner").write_text("owner")


def test_a_finished_mesh_is_measured_beside_itself_and_the_figures_travel_home(tmp_path, spawns,
                                                                               monkeypatch):
    import json
    _finished_mesh(tmp_path)
    seen = []
    monkeypatch.setattr(N, "check_mesh", lambda ws, **kw: (seen.append(ws), {
        "mesh_ok": True, "max_non_ortho": 41.5, "max_skewness": 2.1, "cells": 1200})[1])
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["rc"] == 0 and seen == [tmp_path], "checkMesh did not run beside the mesh"
    assert out["quality"]["max_non_ortho"] == 41.5
    on_disk = json.loads((tmp_path / N.QUALITY_FILE).read_text())
    assert on_disk["max_non_ortho"] == 41.5 and on_disk["cells"] == 1200, (
        "the measurement must be written next to the polyMesh so the worker can read it")


def test_a_2d_mesh_keeps_the_volume_file_its_reviewer_cuts(tmp_path, spawns, monkeypatch):
    _case(tmp_path, two_d=True)
    _finished_mesh(tmp_path)
    monkeypatch.setattr(N, "check_mesh", lambda ws, **kw: {"cells": 3})
    wrote = []
    monkeypatch.setattr(N, "export_volume_vtk", lambda ws, **kw: wrote.append(ws))
    assert "foamToVTK_s" in N._run_cartesian_mesh_local(tmp_path)["timing"] and wrote == [tmp_path]


def test_a_failed_measurement_keeps_the_mesh_and_never_calls_it_good(tmp_path, spawns, monkeypatch):
    import json
    _finished_mesh(tmp_path)

    def _boom(ws, **kw):
        raise RuntimeError("checkMesh exploded")
    monkeypatch.setattr(N, "check_mesh", _boom)
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["rc"] == 0 and out["outcome"] == NativeOutcome.ok.value
    from meshpipeline.engines.check_stops import stops
    q = json.loads((tmp_path / N.QUALITY_FILE).read_text())
    assert "checkMesh exploded" in stops(q).words and stops(q).unmeasured and out["quality"]["check_words"] == q["check_words"]


def test_a_mesher_that_ends_as_if_done_and_leaves_no_mesh_is_a_stop(tmp_path, monkeypatch):
    called, spawns = [], []
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: spawns.append(a) or _Proc(0))
    monkeypatch.setattr(N, "check_mesh", lambda ws, **kw: called.append("check") or {})
    out = N._run_cartesian_mesh_local(tmp_path)
    assert out["rc"] != 0 and out["stop"]["step"] == N.CARTESIAN_MESH and "left no mesh" in out["stop"]["why"]
    assert called == [], "a measurement ran on a workspace with no polyMesh"
    assert len(spawns) == 1


def test_a_run_we_stopped_ourselves_is_said_as_that_and_never_as_a_crash(tmp_path, monkeypatch):
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StoppedByWatch

    def stop(exc):
        def _fake(argv, **kw):
            raise exc
        monkeypatch.setattr(N, "run_guarded", _fake)
        return N._run_cartesian_mesh_local(tmp_path)

    out = stop(StoppedByWatch("cartesianMesh", "the mesh from the octree reads 4,600,000 cells"))
    assert out["rc"] == -1 and out["signalled"] is False and not out["timed_out"]
    assert "NATIVE SIGNAL" not in out["log_tail"] and "4,600,000 cells" in out["log_tail"]
    full = stop(MemoryExpired("cartesianMesh", 10, used_gib=61.0, limit_gib=64.0))
    assert full["out_of_memory"] is True and full["signalled"] is False and "61 GiB" in full["log_tail"]


def test_an_engineers_build_goes_on_past_its_estimate_up_to_what_one_job_builds(tmp_path):
    import json

    from meshpipeline.engines.cfmesh.cfmesh_runner import RUN_PLAN_FILE
    (tmp_path / "system").mkdir()
    (tmp_path / RUN_PLAN_FILE).write_text(json.dumps({"estimated_cells": 1_000_000}))
    log = tmp_path / "log"

    def reads(cells: int):
        log.write_text(f"{cells} cells\n")
        brake = N._cfmesh_brake(tmp_path, log)
        return brake(), brake
    assert reads(2_000_000)[0], "stopped for a caller that plans the case again"
    N.build_to_ceiling(tmp_path)
    why, brake = reads(2_000_000)
    assert why is None and brake.released["cells"] == 2_000_000
    assert reads(N.release_ceiling() + 1)[0], "past what one job builds it still stops"
