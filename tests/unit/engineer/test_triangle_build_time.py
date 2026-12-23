# Responsibility: a part of triangles spends its time once: what moves is never stopped by a clock, a mesher getting
#   nowhere is, the way that worked is taken first by the next build, and gmsh's face split is asked once per surface.
from __future__ import annotations

import json
from pathlib import Path

from meshpipeline.engineer import gmsh_facts as GF
from meshpipeline.engineer import surface_watch as SW
from meshpipeline.engineer.routes import gmsh_fea as R
from meshpipeline.engineer.routes.base import BuildResult


def test_what_moves_is_never_stopped_by_a_clock():
    w = SW.SurfaceWatch(now=0.0)
    w.line("Info    : Meshing 1D...", 1.0)
    for k in range(1, 100):
        w.line(f"Info    : [ 30%] Meshing curve {k} (Discrete curve)", 200.0 * k)
        assert not w.due(200.0 * k + 199.0)
    w.line("Info    : Meshing 3D...", 20000.0)
    for k in range(100):                # (HXT improved one volume for 15 minutes, then delivered it)
        w.line(f"Info    : Improving      {25 - k % 25} tet. on   2 thrd (S & ER)", 20000.0 + 60.0 * k)
        assert not w.due(20000.0 + 60.0 * k + 59.0)


def _route(tmp_path: Path, monkeypatch, answers):
    calls: list = []

    def once(self, run_dir, build_id, controls, *, stall_s, **how):
        calls.append(how)
        out = run_dir / "builds" / build_id
        out.mkdir(parents=True, exist_ok=True)
        ok, error, watched = answers(how, self._quiet[build_id]["watch"])
        if watched:
            w = self._quiet[build_id]["watch"]
            w.fired, w.quiet_for = [(0, "its curves")], 300.0
        (out / "job.json").write_text(json.dumps({"cad": self.cad, "remesh_triangles": bool(how.get("remesh")),
                                                  "raw_triangles": bool(how.get("raw"))}))
        (out / "result.json").write_text(json.dumps({"ok": ok}))
        return BuildResult(build_id=build_id, ok=ok, seconds=1.0, engine="gmsh", error=error, notes=[])
    monkeypatch.setattr(R.GmshFea, "_build_once", once)
    return R.GmshFea(tmp_path / "part.stl"), calls


def test_the_next_build_starts_with_the_way_that_worked(tmp_path, monkeypatch):
    route, calls = _route(tmp_path, monkeypatch, lambda how, w: (bool(how.get("remesh")), "it crossed itself", False))
    assert route.build(tmp_path, "b1", []).ok and calls == [{}, {"remesh": True}]
    calls.clear()
    assert R.GmshFea(tmp_path / "part.stl").build(tmp_path, "b2", []).ok and calls == [{"remesh": True}]
    calls.clear()                       # another file's builds say nothing about this one
    assert R.GmshFea(tmp_path / "other.stl").build(tmp_path, "b3", []).ok and calls == [{}, {"remesh": True}]


def test_gmsh_is_asked_once_whether_it_splits_a_surface(tmp_path, monkeypatch):
    monkeypatch.setattr(GF.tempfile, "gettempdir", lambda: str(tmp_path))
    asked: list = []
    monkeypatch.setattr(GF, "_split_tried", lambda *a: asked.append(1) or "it ran past its limit")
    stl = tmp_path / "a.stl"
    stl.write_bytes(b"one")
    assert [GF.split_reason(stl, 120.0) for _ in range(3)] == ["it ran past its limit"] * 3 and len(asked) == 1
    stl.write_bytes(b"two")
    monkeypatch.setattr(GF, "_split_tried", lambda *a: asked.append(1))
    assert GF.split_reason(stl, 120.0) is None and GF.split_reason(stl, 120.0) is None and len(asked) == 2


def test_a_child_that_talks_and_gets_nowhere_is_ended(tmp_path):
    import sys
    import time

    from meshpipeline.engineer.routes.base import STALLED, run_watched
    from meshpipeline.engines.mesher_log import GmshLogReader

    log = tmp_path / "build.log"
    watch = SW.SurfaceWatch(log)
    talk = ("import time\nprint('Info    : Meshing 3D...', flush=True)\n"
            "for k in range(400):\n print(f'Info    : It. {5000 * k} - {10 * k} nodes created - worst tet radius 3', flush=True)\n"
            " time.sleep(0.05)\n")
    t = time.monotonic()
    code, _s, _tail = run_watched([sys.executable, "-c", talk], log=log, stall_s=300.0, poll_s=0.1,
                                  reader=SW.WatchedReader(GmshLogReader(log), watch, 300.0))
    assert code == STALLED and time.monotonic() - t < 18 and watch.nowhere and watch.fired == [(0, "its volume")]


def test_the_wrap_is_reached_when_every_way_fails_whatever_failed_first(tmp_path, monkeypatch):
    for first in ("it crossed itself", R.OFF_TRIANGLES):
        route, calls = _route(tmp_path / first[:4], monkeypatch, lambda how, w, first=first: (
            bool(how.get("wrap")), first if not how else R.NO_REMESH, False))
        r = route.build(tmp_path / first[:4], "b1", [])
        assert r.ok and calls[-1] == {"remesh": True, "wrap": True}


def test_the_wrap_is_filled_by_delaunay_where_hxt_dies_on_it(tmp_path, monkeypatch):
    log = tmp_path / "builds" / "b1" / "build.log"

    def make(how, _w):
        if how.get("wrap") and not how.get("volume_mesher"):
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("Info    : Meshing 3D...\nInfo    : Creating an empty mesh with 5146 vertices\n"
                           "corrupted size vs. prev_size\n")
            return False, "the mesher stopped", False
        return bool(how.get("wrap")), "it crossed itself" if not how else R.NO_REMESH, False

    route, calls = _route(tmp_path, monkeypatch, make)
    r = route.build(tmp_path, "b1", [])
    assert r.ok and calls[-1] == {"remesh": True, "wrap": True, "volume_mesher": "delaunay"}


def test_a_delaunay_getting_nowhere_is_stopped():
    fine, stuck = SW.SurfaceWatch(now=0.0), SW.SurfaceWatch(now=0.0)
    for k in range(0, 1_000_000, 500):
        fine.line(f"Info    : It. {k} - {k // 16} nodes created - worst tet radius 3 (nodes removed 0 0)", 1.0)
        stuck.line(f"Info    : It. {k} - {k // 200} nodes created - worst tet radius 3 (nodes removed 0 0)", 1.0)
    assert not fine.due(2.0) and stuck.due(2.0) and stuck.nowhere
