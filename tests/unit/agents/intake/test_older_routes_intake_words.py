# Responsibility: Pin wave-6 G (re-audit 5 intake D1-D14): the older intake's fixed lines on the kept routes are plain
#   notices - no "I" / "we" / "our", no "tell me", "say ...", "send it again" - and the flow-conditions question is
#   never asked on a kept 2D case. Every check runs BEFORE the plan step (no intake approval yet), where the card bug hid.
# Boundaries: the lines and the pre-plan readers only; the plan step itself is covered by the approval suites.
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import conditions_reply as CR
from meshpipeline.agents.intake import flow
from meshpipeline.agents.intake import message as msg
from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.agents.intake import reply_writer as RW
from meshpipeline.agents.intake import unit_clarification as uc
from meshpipeline.agents.intake.agent import NO_VISION_LINE
from meshpipeline.agents.intake.brief_reader import NOT_PLACED_WHY, PART_PLACED_WHY
from meshpipeline.application.unit_change import FileUnitKept, UnitChange, UnitFixed
from meshpipeline.contracts.geometry_units import LengthUnit

#: the product speaking as a person, or asking for a typed action (wave 5 decision 1, wave 6 decision 3)
_VOICE = re.compile(r"\b(?:I|I'm|I'll|I've|I'd|me|my|we|our|ours|us)\b|\btell me\b|\bsay (?:it|that|ok|yes)\b|"
                    r"\bsay \"|\bsend (?:it|that) again\b|\bask me\b", re.I)

_DECLARATION = ("GEOMETRY CHECK (confirmed by the user): the file is the fluid volume itself, input_kind fluid-domain; "
                "the fluid flows through it. Openings: inlet_1 (inlet), 40 mm across at (0, 0, 0) mm; outlet_1 "
                "(outlet), 40 mm across at (100, 0, 0) mm. Part size: 100 x 80 x 40 mm.")


def _plain(line: str) -> None:
    assert not _VOICE.search(line), line


def _flow_case(kept):
    """A flow part confirmed on the stage, no plan yet, on the kept route `kept` builds."""
    return [*kept([{"role": "user", "content": "flow through this pipe section"}]),
            {"role": "assistant", "content": _DECLARATION}]


# --- D4: the flow-conditions question on a kept 2D case -------------------------------------------------------------

def test_a_kept_2d_flow_is_never_asked_the_3d_conditions_question():
    """The stage writes the same "the fluid flows through it" declaration for a 2D case, but the questionnaire owns no
    2D turn (flow.owned): the intake's own model proposes the 2D conditions. The fixed 3D question was a second voice."""
    two_d = _flow_case(KP.opus_off_2d)
    assert flow.cfd_declared(two_d) and not flow.owned(two_d)
    assert not flow.conditions_ask_after_plan(two_d) and not flow.conditions_due(two_d)
    # the same part on a kept 3D route still gets it, in plain words
    three_d = _flow_case(lambda m: KP.opus_off(m, "cfd"))
    assert flow.conditions_due(three_d)
    _plain(flow.conditions_question(three_d))


def test_the_pre_plan_turn_asks_nothing_on_a_kept_2d_flow():
    repo = SimpleNamespace(append_message=AsyncMock())
    locked = KP.session(messages=_flow_case(KP.opus_off_2d), dimensionality="2D")
    KP.assert_kept(locked)
    got = asyncio.run(msg._settle_cfd_conditions(SimpleNamespace(session_id=str(locked.id)), None,
                                                messages=list(locked.messages), revision="r1",
                                                session_repo=repo, logger=SimpleNamespace(info=lambda *a, **k: None)))
    assert got is None and repo.append_message.await_count == 0


# --- D5: the conditions question and its said-back sentence --------------------------------------------------------

def test_a_conversation_stored_with_the_first_person_question_still_reads():
    for old in ("For the flow around it, I've assumed air at 20 °C at 10 m/s, with wall functions - OK, or tell me what "
                "to change.", "For the flow through it, I'm using water at 20 °C at 1 m/s at the inlet, with wall "
                "functions - OK, or tell me what to change."):
        assert flow.is_conditions_question(old)
    assert flow.is_conditions_question(flow.conditions_question([]))


@pytest.mark.parametrize("how,their_words", [(CR.EARLIER, "air"), (CR.TYPED, ""), (CR.TYPED, "air, 40 m/s")])
def test_the_conditions_said_back_plainly(how, their_words):
    f = {"how": how, "from_their_words": their_words,
         "taken": {"fluid": "air at 20 °C", "speed": "40 m/s", "wall": "wall functions"},
         "not_taken": [{"words": "40", "why": "another speed"}, {"words": "35 °C", "why": "a temperature"},
                       {"words": "turbulent", "why": "no condition"}]}
    out = CR.plain(f)
    _plain(out)
    assert "40 m/s" in out and "not 40" in out and "isn't used" in out


# --- D2 / D6: the plan line and the pre-plan replies -------------------------------------------------------------

def test_the_plan_line_asks_for_nothing_typed():
    _plain(ap.PROCEED_ASK)
    assert "Proceed" in ap.PROCEED_ASK and ap.ends_with_proceed_ask(ap.PROCEED_ASK)


@pytest.mark.parametrize("last", [ap.PROCEED_ASK, ap.EARLIER_PROCEED_ASK])
def test_a_yes_with_no_plan_is_told_plainly_even_after_the_old_plan_line(last):
    """Before the plan step (no approval): a bare yes after the plan line - as said now, or as a stored conversation
    holds it - gets the plain no-plan notice, never "Tell me what you are meshing, and I'll show the plan"."""
    msgs = [{"role": "user", "content": "mesh this"}, {"role": "assistant", "content": last}]
    got = msg.yes_with_nothing_pending("yes", {}, None, msgs)
    assert got == (msg.NO_PLAN_REPLY, None)
    _plain(msg.NO_PLAN_REPLY)


def test_the_unit_lines_before_the_plan_are_plain():
    _plain(msg.UNIT_CHANGE_FAILED.format(unit="metres"))
    for line in (uc.QUESTION, uc.ON_STAGE, uc.question_for((1040.0, 300.0, 200.0), LengthUnit.metre,
                                                           {"unit": "m", "words": "A car-like body.",
                                                            "confidence": "medium"}),
                 uc.before_run(None, LengthUnit.millimetre), uc.holding(None),
                 uc.holding((1040.0, 300.0, 200.0), LengthUnit.metre)):
        _plain(line)


# --- D12: the unit change's own reply ----------------------------------------------------------------------------

@pytest.mark.parametrize("over", [{}, {"reread": True, "reference_length_m": 0.2}, {"sizes_dropped": True},
                                  {"approval_withdrawn": True}])
def test_a_unit_change_is_said_as_a_plain_notice(over):
    ch = UnitChange(old_unit="mm", new_unit="m", longest_old_m=0.00104, longest_new_m=1.04, **over)
    _plain(ch.reply())
    assert "go on" not in ch.reply()


def test_a_fixed_or_kept_file_unit_is_said_plainly():
    _plain(UnitFixed(LengthUnit.millimetre, "it was converted from ECXML", 0.18).reply())
    _plain(FileUnitKept(LengthUnit.inch, LengthUnit.millimetre, 17.4).reply())
    _plain(FileUnitKept(LengthUnit.inch, LengthUnit.millimetre).reply())


# --- D3 / D7 / D8 / D14: the plan step's said-back lines and the writer's fallbacks ------------------------------

def test_the_fixed_plan_step_lines_are_plain():
    for line in (PT.HOLD_LINE, PT.KEPT_LINE, PT.READ_BEFORE_RUN, PT.PICTURE_ONLY, PT.PICTURE_NOTE,
                 PT.CONFIRM_ON_RESULT, PT.CLICK_IF_ELSEWHERE, PT.READ_FAILED, PT.NOT_READ_MESH, NO_VISION_LINE,
                 RW.CHAT_FALLBACK, RW.RUNNING_FALLBACK, NOT_PLACED_WHY, PART_PLACED_WHY):
        _plain(line)


@pytest.mark.parametrize("what", ["ceiling", "floor", "target"])
def test_a_count_row_is_said_plainly(what):
    _plain(PT.count_line({"count": {"what": what, "typed": "1.5 million", "noun": "elements"}}))


def test_a_place_not_told_apart_or_not_found_is_said_plainly():
    _plain(PT.which_one_line({"which_one": 7, "noun": "fillet"}))
    _plain(PT.none_line({"none_of": "fillet", "found": "10 holes"}))
    _plain(PT.ask_said({"how": "dropped", "why": "two sizes for one face"}))
    _plain(PT.ask_said({"how": "nope", "what": "two rows", "why": "no mesh setting matches it"}))
    _plain(PT.kept_line("y+ of 1 on the walls please"))


def test_a_reply_for_words_with_no_checklist_or_only_a_picture_is_plain():
    _plain(PT.reply_for({"text": "", "attachments": [{"kind": "image", "name": "a.png"}]}, None))
    _plain(PT.reply_for({"text": "", "faces": [{"id": "Face_3", "label": "Face 3"}]}, None))
    _plain(PT.reply_for({"text": "0.5 mm on the lip"}, None))


def test_the_writer_is_never_told_to_speak_in_the_first_person():
    from meshpipeline.agents.intake import plan_reply as PR
    system = PR.compose_system() if hasattr(PR, "compose_system") else "".join(
        b() for _n, _p, b in PR.PLAN_REPLY_PROMPT_BLOCKS)
    assert "first person (" not in system and "send it again" not in system and "send that again" not in system
    assert "never in the first person" in system
