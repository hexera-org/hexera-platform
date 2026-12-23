"""INT-tmp48: the hex core's steps stop on a stall or a crawl, never on a clock - on synthetic inputs only (a tiny
Python child for the watched runner, the routes and the plan's heavy steps faked)."""
from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest
from tests.unit.engines.test_bodyfit_internal import _field, _internal_case

from meshpipeline.engines import progress_watch as PW
from meshpipeline.engines import watched_step as WS


def _fake_time(step_s: float, each=None):
    """A clock that moves `step_s` at every sleep of the watched runner (and really waits a little, so the child
    runs); `each(i)` is called at every sleep (a token written, say)."""
    t = [1000.0]
    n = [0]

    def clock() -> float:
        return t[0]

    def sleep(_s: float) -> None:
        t[0] += step_s
        n[0] += 1
        if each is not None:
            each(n[0])
        time.sleep(0.02)
    return t, clock, sleep


def _child(seconds: float) -> list[str]:
    return [sys.executable, "-c", f"import time; time.sleep({seconds})"]


# ---------------------------------------------------------------- the watched runner


def test_a_slow_step_that_keeps_progressing_is_never_cut(tmp_path):
    log = tmp_path / "log.step"

    def row(i: int) -> None:
        with log.open("a") as fh:
            fh.write(f"layer iteration {i}\n")          # a new line: a token
    # a token every 600 s of the fake clock, the child lives ~1.5 s of real time = many fake hours
    t, clock, sleep = _fake_time(600.0, row)
    t0 = t[0]
    done = WS.run_step(_child(1.5), "fill", log_path=log, clock=clock, sleep=sleep, cpu_reader=lambda pid: None,
                       memory=lambda: None, poll_s=0.0)
    assert done.returncode == 0
    ran = t[0] - t0
    # far past the kind's stall window and past any old clock (the 45-minute job, the 1,800 s fluid guard)
    assert ran > 3 * PW.STAGE_KINDS["fill"].window_s and ran > 2700.0


def test_a_finished_step_is_seen_at_once_not_at_the_next_look(tmp_path):
    t = time.monotonic()
    done = WS.run_step(_child(0.1), "fill", log_path=tmp_path / "log.step", poll_s=30.0)
    assert done.returncode == 0 and time.monotonic() - t < 10.0


def test_a_stalled_step_is_stopped_with_its_record_and_plain_words(tmp_path):
    t, clock, sleep = _fake_time(1000.0)
    with pytest.raises(WS.StepStopped) as got:
        WS.run_step(_child(60.0), "fill", log_path=tmp_path / "log.step", clock=clock, sleep=sleep,
                    cpu_reader=lambda pid: None, memory=lambda: None, poll_s=0.0, plain="volume fill")
    exc = got.value
    assert isinstance(exc, subprocess.TimeoutExpired) and exc.stalled
    assert WS.stopped_kind(exc) == "stall" and exc.record.verdict == PW.Verdict.stalled.value
    said = WS.stop_words(exc, then="so the next planned route was used")
    assert "next planned route" in said and "minutes" in said


def test_only_the_users_own_limit_ends_a_progressing_step(tmp_path):
    log = tmp_path / "log.step"

    def row(i: int) -> None:
        with log.open("a") as fh:
            fh.write(f"step {i}\n")
    t, clock, sleep = _fake_time(100.0, row)
    with pytest.raises(WS.StepStopped) as got:
        WS.run_step(_child(60.0), "fill", log_path=log, clock=clock, sleep=sleep, cpu_reader=lambda pid: None,
                    memory=lambda: None, poll_s=0.0, user_limit_s=300.0)
    assert got.value.user_limit and WS.stopped_kind(got.value) == "user_limit"


# ---------------------------------------------------------------- the wrap stage: one watch decides


def test_the_wrap_stage_is_watched_once_with_the_table_window(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import runner as R
    seen: dict[str, dict] = {}

    def fake(args, kind, **kw):
        seen[args[5]] = {"kind": kind, **kw}
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(WS, "run_step", fake)
    for stage in ("wrap", "iA", "isurface"):
        R._stage(tmp_path, stage, threads=1)
    w = seen["wrap"]
    # the wrap program's own watch (kind "wrap") decides; the stage's outer watch counts the program's log and skins,
    # reads no idle CPU and waits the longest measured window, so it never stops the stage first
    assert w["kind"] == "wrap" and w["window_s"] == PW.LONGEST_WINDOW_S > PW.STAGE_KINDS["wrap"].window_s
    assert w["idle"] is False and tmp_path / R.INNER_WATCHED["wrap"] in w["outputs"]
    assert "timeout" not in w and "stall_s" not in w
    for stage, kind in (("iA", "fill"), ("isurface", "cad_surface")):
        assert seen[stage]["kind"] == kind and seen[stage]["window_s"] is None and seen[stage]["idle"] is True
    assert all(k in PW.LONGEST_HEALTHY_QUIET_S for k in set(R.STAGE_KIND.values()))


def test_a_wrap_stage_whose_program_keeps_writing_is_not_cut_past_the_wrap_window(tmp_path):
    work = tmp_path / "_wrap"
    work.mkdir()

    def grow(i: int) -> None:
        (work / "skin.log").write_text("x" * (i + 1))           # the inner program's log growing: a token
    t, clock, sleep = _fake_time(0.9 * PW.LONGEST_WINDOW_S, grow)
    t0 = t[0]
    done = WS.run_step(_child(0.5), "wrap", log_path=tmp_path / "log.stage", outputs=[work], clock=clock, sleep=sleep,
                       window_s=PW.LONGEST_WINDOW_S, idle=False, memory=lambda: None, poll_s=0.0)
    assert done.returncode == 0 and t[0] - t0 > 2 * PW.STAGE_KINDS["wrap"].window_s


# ---------------------------------------------------------------- a route inside a part


def _stalled(route: str) -> WS.StepStopped:
    t = [0.0]
    w = PW.Watch("plan", clock=lambda: t[0], plain="layer route")
    t[0] = 10 * PW.STAGE_KINDS["plan"].window_s
    assert w.stuck() is not None
    return WS.StepStopped([route], w.record(stopped="process group"))


def test_a_stalled_route_stops_the_build_with_the_watchs_words(tmp_path, monkeypatch):
    IR, started, spec = _internal_case(tmp_path, monkeypatch, {"iP": _stalled("iP")})
    out = IR.run(tmp_path, spec, bashrc="")
    rec = out["bodyfit"]
    assert started == ["iP"] and out["rc"] != 0 and rec["spot"]["why"] == rec["no_mesh_why"]
    (ip,) = rec["routes"]
    assert ip["stopped"] == "stall" and ip["watch"]["rule"] and "next planned route" not in ip["words"]


# ---------------------------------------------------------------- the plan's cells


@pytest.mark.parametrize("left_s", [120.0, 21600.0])
def test_the_plans_cells_are_the_same_whatever_time_passed_before(tmp_path, monkeypatch, left_s):
    import numpy as np

    from meshpipeline.engines import passage as PA
    from meshpipeline.engines.bodyfit import internal as I
    P, F, R = _field()
    monkeypatch.setattr(PA, "staged_passage_field", lambda *a, **kw: (P, F, R))
    monkeypatch.setattr(I, "_boundary_triangles", lambda ws: np.asarray(P)[np.asarray(F)])
    # the clocks read as nearly gone on one run and as six hours on the other
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + (21600.0 - left_s))
    plan = I.plan_case(tmp_path, {"intake_patches": []}, {"source": "", "roles": {}},
                       {"triangle_wall": True, "volume_m3": 3e-5})
    assert plan is not None and "time_held" not in plan and "time_budget_s" not in plan
    (tmp_path.parent / f"plan_{int(left_s)}.json").write_text(json.dumps(
        {k: plan[k] for k in ("estimated_cells", "cell_limit", "h_narrow_m", "cells_across")}))
    both = [tmp_path.parent / f"plan_{n}.json" for n in (120, 21600)]
    if all(p.exists() for p in both):
        assert json.loads(both[0].read_text()) == json.loads(both[1].read_text())


def test_the_plan_holds_no_clock():
    from meshpipeline.engines.bodyfit import internal_plan as IP
    assert not hasattr(IP, "cells_for_time") and WS.RULE == "INT-tmp48"


# ------------------------------------------------ a mesh check that did not finish keeps the mesh, and never calls it sound


def test_a_built_mesh_is_kept_and_not_sound_when_its_check_was_stopped(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import foam_exec as FE

    def stopped(*a, **kw):
        raise _stalled("checkMesh")
    monkeypatch.setattr(WS, "run_captured", stopped)
    (tmp_path / "constant" / "polyMesh").mkdir(parents=True)
    (tmp_path / "constant" / "polyMesh" / "owner").write_text("cells")
    got = FE.check_mesh(tmp_path, bashrc="")
    assert got["check_unmeasured"] and got["mesh_ok"] is False
    assert got["fatal"] == [got["check_words"]] and got["check_words"].startswith("checkMesh did not finish: it gave no sign of life")
    assert (tmp_path / "constant" / "polyMesh" / "owner").read_text() == "cells"
    assert "the mesh check did not finish" in got["failed_check_names"]
