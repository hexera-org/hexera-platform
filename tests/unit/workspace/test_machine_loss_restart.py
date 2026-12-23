# Responsibility: Verify a build or chat turn lost with its machine is picked up again by itself, from the start, once:
#   the worker is killed mid-build in the fakes, its measured heartbeat stops, the sweep restarts it (a family of 3
#   still ends with 3 builds, the finished ones untouched), a second loss ends it plainly, the user's line and Opus's
#   fact are there, and an attempt that was replaced never writes. Also the chat turn's sweep and the single run's line.
# Boundaries: the study engine on its in-memory store with a fake runner and ledger; a dict-backed fake Redis for the
#   chat turns; the job reaper's note on a recording session. No broker, no database.
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from tests import _press as press

import meshpipeline.contracts.workspace  # noqa: F401
from meshpipeline.adapters.pipeline_execution import lost_talk
from meshpipeline.adapters.pipeline_execution.geometry_running import RUNNING_TALK_KEY_TEMPLATE
from meshpipeline.application import study_service as SS
from meshpipeline.application import study_workers as SW
from meshpipeline.contracts.failure_cause import GO_AGAIN

SID = "33333333-3333-4333-8333-333333333333"

# THE INCIDENT THIS PINS. Shared dev, 20 Dec, family st_ebe9feedba884c97ad7a90c1: Google preempted the spot worker
# running rebuilds #4-#6 at 03:44; the new worker's containers came up idle at 03:46, nothing ran the lost builds again,
# and the page said "Build #6 Building" for 9 hours while Opus told the user the rebuilds were running.


class Killed(BaseException):
    """The worker's process dying mid-build: nothing after it runs (not an Exception, so no handler records it)."""


class Ledger:
    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}

    def reserve_build(self, session_id, *, parent, study_id, round, started_by, worker_mode, engine):
        n = 1 + max(self.rows or [0])
        self.rows[n] = {"number": n, "study_id": study_id, "round": round, "status": "building",
                        "status_words": "Building", "facts": {}, "summary": "", "engine": engine or ""}
        return n

    def finish_build(self, session_id, number, **fields):
        self.rows[int(number)].update(fields)

    def get_build(self, session_id, number):
        return self.rows.get(int(number))

    def list_builds(self, session_id, *, study_id=None):
        return [r for _n, r in sorted(self.rows.items()) if study_id is None or r["study_id"] == study_id]


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 20, 3, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.t


@pytest.fixture
def eng():
    SS.reset()
    e = SimpleNamespace(ledger=Ledger(), pushes=[], hooks=[], started=[], clock=Clock(), kill=set(), runs=[])

    def starter(study_id, build, attempt=1):
        e.started.append((study_id, build, attempt))

    def runner(*, study, build, round_n, brief, doing):
        e.runs.append(build)
        doing("Building the mesh", step=2, of=4)
        if build in e.kill:
            e.kill.discard(build)
            raise Killed
        return {"status": "passed", "facts": {"cells": 1000 * build}}
    e.store = SS.use_memory()
    SS.configure(ledger=e.ledger, pusher=lambda sid, status, body: e.pushes.append((status, body)),
                 hooks=lambda name, *a: e.hooks.append((name, *a)), starter=starter,
                 owner=lambda sid: ("u1", None), pool=16, clock=e.clock)
    old = SW.use_runner(runner)
    yield e
    SW.use_runner(old)
    SS.reset()


def _start(e, n: int, kind: str = "study"):
    st = SS.create_study(SID, kind=kind, name="Convergence set", aim=None, limits=[], vary=[], worker_mode="as_set",
                         plan="p", budget_builds=n, card_numbers=["cells"])
    with press.study(st.id):
        SS.start_round(st.id, why="the family", briefs=[{"commands": [], "mode": "as_set"} for _ in range(n)])
    return st


def _worker(st, build: int) -> dict[str, Any]:
    return next(w for r in SS._store().rounds(st.id) for w in r["workers"] if w["build"] == build)


def _kill_mid_build(e, st, build: int, attempt: int = 1) -> None:
    e.kill.add(build)
    with pytest.raises(Killed):
        SW.run_worker(st.id, build, attempt)
    assert _worker(st, build)["state"] == "working"          # nobody said it ended: the machine just went away


def _lose_the_beat(e) -> None:
    e.clock.t += timedelta(seconds=SS.LOST_AFTER_BEATS * SS.BEAT_S + 1)


# ------------------------------------------------------------------------------------------------- study builds
def test_a_build_killed_mid_build_restarts_once_from_the_start(eng):
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)
    assert SS.sweep_lost() == 0                               # its beat is fresh: not lost yet
    _lose_the_beat(eng)
    assert SS.sweep_lost() == 1
    w = _worker(st, 1)
    assert w["attempt"] == 2 and w["lost"] == 1 and w["dispatched"] and w["state"] == "waiting"
    assert "beat_s" not in w and "report" not in w           # nothing of the lost try is kept
    assert eng.started[-1] == (st.id, 1, 2)                   # queued again, as its own task
    assert SS.sweep_lost() == 0                               # restarted once, not on every sweep
    assert SW.run_worker(st.id, 1, 2) == {"status": "passed"}
    assert eng.runs == [1, 1]                                 # built from the start, twice in all
    row = eng.ledger.rows[1]
    assert row["status"] == "passed" and "Restarted from the start" in row["summary"]
    assert eng.hooks.count(("study_round_done", st.id, 1)) == 1


def test_the_user_reads_the_line_in_the_run_block_and_opus_gets_it_as_a_fact(eng):
    from meshpipeline.engineer.ws_tools.part_facts import build_item
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)
    _lose_the_beat(eng)
    SS.sweep_lost()
    line = "The machine running this build was taken back; restarting it."
    said = [b["worker"]["doing"] for s, b in eng.pushes if s == "worker" and b["worker"]["build"] == 1]
    assert said[-1] == line                                   # the run block's worker line
    assert SS.dump(SS.get_study(st.id))["rounds"][0]["workers"][0]["doing"] == line
    row = eng.ledger.rows[1]
    assert row["status"] == "building" and row["summary"] == line
    assert line in build_item(row)["text"]                    # what Opus reads on its next turn


def test_a_build_lost_again_after_its_restart_ends_plainly_instead_of_looping(eng):
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)
    _lose_the_beat(eng)
    SS.sweep_lost()
    _kill_mid_build(eng, st, 1, attempt=2)
    _lose_the_beat(eng)
    assert SS.sweep_lost() == 1
    w = _worker(st, 1)
    assert w["state"] == "failed" and w["status"] == "not_delivered" and "taken back again" in w["doing"]
    assert eng.ledger.rows[1]["status"] == "not_delivered"    # never "Building" on a build no worker owns
    # the one way on (contracts/failure_cause.GO_AGAIN), never a way of its own ("Start it again")
    assert w["doing"].endswith(GO_AGAIN) and eng.ledger.rows[1]["summary"].endswith(GO_AGAIN)
    assert "Start it again" not in w["doing"]
    assert [s for s in eng.started if s[1] == 1] == [(st.id, 1, 1), (st.id, 1, 2)]
    assert eng.hooks.count(("study_round_done", st.id, 1)) == 1


def test_a_live_worker_that_keeps_beating_is_never_restarted(eng):
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)                               # (stands for a long quiet build: its row is working)
    for _ in range(5):
        eng.clock.t += timedelta(seconds=SS.BEAT_S)
        assert SS.worker_beat(st.id, 1, 1)
        assert SS.sweep_lost() == 0
    assert SS.attempt_of(_worker(st, 1)) == 1 and len(eng.started) == 1


def test_a_replaced_attempt_never_runs_or_writes(eng):
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)
    _lose_the_beat(eng)
    SS.sweep_lost()
    # the first try's message handed back by the broker: refused, nothing built
    assert SW.run_worker(st.id, 1, 1) == {"status": "superseded"}
    assert not SS.worker_beat(st.id, 1, 1) and not SS.owns(st.id, 1, 1)
    assert SS.owns(st.id, 1, 2)
    # a second delivery of the restart while it builds: refused too
    SS.worker_started(st.id, 1, beat_s=SS.BEAT_S)
    assert SW.run_worker(st.id, 1, 2) == {"status": "already running"}
    assert eng.runs == [1]


def test_a_family_of_3_completes_with_3_builds_and_its_finished_ones_are_not_redone(eng):
    st = _start(eng, 3, kind="family")
    assert SW.run_worker(st.id, 1) == {"status": "passed"}
    assert SW.run_worker(st.id, 2) == {"status": "passed"}
    done = {n: dict(eng.ledger.rows[n]) for n in (1, 2)}
    _kill_mid_build(eng, st, 3)
    _lose_the_beat(eng)
    SS.sweep_lost()
    assert [s for s in eng.started if s[2] == 2] == [(st.id, 3, 2)]     # only the lost one
    assert SW.run_worker(st.id, 3, 2) == {"status": "passed"}
    assert sorted(eng.ledger.rows) == [1, 2, 3]                         # 3 slots, no 4th build
    assert {n: eng.ledger.rows[n] for n in (1, 2)} == done              # finished builds untouched
    assert eng.runs.count(1) == 1 and eng.runs.count(2) == 1 and eng.runs.count(3) == 2
    got = SS.get_study(st.id)
    assert [w.state for w in got.rounds[0].workers] == ["done"] * 3 and got.budget.used == 3
    assert eng.hooks.count(("study_round_done", st.id, 1)) == 1


def test_a_process_with_no_starter_leaves_a_lost_build_to_the_workers_sweep(eng):
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)
    _lose_the_beat(eng)
    SS.configure(starter=None)
    SS.get_study(st.id)                                       # (the API's read: it cannot start a worker)
    assert _worker(st, 1)["state"] == "working" and eng.ledger.rows[1]["status"] == "building"


def test_a_lost_build_is_never_said_to_be_building(eng):
    st = _start(eng, 1)
    _kill_mid_build(eng, st, 1)
    assert SS.list_studies(SID)[0].rounds[0].workers[0].state == "working"
    _lose_the_beat(eng)
    SS.configure(starter=None)                                # a process that can only say it
    for got in (SS.list_studies(SID)[0], SS.get_study(st.id)):
        w = got.rounds[0].workers[0]
        assert (w.state, w.doing) == ("waiting", SS.LOST_LINE)
    SS.configure(starter=lambda study_id, build, attempt=1: eng.started.append((study_id, build, attempt)))
    SS.list_studies(SID)                                      # one that can start it does, once
    SS.list_studies(SID)
    assert eng.started == [(st.id, 1, 1), (st.id, 1, 2)]


def _from_before(e, st, *builds: int) -> None:
    """Their rows as they were written while nothing looked for lost builds: they do not say when their worker began."""
    def edit(r):
        for w in r["workers"]:
            if w["build"] in builds:
                w.pop("begun", None)
    for r in SS._store().rounds(st.id):
        SS._store().update_round(st.id, r["n"], edit)


@pytest.mark.parametrize("starter", [True, False])
@pytest.mark.parametrize("seen_by", ["the workers' sweep", "the list", "opening it"])
@pytest.mark.parametrize("status", ["running", "stopped"])
def test_a_build_lost_while_nothing_looked_for_it_is_not_built_and_wakes_nobody(eng, seen_by, starter, status):
    from meshpipeline.application import study_lead as LEAD
    SS.configure(pool=2)
    st = _start(eng, 3)
    assert SW.run_worker(st.id, 1) == {"status": "passed"}
    _kill_mid_build(eng, st, 2)
    _from_before(eng, st, 2)
    SS._store().update_round(st.id, 1, lambda r: next(w for w in r["workers"] if w["build"] == 3).update(state="waiting", dispatched=False))
    if status == "stopped":
        SS._store().update(st.id, lambda row: row.update(status="stopped"))
    _lose_the_beat(eng)
    if not starter:
        SS.configure(starter=None)
    before, hooks = list(eng.started), list(eng.hooks)
    for _ in range(2):
        {"the workers' sweep": SS.sweep_lost, "the list": lambda: SS.list_studies(SID), "opening it": lambda: SS.get_study(st.id)}[seen_by]()
    assert eng.started == before and eng.hooks == hooks and eng.runs == [1, 2], "built again, or somebody was woken"
    got = SS.list_studies(SID)[0]
    assert [(w.state, w.status) for w in got.rounds[0].workers] == [("done", "passed"), ("failed", "not_delivered"), ("done", "stopped")]
    assert got.rounds[0].workers[1].doing == SS.LEFT_BEHIND == "Its machine was taken back. Ask for it again in the chat."
    assert got.status == ("ended" if status == "running" else "stopped") and LEAD.running_study(SID) == ""
    assert (eng.ledger.rows[2]["status"], eng.ledger.rows[2]["summary"]) == ("not_delivered", f"Not delivered: {SS.LEFT_BEHIND}")
    # its message handed back by the broker, hours later
    assert SW.run_worker(st.id, 2) == {"status": "already settled"} and eng.runs == [1, 2]


def test_beside_a_build_that_goes_on_the_study_goes_on(eng):
    st = _start(eng, 2)
    _kill_mid_build(eng, st, 1)
    _from_before(eng, st, 1)
    _lose_the_beat(eng)
    SS.worker_started(st.id, 2, beat_s=SS.BEAT_S)
    assert SS.sweep_lost() == 1 and SS.get_study(st.id).status == "running" and eng.hooks == []
    SS.worker_finished(st.id, 2, ok=True, status="passed")
    assert eng.hooks == [("study_round_done", st.id, 1)] and len(eng.started) == 2


def test_a_worker_from_before_the_heartbeat_keeps_the_silence_rule(eng):
    st = _start(eng, 1)
    SS.worker_started(st.id, 1)                               # no beat_s: an old worker's row
    _lose_the_beat(eng)
    assert SS.sweep_lost() == 0
    eng.clock.t += timedelta(seconds=SS.WORKER_SILENT_S)
    assert SS.sweep_lost() == 1
    assert _worker(st, 1)["state"] == "failed" and eng.ledger.rows[1]["status"] == "not_delivered"


# ------------------------------------------------------------------------------------------------- chat turns
class FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.h: dict[str, dict[str, str]] = {}

    def hset(self, key, field, value):
        self.h.setdefault(key, {})[field] = value

    def hdel(self, key, field):
        return 1 if self.h.get(key, {}).pop(field, None) is not None else 0

    def hget(self, key, field):
        return self.h.get(key, {}).get(field)

    def hgetall(self, key):
        return dict(self.h.get(key, {}))

    def exists(self, key):
        return 1 if key in self.kv else 0

    def set(self, key, value, ex=None):
        self.kv[key] = value

    def get(self, key):
        return self.kv.get(key)


def _talk(r: FakeRedis, task_id: str, attempt: int, *, alive: bool) -> dict:
    kwargs = {"session_id": "s1", "key": "k1", "text": "make it finer"}
    r.hset(lost_talk.CLAIMS_KEY, task_id, json.dumps({"kwargs": kwargs, "attempt": attempt, "at": 1.0}))
    if alive:
        r.set(RUNNING_TALK_KEY_TEMPLATE.format(task_id=task_id), "1")
    return kwargs


def test_a_lost_talk_turn_is_asked_again_each_time_and_its_old_message_refused():
    r, asked = FakeRedis(), []
    kwargs = _talk(r, "engineer-talk-s1-k1", 1, alive=False)
    _talk(r, "engineer-talk-s1-k2", 1, alive=True)
    got = lost_talk.sweep(enqueue=lambda kw, a, t: asked.append((kw, a, t)), client_factory=lambda: r, prefix="")
    assert got == {"retried": ["engineer-talk-s1-k1"]}
    assert asked == [(kwargs, 2, "engineer-talk-s1-k1")]
    assert lost_talk.superseded("engineer-talk-s1-k1", 1, client_factory=lambda: r, prefix="")
    assert not lost_talk.superseded("engineer-talk-s1-k1", 2, client_factory=lambda: r, prefix="")
    assert "engineer-talk-s1-k2" in r.hgetall(lost_talk.CLAIMS_KEY)        # the live one is left alone
    # the retry is lost too: asked a third time (Areen, 22 Dec: no message is lost); while the queue takes nothing it stays
    # recorded, and the next sweep asks it
    _talk(r, "engineer-talk-s1-k1", 2, alive=False)

    def no_queue(*_a):
        raise RuntimeError("no queue")
    assert lost_talk.sweep(enqueue=no_queue, client_factory=lambda: r, prefix="") == {"retried": []}
    assert "engineer-talk-s1-k1" in r.hgetall(lost_talk.CLAIMS_KEY)
    lost_talk.sweep(enqueue=lambda kw, a, t: asked.append((kw, a, t)), client_factory=lambda: r, prefix="")
    assert asked[1:] == [(kwargs, 4, "engineer-talk-s1-k1")]


def test_two_sweeps_at_once_ask_a_lost_turn_again_once():
    import threading
    r, asked, both = FakeRedis(), [], threading.Barrier(2)
    kwargs = _talk(r, "engineer-talk-s1-k1", 1, alive=False)
    real = r.hgetall
    r.hgetall = lambda key: (real(key), both.wait(10))[0]
    sweeps = [threading.Thread(target=lambda: lost_talk.sweep(enqueue=lambda kw, a, t: asked.append((kw, a)), client_factory=lambda: r,
                                                              prefix="")) for _ in range(2)]
    for t in sweeps:
        t.start()
    for t in sweeps:
        t.join(20)
    assert asked == [(kwargs, 2)]


def test_a_turn_lost_while_nothing_looked_for_it_stays_as_it_is_and_holds_no_place(monkeypatch):
    """Its record does not say since when it stands: days later its answer is no longer wanted, and the next message does not wait."""
    from meshpipeline.adapters.pipeline_execution import talk_order
    r, asked = LineRedis(), []
    for name, value in (("_default_client", lambda: r), ("_prefix", lambda: ""), ("GONE_S", 0.1), ("POLL_S", 0.02)):
        monkeypatch.setattr(talk_order, name, value)
    monkeypatch.setattr(lost_talk, "_prefix", lambda: "")
    old = json.dumps({"kwargs": {"session_id": "s1", "key": "old"}, "attempt": 1})
    for where, name in ((lost_talk.CLAIMS_KEY, talk_order.talk_task_id("s1", "old")), (lost_talk.READINGS_KEY, "engineer-preread-s1")):
        r.hset(where, name, old)
    for _ in range(2):
        lost_talk.sweep(enqueue=lambda kw, a, t: asked.append(kw), client_factory=lambda: r, prefix="")
        assert lost_talk.lost_readings(client_factory=lambda: r, prefix="") == []
    assert asked == [] and [list(r.h[k].values()) for k in (lost_talk.CLAIMS_KEY, lost_talk.READINGS_KEY)] == [[old], [old]]
    talk_order.join("s1", "old")
    talk_order.join("s1", "new")
    with talk_order.in_order("s1", "new") as waited:
        assert waited < 5


def test_a_talk_turn_is_recorded_only_while_it_runs():
    r = FakeRedis()
    with lost_talk.claimed("t1", {"key": "k"}, 1, client_factory=lambda: r, prefix=""):
        assert "t1" in r.hgetall(lost_talk.CLAIMS_KEY)
    assert r.hgetall(lost_talk.CLAIMS_KEY) == {}


def test_the_page_is_told_and_the_message_waits_for_its_turn_again(monkeypatch):
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.contracts import chat_push
    slots = {"k1": {"key": "k1", "status": EC.RUNNING, "since": 1.0, "began": 2.0}}
    pushed, doing = [], []
    monkeypatch.setattr(CX, "unasked", lambda sid, key: None)
    monkeypatch.setattr(chat_push, "publish", lambda sid, key, status, words="", **k: pushed.append(words))
    monkeypatch.setattr(EC, "_read_json", lambda sid, name: dict(slots["k1"]))
    monkeypatch.setattr(EC, "_write_slot", lambda sid, key, row: slots.__setitem__(key, row))
    monkeypatch.setattr(EC, "_write_doing", lambda sid, key, words: doing.append(words))
    EC.tell_lost("s1", "k1")
    assert pushed == [EC.LOST_TURN_LINE] and doing == [EC.LOST_TURN_LINE]
    assert slots["k1"]["status"] == EC.QUEUED and not EC.overdue("s1", slots["k1"])


def test_the_talk_task_refuses_an_attempt_a_later_one_replaced(monkeypatch):
    from meshpipeline.adapters.pipeline_execution import celery as C
    monkeypatch.setattr(lost_talk, "superseded", lambda task_id, attempt: attempt < 2)
    import meshpipeline.application.engineer_chat as EC
    monkeypatch.setattr(EC, "run_talk", lambda **kw: pytest.fail("a replaced attempt ran"))
    assert C.engineer_talk(session_id="s1", key="k1", text="hi") == {"status": "superseded"}


@pytest.mark.parametrize(("kept", "answered"), [({"attempt": 1}, False), ({"attempt": 1, "at": 1.0}, True), (None, True)])
def test_a_message_handed_back_hours_later_is_answered_only_when_its_loss_was_looked_for(monkeypatch, kept, answered):
    from contextlib import nullcontext

    import meshpipeline.application.engineer_chat as EC
    from meshpipeline.adapters.pipeline_execution import celery as C
    from meshpipeline.adapters.pipeline_execution import geometry_running, talk_order
    r, ran = LineRedis(), []
    monkeypatch.setattr(lost_talk, "_client", lambda factory=None: r)
    monkeypatch.setattr(lost_talk, "_prefix", lambda: "")
    monkeypatch.setattr(geometry_running, "running", lambda *a, **k: nullcontext())
    monkeypatch.setattr(talk_order, "in_order", lambda *a: nullcontext(0.0))
    monkeypatch.setattr(EC, "run_talk", lambda **kw: ran.append(kw["key"]) or {"status": "done"})
    if kept:
        r.hset(lost_talk.CLAIMS_KEY, talk_order.talk_task_id("s1", "k1"), json.dumps({"kwargs": {}, **kept}))
    C.engineer_talk(session_id="s1", key="k1", text="hi")
    assert ran == (["k1"] if answered else [])


# ------------------------------------------------------------------------------------------------- single runs
def test_a_re_run_single_build_says_its_number_and_keeps_the_line_for_opus(monkeypatch):
    from meshpipeline.application.maintenance import cleanup
    from meshpipeline.persistence.repositories import build_repository
    row = SimpleNamespace(number=4, status="building", summary="")
    commits = []

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def commit(self): commits.append(1)

    async def get_by_job(self, db, job_id):
        return row
    monkeypatch.setattr(build_repository.BuildRepository, "get_by_job", get_by_job)
    line = asyncio.run(cleanup.lost_build_note(Session, "job-1"))
    assert line == "The machine running this build was taken back; restarting it."
    assert row.summary == line and commits


def test_the_ledger_sync_keeps_the_line_while_the_re_run_builds():
    from meshpipeline.application import build_ledger_db as DB
    from meshpipeline.application.maintenance.cleanup import RERUN_MARK
    now = datetime.now(UTC)
    job = SimpleNamespace(id="j", status="running", final_result=None, dispatch_payload={}, started_at=now,
                          created_at=now, ended_at=None, pipeline_dispatch_state=RERUN_MARK)
    assert DB.job_fields(job)["summary"] is None
    job.pipeline_dispatch_state = "submitted"
    assert DB.job_fields(job)["summary"] == ""


async def test_the_reaper_tells_the_run_block_the_build_s_number(monkeypatch):
    from tests.unit.application.test_worker_loss_rerun import _Launcher, _lost, _reap

    from meshpipeline.application.maintenance import cleanup

    async def note(session_factory, job_id):
        return "The machine running this build was taken back; restarting it."
    monkeypatch.setattr(cleanup, "lost_build_note", note)
    result, _updates, events = await _reap(monkeypatch, [_lost()], _Launcher())
    assert result["rerun"] == ["job-lost"]
    assert [e[2] for e in events if e[0] == "note"] == ["The machine running this build was taken back; restarting it."]


class LineRedis(FakeRedis):
    """FakeRedis plus the line talk_order keeps (lists) and the commands it and the claim use."""

    def __init__(self) -> None:
        super().__init__()
        self.lists: dict[str, list[str]] = {}
        self.lock = __import__("threading").Lock()

    def delete(self, key):
        self.kv.pop(key, None)

    def rpush(self, key, value):
        with self.lock:
            self.lists.setdefault(key, []).append(value)

    def expire(self, key, seconds):
        pass

    def lrange(self, key, a, b):
        with self.lock:
            return list(self.lists.get(key, []))

    def lrem(self, key, count, value):
        with self.lock:
            self.lists[key] = [v for v in self.lists.get(key, []) if v != value]


def test_a_re_asked_lost_turn_keeps_its_place_ahead_of_a_later_turn_waiting(monkeypatch):
    """Decision 9 (wave 9): turn A's machine is lost while a later turn B of the same chat waits in the line. B used to
    drop A after GONE_S and run; A's attempt 2 then ran beside or after B. Now A holds its place through the sweep and
    until its attempt 2 has run, and B starts only after it."""
    import threading
    import time

    from meshpipeline.adapters.pipeline_execution import talk_order
    r = LineRedis()
    monkeypatch.setattr(talk_order, "_default_client", lambda: r)
    monkeypatch.setattr(talk_order, "_prefix", lambda: "")
    monkeypatch.setattr(lost_talk, "_prefix", lambda: "")
    monkeypatch.setattr(talk_order, "GONE_S", 0.2)
    monkeypatch.setattr(talk_order, "POLL_S", 0.02)
    a_id = talk_order.talk_task_id("s1", "A")
    for key in ("A", "B"):
        talk_order.join("s1", key)
    # A ran on a machine that was then lost: its claim is recorded, its running mark is gone
    r.hset(lost_talk.CLAIMS_KEY, a_id, json.dumps({"kwargs": {"session_id": "s1", "key": "A"}, "attempt": 1, "at": 1.0}))
    order: list[str] = []

    def turn_b():
        with talk_order.in_order("s1", "B"):
            order.append("B")

    b = threading.Thread(target=turn_b)
    b.start()
    time.sleep(0.6)                                    # three GONE_S: A's claim keeps its place
    assert not order and "A" in r.lrange(talk_order._line("s1"), 0, -1)
    asked: list = []
    got = lost_talk.sweep(enqueue=lambda kw, at, t: asked.append(at), client_factory=lambda: r, prefix="")
    assert got["retried"] == [a_id] and asked == [2]
    time.sleep(0.6)                                    # re-asked, waiting for a worker: still held
    assert not order and "A" in r.lrange(talk_order._line("s1"), 0, -1)
    # attempt 2 starts (its own claim and running mark), answers, and leaves the line; only then does B run
    r.set(RUNNING_TALK_KEY_TEMPLATE.format(task_id=a_id), "1")
    with lost_talk.claimed(a_id, {"key": "A"}, 2, client_factory=lambda: r, prefix=""), \
            talk_order.in_order("s1", "A"):
        assert not r.exists(lost_talk.REASKED_KEY_TEMPLATE.format(task_id=a_id))
        time.sleep(0.3)
        order.append("A")
    b.join(timeout=5)
    assert order == ["A", "B"]


def test_a_conversation_s_line_outlives_a_turn_that_waits_for_hours():
    """It was kept an hour: a message sent later then ran beside the one still waiting for Opus."""
    from meshpipeline.adapters.pipeline_execution import talk_order
    assert talk_order.LINE_TTL_S == lost_talk.ATTEMPT_TTL_S >= 24 * 3600
