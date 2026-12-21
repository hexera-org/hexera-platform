# Responsibility: Verify clean-out rule 3 (18 Dec): NO WORD RULE OVERRIDES OPUS WHILE IT IS REACHABLE, through the REAL
#   chat route and message authority (api/v1/chat -> agents/intake/message.accept) on an engineer session. One case per
#   rule of the clean-out's rows: a "yes" with no plan live (C2), a unit (C3), the other analysis named (C4), "go ahead"
#   to the plan (C6-C8), "ok" to the conditions (C10), conditions typed at the plan (C11) - each reaches Opus, and no
#   word rule runs; a typed Proceed is a message like any other; after a failed turn the next message still goes to
#   Opus (no word-rule fallback) and starts nothing; and on a session that is not the engineer's the older route reads
#   the message.
#   Opus's turns are scripted; the word rules are made to fail loudly if any runs.
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC

from .test_study_lead_proceed_route import SID, plan_up, route  # noqa: F401


def _boom(name):
    def fail(*a, **k):
        raise AssertionError(f"the word rule {name} ran on the engineer's session while Opus was reachable")
    return fail


@pytest.fixture
def eng(route, monkeypatch):  # noqa: F811 - the imported fixture, taken by name
    """The engineer session, with every word rule the clean-out names made to fail if it runs."""
    from meshpipeline.agents.intake import flow as FL
    from meshpipeline.agents.intake import plan_go as PG

    async def _aboom(*a, **k):
        raise AssertionError("a word rule ran on the engineer's session while Opus was reachable")
    monkeypatch.setattr(msg, "_settle_unit_change", _aboom)                    # C3
    monkeypatch.setattr(msg, "_settle_route_change", _aboom)                   # C4
    monkeypatch.setattr(PG, "read", _aboom)                                    # C7, C8
    monkeypatch.setattr(ap, "classify", _boom("ap.classify"))                  # C6
    # C10 / C11: the conditions readers at the plan (flow.conditions_kept_at_plan / _changed_at_plan) are gone (wave 11,
    # lead decision 1); the words below must still reach Opus untouched
    assert not hasattr(FL, "conditions_kept_at_plan") and not hasattr(FL, "conditions_changed_at_plan")
    route.opus = lambda s, kw: None                    # Opus answers in words (scripted per test where it acts)
    return route


@pytest.mark.parametrize("words", [
    "it's in inches",                                       # C3: a stated unit
    "could we also do a structural check later?",           # C4: the other analysis named, as a question
    "go ahead",                                             # C6-C8: a go in words
    "looks good",
    "ok",                                                   # C10: "ok" to the conditions the plan assumed
    "make it 50 m/s",                                       # C11: conditions typed at the plan
])
async def test_every_typed_message_reaches_opus_and_no_word_rule_runs(eng, words):
    before = dict(eng.repo.row.intake_gate["approval"])
    got = await eng.send(words)
    assert eng.asked[-1]["text"] == words and eng.jobs == []
    assert got.reply_later and got.engineer_reply == "key1"
    assert eng.repo.row.intake_gate["approval"] == before, "the plan was touched by a word rule"
    assert eng.repo.row.messages[-1] == {"role": "user", "content": words}        # no fixed reply of ours


async def test_a_yes_with_no_plan_live_reaches_opus_never_our_fixed_line(eng):
    # C2: the plan offered last has expired (or a run delivered): "yes" answers Opus's own question
    eng.repo.row.intake_gate["approval"]["expires_at"] = time.time() - 5
    before = dict(eng.repo.row.intake_gate["approval"])
    await eng.send("yes")
    assert eng.asked[-1]["text"] == "yes" and eng.jobs == []
    assert eng.repo.row.intake_gate["approval"] == before, "the old plan was offered again by a word rule"
    assert eng.repo.row.messages[-1]["role"] == "user"


async def test_a_typed_proceed_is_a_message_for_opus_like_any_other(eng):
    card = plan_up()
    await eng.send("Proceed")
    assert eng.jobs == [] and eng.asked[-1]["text"] == "Proceed" and CR.front(str(SID))["revision"] == card["revision"]


async def test_a_turn_that_leaves_no_plan_takes_its_card_back(eng):
    # F18: an old plan is never left armed after Opus took it back
    plan_up()
    EC._plan_card(str(SID), SimpleNamespace(s={"plan_to_build": False}, t={}), time.time())
    assert await eng.card() is None and eng.jobs == []


async def test_after_a_failed_turn_the_next_message_still_goes_to_opus_and_starts_nothing(eng, monkeypatch):
    # (19 Dec, no old-intake fallback: Opus's last turn failed a minute ago - the old code gave the plan step's word
    # rules the chat for 15 minutes; now Opus is asked again, and no word rule runs - eng makes any fail loudly)
    plan_up()
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k0", "status": "failed", "since": time.time() - 60})
    got = await eng.send("go ahead")
    assert eng.asked[-1]["text"] == "go ahead" and got.engineer_reply == "key1"
    assert eng.jobs == [] and got.job_id is None and (await eng.card())["can_approve"] is True


async def test_on_a_session_that_is_not_the_engineers_nothing_changes(route, monkeypatch):  # noqa: F811
    # (the real check on a real kept route: the part check settled the structural part as a shell)
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "shell")
    assert not EC.owns(route.repo.row)
    assert await msg.opus_reads(msg.InboundMessage(session_id=SID, owner_id="alice", content="go ahead"),
                                route.repo.row, gate=route.repo.row.intake_gate,
                                messages=route.repo.row.messages) == ""


def test_the_lead_prompt_says_every_message_comes_to_opus():
    from meshpipeline.engineer import ws_registry as WR
    WR.load_all()
    assert "Every typed message comes to you" in WR.prompt_text("lead")
