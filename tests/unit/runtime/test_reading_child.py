# Responsibility: THE READING BEHIND PROCEED WAITS FOR NOTHING (23 Dec: 155 s in the queue while a check and a naming held both of the
#   machine's check slots), runs in a program of its own beside the chats, makes room when the memory runs out without ever
#   starting over what the user has, and is asked for again when its program or its machine goes away.
# Boundaries: real programs on small made parts (reading_drive.py is what they are given, and drives the workers of the first test: real
#   ones on an in-memory broker, with the work stood in for); the memory guard is a small one, on what the programs really hold.
from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.runtime import reading_drive as DRIVE
from tests.unit.runtime.talk_worker_drive import Redis

from meshpipeline.application import engineer_part as EP
from meshpipeline.contracts import geometry_check as CGK
from meshpipeline.contracts import object_storage
from meshpipeline.engineer import kept_reading as KEPT
from meshpipeline.runtime import reading_child as RC
from meshpipeline.sandbox import liveness

REPO = Path(__file__).resolve().parents[3]
SRC = {"source_id": "s1"}


@pytest.fixture
def here(tmp_path, monkeypatch):
    import meshpipeline.settings.runtime as rtcfg
    monkeypatch.setattr(rtcfg, "JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setattr(EP, "_sha", lambda source: "a" * 64)
    monkeypatch.setattr(EP, "bound_unit", lambda sid: None)
    monkeypatch.setattr(EP, "_stored_check", lambda sid: None)

    def given(how):
        monkeypatch.setattr(RC, "_compose", functools.partial(how, str(tmp_path)))
    given(DRIVE.compose)
    queued: list[dict] = []
    monkeypatch.setattr(CGK, "_engineer_preread_enqueuer", lambda **kw: queued.append(kw))
    store = DRIVE.store(tmp_path)
    object_storage.set_object_store(store)
    yield SimpleNamespace(dir=tmp_path, store=store, queued=queued, given=given,
                          said=lambda: (tmp_path / "said.txt").read_text().splitlines() if (tmp_path / "said.txt").exists() else [])
    for sid in [r.session_id for r in RC._at_work]:
        RC.end(sid)
    object_storage.set_object_store(None)


def _block(path: Path) -> None:
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        a, b = gmsh.model.occ.addBox(0, 0, 0, 40, 30, 10), gmsh.model.occ.addCylinder(20, 15, -1, 0, 0, 12, 5)
        gmsh.model.occ.cut([(3, a)], [(3, b)])
        gmsh.model.occ.addBox(60, 0, 0, 10, 10, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()


def _driven(what: str) -> dict:
    got = subprocess.run([sys.executable, str(Path(DRIVE.__file__)), what], cwd=REPO, text=True, capture_output=True, timeout=300,
                         env={**os.environ, "PYTHONPATH": f"{REPO / 'src'}{os.pathsep}{REPO}"})
    line = next((ln for ln in got.stdout.splitlines() if ln.startswith("DRIVEN ")), None)
    assert line, got.stdout[-3000:] + got.stderr[-6000:]
    return json.loads(line[len("DRIVEN "):])


def test_the_chats_worker_looks_for_lost_work_from_its_start():
    assert _driven("sweeps") == {"swept": True}


def test_a_reading_starts_at_once_while_a_check_and_a_naming_hold_both_check_slots():
    driven = _driven("main")
    assert driven["held"] == ["check", "naming"] and driven["still_held"], driven
    assert driven["began_after_s"] is not None and driven["began_after_s"] < 5.0, driven   # (that broker is looked at once a second)


def test_the_chats_worker_reads_in_programs_of_their_own(monkeypatch):
    from meshpipeline.engineer import drawing
    from meshpipeline.runtime import celery_worker
    for name in ("_compose_process", "_pictures_self_test", "_load_chat"):
        monkeypatch.setattr(celery_worker, name, lambda: None)
    for holder, name in ((drawing, "_runner"), (EP, "_read"), (EP, "_end")):
        monkeypatch.setattr(holder, name, getattr(holder, name))
    celery_worker._compose_thread_worker()
    assert (EP._read, EP._end) == (RC.read, RC.end)


def test_a_part_is_read_in_a_program_of_its_own_behind_the_chats(here):
    _block(here.dir / "part.step")
    assert EP.queue_preread("s1", "u1", SRC)
    assert RC.read(**here.queued[0]) == {"state": "done"}
    mark = KEPT.marker(here.store, "s1")
    assert mark["state"] == "done" and mark["basics"] and mark["waiting"] == []
    assert here.said() == [f"nice {min(19, os.getpriority(os.PRIO_PROCESS, 0) + RC.BEHIND_THE_CHATS)} group 1", "s1 basics", "s1 done"]
    assert RC._at_work == [] and not list((here.dir / "jobs" / "s1").iterdir()), "nothing is left behind"


def test_a_program_that_dies_costs_its_reading_only_and_is_asked_for_again(here, monkeypatch):
    here.given(DRIVE.compose_dies)
    assert EP.queue_preread("s1", "u1", SRC)
    for n in range(1, EP.LOST_MOST + 1):
        assert len(here.queued) == n and RC.read(**here.queued[-1]) == {"state": RC.LOST}
    mark = KEPT.marker(here.store, "s1")
    assert len(here.queued) == EP.LOST_MOST and (mark["state"], mark["why"]) == ("failed", EP.LOST_WHY.format(n=EP.LOST_MOST))


def test_ten_at_once_share_the_cores_and_none_is_taken_for_dead(here):
    here.given(DRIVE.compose_works)
    got: dict[str, dict] = {}
    sids = [f"s{n}" for n in range(10)]
    at_once = [threading.Thread(target=lambda s=s: got.update({s: RC.read(session_id=s, sha="a", owner_id="u1", source=SRC)})) for s in sids]
    for t in at_once:
        t.start()
    for t in at_once:
        t.join(300)
    assert got == {s: {"state": "done"} for s in sids} and here.queued == []
    said = [s for s in here.said() if "nice" not in s]
    assert [s.split()[1] for s in said[:10]] == ["begins"] * 10, said


def test_the_same_part_asked_for_twice_is_read_once_and_a_stop_ends_it(here, monkeypatch):
    here.given(DRIVE.compose_takes_memory)
    got: dict[str, dict] = {}
    t = threading.Thread(target=lambda: got.update(first=RC.read(session_id="s1", sha="a", source=SRC)))
    t.start()
    end = time.monotonic() + 60
    while "s1 begins" not in here.said() and time.monotonic() < end:
        time.sleep(0.05)
    assert RC.read(session_id="s1", sha="a", source=SRC) == {"state": "reading"}
    monkeypatch.setattr(EP, "_end", RC.end)
    # the worker's answer to "stop reading": its reading ended, and never this process, which is where the chats are answered
    from meshpipeline.adapters.pipeline_execution import stop_reading as STOP
    turn = SimpleNamespace(kwargs={"session_id": "s1"}, worker_pid=os.getpid(), id="turn",
                           terminate=lambda *a, **k: pytest.fail("a chat turn was ended"))
    monkeypatch.setattr(STOP, "requests_at_work", lambda: [turn])
    assert STOP.stop_reading_here(SimpleNamespace(consumer=None), "s1") == {"ended": ["reading"]}
    t.join(30)
    assert got["first"] == {"state": RC.ENDED} and here.said().count("s1 begins") == 1 and "s1 ends" not in here.said()
    assert here.queued == [], "ended by the user: not read again"


def test_readings_that_do_not_fit_together_make_room_and_the_first_never_does(here, monkeypatch):
    """Three at once on a machine that holds one and a half: the one that began last ends and goes on when there is room."""
    here.given(DRIVE.compose_takes_memory)
    whole = DRIVE.STEP_MB * DRIVE.STEPS * (1 << 20)
    base: dict[int, int] = {}

    def in_use():
        held = 0
        for r in list(RC._at_work):
            pid = getattr(r.child, "pid", None)
            now = liveness.sample_tree(pid) if pid else None
            if now is not None:
                held += max(0, now.rss_bytes - base.setdefault(pid, now.rss_bytes))
        return held, int(1.5 * whole)
    monkeypatch.setattr(liveness, "memory_in_use", in_use)
    waited: list[str] = []
    monkeypatch.setattr(EP, "waits_for_room", lambda sid, sha: waited.append(sid))
    got: dict[str, dict] = {}
    threads = []
    for sid in ("first", "second", "third"):
        t = threading.Thread(target=lambda sid=sid: got.update({sid: RC.read(session_id=sid, sha="a", source=SRC)}))
        t.start()
        threads.append(t)
        while len(RC._at_work) < len(threads):
            time.sleep(0.01)
    for t in threads:
        t.join(120)
    said = [s for s in here.said() if not s.startswith("nice")]
    assert got == dict.fromkeys(("first", "second", "third"), {"state": "done"}), said
    assert said.count("first begins") == 1 and next(s for s in said if s.endswith("ends")) == "first ends", said
    assert waited, "they did fit: the test shows nothing"
    # nobody is sent away again and again: each began once more at the most for each one before it
    assert said.count("second begins") <= 2 and said.count("third begins") <= 3, said


def test_a_reading_that_goes_on_keeps_what_the_user_has(here, monkeypatch):
    """Its program ended after the basics: they stay marked and given, nobody is woken for them again, the CAD is not asked for them
    again, and the whole is the same to the last digit as read in one go."""
    import meshpipeline.engineer.routes.gmsh_fea as R
    _block(here.dir / "part.step")
    monkeypatch.setattr(EP, "_upload", lambda sid, src: str(here.dir / "part.step"))
    monkeypatch.setattr(EP, "_understanding", lambda sid: None)
    woken: list[tuple[str, str]] = []
    monkeypatch.setattr("meshpipeline.application.engineer_chat.wake_reading", lambda sid, state: woken.append((sid, state)))

    def scene(sid):
        assert KEPT.fetch(here.store, sid, here.dir / sid)
        return json.loads((here.dir / sid / "scene" / "scene.json").read_text())
    assert EP.queue_preread("whole", "u1", SRC) and EP.preread(**here.queued[-1]) == {"state": "done"}
    assert EP.queue_preread("s1", "u2", SRC)          # (another owner: nobody's finished reading is taken over)
    folder = here.dir / "went"
    folder.mkdir()
    real = R.run_child

    class Gone(BaseException):
        pass

    def ends(*a, **k):
        real(*a, **k)
        (folder / "scene" / "scene.json").unlink()
        raise Gone
    monkeypatch.setattr(R, "run_child", ends)
    with pytest.raises(Gone):
        EP.preread(**here.queued[-1], folder=str(folder))
    monkeypatch.setattr(R, "run_child", real)
    early = scene("s1")
    KEPT.put_marker(here.store, "s1", {**KEPT.marker(here.store, "s1"), "state": "reading", "basics": True, "read_as": "cad",
                                      "waiting": early["loaded"]["waiting"], "reader": KEPT.reader(), "since": time.time() - 40})
    # (a number of its own in what was read before: found again, so it was not asked of the CAD)
    kept = json.loads((folder / "scene" / "basics" / "scene.json").read_text())
    kept["parts"][0]["name"] = "as read before"
    (folder / "scene" / "basics" / "scene.json").write_text(json.dumps(kept))
    woken.clear()
    assert EP.preread(**here.queued[-1], folder=str(folder)) == {"state": "done"}
    assert woken == [("s1", "done")]
    assert KEPT.marker(here.store, "s1")["seconds"] >= 40, "it is one reading, from its beginning"
    once, again = scene("whole"), scene("s1")
    assert again["parts"][0].pop("name") == "as read before" and once["parts"][0].pop("name") is not None
    assert {k: again[k] for k in ("parts", "faces", "edges", "box_mm")} == {k: once[k] for k in ("parts", "faces", "edges", "box_mm")}


def test_a_reading_whose_machine_goes_away_is_asked_for_again_by_the_sweep(here, monkeypatch):
    from meshpipeline.adapters.pipeline_execution import celery as tasks
    from meshpipeline.adapters.pipeline_execution import geometry_running as gr
    from meshpipeline.adapters.pipeline_execution import lost_talk
    from meshpipeline.application import study_service
    redis = Redis()
    monkeypatch.setattr(gr, "_default_client", lambda: redis)
    monkeypatch.setattr(lost_talk, "_default_client", lambda: redis)
    monkeypatch.setattr(study_service, "sweep_lost", lambda: {})

    class Gone(BaseException):
        pass

    def goes_away(**_k):
        KEPT.put_marker(here.store, "s1", {**KEPT.marker(here.store, "s1"), "state": "reading", "beat": time.time()})
        raise Gone
    monkeypatch.setattr(EP, "_read", goes_away)
    # (a machine that is gone tidies nothing up)
    monkeypatch.setattr(redis, "delete", lambda key: None)
    hdel = redis.hdel
    monkeypatch.setattr(redis, "hdel", lambda key, field: 0)
    assert EP.queue_preread("s1", "u1", SRC)
    with pytest.raises(Gone):
        tasks.engineer_preread(**here.queued[0])
    monkeypatch.setattr(redis, "hdel", hdel)
    assert tasks.sweep_lost_work()["readings"] == [] and len(here.queued) == 1, "its mark is still fresh: it may be alive"
    redis.keys.clear()                    # (the mark ran out)
    assert len(tasks.sweep_lost_work()["readings"]) == 1
    assert len(here.queued) == 2 and here.queued[1] == here.queued[0] and KEPT.marker(here.store, "s1")["lost"] == 1
    assert tasks.sweep_lost_work()["readings"] == [] and len(here.queued) == 2, "asked for once"
