"""CFDREQ-37: the flow conditions the user typed are said back before the plan line - the values the plan really
carries, in a sentence the model writes under a guard, with the code's own sentence when it cannot - the pieces.

(The chat side was the intake's on a 3D flow from a CAD or triangle upload: Opus's from the upload on, which settles
and says the conditions in its own plan (lead decision 10, 20 Dec). Those chat tests went with it.)"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from tests.unit.agents.intake.test_standard_questionnaire import EXTERNAL_DECL

from meshpipeline.agents.intake import conditions_reply as CR
from meshpipeline.agents.intake import flow
from meshpipeline.contracts import flow_conditions as FC

TYPED = "Air at 20 °C, 40 m/s, wall functions is fine."


@pytest.mark.asyncio
async def test_the_model_is_never_waited_on_past_the_time_cap():
    import asyncio

    async def slow(*a, **k):
        await asyncio.sleep(5)
        return "I'm using air at 20 °C, 40 m/s, with wall functions."
    f = _facts(TYPED)
    got = await CR.written(f, ask_fn=slow, timeout_s=0.05)
    assert got["source"] == CR.SOURCE_FALLBACK and got["text"] == f["plain_version_that_is_exactly_right"]


# ------------------------------------------------------------------------------------- the pieces ----

def _facts(said: str, *, speed: str = "40 m/s", wall: str = "functions", accepted: str = "") -> dict:
    msgs = [{"role": "user", "content": "external aero over this car"},
            {"role": "assistant", "content": EXTERNAL_DECL},
            {"role": "assistant", "content": flow.EXTERNAL_LEAD + " I'd go with ..."},
            {"role": "user", "content": said}]
    request = FC.sentence("air at 20 °C", speed, wall, internal=False) + (f" {FC.ACCEPTED_LEAD} {accepted}." if accepted
                                                                         else "")
    f = CR.facts(msgs, request, first_plan=True)
    assert f is not None
    return f


def test_the_values_said_back_are_the_plans_not_the_words():
    # the plan is the truth: words that say 50 m/s beside a plan that carries 40 m/s are told as not taken
    f = _facts("air, 50 m/s", speed="40 m/s")
    assert f["taken"]["speed"] == "40 m/s"
    assert f["not_taken"] == [{"words": "50 m/s", "why": "another speed than the one taken (40 m/s)"}]
    assert CR.check("I'm using air at 20 °C, 40 m/s, with wall functions.", f) != ""
    assert CR.check("I'm using air at 20 °C, 40 m/s, with wall functions. I took 40 m/s, not 50 m/s.", f) == ""


def test_the_plain_sentence_always_passes_its_own_guard():
    for said, kw in ((TYPED, {}), ("air at 35 °C, 25 m/s", {"speed": "25 m/s"}), ("air, 40, wall functions",
                                                                                 {"speed": "10 m/s"}),
                     ("the usual please", {"speed": "10 m/s", "accepted": "the fluid, its speed, the wall treatment"})):
        f = _facts(said, **kw)
        assert CR.check(f["plain_version_that_is_exactly_right"], f) == "", f


def test_words_that_named_nothing_are_said_as_an_ok():
    f = _facts("the usual please", speed="10 m/s", accepted="the fluid, its speed, the wall treatment")
    assert f["from_their_words"] == [] and f["not_taken"] == []
    assert f["plain_version_that_is_exactly_right"] == "I took that as an OK to air at 20 °C, 10 m/s, with wall functions."


def test_the_guard_refuses_a_plan_line_a_rule_id_and_an_exclamation():
    f = _facts(TYPED)
    for bad in ("I'm using air at 20 °C, 40 m/s, with wall functions. Press Proceed when ready.",
                "I'm using air at 20 °C, 40 m/s, with wall functions (CFDREQ-8).",
                "I'm using air at 20 °C, 40 m/s, with wall functions!"):
        assert CR.check(bad, f) != "", bad


@pytest.mark.asyncio
async def test_a_failed_model_gives_the_plain_sentence():
    f = _facts(TYPED)
    got = await CR.written(f, ask_fn=AsyncMock(side_effect=RuntimeError("down")))
    assert got == {"text": "I'm using air at 20 °C, 40 m/s, with wall functions.", "source": CR.SOURCE_FALLBACK,
                   "why": "no answer (RuntimeError)"}


def test_the_prompt_blocks_are_the_plan_steps_voice_and_language():
    names = [b[0] for b in CR.CONDITIONS_REPLY_PROMPT_BLOCKS]
    assert names[0] == "voice" and names[-1] == "language"
    assert "taken" in CR.compose_system()
