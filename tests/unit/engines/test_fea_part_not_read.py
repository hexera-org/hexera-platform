# Responsibility: Verify a staged part nothing can read is a stop Opus is asked at on an FEA run, never the run's end and
#   never another reading picked by code (Areen, 22 Dec): the reading child that raises, dies on a signal, hangs, an empty
#   and a broken file - Opus gets the step, the reason and the file's own facts, a build says the same, and the reading it
#   picks is carried out.
# Boundaries: a real staged part, the real FE.drive and real reading children; Opus's turn is stood in for.
from __future__ import annotations

import asyncio
import json
import sys

import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer.recorded import SAID  # noqa: E402
from tests.unit.engines.test_fea_open_triangles import _drive, _opus_state, bracket, said  # noqa: E402, F401

from meshpipeline.engineer.session import TurnOutcome  # noqa: E402
from meshpipeline.engines import fea_engineer as FE  # noqa: E402

DIES = {"raises": "raise RuntimeError('Standard_ConstructionError: no curve on this edge')",
        "killed": "import os, signal\nos.kill(os.getpid(), signal.SIGSEGV)",
        "hangs": "import time\ntime.sleep(600)"}


def _ends(code, log):
    """A real child that ends this way; the short limit on silence only for the one that hangs (a start takes seconds on a
    busy machine)."""
    from meshpipeline.engineer.routes import base as BASE
    return BASE.run_watched([sys.executable, "-c", code], log=log, stall_s=2 if code == DIES["hangs"] else 300, poll_s=.1)


@pytest.fixture
def reader_dies(monkeypatch):
    """The reading child of the staged CAD dies one real way; every other child runs as it is."""
    from meshpipeline.engineer.routes import gmsh_fea as GR
    real, asked = GR.run_child, []

    def dies(code):
        def child(module, args, *, log, **kw):
            if args[0] == "scene" and json.loads(open(args[1]).read())["cad"].endswith(".brep"):
                asked.append(args)
                return _ends(code, log)
            return real(module, args, log=log, **kw)
        monkeypatch.setattr(GR, "run_child", child)
        return asked
    return dies


@pytest.mark.parametrize("how", list(DIES))
def test_a_reader_that_dies_is_a_stop_opus_answers_and_its_reading_is_carried_out(bracket, said, monkeypatch, reader_dies, how):  # noqa: F811
    asked, seen = reader_dies(DIES[how]), {}

    async def turn(self, words, **kw):
        seen["facts"] = kw.get("pressed") or ""
        seen["scene"] = self._ensure_scene().summary()
        seen["loaded"] = dict(self.scene.facts["loaded"])
        seen["build"] = self._route().build(self.dir, "b1", [])
        seen["same"] = await self._t_read_cad_again({"bond": False, "why": "x"}, None)
        seen["still"] = bool(self._route().not_read)
        seen["again"] = await self._t_read_cad_again({"surface": "triangles", "bond": True, "why": "x"}, None)
        seen["read"] = await self._t_read_cad_again({"surface": "triangles", "why": "x"}, None)
        seen["after"] = self._route().build(self.dir, "b2", [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 5}])
        seen["s"] = dict(self.s)
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    _drive(bracket, _opus_state(), turn, monkeypatch)
    # the run did not end before Opus, and nothing was read in its place
    assert not [t for op, t in said if op == FE.OP_STOPPED and t != "done"]
    assert seen["loaded"]["read_as"] == "facts" and not seen["scene"].get("faces")
    facts = seen["facts"]
    assert "reading the part" in facts and "read_cad_again" in facts and '"type": "brep"' in facts and '"faces": 8' in facts
    for setting in ("scaling", "prepare", "bond", "apart", "join_within_mm", "heal", "surface"):
        assert setting in facts
    reason = {"raises": "no curve on this edge", "killed": "ended by signal 11 (SIGSEGV)", "hangs": "no sign of life"}[how]
    assert reason in facts and reason in seen["build"].error
    # a build says the same reason and starts no reader
    assert not seen["build"].ok and "not read" in seen["build"].error
    assert "failed" in seen["same"]["refused"] and seen["still"]
    assert "does nothing" in seen["again"]["refused"]
    # its own choice is carried out: the part is there, the right size, and it meshes
    assert seen["read"]["part"]["faces"] >= 6, seen["read"]
    assert seen["after"].ok, seen["after"].error
    assert seen["s"]["reading"] == {"surface": "triangles"} and seen["s"]["scene_from"]["file"] == "staged"
    assert len(asked) >= 2


@pytest.mark.parametrize("data", [b"", b"DBRep_DrawableShape\n\nCASCADE Topology V1, (c) Matra-Datavision\nLocations 3\n"],
                         ids=["empty", "cut_short"])
def test_a_file_no_reader_opens_still_reaches_opus(bracket, said, monkeypatch, data):  # noqa: F811
    (bracket / "geometry.brep").write_bytes(data)
    seen = {}

    async def turn(self, words, **kw):
        seen["facts"] = kw.get("pressed") or ""
        seen["no"] = [await self._t_read_cad_again({**a, "why": "x"}, None)
                      for a in ({"heal": True}, {"scaling": "gmsh"}, {"surface": "triangles"})]
        seen["build"] = self._route().build(self.dir, "b1", [])
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["Your file holds no part."])
    _drive(bracket, _opus_state(), turn, monkeypatch)
    assert f'"bytes": {len(data)}' in seen["facts"] and '"faces": 0' in seen["facts"]
    assert all("refused" in r and "as it was before" in r["refused"] for r in seen["no"]), seen["no"]
    assert not seen["build"].ok


@pytest.mark.parametrize("alone", [True, False])       # (FEA reads it only apart; the other runs through _metre_box)
def test_the_size_is_read_while_another_thread_draws_a_picture(bracket, tmp_path, alone):  # noqa: F811
    """A fork at that moment waited for ever on numpy's own lock (22 Dec): the reader is a program started fresh."""
    import threading

    import numpy as np

    from meshpipeline.engines import fea_driver as FD
    points, turned, stop = np.random.rand(300_000, 3), np.eye(3), threading.Event()

    def draws():
        while not stop.is_set():
            points @ turned
    t = threading.Thread(target=draws, daemon=True)
    t.start()
    try:
        step = FD.staged_solid(bracket)
        got = [FE.staged_box(step, tmp_path / "box" if alone else None) for _ in range(3)]
    finally:
        stop.set()
        t.join(30)
    assert got[0] == got[1] == got[2] and got[0][1] == pytest.approx(FD._metre_box_here(step)[1])


@pytest.mark.parametrize("how,why", [("killed", "ended by signal 11 (SIGSEGV)"), ("hangs", "no sign of life")])
def test_a_kernel_that_dies_on_the_cads_triangles_too_never_takes_the_run_with_it(bracket, said, monkeypatch, reader_dies, how, why):  # noqa: F811
    from meshpipeline.engineer.routes import base as BASE
    reader_dies(DIES["killed"])
    monkeypatch.setattr(BASE, "run_child", lambda _m, _a, *, log, **_k: _ends(DIES[how], log))
    seen = {}

    async def turn(self, words, **kw):
        seen["no"] = await self._t_read_cad_again({"surface": "triangles", "why": "x"}, None)
        seen["still"] = self._route().not_read
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    _drive(bracket, _opus_state(), turn, monkeypatch)
    assert why in seen["no"]["refused"] and "as it was before" in seen["no"]["refused"] and seen["still"]


def test_a_size_whose_reader_dies_is_not_read_again_in_the_run(bracket, monkeypatch):  # noqa: F811
    from meshpipeline.engineer.routes import base as BASE
    from meshpipeline.engines import fea_driver as FD
    monkeypatch.setattr(BASE, "run_child", lambda _m, _a, *, log, **_k: _ends(DIES["killed"], log))
    monkeypatch.setattr(FD, "_metre_box_here", lambda _s: pytest.fail("read in the run itself"))
    with pytest.raises(RuntimeError, match="ended by signal 11"):
        FD._metre_box(FD.staged_solid(bracket))


def test_a_reading_chosen_before_is_the_runs_own(bracket, said, monkeypatch, reader_dies):  # noqa: F811
    """`surface: triangles` chosen in the talk: the run opens the part that way at once, and asks nobody again."""
    asked, seen = reader_dies(DIES["raises"]), {}
    here = bracket / FE.ENGINEER_DIR
    here.mkdir(parents=True, exist_ok=True)

    async def turn(self, words, **kw):
        seen["facts"], seen["faces"] = kw.get("pressed") or "", len(self._ensure_scene().facts["faces"])
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    real = FE._record_field
    monkeypatch.setattr(FE, "_record_field", lambda h, k: {"surface": "triangles"} if k == "reading" else real(h, k))
    _drive(bracket, _opus_state(), turn, monkeypatch)
    assert seen["faces"] >= 6 and "STOPPED AT ITS FIRST STEP" not in seen["facts"] and not asked


def test_the_files_own_counts_need_no_kernel(tmp_path):
    from meshpipeline.engineer import reread as RR
    step = tmp_path / "p.step"
    step.write_text("#1=ADVANCED_FACE('',(#2),#3,.T.);\n#4 = ADVANCED_FACE('',(#5),#6,.T.);\n#7=OPEN_SHELL('',(#1,#4));")
    assert RR.file_facts(step) == {"type": "step", "bytes": step.stat().st_size, "solids": 0, "closed_shells": 0,
                                   "open_shells": 1, "faces": 2}
    assert "not_opened" in RR.file_facts(tmp_path / "none.brep")


def test_the_whole_run_goes_from_the_stop_to_a_mesh_by_opuss_own_calls(bracket, said, monkeypatch, reader_dies):  # noqa: F811
    """The real turn, its tool calls played back: a build made too early stops with the reason and a stop fix_spot answers,
    Opus reads the CAD's triangles, builds and delivers."""
    from tests.unit.engineer.recorded import Recorded, decide, reply
    from tests.unit.engineer.test_engineer_live import _replies, _Run

    from meshpipeline.engineer import ports
    from meshpipeline.pipeline import opus_run as OR
    reader_dies(DIES["killed"])
    heard: list = []
    first, *rest = _replies(4.0, "4 mm", "4 mm everywhere. Engine: gmsh.")

    def after_the_stop(messages):
        heard.append(messages[-1]["content"])
        heard.append(messages[-3]["content"])            # (its size command, with the part's real size at hand)
        return reply(("fix_spot", {**SAID, "how": "script", "code": "gmsh.model.mesh.generate(3)", "why": "x"}),
                     ("read_cad_again", {"surface": "triangles", "why": "its exact faces kill the reader"}))

    def then(messages):
        heard.extend(m["content"] for m in messages[-2:])
        return reply(decide("rebuild", "the part is read now"), ("build", {"fix": SAID}))
    opus = Recorded([first, after_the_stop, then, *rest])
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": opus)
    state = {**_opus_state(), "user_notes": [{"text": "Mesh it with 4 mm tetrahedra.", "source": "chat", "turn": 1}]}
    assert OR.owns(state)
    ok, marker, _o = asyncio.run(FE.drive(bracket, state, job_id="j1", publish=None, run=_Run()))
    told = [str(h) for h in heard]
    assert "not read" in told[0] and "reading the part" in told[0], told[0]
    assert '"warnings": []' in told[1], told[1]
    assert "nothing has read this one yet" in told[2] and '"surface": "triangles"' in told[3], told[2:]
    assert "as chosen" in told[3] and "could not be opened" not in told[3]
    assert ok, (marker, said, told)
