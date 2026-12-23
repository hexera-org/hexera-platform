# Responsibility: Verify that the wait for Opus is shown where the user looks (THE PIPELINE, 22 Dec): kept in the run's stored
#   log, so /graph and the chat's record of the run say it, also to a page loaded in the middle; and that a request the
#   service sends nothing back for is told apart from one it answers slowly.
# Boundaries: pure folds over recorded events; the Anthropic protocol over a stand-in stream.
# Collaborates with: contracts/run_rows.py, application/build_graph.py, application/run_state.py, contracts/live_reply.py,
#   adapters/model_inference/protocols/anthropic.py.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from meshpipeline.application import build_graph as BG
from meshpipeline.application import run_state as RS
from meshpipeline.contracts import live_reply
from meshpipeline.contracts import run_rows as RR
from meshpipeline.engineer import reach as RC


def _e(at, typ, **kw):
    return {"type": typ, "stage": kw.pop("stage", "builder"), "ts": f"2026-12-22T20:{at:02d}:00+00:00", **kw}


BUILT = [_e(0, "narrate", kind="plan", text="Planning the mesh"), _e(1, "narrate", kind="machine", text="Starting the mesher"),
         _e(1, "meshing", engine="gmsh"), _e(2, "meshed", cells=1000, unit="elements")]
WAITS = [*BUILT, _e(3, "narrate", kind="wait", text=RC.WAITING), _e(9, "narrate", kind="plan", text=RC.STILL)]
ROW = {"number": 1, "status": "building", "started_at": "2026-12-22T20:00:00+00:00"}


def test_the_graph_says_that_the_run_waits_and_since_when():
    got = BG.graph_of(ROW, events=WAITS, now="2026-12-22T20:10:00+00:00")
    assert got["live"] is True and got["waiting"] == {"words": RC.WAITING, "since": "2026-12-22T20:03:00+00:00"}


@pytest.mark.parametrize("after", [
    _e(10, "narrate", kind="goes_on", text=RC.BACK), _e(10, "attempt", n=2),
    {"type": "note", "ts": "2026-12-22T20:10:00+00:00", "text": "The worker stopped, so we started your job again."}])
def test_a_run_that_goes_on_waits_no_more(after):
    assert "waiting" not in BG.graph_of(ROW, events=[*WAITS, after], now="2026-12-22T20:11:00+00:00")
    assert RR.away_of([*WAITS, after]) == {}


def test_an_ended_build_waits_for_nobody():
    assert "waiting" not in BG.graph_of({**ROW, "status": "stopped"}, events=WAITS)


def test_the_chat_is_told_as_well_and_the_step_stays_the_step():
    got = RS.state_of(ROW, events=WAITS, now=RS._epoch("2026-12-22T20:10:00+00:00"))
    assert got["waits_for_opus"]["said"] == RC.WAITING and got["waits_for_opus"]["for"] == RS.spell(7 * 60)
    # the wait is no step of its own: the step at work is still the one the run goes on with
    assert got["step"]["name"] == "Creating the mesh" and got["step"]["doing"] == "Starting the mesher"


@pytest.mark.parametrize("words", [RC.WAITING, RC.WAITING_READY, RC.BACK])
def test_the_words_pass_the_users_own_filter_whole(words):
    from meshpipeline import events
    from meshpipeline.contracts import narration as N
    assert N.plain(words) == words
    assert events.narrate("builder", "wait", words).data["text"] == words


class _Stream:
    def __init__(self, sign, opens, seen):
        self.sign, self.opens, self.seen = sign, opens, seen

    async def __aenter__(self):
        self.seen.append(("sent", self.sign.open))
        if not self.opens:
            raise ConnectionError("gone")
        return self

    async def __aexit__(self, *_a):
        return False

    async def __aiter__(self):
        yield SimpleNamespace(type="message_start")
        self.seen.append(("first word", self.sign.open))
        yield SimpleNamespace(type="message_stop")

    async def get_final_message(self):
        raise RuntimeError("enough seen")


@pytest.mark.parametrize("opens, seen_open", [(True, [("sent", True), ("first word", False)]), (False, [("sent", True)])])
def test_the_anthropic_protocol_says_when_the_service_has_not_answered_at_all(monkeypatch, opens, seen_open):
    from meshpipeline.adapters.model_inference.protocols import anthropic as A
    seen: list = []

    async def ready(_target): ...
    monkeypatch.setattr(A, "build_request", lambda *a, **k: ({}, False, None))
    monkeypatch.setattr(A.providers, "ready", ready)

    async def run():
        with live_reply.listening() as sign:
            client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **k: _Stream(sign, opens, seen))))
            monkeypatch.setattr(A.providers, "client_for", lambda _t: client)
            with pytest.raises((ConnectionError, RuntimeError)):
                await A.AnthropicMessages().invoke(None, None, tools=None, tool_choice=None, spec=None, parallel_tool_calls=None,
                                                   on_reasoning=None, label="t", trace={})
            return sign
    sign = asyncio.run(run())
    assert seen == seen_open
    assert sign.sent == 1 and sign.open is False, "a call that failed still stood as unanswered"
