# Responsibility: a part of triangles spends its time once: what moves is never stopped, by a clock or by a count, and
#   gmsh's face split is asked once per surface.
from __future__ import annotations

from meshpipeline.engineer import gmsh_facts as GF
from meshpipeline.engineer import surface_watch as SW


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


def test_a_delaunay_that_keeps_few_of_its_points_still_moves():
    w = SW.SurfaceWatch(now=0.0)
    w.line("Info    : Meshing 3D...", 0.0)
    for k in range(0, 1_000_000, 500):
        w.line(f"Info    : It. {k} - {k // 200} nodes created - worst tet radius 3 (nodes removed 0 0)", k / 100.0)
        assert not w.due(k / 100.0 + 4.0)


def test_a_build_silent_outside_its_faces_is_stopped_by_progress(tmp_path):
    """22 Dec: only the face by face step had a rule; a build silent anywhere else ran for ever."""
    from meshpipeline.engines.progress_watch import STAGE_KINDS

    window = STAGE_KINDS[SW.KIND].window_s
    # a volume whose mesher says nothing more, once it had been silent for a second at most
    w = SW.SurfaceWatch(now=0.0)
    for k, ln in enumerate(("Info    : Meshing 1D...", "Info    : Meshing surface 4 (Plane, Frontal-Delaunay)",
                            "Info    : Done meshing 2D (Wall 1s, CPU 1s)", "Info    : Meshing 3D...", "Info    : 3D refinement")):
        w.line(ln, 1.0 * k)
    assert not w.due(4.0 + 0.9 * window) and w.stopped() == ""
    assert w.due(5.0 + window) and "after: Info    : 3D refinement" in w.stopped() and w.fired[0][1] == "its volume"
    # memory that grows, and our own code getting on, are movement
    w = SW.SurfaceWatch(tmp_path / "build.log", now=0.0)
    w.memory(100.0, 0.0)
    for k in range(1, 9):
        now = 0.8 * window * k
        if k % 2:
            w.memory(100.0 * 1.5 ** k, now)
        else:
            with open(tmp_path / SW.MARKS, "a") as fh:
                fh.write("1 solid gmsh_prep.py bond:12\n")
            w.poll(now)
        assert not w.due(now + 0.7 * window), k
    # a build that was that slow already is given its own pace
    assert not w.due(now + 2 * window) and w.due(now + SW.STOP_MULTIPLE * window)


def test_a_hung_child_is_stopped_and_opus_is_told_after_what(tmp_path, monkeypatch):
    import sys

    from meshpipeline.engineer import spot as SPOT
    from meshpipeline.engineer.routes.base import STALLED, run_watched
    from meshpipeline.engines import progress_watch as PW
    from meshpipeline.engines.mesher_log import GmshLogReader

    k = PW.STAGE_KINDS[SW.KIND]
    monkeypatch.setitem(PW.STAGE_KINDS, SW.KIND, PW.StageKind(k.name, 1.5, k.plain, k.slowest_rate, "test"))
    log = tmp_path / "build.log"
    watch = SW.SurfaceWatch(log, quiet_s=60.0)
    code, seconds, _tail = run_watched(
        [sys.executable, "-u", "-c", "import time; print('Info    : Meshing 1D...'); print('Info    : [ 40%] Meshing curve 7 (Line)'); time.sleep(60)"],
        log=log, stall_s=0.5, poll_s=0.1, reader=SW.WatchedReader(GmshLogReader(log), watch, 60.0))
    assert code == STALLED and seconds < 50 and "after: Info    : [ 40%] Meshing curve 7" in watch.stopped()
    stop = SPOT.from_log(tmp_path, watch.stopped(), threads=1, quiet=[])
    assert "E7" in str(stop) and "nothing moved for" in str(stop)
