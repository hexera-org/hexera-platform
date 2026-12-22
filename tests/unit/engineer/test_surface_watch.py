"""The per-surface no-progress watchdog (engineer/surface_watch): which surfaces it names, when it fires, the bounded
ladder, and the steps set on a synthetic part (no customer file)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from meshpipeline.engineer import surface_watch as SW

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


def test_a_quiet_volume_stage_is_not_the_surface_watch_s_business():
    w = _watch([*LINES, "Info    : Done meshing 2D (Wall 2s, CPU 2s)", "Info    : Meshing 3D..."])
    assert not w.due(10_000.0)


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


def test_the_ladder_gives_each_quiet_surface_each_step_once_then_stops():
    done: dict = {}
    got = [SW.next_steps(done, [(7, "MeshAdapt")]) for _ in range(4)]
    assert [g and g[7]["steps"][-1] for g in got] == ["refine", "algorithm", "compound", None]
    assert got[2][7] == {"steps": ["refine", "algorithm", "compound"], "stuck_in": "MeshAdapt"}


def test_a_second_quiet_surface_keeps_the_first_one_s_steps():
    done: dict = {}
    SW.next_steps(done, [(7, "MeshAdapt")])
    got = SW.next_steps(done, [(9, "Frontal-Delaunay")])
    assert got == {7: {"steps": ["refine"], "stuck_in": "MeshAdapt"},
                   9: {"steps": ["refine"], "stuck_in": "Frontal-Delaunay"}}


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


def test_the_line_said_names_the_surface_and_the_step():
    said = SW.words({2: {"steps": ["refine"], "stuck_in": "MeshAdapt"}}, 301.0, [(2, "MeshAdapt")])
    assert "surface 2 (MeshAdapt)" in said and "surface 2: refine" in said and "301 s" in said


gmsh = pytest.importorskip("gmsh")


@pytest.fixture
def box():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 10, 4, 2)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 1.0)
    yield gmsh
    gmsh.finalize()


@pytest.mark.parametrize("steps", [["refine"], ["refine", "algorithm"], ["refine", "algorithm", "compound"]])
def test_each_step_is_set_on_that_surface_alone_and_the_part_still_meshes(box, steps):
    tag = 1
    said = SW.apply(box, {str(tag): {"steps": steps, "stuck_in": "MeshAdapt"}})
    assert len(said) == 1 and "not taken" not in said[0], said
    box.model.mesh.generate(3)
    assert len(box.model.mesh.getElementsByType(4)[0]) > 0
    curve = abs(box.model.getBoundary([(2, tag)], oriented=False)[0][1])
    other = next(abs(c) for _d, c in box.model.getEntities(1)
                 if abs(c) not in {abs(x) for _d2, x in box.model.getBoundary([(2, tag)], oriented=False)})
    n_refined = len(box.model.mesh.getNodes(1, curve, includeBoundary=True)[0])
    n_other = len(box.model.mesh.getNodes(1, other, includeBoundary=True)[0])
    length = {abs(c): box.model.occ.getMass(1, abs(c)) for _d, c in box.model.getEntities(1)}
    if length[curve] == length[other]:
        assert n_refined > n_other


@pytest.mark.skipif(sys.platform == "win32", reason="the child is a posix process group")
def test_a_route_build_stuck_on_a_surface_is_stopped_and_rebuilt_with_that_surface_s_step(tmp_path: Path,
                                                                                         monkeypatch):
    from meshpipeline.engineer.routes import gmsh_fea as R

    calls: list = []

    def fake_once(self, run_dir, build_id, controls, *, stall_s, **how):
        watch = self._quiet[build_id]["watch"]
        calls.append({k: dict(v) for k, v in self._quiet[build_id]["steps"].items()})
        from meshpipeline.engineer.routes.base import BuildResult
        if len(calls) == 1:
            watch.fired, watch.quiet_for = [(15, "MeshAdapt")], 300.0
            return BuildResult(build_id=build_id, ok=False, seconds=300.0, engine="gmsh", error="stopped")
        return BuildResult(build_id=build_id, ok=True, seconds=5.0, engine="gmsh", notes=[])

    monkeypatch.setattr(R.GmshFea, "_build_once", fake_once)
    route = R.GmshFea(tmp_path / "part.step")
    r = route._watched(tmp_path, "b1", [], stall_s=1200.0)
    assert r.ok and calls == [{}, {15: {"steps": ["refine"], "stuck_in": "MeshAdapt"}}]
    assert r.seconds == 305.0 and any("surface 15 (MeshAdapt)" in n for n in r.notes)


def test_every_rung_shares_one_bound_and_keeps_the_steps_found(tmp_path: Path, monkeypatch):
    from meshpipeline.engineer import surface_watch as SW
    from meshpipeline.engineer.routes import gmsh_fea as R
    from meshpipeline.engineer.routes.base import BuildResult

    n = []

    def always_quiet(self, run_dir, build_id, controls, *, stall_s, **how):
        n.append(how)
        self._quiet[build_id]["watch"].fired = [(len(n), "MeshAdapt")]
        self._quiet[build_id]["watch"].quiet_for = 300.0
        return BuildResult(build_id=build_id, ok=False, seconds=300.0, engine="gmsh", error="stopped")

    monkeypatch.setattr(R.GmshFea, "_build_once", always_quiet)
    monkeypatch.setattr(R.GmshFea, "_parts", staticmethod(lambda _run: 2))
    route = R.GmshFea(tmp_path / "part.step")
    r = route.build(tmp_path, "b1", [])
    # the first build and its rebuilds, then the parts on their own once and the CAD kernel's triangles once: those
    # rungs find the bound already used up
    assert not r.ok and len(n) == SW.MAX_REBUILDS + 3
    assert set(route._quiet["b1"]["steps"]) == {1, 2, 3}
