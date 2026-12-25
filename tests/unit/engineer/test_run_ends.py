# Responsibility: Verify how a mesh run ENDS (THE PIPELINE, Areen, 22 Dec): Opus out of reach is waited for - minutes or hours,
#   also in the middle of a stop - and the run goes on where it was; a stopped or restarted worker keeps what was built; the
#   user's Stop hands over a mesh that is ready; the best valid mesh goes out at every end and one with broken cells never does;
#   the closest mesh is asked for before none; a fault of ours is told to Opus once.
# Boundaries: real gmsh builds on synthetic parts, recorded model replies, a fake clock for the waits, the object store in
#   memory; no service is asked.
# Collaborates with: engineer/session.py, engineer/reach.py, engineer/ready_mesh.py, contracts/progress_clock.py.
from __future__ import annotations

import asyncio
import contextlib
import json

import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer import synthetic_parts as SP  # noqa: E402
from tests.unit.engineer.recorded import (  # noqa: E402
    SAID,
    Recorded,
    checker_passes,
    decide,
    derived,
    reply,
    result,
    session,
)
from tests.unit.engineer.test_engineer_review_3 import _Store  # noqa: E402

from meshpipeline.contracts import build_stop as BS  # noqa: E402
from meshpipeline.contracts import fix_spot as FX  # noqa: E402
from meshpipeline.contracts import progress_clock  # noqa: E402
from meshpipeline.contracts.model_inference import ModelRoundResult, ProviderAttemptInfo  # noqa: E402
from meshpipeline.contracts.model_routing import FailureCategory  # noqa: E402
from meshpipeline.engineer import reach as RC  # noqa: E402
from meshpipeline.engineer import ready_mesh as RM  # noqa: E402
from meshpipeline.engineer import session as S  # noqa: E402
from meshpipeline.engineer.routes.base import BuildResult  # noqa: E402

JOB = "job-ends"
LINE = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
        "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 60}
LOOKS = ("look_views", {"show": ["iso"]})
REPORT = reply(("report", {"message": "Here is the mesh you asked for."}))
FOR_EVER = 1e12


def size(mm):
    return ("set_size", {"where": ["all"], "size_mm": mm, "sources": {"size_mm": derived(f"try {mm} mm")}})


FIRST = (size(6.0), ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [LINE]}), ("build", {}))


def failed(category: FailureCategory) -> ModelRoundResult:
    return ModelRoundResult(failure_marker="the call failed", provider=ProviderAttemptInfo(category=category.value))


class Clock:
    """Hours in no time: `at` holds what happens at a second of the wait."""

    def __init__(self):
        self.now, self.at = 0.0, []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds
        for due in [x for x in self.at if x[0] <= self.now]:
            self.at.remove(due)
            due[1]()
        await asyncio.sleep(0)


class Away:
    """Opus, out of reach for `seconds` from its reply number `after` on."""

    def __init__(self, inner, clock, *, after, seconds, why=FailureCategory.SERVICE_UNAVAILABLE):
        self.inner, self.clock, self.after, self.seconds, self.why = inner, clock, after, seconds, why
        self.start, self.asked_at = None, []

    async def __call__(self, messages, tools, effort=""):
        if len(self.inner.requests) == self.after and self.start is None:
            self.start = self.clock.now
        if self.start is not None and self.clock.now < self.start + self.seconds:
            self.asked_at.append(self.clock.now)
            return failed(self.why)
        return await self.inner(messages, tools, effort)


class HeldOpen(Away):
    """The service takes the request and sends nothing back while it is away (a service that hung, dev box, 22 Dec)."""

    async def __call__(self, messages, tools, effort=""):
        from meshpipeline.contracts import live_reply
        live_reply.asked()
        try:
            if len(self.inner.requests) == self.after and self.start is None:
                self.start = self.clock.now
            if self.start is not None and self.clock.now < self.start + self.seconds:
                self.asked_at.append(self.clock.now)
                await asyncio.Event().wait()
            return await self.inner(messages, tools, effort)
        finally:
            live_reply.answered()


class Refusing(Away):
    """The service refuses each request at once, and the route tries again by itself for TRIES_S inside one call."""
    TRIES_S, PAUSE_S = 44.0, 4.0
    said_at: list[float]

    async def __call__(self, messages, tools, effort=""):
        from meshpipeline.contracts import live_reply
        if len(self.inner.requests) != self.after:
            return await self.inner(messages, tools, effort)
        if self.start is None:
            self.start, self.said_at = self.clock.now, []
        ends = self.clock.now + self.TRIES_S
        while self.clock.now < ends:
            live_reply.asked()
            live_reply.answered()
            await self.clock.sleep(self.PAUSE_S)
        self.said_at.append(self.clock.now - self.start)
        return failed(self.why)


class Store(_Store):
    def get_bytes(self, *, object_key):
        with self._lock:
            return self.objects[object_key]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A run as engines/fea_engineer sets it up, on a fake clock, with the machines it lets go and the pauses it marks."""
    from meshpipeline.contracts import object_storage as OS
    from meshpipeline.engineer import ws_registry as R
    held, clock = Store(), Clock()
    monkeypatch.setattr(OS, "get_object_store", lambda: held)
    R.load_all()
    monkeypatch.setattr(R, "_hooks", {p: [h for h in hs if not h[0].endswith("stage_views_hook")] for p, hs in R._hooks.items()})
    monkeypatch.setattr(RC, "AGAIN_S", (5.0, 20.0, 60.0))
    let_go, marked = [], []
    monkeypatch.setattr(RC, "machine_due", lambda due: let_go.append(due) or True)
    real = progress_clock.waiting

    @contextlib.contextmanager
    def waiting(limit_s):
        marked.append(limit_s)
        with real(limit_s):
            yield
    monkeypatch.setattr(progress_clock, "waiting", waiting)
    cad = SP.two_blocks(tmp_path)

    def start(eng, name="run", **caps):
        s = session(tmp_path / name, cad, eng, checker_passes(), **caps)
        s.job_id, s.take = JOB, BS.Reader(lambda: RM.taken(JOB), every_s=0.0)
        s.reach.clock, s.reach.sleep = clock, clock.sleep
        s.chat, s.box = [], []

        async def on_wait(words, waiting):
            s.chat.append(words)

        async def on_ready(words):
            s.box.append(words)
        s.on_wait, s.on_ready = on_wait, on_ready
        s.on_tool = s.box.append
        return s
    start.clock, start.let_go, start.marked, start.tmp = clock, let_go, marked, tmp_path
    return start


def nothing_builds(s, monkeypatch, *, until=99):
    """The route's builds stop at one place up to build number `until`."""
    route = s._route()
    real = route.build

    def build(run_dir, bid, controls, **kw):
        if int(bid[1:]) >= until:
            return real(run_dir, bid, controls, **kw)
        (run_dir / "builds" / bid).mkdir(parents=True, exist_ok=True)
        FX.unforeseen(run_dir / "builds" / bid, "the volume could not be filled")
        return BuildResult(build_id=bid, ok=False, seconds=0.0, error="the volume could not be filled")
    monkeypatch.setattr(route, "build", build)


# ----------------------------------------------------------------------------------------------- the machine it holds
@pytest.mark.parametrize("flow", [False, True])
def test_a_run_needs_its_machine_for_a_build_and_until_a_flow_mesh_is_solved_on(world, monkeypatch, flow):
    due, checked = [], []

    class Last:
        def __call__(self, _bounds, _facts):
            return []

        def before_delivery(self, _rec):
            checked.append(list(due))
            return []
    s = world(Recorded([reply(*FIRST), reply(LOOKS, decide())], when_empty=REPORT))
    s.final_check, made = Last(), s._made

    def said(needed):
        due.append(needed)
        s.purpose = "fea"
    monkeypatch.setattr(S, "machine_due", said)
    monkeypatch.setattr(s, "_made", lambda *a: (made(*a), setattr(s, "purpose", "cfd" if flow else "fea"))[0])
    assert asyncio.run(s.turn("blocks about 6 mm")).delivered == "b1"
    assert checked == [[True, flow]] and due == [True, flow, False]


def test_nothing_is_due_on_the_machine_after_a_build_that_failed(world, monkeypatch):
    due = []
    s = world(Recorded([reply(*FIRST)], when_empty=REPORT))
    nothing_builds(s, monkeypatch)
    monkeypatch.setattr(S, "machine_due", due.append)
    asyncio.run(s.turn("blocks about 6 mm"))
    assert due[:2] == [True, False]


# ----------------------------------------------------------------------------------------------- Opus can't be reached
@pytest.mark.parametrize("seconds", [120, 3 * 3600])
@pytest.mark.parametrize("why", [FailureCategory.SERVICE_UNAVAILABLE, FailureCategory.INSUFFICIENT_BALANCE])
def test_a_run_waits_for_opus_and_goes_on_where_it_was(world, seconds, why):
    eng = Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)
    away = Away(eng, world.clock, after=1, seconds=seconds, why=why)
    s = world(away)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    # nothing is built twice and nothing is lost: Opus's next request is the one that was not answered
    assert out.delivered == "b1" and list(s.s["builds"]) == ["b1"] and s.t.get("stopped_by") in (None, "")
    assert result(eng.requests[1][0], "build")
    # said once in the chat, with the ready mesh, and once that it goes on; the box shows it
    assert s.chat == [RC.WAITING_READY, RC.BACK]
    assert RC.STILL in s.box
    if seconds > 3600:
        assert s.box.count(RC.STILL) >= seconds / RC.LONGEST_PAUSE_S - 6
    # goes on within one pause of the service's return, asks no more than every 5 min, and every pause is marked as no silence
    assert world.clock.now - seconds <= RC.LONGEST_PAUSE_S + RC.LOOK_S
    assert len(away.asked_at) <= 6 + seconds / RC.LONGEST_PAUSE_S
    assert max(world.marked) > RC.LONGEST_PAUSE_S if seconds > 3600 else world.marked
    # nothing is due on its mesh machine meanwhile, and what was due before is due again after
    assert world.let_go == [False, True]
    assert s.reach.waits[0]["seconds"] == pytest.approx(seconds, abs=RC.LONGEST_PAUSE_S + 5)


@pytest.mark.parametrize("seconds", [120, 900, 3 * 3600])
def test_a_service_that_holds_its_requests_open_is_away_too_and_the_user_hears_it_after_a_minute(world, seconds):
    eng = HeldOpen(Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT), world.clock, after=1, seconds=seconds)
    s = world(eng)
    out = asyncio.run(s.turn("Blocks of about 6 mm."))
    assert out.delivered == "b1" and out.messages[-1] == "Here is the mesh you asked for."
    assert s.chat == [RC.WAITING_READY, RC.BACK]
    # said after one quiet minute; asked again at least every five minutes and a look; each quiet call is part of its pause
    gaps = [b - a for a, b in zip(eng.asked_at, eng.asked_at[1:], strict=False)]
    assert all(RC.QUIET_S <= g <= RC.LONGEST_PAUSE_S + 3 * RC.LOOK_S for g in gaps), gaps
    assert seconds <= s.reach.waits[0]["seconds"] <= seconds + RC.LONGEST_PAUSE_S + 3 * RC.LOOK_S
    assert world.let_go == [False, True]
    assert RC.STILL in s.box


def test_an_answer_that_has_begun_is_never_given_up_however_long_it_takes(world):
    from meshpipeline.contracts import live_reply
    inner = Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)

    async def slow(messages, tools, effort=""):
        live_reply.asked()
        live_reply.answered()
        until = world.clock.now + 20 * 60
        while world.clock.now < until:
            await asyncio.sleep(0)
        return await inner(messages, tools, effort)
    s = world(slow)
    out = asyncio.run(s.turn("Blocks of about 6 mm."))
    assert out.delivered == "b1" and s.chat == [] and not s.reach.waits


def test_stop_while_a_request_is_held_open_ends_the_wait(world):
    s = world(HeldOpen(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER))
    world.clock.at.append((400, lambda: RM.ask(JOB, why=RM.BY_STOP)))
    out = asyncio.run(s.turn("Blocks of about 6 mm."))
    assert out.delivered == "b1" and world.clock.now < 400 + RC.LONGEST_PAUSE_S + 3 * RC.LOOK_S


def test_a_chat_answer_is_not_kept_waiting_for_a_service_that_holds_it_open(world):
    s = world(HeldOpen(Recorded([]), world.clock, after=0, seconds=FOR_EVER))
    s.on_wait = None
    out = asyncio.run(s.talk("How many blocks are there?"))
    # (application/engineer_chat says it to the user)
    assert out.record["stopped_by"] == "the engineer could not be reached" and world.clock.now <= 2 * (RC.QUIET_S + 2 * RC.LOOK_S)


def test_a_job_that_is_taken_away_takes_the_held_call_with_it(world):
    gone = []

    async def held(messages, tools, effort=""):
        try:
            await asyncio.Event().wait()
        finally:
            gone.append(True)

    async def run():
        s = world(held)
        turn = asyncio.ensure_future(s.turn("Blocks of about 6 mm."))
        for _ in range(200):
            await asyncio.sleep(0)
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
    asyncio.run(run())
    assert gone == [True]


def test_a_gap_of_a_few_seconds_is_not_worth_a_word(world):
    s = world(Away(Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT), world.clock, after=1, seconds=4))
    assert asyncio.run(s.turn("blocks about 6 mm")).delivered == "b1" and s.chat == []


def test_opus_goes_away_in_the_middle_of_a_stop(world, monkeypatch):
    eng = Recorded([reply(*FIRST), reply(decide("rebuild", "another size"), size(5.0), ("build", {})), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)
    s = world(Away(eng, world.clock, after=1, seconds=3 * 3600))
    nothing_builds(s, monkeypatch, until=2)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    # the stop is still what Opus answers, and its next build is made
    assert "could not be filled" in json.dumps(eng.requests[1][0], default=str)
    assert out.delivered == "b2" and s.chat == [RC.WAITING, RC.BACK]


def test_a_worker_that_restarts_while_the_run_waits_keeps_its_record_and_the_next_one_asks_opus_again(world):
    s = world(Away(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER))

    async def stopped_worker():
        turn = asyncio.create_task(s.turn("blocks about 6 mm"))
        while world.clock.now < 600:
            await asyncio.sleep(0)
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
    asyncio.run(stopped_worker())
    # kept as the wait began: the build and its answer
    kept = json.loads(s.path.read_text())
    assert kept["builds"]["b1"]["ok"] and "build" in json.dumps(kept["messages"])
    # the job starts again on another worker, and Opus is still away for a while
    eng = Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)
    again = world(Away(eng, world.clock, after=0, seconds=600), name="next")
    assert asyncio.run(again.turn("blocks about 6 mm")).delivered == "b1"
    assert again.chat == [RC.WAITING, RC.BACK]


@pytest.mark.parametrize("why,line", [(RM.BY_STOP, "stopped"), ("take", "taken_away")])
def test_stop_while_it_waits_hands_the_ready_mesh_over(world, why, line):
    s = world(Away(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER))
    world.clock.at.append((3600.0, lambda: RM.ask(JOB, words="they pressed Stop", why=why)))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and world.clock.now < 3600 + 5 * RC.LONGEST_PAUSE_S
    assert RM.LINES[line] in s.box
    assert s.t["stopped_by"] == S.TAKEN_AWAY and out.messages


def test_after_stop_the_mesh_comes_without_the_ways_own_tries(world):
    """22 Dec, hexsweep-7: a refused request was tried again for 44 s inside the call, twice after Stop: 88 s to a ready mesh."""
    away = Refusing(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER)
    s = world(away)
    pressed = []
    world.clock.at.append((600.0, lambda: (RM.ask(JOB, why=RM.BY_STOP), pressed.append(world.clock.now))))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and world.clock.now - pressed[0] < RC.LEAVING_S + 2 * RC.LOOK_S
    # (and the user read why nothing happens after the first call that failed, not after the second)
    assert s.chat == [RC.WAITING_READY] and away.said_at[0] <= Refusing.TRIES_S + RC.LOOK_S


# ------------------------------------------------------------------------------------------------- whose mesh it is
def _not_seen(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("no display")
    monkeypatch.setattr(S, "drawn", broken)


def _stopped_run(world, monkeypatch, why):
    s = world(Away(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER))
    world.clock.at.append((600.0, lambda: RM.ask(JOB, why=why)))
    return s


def _by_stop(world, monkeypatch):
    return _stopped_run(world, monkeypatch, RM.BY_STOP)


def _taken_away(world, monkeypatch):
    return _stopped_run(world, monkeypatch, "take")


def _taken(world, monkeypatch):
    _not_seen(monkeypatch)
    eng = Recorded([reply(*FIRST), reply(LOOKS), reply(decide()), REPORT])
    s = world(eng)
    real = s._t_build

    async def build(*a, **k):
        got = await real(*a, **k)
        RM.ask(JOB, words="give me that one", why="take")
        return got
    monkeypatch.setattr(s, "_t_build", build)
    return s


def _by_the_chats_stop(world, monkeypatch):
    from meshpipeline.engineer import ws_registry as R
    s = world(Recorded([reply(*FIRST)]))
    monkeypatch.setitem(R._hooks, "between_calls", [("t.stop", 0, lambda x: bool(x.t.get("builds")))])
    return s


def _by_opus(world, monkeypatch):
    _not_seen(monkeypatch)
    return world(Recorded([reply(*FIRST), reply(LOOKS), reply(decide()), REPORT]))


def _by_a_question(world, monkeypatch):
    _not_seen(monkeypatch)
    return world(Recorded([reply(*FIRST), reply(LOOKS), reply(("ask_user", {"question": "Shall the blocks be one part?"}))]))


def _going_round(world, monkeypatch):
    _not_seen(monkeypatch)
    return world(Recorded([reply(*FIRST), *[reply(("look_parts", {}))] * 3, REPORT]), rounds=3)


def _refused(world, monkeypatch):
    s = world(Away(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER, why=FailureCategory.INVALID_REQUEST))
    s._lighter = lambda _n: None
    return s


@pytest.mark.parametrize("end,whose", [
    (_by_stop, "the one that was ready when you stopped the run"),
    (_taken_away, "the ready one you took"),
    (_taken, "the ready one you took"),
    (_by_the_chats_stop, "the one that was ready when the run was stopped"),
    (_by_opus, "the mesh Opus decided to deliver"),
    (_by_a_question, "the one Opus had when it asked you this"),
    (_going_round, "the best one this run had when it ended"),
    (_refused, "the best one this run had when it ended")], ids=lambda x: getattr(x, "__name__", "").strip("_"))
def test_the_words_say_who_had_the_mesh_go_out(world, monkeypatch, end, whose):
    """22 Dec, hexsweep-7: the user pressed Stop while Opus was away and read "the mesh Opus decided to deliver"."""
    s = end(world, monkeypatch)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = " ".join(out.messages)
    assert out.delivered == "b1" and said.count("This mesh was not reviewed: ") == 1, said
    assert f"It is mesh 1, built as a tetrahedral mesh: {whose}." in said, said
    assert ("Opus decided" in said) is (end is _by_opus) and "or shell" not in said


def test_a_stop_with_nothing_ready_ends_the_wait_with_no_mesh(world, monkeypatch):
    from meshpipeline.engineer import ws_registry as R
    stop = []
    monkeypatch.setitem(R._hooks, "between_calls", [("t.stop", 0, lambda _s: bool(stop))])
    s = world(Away(Recorded([]), world.clock, after=0, seconds=FOR_EVER))
    world.clock.at.append((900.0, lambda: stop.append(1)))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert not out.delivered and out.messages == ["Stopped."] and world.clock.now < 900 + 2 * RC.LOOK_S


def test_a_request_the_service_never_takes_is_made_smaller_and_then_ends_with_the_best_mesh(world):
    away = Away(Recorded([reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER, why=FailureCategory.INVALID_REQUEST)
    s = world(away)
    smaller = []
    s._lighter = smaller.append
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and s.t["stopped_by"] == S.OUR_REQUEST and s.chat == []
    assert smaller[:3] == [1, 2, 3] and world.clock.now < 600


def test_a_smaller_request_keeps_every_call_answered_and_the_users_words(world):
    s = world(Recorded([]))
    long = "x" * 5000
    s.live = [{"role": "user", "content": "blocks about 6 mm " + long}]
    for i in range(4):
        s.live += [{"role": "assistant", "tool_calls": [{"id": f"c{i}"}]},
                   {"role": "tool", "tool_call_id": f"c{i}", "name": "look", "content": long}]
    s._lighter(2)
    cut = [len(m["content"]) < 1000 for m in s.live if m["role"] == "tool"]
    assert cut == [True, False, False, False] and len(s.live[0]["content"]) > 5000
    s._lighter(3)
    assert [len(m["content"]) < 1000 for m in s.live if m["role"] == "tool"] == [True, True, True, False]
    assert [m.get("tool_call_id") for m in s.live if m["role"] == "tool"] == ["c0", "c1", "c2", "c3"]


@pytest.mark.parametrize("category,waits", [
    (FailureCategory.SERVICE_UNAVAILABLE, True), (FailureCategory.TIMEOUT, True), (FailureCategory.RATE_LIMIT, True),
    (FailureCategory.INSUFFICIENT_BALANCE, True), (FailureCategory.AUTH, True),
    (FailureCategory.INVALID_REQUEST, False), (FailureCategory.POLICY_REJECTION, False)])
def test_what_is_worth_waiting_for(category, waits):
    assert RC.away(failed(category)) is waits


# --------------------------------------------------------------------------------- what goes out, and what never does
def test_a_mesh_with_broken_cells_never_goes_out(world):
    def broken(_messages):
        s.s["builds"]["b1"]["final_check"] = [{"check": "inverted", "found": 3, "said": "3 inverted cells"}]
        s.t["best"] = "b1"
        return failed(FailureCategory.INVALID_REQUEST)
    s = world(Recorded([reply(*FIRST), broken]))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert not out.delivered and not out.mesh_path and out.messages


def test_the_closest_mesh_is_asked_for_before_none_and_the_end_says_where_and_what_was_tried(world, monkeypatch):
    eng = Recorded([reply(*FIRST), reply(decide("deliver", "it cannot be meshed")), reply(decide("rebuild", "another size"), size(4.0), ("build", {})),
                    reply(decide("deliver", "no mesh of it can be made")), reply(decide("deliver", "no mesh of it can be made"))])
    s = world(eng)
    nothing_builds(s, monkeypatch)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = result(eng.requests[2][0], "decide")
    assert S.CLOSEST in said["refused"] and said["tried_so_far"]
    assert list(s.s["builds"]) == ["b1", "b2"] and not out.delivered
    words = "\n".join(out.messages)
    assert "could not be filled" in words, words


def test_choosing_repair_goes_on_to_the_closest_mesh(world, monkeypatch):
    from meshpipeline.application import card_rule
    monkeypatch.setattr(card_rule, "repair_when_over", lambda *_a: True)
    eng = Recorded([reply(*FIRST), reply(("fix_spot", {**SAID, "how": "repair", "why": "two faces cross"})),
                    reply(decide("rebuild", "another size"), size(5.0), ("build", {})), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)
    s = world(eng)
    nothing_builds(s, monkeypatch, until=2)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    got = result(eng.requests[2][0], "fix_spot")
    if "refused" in got:        # (a stop nobody foresaw offers no repair here: the answer itself is read below)
        pytest.fail(str(got))
    assert S.CLOSEST in got["next"] and "do not build" not in got["next"]
    assert out.delivered == "b2" and s.t["repair_next"] == "two faces cross"


# ------------------------------------------------------------------------------------------------- a fault of our own
def test_a_fault_of_ours_is_told_to_opus_and_the_turn_goes_on(world, monkeypatch):
    eng = Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)
    s = world(eng)
    real, faults = s._part_news, [RuntimeError("disk gone")]

    async def news(**kw):
        if kw.get("between") and faults:
            raise faults.pop()
        return await real(**kw)
    monkeypatch.setattr(s, "_part_news", news)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and "disk gone" in json.dumps(eng.requests[1][0][-1], default=str)
    assert s.t["faults"] and not s.t.get("stopped_by")


def test_the_same_fault_twice_ends_it_and_the_best_mesh_goes_out_as_not_reviewed(world, monkeypatch):
    from meshpipeline.engines.fea_engineer import salvage_turn
    s = world(Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}))]))
    real = s._part_news

    async def news(**kw):
        if kw.get("between"):
            raise RuntimeError("disk gone")
        return await real(**kw)
    monkeypatch.setattr(s, "_part_news", news)
    with pytest.raises(RuntimeError):
        asyncio.run(s.turn("blocks about 6 mm"))
    out = salvage_turn(s)
    assert out.delivered == "b1" and s.t["unreviewed"]["said"] in out.messages[0]
    assert "the best one this run had when it ended" in out.messages[0] and "Opus decided" not in out.messages[0]


def test_files_that_cannot_be_written_are_opus_to_answer_and_the_same_commands_may_be_built_again(world):
    eng = Recorded([reply(*FIRST), reply(LOOKS, decide()), reply(decide()), REPORT,
                    reply(("build", {})), reply(LOOKS, decide()), reply(decide())], when_empty=REPORT)
    s = world(eng)
    first = asyncio.run(s.turn("blocks about 6 mm"))
    assert first.delivered == "b1"
    out = asyncio.run(s.files_failed("b1", "OSError: the mesh file is empty"))
    told = json.dumps(eng.requests[4][0][-1], default=str)
    assert "the mesh file is empty" in told and "has not gone out" in told
    assert out.delivered == "b2" and out.messages[-1].startswith("Here is the mesh you asked for.")
    assert len(s.s["turns"]) == 1 and s.s["turns"][-1]["builds"] == ["b1", "b2"]
