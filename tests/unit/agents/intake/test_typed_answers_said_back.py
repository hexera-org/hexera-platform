"""CFDREQ-37 (amended): the pieces of the older intake's "what you typed, said back" - the model writes the sentence
under a guard, a wrong one is refused and the code's sentence said."""
from __future__ import annotations

import pytest

from meshpipeline.agents.intake import step_ack as SA

# ------------------------------------------------------------------------------------ the pieces ----

@pytest.mark.asyncio
async def test_the_model_is_never_waited_on_past_the_time_cap():
    import asyncio

    async def slow(*a, **k):
        await asyncio.sleep(5)
        return "Okay, flow through the part."
    f = SA.facts(SA.FLOW_KIND, words="through it", flow="internal")
    got = await SA.written(f, ask_fn=slow, timeout_s=0.05)
    assert got == {"text": "Okay, flow through the part.", "source": SA.SOURCE_FALLBACK, "why": "no answer (TimeoutError)"}
    assert SA.TIMEOUT_S <= 6.0


def test_every_plain_sentence_passes_its_own_guard():
    for f in (SA.facts(SA.FLOW_KIND, words="x", flow="external"),
              SA.facts(SA.PURPOSE, words="x", route="flow", flow="internal"),
              SA.facts(SA.PURPOSE, words="x", route="fea", analysis="impact", analysis_label="Impact or crash"),
              SA.facts(SA.PURPOSE, words="x", route="electronics"),
              SA.facts(SA.ANALYSIS, words="x", analysis="thermal", analysis_label="Thermal or thermal stress")):
        assert f["plain_version_that_is_exactly_right"] and SA.check(f["plain_version_that_is_exactly_right"], f) == "", f


def test_nothing_taken_says_nothing():
    assert SA.facts(SA.PURPOSE, words="hello")["plain_version_that_is_exactly_right"] == ""


def test_the_prompt_blocks_are_the_plan_steps_voice_and_language():
    names = [b[0] for b in SA.STEP_ACK_PROMPT_BLOCKS]
    assert names[0] == "voice" and names[-1] == "language" and "taken" in SA.compose_system()

