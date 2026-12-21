"""CFDREQ-37 (amended): what the user typed is said back with the values the application stored.

- a typed FEA analysis is said back in one short sentence before the plan's line, on the kept FEA shell route (the
  intake's rules answer only there: on a CAD upload Opus reads every word of an FEA solid or a flow, lead decision 10);
- the model writes the sentence under a guard; a wrong one is refused and the code's sentence said; a click on one
  of our buttons adds nothing.
(The flow conditions, through-or-around and purpose said back on a CAD upload were the intake's on 3D flow parts and
before any route - Opus's from the upload on; their sentence pieces keep the unit tests below.)"""
from __future__ import annotations

import pytest
from tests.unit.agents.intake import flow_steps as FS
from tests.unit.agents.intake.test_standard_questionnaire import (
    EXTERNAL_DECL,
    SHELL,
    SHELL_DECL,
    _run,
)

import meshpipeline.agents.intake.approval as ap
from meshpipeline.agents.intake import flow, plan_submission
from meshpipeline.agents.intake import step_ack as SA
from meshpipeline.contracts import flow_conditions as FC


def _last(world) -> str:
    return str(world.session.messages[-1]["content"])


def _model_says(monkeypatch, text: str) -> list:
    """The step-ack call answered by a stand-in that says `text` (the calls are recorded)."""
    calls: list = []

    async def _ask(messages, *, job_id, user_id):
        calls.append(messages)
        return text
    monkeypatch.setattr(SA, "_ask", _ask)
    return calls


# ------------------------------------------------------------------ 1. conditions at the plan card ----

def test_a_summary_redone_with_the_old_sentence_takes_the_typed_value():
    msgs = [{"role": "user", "content": "external aero over this car"}, {"role": "assistant", "content": EXTERNAL_DECL},
            {"role": "assistant", "content": flow.conditions_question([])},
            {"role": "user", "content": "OK"}, {"role": "user", "content": "make it 50 m/s"}]
    old = ("External flow around the car. " + FC.sentence("air at 20 °C", "10 m/s", "functions", internal=False)
           + f" {FC.ACCEPTED_LEAD} the fluid, its speed, the wall treatment. The user's own words are kept.")
    args = plan_submission.with_conditions_sentence(msgs, {"request_txt": old, "patches": []})
    got = FC.read(args["request_txt"])
    assert got["speed_words"] == "50 m/s" and args["request_txt"].count("Fluid: ") == 1
    assert FC.accepted(args["request_txt"]) == {"the fluid", "the wall treatment"}
    assert "The user's own words are kept." in args["request_txt"]


def test_the_conditions_sentence_is_taken_out_whole():
    s = FC.sentence("oil", "2.5 m/s", "functions", internal=True)
    text = f"Internal flow. {s} {FC.ACCEPTED_LEAD} the wall treatment. Openings: a, b."
    assert FC.without(text) == "Internal flow. Openings: a, b."


# ------------------------------------------------------------------------------ the analysis ----

@pytest.mark.asyncio
async def test_a_typed_analysis_is_said_back_before_the_plan_line(monkeypatch):
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL),
                                     ("say", "a modal one please")], kept="shell")
    assert "vibration (modal) analysis" in world.session.request_txt
    # RENDER FIRST: the analysis is typed at the plan (nothing asked it) - the plan changes and says so
    assert _last(world).endswith("\n\nOkay, a vibration (modal) analysis.\n\n" + ap.PROCEED_ASK)
    assert FS.steps(world.session.messages)[-1] == FS.PLAN


@pytest.mark.asyncio
async def test_an_analysis_buttons_words_stay_the_plan_line(monkeypatch):
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL),
                                     ("say", "Vibration (modal)")], kept="shell")
    assert _last(world).endswith(ap.PROCEED_ASK) and "Okay" not in _last(world)


@pytest.mark.asyncio
async def test_a_wrong_analysis_sentence_is_refused(monkeypatch):
    _model_says(monkeypatch, "Sure, a buckling analysis.")
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL),
                                     ("say", "a modal one please")], kept="shell")
    assert _last(world).endswith("\n\nOkay, a vibration (modal) analysis.\n\n" + ap.PROCEED_ASK)


@pytest.mark.asyncio
async def test_a_good_analysis_sentence_is_said(monkeypatch):
    _model_says(monkeypatch, "Sure, a modal analysis then.")
    world = await _run(monkeypatch, [("say", SHELL), ("stage", SHELL_DECL),
                                     ("say", "a modal one please")], kept="shell")
    assert _last(world).endswith("\n\nSure, a modal analysis then.\n\n" + ap.PROCEED_ASK)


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

