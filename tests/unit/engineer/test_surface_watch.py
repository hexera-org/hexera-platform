"""The per-surface no-progress watchdog (engineer/surface_watch): which surfaces it names and when it fires."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from meshpipeline.engineer import surface_watch as SW
from meshpipeline.engines.mesher_log import AT_ONCE_SAID

LINES = ["Info    : Meshing 1D...", "Info    : Done meshing 1D (Wall 0.1s, CPU 0.1s)", "Info    : Meshing 2D...",
         "Info    : [  0%] Meshing surface 1 (Discrete surface, Frontal-Delaunay)",
         "Info    : [ 10%] Meshing surface 2 (Discrete surface, Frontal-Delaunay)",
         "Info    : [ 10%] Meshing surface 2 (Discrete surface, MeshAdapt)"]


def _watch(lines, threads=1, at=0.0):
    w = SW.SurfaceWatch(None, quiet_s=300.0, threads=threads, now=at)
    for ln in lines:
        w.line(ln, at)
    return w


def test_a_surface_quiet_past_the_limit_is_named_with_the_algorithm_it_was_stuck_in():
    w = _watch(LINES)
    assert not w.due(299.0)
    assert w.due(301.0)
    assert w.fired == [(2, "MeshAdapt")]
    assert w.quiet_for == 301.0


def test_with_two_threads_the_last_two_surfaces_started_are_named():
    w = _watch(LINES, threads=2)
    assert w.due(400.0)
    assert w.fired == [(1, "Frontal-Delaunay"), (2, "MeshAdapt")]


def test_a_quiet_volume_stage_is_judged_by_its_own_window_and_by_no_surface():
    from meshpipeline.engines.progress_watch import STAGE_KINDS
    w = _watch([*LINES, "Info    : Done meshing 2D (Wall 2s, CPU 2s)", "Info    : Meshing 3D..."])
    window = STAGE_KINDS[SW.KIND].window_s
    assert not w.due(window - 1.0) and w.due(window + 1.0)
    assert w.fired == [(0, "its volume")] and "Meshing 3D" in w.stopped()


def test_a_surface_whose_mesher_keeps_growing_is_not_stuck_and_one_that_stopped_growing_is():
    w = _watch(LINES)
    for t in range(0, 2000, 10):                    # (no line for 33 minutes, one big face being filled)
        w.memory(500.0 + 10 * t, float(t))
        assert not w.due(float(t)), t
    grew = w.last                                   # (it stands still: as it does while it smooths what it filled)
    w.memory(20_400.0, grew + 400.0)
    assert not w.due(grew + 400.0) and w.last == grew and not w.due(grew + (SW.STOP_MULTIPLE - 0.1) * grew)
    assert w.due(grew + SW.STOP_MULTIPLE * grew) and w.fired == [(2, "MeshAdapt")]
    small = _watch(LINES)                           # (one that never grew is stopped at the floor)
    small.memory(500.0, 0.0)
    small.memory(501.0, 299.0)
    assert not small.due(299.0) and small.due(300.0)


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="memory is read from /proc")
def test_a_program_that_fills_memory_without_a_line_runs_to_its_end_and_one_that_waits_is_stopped(tmp_path):
    from meshpipeline.engineer.routes.base import STALLED, run_watched
    from meshpipeline.engines.mesher_log import GmshLogReader

    def run(body: str) -> int:
        log = tmp_path / "build.log"
        watch = SW.SurfaceWatch(log, quiet_s=1.0)
        reader = SW.WatchedReader(GmshLogReader(log), watch, 1.0)
        code = f"import time\nprint({LINES[2]!r})\nprint({LINES[3]!r}, flush=True)\nkept = []\n{body}"
        return run_watched([sys.executable, "-c", code], log=log, stall_s=1.0, watch=None, poll_s=0.1, reader=reader)[0]

    assert run("for _ in range(30):\n    kept.append(bytearray(4_000_000))\n    time.sleep(0.1)") == 0
    assert run("time.sleep(30)") == STALLED


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="processor time is read from /proc")
def test_a_build_in_which_nothing_moves_is_stopped_in_any_step_and_a_busy_one_never(tmp_path):
    from meshpipeline.engineer.routes.base import STALLED, run_watched
    from meshpipeline.engines.mesher_log import GmshLogReader

    def run(body: str, stage: str) -> tuple[int, str | None]:
        log = tmp_path / "build.log"
        reader = SW.WatchedReader(GmshLogReader(log), SW.SurfaceWatch(log, quiet_s=3.0), 3.0)
        # (a slow start: by the build's own pace alone the silence after it would be waited out for half a minute)
        code = f"import time\ntime.sleep(2)\nprint({stage!r}, flush=True)\n{body}"
        got = run_watched([sys.executable, "-c", code], log=log, stall_s=3.0, watch=None, poll_s=0.1, reader=reader)
        return got[0], reader.pace.stage

    asleep = "time.sleep(40)"
    assert run(asleep, "Info    : Meshing 3D...") == (STALLED, "volume")
    assert run(asleep, "Info    : Meshing order 2 (curvilinear on)...") == (STALLED, "curving")
    assert run(asleep, "Info    : Writing 'mesh.msh'...") == (STALLED, "writing")
    # working without a word, itself or in a program it started, is no silence
    work = "end = time.monotonic() + 6\nwhile time.monotonic() < end:\n    pass"
    assert run(work, "Info    : Meshing 3D...") == (0, "volume")
    child = f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {('import time' + chr(10) + work)!r}])"
    assert run(child, "Info    : Meshing 3D...") == (0, "volume")


def test_the_reader_wrapper_stops_only_on_the_watch():
    class Inner:
        class pace:  # noqa: N801 - a stand-in for engines/mesher_log.Pace
            last = 0.0

            @staticmethod
            def stop_due(now, floor_s):
                return True

        stalls: list = []

        def poll(self, now=None):
            return None

    w = _watch(LINES)
    r = SW.WatchedReader(Inner(), w, floor_s=1200.0)
    assert not r.pace.stop_due(100.0, 300.0)
    assert r.pace.stop_due(301.0, 300.0)
    assert r.stalls == []


def test_the_build_says_how_many_faces_are_meshed_at_once():
    w = _watch([AT_ONCE_SAID.format(8), *LINES], threads=2)
    assert w.threads == 8 and w.due(500.0)
    assert [t for t, _a in w.fired] == [1, 2]
