# Responsibility: Pin wave-6 G (re-audit 5 intake D1-D14): the older intake's fixed lines on the kept routes are plain
#   notices - no "I" / "we" / "our", no "tell me", "say ...", "send it again" - and no flow-conditions question is
#   asked or said back on any route (wave 11, lead decision 1: a 3D flow is Opus's; the 2D case is the intake model's). Every check runs BEFORE the plan step (no intake approval yet), where the card bug hid.
# Boundaries: the lines and the pre-plan readers only; the plan step itself is covered by the approval suites.
from __future__ import annotations

import importlib.util
import re

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import flow, plan_submission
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


# --- D4 / wave 11 D1-D3: no flow-conditions question, no scripted 3D flow plan ---------------------------------------

@pytest.mark.parametrize("kept", [KP.opus_off_2d, lambda m: KP.opus_off(m, "cfd")], ids=["2d", "3d_handed_off"])
def test_a_kept_flow_part_gets_no_scripted_plan_and_no_conditions_question(kept):
    """The stage writes "the fluid flows through it" for a 2D case and for a 3D flow Opus handed off alike. The
    questionnaire owns neither turn (flow.owned): the 2D case is the intake model's own, and a 3D flow is Opus's
    (wave 11, lead decision 1) - the older intake plans no 3D flow and asks no fixed conditions question."""
    case = _flow_case(kept)
    KP.assert_kept(KP.session(messages=case, dimensionality="2D" if kept is KP.opus_off_2d else "3D"))
    assert not flow.owned(case)
    assert flow.turn_mode(case, approval_live=False) == flow.MODE_FREE
    assert flow.return_line(case, approval_live=False) == ""
    turn = plan_submission.ScriptedPlanTurn(exec_state=None, messages=case, model=None, mode=flow.MODE_PLAN)
    assert turn.next_call("") is None                     # nothing to plan: no 3D flow plan is written here
    assert not flow.plan_due(case, approval_live=False)


def test_the_conditions_question_and_its_said_back_sentence_are_gone():
    for name in ("conditions_question", "conditions_due", "conditions_ask_after_plan", "cfd_submission", "cfd_case",
                 "cfd_plan_due", "with_conditions_sentence", "conditions_kept_at_plan", "conditions_changed_at_plan"):
        assert not hasattr(flow, name), name
    assert not hasattr(msg, "_settle_cfd_conditions") and not hasattr(PT, "KEPT_LINE")
    assert importlib.util.find_spec("meshpipeline.agents.intake.conditions_reply") is None


# --- D5: the stored conditions question ----------------------------------------------------------------------------

def test_a_conversation_stored_with_the_conditions_question_still_reads():
    for old in ("For the flow around it, I've assumed air at 20 °C at 10 m/s, with wall functions - OK, or tell me what "
                "to change.", "For the flow through it, I'm using water at 20 °C at 1 m/s at the inlet, with wall "
                "functions - OK, or tell me what to change.",
                "For the flow around it, the plan assumes air at 20 °C at 10 m/s, with wall functions."):
        assert flow.is_conditions_question(old)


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
    for line in (PT.HOLD_LINE, PT.READ_BEFORE_RUN, PT.PICTURE_ONLY, PT.PICTURE_NOTE,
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
    system = "".join(b() for _n, _p, b in PR.PLAN_REPLY_PROMPT_BLOCKS)
    assert "first person (" not in system and "send it again" not in system and "send that again" not in system
    assert "never in the first person" in system
