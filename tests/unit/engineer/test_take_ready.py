# Responsibility: THE USER TAKES A MESH THAT IS READY WHILE ITS RUN GOES ON (own manifold run, 22 Dec): a finished mesh of
#   the run is ready the moment it is measured and said so; the chat's Opus is told the run as it stands (from another
#   process, by the run's trace alone) and has one tool; the running build stops with every program it started; Opus
#   delivers the ready mesh; with none ready nothing stops and that is said; a build that ends as they ask is offered
#   beside the ready one; the next run builds as always. And: no number of rebuilds ends a turn.
# Boundaries: real gmsh builds on synthetic parts and real child processes; recorded model replies; the object store in
#   memory. The hex core and Snappy stop through mesh_execution's executor seam (a stand-in that waits as the Cloud Run
#   client does); their real engines are run on a lab machine, not here.
# Collaborates with: engineer/session.py, engineer/ready_mesh.py, engineer/ws_tools/take_ready.py,
#   contracts/build_stop.py, contracts/mesh_execution.py, engineer/routes/base.py.
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time

import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer import synthetic_parts as SP  # noqa: E402
from tests.unit.engineer.recorded import Recorded, checker_passes, decide, derived, reply, result, session  # noqa: E402
from tests.unit.engineer.test_engineer_review_3 import _Store  # noqa: E402

from meshpipeline.contracts import build_stop as BS  # noqa: E402
from meshpipeline.contracts import fix_spot as FX  # noqa: E402
from meshpipeline.engineer import ready_mesh as RM  # noqa: E402

JOB = "job-take"
LINE = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
        "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 60}
WORDS = "that's good enough, just give me the mesh you already have"


class Store(_Store):
    def get_bytes(self, *, object_key):
        with self._lock:
            return self.objects[object_key]

    def delete_object(self, *, object_key):
        with self._lock:
            del self.objects[object_key]


@pytest.fixture
def store(monkeypatch):
    from meshpipeline.contracts import object_storage as OS
    held = Store()
    monkeypatch.setattr(OS, "get_object_store", lambda: held)
    # (the step pictures ask a real model for their views: not what is tested here)
    from meshpipeline.engineer import ws_registry as R
    R.load_all()
    monkeypatch.setattr(R, "_hooks", {p: [h for h in hs if not h[0].endswith("stage_views_hook")]
                                      for p, hs in R._hooks.items()})
    return held


def size(mm):
    return ("set_size", {"where": ["all"], "size_mm": mm, "sources": {"size_mm": derived(f"try {mm} mm")}})


FIRST = (size(6.0), ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [LINE]}), ("build", {}))
AGAIN = (("look_views", {"show": ["iso"]}), decide("rebuild", "finer everywhere"))
REPORT = reply(("report", {"message": "Here is the mesh you asked for."}))


def run_session(tmp_path, cad, eng, **caps):
    """The run's session as engines/fea_engineer sets it up: its job, the mark it reads, the lines it says."""
    s = session(tmp_path, cad, eng, checker_passes(), **caps)
    s.job_id = JOB
    s.take = BS.Reader(lambda: RM.taken(JOB), every_s=0.0, forget=lambda: RM.take_back(JOB))
    s.lines = []

    async def said(words):
        s.lines.append(words)
    s.on_ready = said
    return s


def chat(tmp_path, cad, eng, words, name="chat"):
    """A message during the run, answered by the chat's own session: another process, which has only the store."""
    c = session(tmp_path / name, cad, eng, checker_passes())
    c.run_job, c.session_id = JOB, "sid"
    out = asyncio.run(c.talk(words, running=True))
    return c, out


def told_of(eng: Recorded) -> str:
    return json.dumps([m for r in eng.requests for m in r[0] if m.get("role") in ("tool", "user")], default=str)


def slow_child(s, monkeypatch, *, builds_from=2, seconds=60):
    """From the n-th build on, the mesher runs `seconds` longer: a real program that starts a program of its own."""
    from meshpipeline.engineer.routes import base as B
    route = s._route()
    real, pids = route.build, []

    def build(run_dir, bid, controls, **kw):
        if int(bid[1:]) >= builds_from:
            out = run_dir / "builds" / bid
            out.mkdir(parents=True, exist_ok=True)
            code = ("import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(300)']);"
                    f"open('pids.txt','w').write(str(p.pid));time.sleep({seconds})")
            rc, took, tail = B.run_watched([sys.executable, "-c", code], log=out / "slow.log", cwd=out, poll_s=0.1)
            pids.append(int((out / "pids.txt").read_text()))
            if rc:
                FX.unforeseen(out, B.exit_words(rc))        # (as gmsh's and Snappy's own routes do when one ends early)
                return B.BuildResult(build_id=bid, ok=False, engine="gmsh", seconds=took, error=B.exit_words(rc))
        return real(run_dir, bid, controls, **kw)
    monkeypatch.setattr(route, "build", build)
    return pids


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with contextlib.suppress(OSError):
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
    return True


# -------------------------------------------------------------------------------------------- the running build stops
@pytest.mark.skipif(os.name == "nt", reason="process groups")
def test_a_rebuild_is_stopped_and_the_ready_mesh_delivered_from_another_process(tmp_path, monkeypatch, store):
    cad = SP.two_blocks(tmp_path)
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.0), ("build", {})), reply(decide("deliver", "they took it"))],
                   when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    pids = slow_child(s, monkeypatch)
    seen = {}
    talk = Recorded([reply(("take_ready_mesh", {"why": WORDS})),
                     reply(("reply", {"message": "The mesh you have is on its way.", "about_run": "question"}))])

    def ask():
        while not (tmp_path / "run" / "builds" / "b2" / "pids.txt").exists():
            time.sleep(0.05)
        time.sleep(0.3)
        seen["chat"], seen["out"] = chat(tmp_path, cad, talk, WORDS)
        seen["at"] = time.monotonic()
    th = threading.Thread(target=ask)
    th.start()
    out = asyncio.run(s.turn("blocks about 6 mm"))
    took = time.monotonic() - seen["at"]
    th.join()
    # the chat knew the ready mesh with its numbers, the build running, what it tries and why
    first = json.dumps(talk.requests[0][0], default=str)
    assert "THE RUN NOW" in first and '\\"ready\\": [{\\"build\\": \\"b1\\"' in first
    assert '\\"building\\": {\\"build\\": \\"b2\\"' in first and "finer everywhere" not in first.split("THE RUN NOW")[0]
    assert seen["out"].messages == ["The mesh you have is on its way."]
    # a build they stopped is no failure: it leaves Opus no spot to fix, now or in a later turn
    assert s._spot_of("b2") is None and "failed_at" not in told_of(eng)
    # the build and the program it started are gone, within seconds, and no other build ran
    assert out.delivered == "b1" and s.s["turns"][-1]["builds"] == ["b1", "b2"]
    assert took < 20 and not alive(pids[0])
    b2 = s.s["builds"]["b2"]
    assert b2["stopped"] is True and b2["error"] == BS.STOPPED_BY_USER
    # Opus was told in the stopped build's own answer, in the user's words
    assert WORDS in told_of(eng) and "stopped_build" in told_of(eng)
    # the page: ready, being improved, then taken
    assert s.lines[0] == RM.LINES["checking"] and s.lines[1].startswith(RM.LINES["improving"])
    assert s.lines[-1] == RM.LINES["taken"]


def RM_trace(store):
    from meshpipeline.artifact_keys import build_trace_key
    raw = store.objects.get(build_trace_key(JOB))
    return json.loads(raw) if raw else None


@pytest.mark.parametrize("how, says, never", [
    ({"building": {"build": "b2"}}, "At this moment the build still runs", "no build is running"),
    ({"between_builds": "deciding"}, "no build is running this moment", "stops its build"),
    ({"waits": "the machine was taken back"}, "Once the next machine is up", "stops its build")])
def test_what_comes_next_is_said_as_the_run_stands(monkeypatch, store, how, says, never):
    """Real Opus said "I've stopped the build" of one only asked to stop, and "the run is stopping the build" of a run that
    had no machine: what the tool tells it is what is so at that moment, with the stop and the mesh still to come."""
    from types import SimpleNamespace

    from meshpipeline.engineer.ws_tools import take_ready as TR

    async def run_now(*_a):
        return {"going": True, "ready": [{"build": "b1"}], **how}
    monkeypatch.setattr(TR, "run_now", run_now)
    monkeypatch.setattr(RM, "ask", lambda *a, **k: {"build": "b1", "first": True})
    got = asyncio.run(TR.take_ready_mesh(SimpleNamespace(run_job=JOB, session_id="sid"), {"why": WORDS}))
    assert got["asked"] is True and got["delivers"] == "b1"
    assert says in got["next"] and never not in got["next"] and "is theirs" in got["next"]


def test_with_nothing_ready_nothing_stops_and_that_is_said(tmp_path, monkeypatch, store):
    cad = SP.two_blocks(tmp_path)
    s = run_session(tmp_path, cad, Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide())],
                                            when_empty=REPORT))
    seen = {}
    talk = Recorded([reply(("take_ready_mesh", {"why": WORDS})),
                     reply(("reply", {"message": "No mesh is finished yet, so the build goes on.",
                                      "about_run": "question"}))])
    route, real = s._route(), s._route().build

    def build(*a, **k):
        # (asked while the first build runs)
        seen["chat"], seen["out"] = chat(tmp_path, cad, talk, WORDS)
        return real(*a, **k)
    monkeypatch.setattr(route, "build", build)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    got = result(talk.requests[1][0], "take_ready_mesh")
    assert got["nothing_ready"] is True and got["stopped"].startswith("nothing")
    assert RM.taken(JOB, store=store) is None
    assert out.delivered == "b1" and not s.s["turns"][-1].get("taken")


def test_the_first_usable_mesh_as_soon_as_it_is_made(tmp_path, store):
    # nothing is ready and they want the first one: the running build goes on, and its mesh is not improved
    cad = SP.two_blocks(tmp_path)
    eng = Recorded([reply(*FIRST), reply(decide("rebuild", "finer")), reply(decide())], when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    RM.ask(JOB, words="give me the first one you get", store=store)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and s.s["turns"][-1]["builds"] == ["b1"]
    assert "the user took the ready mesh b1: decide deliver" in told_of(eng)


def test_a_build_that_ends_as_they_ask_is_offered_beside_the_ready_one(tmp_path, monkeypatch, store):
    cad = SP.two_blocks(tmp_path)
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.5), ("build", {})),
                    lambda m: reply(("decide", {**decide()[1], "build": "b2"}))], when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    route, real = s._route(), s._route().build

    def build(run_dir, bid, controls, **kw):
        got = real(run_dir, bid, controls, **kw)
        if bid == "b2":
            RM.ask(JOB, build="b1", words=WORDS, store=store)       # (they ask as it ends)
        return got
    monkeypatch.setattr(route, "build", build)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert '\\"made_since\\": [\\"b2\\"]' in told_of(eng)
    # both are Opus's to weigh; no third build runs
    assert out.delivered == "b2" and s.s["turns"][-1]["builds"] == ["b1", "b2"]
    assert not s.s["builds"]["b2"].get("stopped")


def test_the_next_run_builds_as_always_even_the_stopped_commands(tmp_path, monkeypatch, store):
    cad = SP.two_blocks(tmp_path)
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.0), ("build", {})), reply(decide())], when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    slow_child(s, monkeypatch)

    def ask():
        while not (tmp_path / "run" / "builds" / "b2" / "pids.txt").exists():
            time.sleep(0.05)
        RM.ask(JOB, words=WORDS, store=store)
    threading.Thread(target=ask).start()
    assert asyncio.run(s.turn("blocks about 6 mm")).delivered == "b1"
    # a new run of the same conversation, on its record: its own job has no mark
    eng2 = Recorded([reply(size(5.0), ("state_plan", {"message": "Finer.", "acceptance": [LINE]}), ("build", {})),
                     reply(("look_views", {"show": ["iso"]}), decide())], when_empty=REPORT)
    n = session(tmp_path, cad, eng2, checker_passes())
    n.job_id = "job-next"
    n.take = BS.Reader(lambda: RM.taken("job-next"), every_s=0.0)
    out = asyncio.run(n.turn("go on with the finer one"))
    assert out.delivered == "b3" and n.s["builds"]["b3"]["ok"]


def test_a_second_ask_changes_nothing_and_a_run_that_ended_is_said(tmp_path, monkeypatch, store):
    cad = SP.two_blocks(tmp_path)
    s = run_session(tmp_path, cad, Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide())],
                                            when_empty=REPORT))
    asyncio.run(s.turn("blocks about 6 mm"))
    first = RM.ask(JOB, build="b1", words="one", store=store)
    again = RM.ask(JOB, build="b9", words="two", store=store)
    assert first["first"] and not again["first"] and again["build"] == "b1"
    from meshpipeline.application import build_ledger as BL
    from meshpipeline.engineer.build_trace import keep
    keep(s, done=True)
    # (Opus's own turn is over: the checks and the review go on, and only the job's row says the run is)
    row = {"number": 1, "job_id": JOB, "status": "building", "status_words": "Building"}

    class Ledger:
        def list_builds(self, sid, *, study_id=None):
            return [dict(row)]
    monkeypatch.setattr(BL, "_backend", Ledger())

    def asked(name):
        talk = Recorded([reply(("take_ready_mesh", {"why": WORDS})),
                         reply(("reply", {"message": "It has just finished: your mesh is above.", "about_run": "question"}))])
        chat(tmp_path, cad, talk, WORDS, name)
        return result(talk.requests[1][0], "take_ready_mesh")
    got = asked("reviewing")
    assert "run_is_over" not in got and got["already_chosen"]["build"] == "b1"
    row.update(status="passed", status_words="Passed")
    got = asked("ended")
    assert got["run_is_over"] is True and got["handed_over"] is True


def test_outside_a_run_the_tool_is_refused(tmp_path, store):
    cad = SP.two_blocks(tmp_path)
    talk = Recorded([reply(("take_ready_mesh", {"why": WORDS})), reply(("reply", {"message": "Nothing is running."}))])
    c = session(tmp_path, cad, talk, checker_passes())
    asyncio.run(c.talk(WORDS))
    assert "refused" in result(talk.requests[1][0], "take_ready_mesh")


# ----------------------------------------------------------------------------------------------------- what is ready
def test_a_mesh_with_a_hard_miss_is_not_ready_and_one_with_a_caveat_is():
    ok = {"ok": True, "mesh_path": "m", "final_check": []}
    assert RM.ready(ok)
    assert not RM.ready({**ok, "ok": False}) and not RM.ready({**ok, "mesh_path": ""})
    assert not RM.ready({"ok": True, "mesh_path": "m"})                          # not judged yet
    from meshpipeline.engines.cfd_engineer import final_check as cfd
    from meshpipeline.engines.fea_engineer import final_check as fea
    assert RM.ready({**ok, "final_check": fea({}, {"quality": {"min": 0.05}})})
    assert not RM.ready({**ok, "final_check": fea({}, {"quality": {"min": -0.1}})})
    assert not RM.ready({**ok, "final_check": fea({}, {"quality": {"min": 0.3, "inverted": 2}})})
    assert callable(cfd)


# --------------------------------------------------------------------------------------- a mesher on another machine
@pytest.mark.parametrize("engine", ["bodyfit", "snappy"])
def test_a_remote_mesher_is_told_to_stop_and_none_is_started_after(tmp_path, monkeypatch, engine):
    from meshpipeline.adapters.mesh_execution import cloud_run_client as CR
    from meshpipeline.contracts import mesh_execution as ME
    ended = []

    class Waits:
        """Waits on the remote as cloud_run_client's poll does: the reason to give up is asked at each look."""

        def run(self, workspace, *, engine, timeout, operation_key=""):
            for _ in range(200):
                why = ME.abandonment_reason()
                if why:
                    left, _said = CR.remote_left_running(why, {"stage": "layers"}, None, "out")
                    ended.append((engine, left, why))
                    return {"rc": ME.RC_INFRASTRUCTURE, "log_tail": why}
                time.sleep(0.02)
            return {"rc": 0}
    monkeypatch.setattr(ME, "_executor", Waits(), raising=False)
    monkeypatch.setattr(ME, "get_mesh_executor", lambda: Waits(), raising=False)
    ask = {"now": False}
    with BS.watching(lambda: ask["now"]):
        threading.Timer(0.2, lambda: ask.update(now=True)).start()
        ME.run_mesh(tmp_path, engine=engine, timeout=60)
        assert ended == [(engine, False, BS.STOPPED_BY_USER)]          # not left running: the machine is told
        got = ME.run_mesh(tmp_path, engine=engine, timeout=60)
    assert got["stopped"] is True and len(ended) == 1                  # and nothing was started after


def test_a_store_that_cannot_be_read_stops_nothing():
    def down():
        raise OSError("store down")
    with BS.watching(BS.Reader(down, every_s=0.0)):
        assert BS.asked() is False
    assert BS.asked() is False


# ------------------------------------------------------------------------------------- "Use this mesh" on the page
@pytest.mark.skipif(os.name == "nt", reason="process groups")
def test_the_pages_button_stops_the_rebuild_and_the_mesh_pressed_is_delivered(tmp_path, monkeypatch, store):
    from meshpipeline.application import take_mesh as TM
    cad = SP.two_blocks(tmp_path)
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.0), ("build", {})), reply(decide("deliver", "they took it"))],
                   when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    pids, seen = slow_child(s, monkeypatch), {}

    def press():
        while not (tmp_path / "run" / "builds" / "b2" / "pids.txt").exists():
            time.sleep(0.05)
        seen["before"] = asyncio.run(TM.offered(TM.Run(JOB, "sid")))
        seen["pressed"] = asyncio.run(TM.take(TM.Run(JOB, "sid")))
        seen["at"] = time.monotonic()
    th = threading.Thread(target=press)
    th.start()
    out = asyncio.run(s.turn("blocks about 6 mm"))
    took = time.monotonic() - seen["at"]
    th.join()
    row, = seen["before"]["meshes"]
    assert row["build"] == "b1" and row["name"] == "First mesh" and row["best"] is True and row["count"].endswith(" elements")
    assert seen["pressed"]["over"] is True and seen["pressed"]["says"] == RM.LINES["taken"] == s.lines[-1]
    assert out.delivered == "b1" and s.s["builds"]["b2"]["stopped"] is True and took < 20 and not alive(pids[0])
    # Opus is told what they did, and says so in its report
    assert TM.PRESSED in json.loads(json.dumps(told_of(eng))).replace('\\"', '"').replace('\\', '')


def test_once_opus_chose_its_mesh_there_is_nothing_left_to_press(tmp_path, store):
    from meshpipeline.application import take_mesh as TM
    cad, seen = SP.two_blocks(tmp_path), {}

    def report(_messages):
        seen["offered"] = TM.rows(RM_trace(store))
        seen["pressed"] = TM.take(TM.Run(JOB, "sid"), "b1")
        return REPORT
    s = run_session(tmp_path, cad, Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide()), report], when_empty=REPORT))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert seen["offered"] and asyncio.run(seen["pressed"]) == {"meshes": [], "over": True, "says": RM.LINES["chosen"]}
    assert out.delivered == "b1" and RM.taken(JOB, store=store) is None
    # the box says so in the place of the line that Opus still works on it
    assert s.lines == [RM.LINES["checking"], RM.LINES["chosen"]]


@pytest.mark.parametrize("press, given", [("b1", "b1"), ("b2", "b2"), ("", "b1")])
@pytest.mark.parametrize("while_", ["opus writes its decision", "the review goes over the mesh"])
def test_a_mesh_taken_as_opus_decides_is_the_one_they_get(tmp_path, store, while_, press, given):
    """No build runs any more, Opus is about to deliver b2 (the numbers' best is b1) and they press: what the page answers is
    what they get."""
    from meshpipeline.application import take_mesh as TM
    cad, seen = SP.two_blocks(tmp_path), {}

    def pressed():
        if "said" not in seen:
            seen["said"] = asyncio.run(TM.take(TM.Run(JOB, "sid"), press))

    def in_a_thread():
        th = threading.Thread(target=pressed)
        th.start()
        th.join()

    def decides(_messages):
        if while_.startswith("opus"):
            in_a_thread()
        return reply(("look_views", {"show": ["iso"]}), ("decide", {**decide()[1], "build": "b2"}))
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.0), ("build", {})), decides,
                    *([reply(("look_views", {"show": ["iso"]}), decide())] if given == "b1" else [])], when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    s.take = BS.Reader(lambda: RM.taken(JOB))              # (the run's own: asked every few seconds, and once more at the end)
    checks = s.checker

    async def reviewed(*a, **k):
        if while_.startswith("the review") and s.t["builds"] == ["b1", "b2"]:
            in_a_thread()
        return await checks(*a, **k)
    s.checker = reviewed
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert seen["said"]["build"] == given == out.delivered and seen["said"]["says"] == RM.LINES["taken"] == s.lines[-1]
    # Opus knows they took it, whichever it had chosen
    told = json.loads(json.dumps(told_of(eng))).replace('\\"', '"').replace('\\', '')
    assert TM.PRESSED in told and ('"you_had_chosen": "b2"' in told) is (given == "b1")


@pytest.mark.parametrize("sticks_to", [{"action": "deliver", "build": "b2"}, {"action": "rebuild", "build": ""}])
@pytest.mark.parametrize("when", ["while it builds", "as it decides"])
def test_a_mesh_pressed_on_goes_out_whatever_opus_would_choose(tmp_path, store, monkeypatch, when, sticks_to):
    """A press is an order: Opus answers every question with its own choice, and the mesh pressed on is delivered."""
    from meshpipeline.application import take_mesh as TM
    cad, seen = SP.two_blocks(tmp_path), {}

    def press():
        th = threading.Thread(target=lambda: seen.update(said=asyncio.run(TM.take(TM.Run(JOB, "sid"), "b1"))))
        th.start()
        th.join()

    def stubborn(_messages):
        if when == "as it decides" and "said" not in seen:
            press()
        return reply(("look_views", {"show": ["iso"], "build": "b2"}), ("decide", {**decide(sticks_to["action"], "mine is better")[1],
                                                                                 "build": sticks_to["build"]}))
    first = lambda _m: reply(("look_views", {"show": ["iso"]}), ("decide", {**decide()[1], "build": "b2"}))      # noqa: E731
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.0), ("build", {})),
                    *([first] if when == "as it decides" and sticks_to["action"] == "rebuild" else []), *[stubborn] * 5], when_empty=REPORT)
    s = run_session(tmp_path, cad, eng)
    if when == "while it builds":
        route, real = s._route(), s._route().build

        def build(run_dir, bid, controls, **kw):
            got = real(run_dir, bid, controls, **kw)
            if bid == "b2":
                press()                     # (as it ends: both meshes stand)
            return got
        monkeypatch.setattr(route, "build", build)
    elif sticks_to["action"] == "rebuild":
        checks = s.checker

        async def reviewed(*a, **k):
            if s.t["builds"] == ["b1", "b2"] and "said" not in seen:
                press()
            return await checks(*a, **k)
        s.checker = reviewed
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert seen["said"]["build"] == "b1" == out.delivered and s.s["turns"][-1]["builds"] == ["b1", "b2"]
    assert s.lines[-1] == RM.LINES["taken"] and "they_pressed_on" in told_of(eng)


def test_a_study_workers_ready_mesh_can_be_taken_as_a_runs_can(tmp_path, monkeypatch, store):
    from meshpipeline.application import study_service as SS
    from meshpipeline.application import study_workers as SW
    from meshpipeline.application import take_mesh as TM
    from meshpipeline.artifact_keys import study_run
    cad, said = SP.two_blocks(tmp_path), []
    monkeypatch.setattr(SS, "worker_brief", lambda *_a: {"state": "working", "attempt": 2})
    monkeypatch.setattr(SS, "worker_ready", lambda study, build, line, attempt=None: said.append((study, build, line)))
    s = session(tmp_path, cad, Recorded([reply(*FIRST), reply(decide("rebuild", "finer")), reply(decide())], when_empty=REPORT),
                checker_passes())
    SW._meshes_can_be_taken(s, "st_1", 7)
    s.take = BS.Reader(lambda: RM.taken(s.run_key), every_s=0.0)
    run, real = TM.Run(study_run("st_1", 7, 2), "sid"), s.on_ready

    async def on_ready(line):
        await real(line)
        if line == RM.LINES["checking"]:
            assert [m["build"] for m in (await TM.offered(run))["meshes"]] == ["b1"]
            assert (await TM.take(run))["over"] is True
    s.on_ready = on_ready
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and s.s["turns"][-1]["builds"] == ["b1"]
    assert said[0] == ("st_1", 7, RM.LINES["checking"]) and said[-1][2] == RM.LINES["taken"]
    SW._nothing_left_to_take(s, "st_1", 7)
    assert said[-1] == ("st_1", 7, "") and asyncio.run(TM.offered(run)) == {"meshes": [], "over": True}


class TrialSolve:
    """The product's last check: every build passes it, and the trial solve on the one that goes out fails `bad`."""
    WORDS = "The trial solve did not run on it"

    def __init__(self, bad):
        self.bad = bad

    def __call__(self, _bounds, _facts):
        return []

    def before_delivery(self, rec):
        return [{"what": "trial solve", "words": self.WORDS, "measured": None, "where": {}}] if f"/{self.bad}/" in rec["mesh_path"] else []


def pressed_as_opus_decides(s, eng, take, builds):
    """`take()` in a thread of its own while Opus answers, once `builds` stand."""
    done = []

    async def engineer(*a, **k):
        if s.t.get("builds") == builds and not done and s.s["builds"][builds[-1]].get("final_check") is not None:
            done.append(True)
            await asyncio.to_thread(take)
        return await eng(*a, **k)
    s.engineer = engineer


def test_a_chosen_mesh_the_last_check_fails_is_said_and_the_other_one_goes_out(tmp_path, store):
    from meshpipeline.application import take_mesh as TM
    run = TM.Run(JOB, "sid")
    eng = Recorded([reply(*FIRST), reply(*AGAIN, size(5.0), ("build", {})), reply(("look_views", {"show": ["iso"], "build": "b1"}), decide()),
                    reply(("look_views", {"show": ["iso"], "build": "b2"}), ("decide", {**decide()[1], "build": "b2"}))], when_empty=REPORT)
    s = run_session(tmp_path, SP.two_blocks(tmp_path), eng)
    s.final_check = TrialSolve("b1")
    pressed_as_opus_decides(s, eng, lambda: asyncio.run(TM.take(run, "b1")), ["b1", "b2"])
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = f"The mesh you chose failed the last check, so another one of this run goes out: {TrialSolve.WORDS}."
    assert out.delivered == "b2" and s.t["builds"] == ["b1", "b2"] and s.lines[-1] == said
    # the page reads the same when it asks (a page opened again too), Opus is told to say it, and it stands with the mesh they get
    assert asyncio.run(TM.offered(run))["says"] == said and asyncio.run(TM.offered(run))["over"]
    assert "say so first in the report" in told_of(eng)
    assert any(w.startswith("This is not the mesh you chose") and TrialSolve.WORDS in w for w in s._miss_lines("b2"))


def test_a_press_on_the_only_mesh_is_taken_back_when_it_fails_and_the_run_goes_on(tmp_path, store):
    from meshpipeline.application import take_mesh as TM
    run, seen = TM.Run(JOB, "sid"), {}

    def after(_messages):
        seen.update(said=s.lines[-1], mark=RM.taken(JOB))
        return reply(size(5.0), ("build", {}))
    eng = Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide()), after,
                    reply(("look_views", {"show": ["iso"], "build": "b2"}), decide())], when_empty=REPORT)
    s = run_session(tmp_path, SP.two_blocks(tmp_path), eng)
    s.final_check = TrialSolve("b1")
    pressed_as_opus_decides(s, eng, lambda: asyncio.run(TM.take(run)), ["b1"])
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert seen["said"].startswith("The mesh you chose failed the last check, so the run goes on: ") and seen["mark"] is None
    assert out.delivered == "b2" and not s.t.get("taken") and "stopped" not in s.s["builds"]["b2"]


def test_a_press_on_a_mesh_that_has_just_failed_takes_no_other_one(tmp_path, store):
    """Their page still showed it: the press is answered with what happened to it, and the next mesh is Opus's to finish."""
    def late(_messages):
        RM.ask(JOB, build="b1", words="Use this mesh", why=RM.BY_BUTTON)
        return reply(size(5.0), ("build", {}))
    eng = Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide()), late,
                    reply(("look_views", {"show": ["iso"], "build": "b2"}), decide())], when_empty=REPORT)
    s = run_session(tmp_path, SP.two_blocks(tmp_path), eng)
    s.final_check = TrialSolve("b1")
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b2" and not s.t.get("taken") and RM.taken(JOB) is None and RM.LINES["taken"] not in s.lines
    assert [w for w in s.lines if "failed the last check" in w] == [f"The mesh you chose failed the last check, so the run goes on: {TrialSolve.WORDS}."]


def test_a_stop_after_one_mesh_failed_takes_the_one_that_is_ready(tmp_path, store):
    """The mesh that failed is not what they stopped for: the ready one goes out, and nothing is said of a choice."""
    def stop(_messages):
        RM.ask(JOB, words="Stop", why=RM.BY_STOP)
        return reply(("look_views", {"show": ["iso"], "build": "b2"}))
    eng = Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide()), reply(size(5.0), ("build", {})), stop, reply(decide())],
                   when_empty=REPORT)
    s = run_session(tmp_path, SP.two_blocks(tmp_path), eng)
    s.final_check = TrialSolve("b1")
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b2" and s.t["taken"]["by_stop"] and "choice_failed" not in s.t
    assert not any("failed the last check" in w for w in s.lines)


def test_after_stop_a_ready_mesh_that_fails_starts_no_build(tmp_path, store):
    eng = Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide()), reply(decide())], when_empty=REPORT)
    s = run_session(tmp_path, SP.two_blocks(tmp_path), eng)
    s.final_check = TrialSolve("b1")
    pressed_as_opus_decides(s, eng, lambda: RM.ask(JOB, words="Stop", why=RM.BY_STOP), ["b1"])
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered is None and s.t["builds"] == ["b1"]
    assert "The mesh that was ready failed the last check, so there is none to hand over" in s.lines[-1]
