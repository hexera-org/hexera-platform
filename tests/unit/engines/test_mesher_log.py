# Responsibility: Verify the run box follows a real engineer build: the gmsh log read into stages and counts, the stall
# fact judged on the build's own pace (never a fixed clock), and a build saying meshing -> its steps -> meshed.
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from meshpipeline.contracts import mesh_progress
from meshpipeline.engineer.routes.base import run_watched
from meshpipeline.engines import mesher_log as ML

GMSH_LOG = """Info    : Reading 'part.igs'...
Info    : Done reading 'part.igs'
Info    : Meshing 1D...
Info    : [ 40%] Meshing curve 5 (BSpline)
Info    : Done meshing 1D (Wall 0.2s, CPU 0.2s)
Info    : Meshing 2D...
Info    : [ 70%] Meshing surface 23 (BSpline surface, Frontal-Delaunay)
Info    : Done meshing 2D (Wall 4s, CPU 4s)
Info    : Meshing 3D...
Info    : It. 500 - 500 nodes created - worst tet radius 6.1 (nodes removed 0 0)
Info    :  - 844947 tetrahedra created in 312.4 sec (2704 tets/s)
Info    : Done meshing 3D (Wall 3000s, CPU 2900s)
Info    : Optimizing mesh...
Info    : 0.00 < quality < 0.10 :       12 elements
Info    : Meshing order 2 (curvilinear on)...
Info    : Writing 'mesh.msh'...
"""


def test_each_gmsh_stage_line_is_read_and_its_closing_line_is_not():
    got = [ML.parse_line(ln).get("stage") for ln in GMSH_LOG.splitlines()]
    assert [g for g in got if g] == ["edges", "surface", "volume", "optimising", "curving", "writing"]
    # gmsh's closing line is no stage: it carries the mesher's own time for the stage it closes (the canvas's steps)
    assert ML.parse_line("Info    : Done meshing 2D (Wall 4s, CPU 4s)") == {"done": ("surface", 4.0)}
    assert ML.parse_line("Info    : Done meshing order 2 (Wall 0.000547956s, CPU 0.000548s)") == {
        "done": ("curving", 0.001)}


def test_a_surface_drawn_anew_is_the_surface_step_and_a_cad_file_on_the_way_is_no_solver_file():
    """23 Dec: the page said "Writing the solver files" for half an hour over a surface that was still being drawn."""
    log = """Info    : Meshing 1D...
Info    : Meshing 2D...
Info    : Writing '/work/tmpabc/model.brep'...
Info    : Done writing '/work/tmpabc/model.brep'
surface remesh: 213434 triangles, 0.4 to 4 mm across, 0.0172 to 0.15 mm off, folds over 30 deg kept
[remesh] 105453 splitted,        0 collapsed,    71436 swapped
Info    : Writing '/work/run/builds/b3/spot_part.msh'...
Info    : Meshing 3D...
Info    : Writing '/work/run/builds/b3/mesh.msh'..."""
    assert [g for ln in log.splitlines() if (g := ML.parse_line(ln).get("stage"))] == ["edges", "surface", "surface", "volume", "writing"]
    # a build that begins with the redraw (no step of gmsh's before it) says that it is at the surface
    assert ML.parse_line("surface remesh: 480 triangles, 1 to 4 mm across, 0.1 to 0.1 mm off, folds over 30 deg kept")["stage"] == "surface"
    assert "stage" not in ML.parse_line("surface remesh: 12 flat triangle(s) taken out")


def test_the_count_is_the_created_one_never_a_quality_bucket():
    assert ML.parse_line("Info    :  - 844947 tetrahedra created in 312.4 sec (2704 tets/s)")["elements"] == 844947
    assert "elements" not in ML.parse_line("Info    : 0.00 < quality < 0.10 :       12 elements")
    assert ML.parse_line("Info    : [ 70%] Meshing surface 23")["pct"] == 70


def test_the_stall_is_measured_against_the_builds_own_pace():
    p = ML.Pace(0.0)
    assert p.stall(10_000.0) is None, "no pace yet: nothing is judged, however long"
    p.moved(30.0, "edges")          # 30 s to read the part: its first measure of pace
    p.moved(31.0, "surface")
    p.moved(91.0, "volume")         # the surface stage took 60 s: the slowest so far
    assert p.reference() == 60.0
    assert p.stall(91.0 + 239.0) is None
    fact = p.stall(91.0 + 240.0)
    assert fact and fact["stage"] == "volume" and fact["times"] == 4.0 and fact["slowest_s"] == 60.0
    assert "surface" in fact["stage_times_s"]
    # a slow part earns a long allowance: the same quiet stretch on a part whose surface took 10 min is no stall
    q = ML.Pace(0.0)
    q.moved(30.0, "edges"), q.moved(31.0, "surface"), q.moved(631.0, "volume")
    assert q.stall(631.0 + 240.0) is None


def test_a_build_is_stopped_only_past_both_the_floor_and_its_own_multiple():
    p = ML.Pace(0.0)
    p.moved(5.0, "edges"), p.moved(6.0, "surface"), p.moved(306.0, "volume")      # slowest: 300 s
    floor = 20 * 60.0
    assert not p.stop_due(306.0 + floor + 1, floor), "12x 300 s = 1 h: a 21 min quiet stretch is not enough"
    assert p.stop_due(306.0 + 3600.0, floor)
    fast = ML.Pace(0.0)
    fast.moved(1.0, "edges"), fast.moved(2.0, "volume")
    assert not fast.stop_due(2.0 + 60.0, floor), "never sooner than the no-output floor"


def test_the_reader_reports_stages_and_count_and_keeps_progress(tmp_path):
    log = tmp_path / "build.log"
    log.write_text("")
    seen: list[dict] = []
    r = ML.GmshLogReader(log, now=0.0)
    with mesh_progress.relaying(seen.append):
        lines = GMSH_LOG.splitlines(keepends=True)
        t = 0.0
        for ln in lines:
            with open(log, "a") as fh:
                fh.write(ln)
            t += 1.0
            r.poll(t)
    keys = [s["key"] for s in seen if "mesher_s" not in s]
    assert keys[:4] == ["reading", "edges", "surface", "volume"] and keys[-1] == "writing"
    timed = [(s["key"], s["mesher_s"]) for s in seen if "mesher_s" in s]
    assert all(isinstance(v, float) for _k, v in timed)
    counted = [s for s in seen if s.get("n")]
    assert counted and counted[0]["n"] == 844947 and counted[0]["unit"] == "elements"
    kept = ML.read_progress(tmp_path)
    assert kept["stage"] == "writing" and kept["elements"] == 844947


def test_only_the_mesh_is_a_solver_file_and_a_cad_kept_before_the_first_step_is_the_part_being_read(tmp_path):
    """An assembly's joined CAD is written beside the build before its first edge is meshed: the run box said "Writing the solver
    files" there, before "Meshing the edges" (23 Dec). One kept later, for a script to come, is no step."""
    log = tmp_path / "build.log"
    log.write_text("Info    : Writing '/tmp/x/model.brep'...\nInfo    : Done writing '/tmp/x/model.brep'\n"
                   "Info    : Meshing 1D...\nInfo    : Writing '/run/builds/b4/script_part.brep'...\nInfo    : Meshing 2D...\n"
                   "Info    : Writing '/run/builds/b4/mesh.msh'...\n")
    seen: list[dict] = []
    with mesh_progress.relaying(seen.append):
        ML.GmshLogReader(log, now=0.0).poll(1.0)
    assert [s["key"] for s in seen] == ["reading", "edges", "surface", "writing"]


def test_a_join_of_bodies_has_a_name_of_its_own_before_the_first_edge(tmp_path):
    """gmsh says nothing while it joins an assembly, minutes on some, and a build stood there without a word."""
    import os

    import gmsh

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import gmsh_prep as PREP
    log = tmp_path / "build.log"
    gmsh.initialize(["-noenv"], interruptible=False)
    out = os.dup(1)
    try:
        with open(log, "w") as fh:
            os.dup2(fh.fileno(), 1)
            gmsh.option.setNumber("General.Terminal", 1)
            bodies = [gmsh.model.occ.addBox(k, 0, 0, 1, 1, 1) for k in range(3)]
            gmsh.model.occ.synchronize()
            PREP._fragment(gmsh, bodies, 0.0, PREP.NUMBERS)
            gmsh.model.mesh.generate(1)
    finally:
        gmsh.finalize()
        os.dup2(out, 1)
        os.close(out)
    seen: list[dict] = []
    with mesh_progress.relaying(seen.append):
        ML.GmshLogReader(log, now=0.0).poll(1.0)
    assert [s["key"] for s in seen if "mesher_s" not in s][:2] == ["bonding", "edges"]
    assert narration.STAGES["bonding"] == ("read", "Joining the parts where they touch")


def test_the_stall_is_told_once_to_the_box_and_kept_for_opus(tmp_path):
    log = tmp_path / "build.log"
    log.write_text("")
    seen: list[dict] = []
    r = ML.GmshLogReader(log, now=0.0)
    with mesh_progress.relaying(seen.append):
        for t, ln in ((10.0, "Info    : Meshing 1D...\n"), (11.0, "Info    : Meshing 2D...\n"),
                      (41.0, "Info    : Meshing 3D...\n")):
            with open(log, "a") as fh:
                fh.write(ln)
            r.poll(t)
        assert r.poll(41.0 + 119.0) is None
        fact = r.poll(41.0 + 121.0)          # 4x the 30 s surface stage
        assert fact and fact["stage"] == "volume"
        assert r.poll(41.0 + 500.0) is None, "said once per quiet stretch"
    words = [s.get("words") for s in seen if s.get("words")]
    assert len(words) == 1 and words[0].startswith("No progress for 2 min")
    told = ML.progress_fact(tmp_path)
    assert "STALLED" in told and "volume" in told and "4x" in told
    (tmp_path / "result.json").write_text("{}")
    assert ML.progress_fact(tmp_path) == "", "a finished build is not 'the running build'"


def test_run_watched_relays_a_childs_log_as_it_runs(tmp_path):
    script = tmp_path / "child.py"
    script.write_text("import time,sys\n"
                      "for ln in ['Info    : Meshing 1D...','Info    : Meshing 2D...','Info    : Meshing 3D...',"
                      "'Info    : 1200 tetrahedra created in 0.1 sec']:\n"
                      "    print(ln, flush=True); time.sleep(0.15)\n")
    log = tmp_path / "build.log"
    seen: list[dict] = []
    with mesh_progress.relaying(seen.append):
        code, _s, _tail = run_watched([sys.executable, str(script)], log=log, poll_s=0.05,
                                      reader=ML.GmshLogReader(log))
    assert code == 0
    assert [s["key"] for s in seen if "words" not in s][:3] == ["edges", "surface", "volume"]
    assert any(s.get("n") == 1200 for s in seen)


class _Pub:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    async def anarrate(self, kind, text, *, n=None, of=None, unit="", op_id=""):
        self.events.append(("narrate", kind, text, n))

    async def ameshing(self, engine, budget_s, history=None, op_id=""):
        self.events.append(("meshing", engine))

    async def ameshed(self, cells=None, op_id="", unit=""):
        self.events.append(("meshed", cells, unit))

    async def amesh_stage(self, key, label, op_id=""):
        self.events.append(("mesh_stage", key))


def test_an_engineer_build_says_meshing_then_its_steps_then_meshed(tmp_path):
    from meshpipeline.engines.fea_engineer import _build_box
    pub = _Pub()
    kind = SimpleNamespace(purpose="fea", picks_engine=False, route_name="gmsh_fea")
    session = SimpleNamespace(s={"engine": "gmsh"}, t={})
    box = _build_box(pub, tmp_path / "engineer", kind, session)

    async def go():
        async with box("b1") as seen:
            def build():
                mesh_progress.report({"key": "surface", "label": "surface"})
                mesh_progress.report({"key": "volume", "label": "volume", "n": 400000, "unit": "elements"})
                return SimpleNamespace(ok=True, elements=844947)
            seen["result"] = await asyncio.to_thread(build)
    asyncio.run(go())
    kinds = [e[0] for e in pub.events]
    assert kinds[0] == "narrate" and pub.events[0][1] == "machine"
    assert kinds[1] == "meshing", "the mesher starting opens 'Creating the mesh'"
    assert kinds[-1] == "meshed" and pub.events[-1][1:] == (844947, "elements")
    steps = [e for e in pub.events if e[0] == "narrate"][1:]
    assert [s[2] for s in steps] == ["Meshing the surfaces", "Filling the volume"] and steps[1][3] == 400000
    assert kinds.index("meshing") < kinds.index("mesh_stage") < kinds.index("meshed")


def test_a_failed_build_is_said_ended_with_no_count(tmp_path):
    from meshpipeline.engines.fea_engineer import _build_box
    pub = _Pub()
    kind = SimpleNamespace(purpose="cfd", picks_engine=False, route_name="bodyfit")
    box = _build_box(pub, Path(tmp_path), kind, SimpleNamespace(s={}, t={}))

    async def go():
        async with box("b2") as seen:
            seen["result"] = SimpleNamespace(ok=False, elements=0)
    asyncio.run(go())
    assert pub.events[-1] == ("meshed", None, "cells")
