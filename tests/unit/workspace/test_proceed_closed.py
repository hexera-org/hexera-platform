# Responsibility: Verify that a closed Proceed always says why (22 Dec, real Opus on a file that states no unit: "press
#   Proceed to start it" to a user whose Proceed was closed): every reason there is reaches the card, the refusal of a
#   press and Opus, in the turn it plans or answers in, and Opus hears when it opens again; and the check's guess of a
#   unit stands on the card as assumed when it is sure enough, so that Proceed is open and records it.
# Boundaries: the harness is test_card_part's (the real card record, Save, press and route); the page's own words are
#   tests/ui/test_ws_chat_live_card's.
# ruff: noqa: F811 - the fixtures `live`, `route` and `part` are imported from the harness
from __future__ import annotations

import ast
import copy
import inspect
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from meshpipeline.agents.intake import message as msg
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import engineer_followup as FU
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import plan_record as PLAN
from meshpipeline.application import study_lead as LEAD
from meshpipeline.contracts.workspace import LiveCard
from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.part_input import unit_reading
from meshpipeline.engineer.ws_tools import proceed_closed as PC

from .test_card_part import CAR, PIPE, _set, part  # noqa: F401
from .test_live_card_rule import live  # noqa: F401
from .test_study_lead_proceed_route import SID, _study, route  # noqa: F401


def _guess(confidence: str, unit: str = "mm") -> dict:
    """A file that states no unit, with the check's guess of it (its sizes are read in millimetres until one is set)."""
    long = 1.0546 * {"mm": 1.0, "in": 25.4}[unit]
    return {"unit_assumed": True, "unit_inference": {"unit": unit, "confidence": confidence, "longest_m": long,
                                                     "alternative": "m", "alternative_longest_m": 1054.6}}


@pytest.fixture
def turn(part, monkeypatch):
    """The part's card beside a turn of Opus's: `turn.told()` is what the turn is told about Proceed now."""
    @asynccontextmanager
    async def db():
        yield None

    async def row(_db, _sid):
        return part.live.repo.row
    monkeypatch.setattr(FU, "_own_db", db)
    part.live.repo.get_internal = row
    part.live.repo.row.geometry_source_id = "source"
    part.live.repo.row.geometry_interpretation_id = "unit"
    s = SimpleNamespace(session_id=str(SID), s={"facts_said": {}}, t={"mode": "talk"}, role="lead")

    async def told() -> str:
        got = await PC.proceed_fact(s)
        s.s["facts_said"].update({i["key"]: i["text"] for i in got})        # (session._part_news keeps what was said)
        return got[0]["text"] if got else ""
    return SimpleNamespace(part=part, live=part.live, s=s, told=told, patch=monkeypatch)


def _no_unit(turn) -> None:
    turn.part.unit["unit"] = ""
    turn.live.repo.row.geometry_interpretation_id = None


# ------------------------------------------------------------------------------------ every reason, one way to have each
async def _unread(turn):
    await turn.part.up(CAR)
    turn.patch.setattr(EC, "owed", lambda sid: {"key": "k", "status": "thinking", "since": time.time()})
    return CP.OPUS_ANSWERING, ""


async def _older_plan(turn):
    await turn.part.up(CAR)
    CR._write(str(SID), {**CR.front(str(SID)), "form": None})
    return CP.OLDER_PLAN, CP.OPUS_OLDER_PLAN


async def _reading(turn):
    await turn.part.up(CAR)
    turn.patch.setattr(CP, "_reading_marker", lambda sid: {"state": "reading", "since": time.time()})
    return CP.READING_FIRST, CP.OPUS_READING


async def _plan_of_other(turn):
    await turn.part.up(CAR)
    gc.keep_opus_stage(str(SID), {**PLAN.read(str(SID)), "analysis": PLAN.FEA, "flow": ""})
    of = {"had": PLAN.WHAT[PLAN.EXTERNAL], "now": PLAN.WHAT[PLAN.FEA]}
    return CARD.PLAN_OF_OTHER.format(**of), CARD.OPUS_PLAN_OF_OTHER.format(**of)


async def _openings(turn):
    facts = copy.deepcopy(PIPE)
    facts["openings"][1]["role"] = "inlet"
    card = await turn.part.up(facts)
    due = card["missing"].removeprefix("Set ").removesuffix(" here or on the part. Proceed opens then.")
    return CARD.SET_OPENINGS.format(due=due), CARD.OPUS_SET_OPENINGS.format(due=due)


async def _unit(turn):
    _no_unit(turn)
    await turn.part.up({**CAR, **_guess("low")})
    return CARD.SET_UNIT, CP.OPUS_UNIT


async def _run(turn):
    async def going(session, db_factory):
        return True
    await turn.part.up(CAR)
    turn.patch.setattr(CP, "_run_going", going)
    return CP.RUN_GOING, CP.OPUS_RUN_GOING


async def _running_study(turn):
    await turn.part.up(CAR)
    turn.patch.setattr(LEAD, "running_study", lambda sid: "Base size")
    return CP.STUDY_GOING.format(name="Base size"), CP.OPUS_STUDY_GOING.format(name="Base size")


async def _flow(turn):
    await turn.part.up(CAR, lies=())
    what = CARD.and_words(list(CARD.FLOW_WORDS.values()))
    return CARD.SET_FLOW_HERE.format(rows="Up, Direction, On the ground and Far field"), CARD.OPUS_SET_FLOW.format(what=what)


REASONS = {"flow setup": _flow, "unread": _unread, "older plan": _older_plan, "reading": _reading, "plan of other": _plan_of_other,
           "openings": _openings, "unit": _unit, "run": _run, "study": _running_study}


def _held_calls() -> dict[str, ast.Call]:
    """Every reason the code can give: the calls that make one, by their key."""
    out = {}
    for module in (CP, CARD):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "Held":
                out.setdefault(ast.literal_eval(node.args[0]), []).append(node)
    return out


def test_every_reason_there_is_is_tested_here_and_has_words_for_opus():
    calls = _held_calls()
    assert set(calls) == set(REASONS)
    # (the one about the very turn Opus is in, and a kept route's unit, where no Opus is)
    without = {key for key, made in calls.items() if all(len(c.args) < 3 for c in made)}
    assert without == {"unread"}


@pytest.mark.parametrize("key", REASONS)
async def test_a_closed_proceed_says_why_on_the_card_at_the_press_and_to_opus(turn, key):
    page, opus = await REASONS[key](turn)
    card = await turn.live.card()
    LiveCard.model_validate(card)
    assert card["can_approve"] is False and card["missing"] == page, card["missing"]
    with pytest.raises(HTTPException) as no:
        await turn.live.press(card["id"], card["revision"])
    assert no.value.status_code == 409 and turn.live.jobs == []
    assert no.value.detail["message"] == {"unit": CP.UNIT_TO_OPUS, "flow setup": CARD.SET_FLOW.format(
        what=CARD.and_words(list(CARD.FLOW_WORDS.values())))}.get(key, page)
    said = await turn.told()
    if not opus:
        assert said == ""
        return
    assert said.startswith("PROCEED IS CLOSED") and opus in said and "never tells them to press Proceed" in said


async def test_opus_is_told_every_reason_at_once_and_that_proceed_is_open_again(turn):
    _no_unit(turn)
    facts = copy.deepcopy(PIPE)
    facts["openings"][1]["role"] = "inlet"
    card = await turn.part.up({**facts, **_guess("low")})
    said = await turn.told()
    assert CP.OPUS_UNIT in said and "set_stage_openings" in said
    await turn.part.save(card, [_set("part.opening", "outlet", "2")])
    said = await turn.told()
    assert CP.OPUS_UNIT in said and "set_stage_openings" not in said
    turn.part.unit["unit"], turn.live.repo.row.geometry_interpretation_id = "mm", "unit"
    assert await turn.told() == PC.OPEN
    # nothing is said of a Proceed that was never closed, in a run, or to a study's worker
    turn.s.s["facts_said"] = {}
    assert await turn.told() == ""
    _no_unit(turn)
    for t, role in (({"mode": "build"}, "lead"), ({"mode": "talk"}, "worker")):
        turn.s.t, turn.s.role = t, role
        assert await turn.told() == ""


async def test_the_unit_is_told_before_any_card_is_up(turn):
    """The card goes up after the reply: what will keep it closed is told in the very turn that plans it."""
    _no_unit(turn)
    await turn.part.up({**CAR, **_guess("low")})
    CR.withdraw(str(SID))
    assert await turn.live.card() is None
    assert CP.OPUS_UNIT in await turn.told()
    assert PC.proceed_fact in REG._ordered("turn_facts")


# ------------------------------------------------------------------------------------------------- the assumed unit
@pytest.mark.parametrize("confidence", ["high", "medium"])
async def test_a_guess_that_is_sure_enough_stands_as_assumed_and_the_press_records_it(turn, confidence):
    _no_unit(turn)
    card = await turn.part.up({**CAR, **_guess(confidence)})
    LiveCard.model_validate(card)
    unit = next(r for r in card["form"]["settings"] if r["key"] == "part.unit")
    assert (unit["value"], unit["editable"]) == ("mm", True) and unit["assumed"] == "assumed, 1.05 m long", unit
    assert card["can_approve"] and not card["missing"] and await turn.told() == ""
    record: list = []

    async def change(sid, want, **kw):
        assert turn.live.jobs == []                     # (before anything is started)
        record.append((want.value, kw["where"]))
        turn.part.unit["unit"], turn.live.repo.row.geometry_interpretation_id = want.value, "unit"
        return {"change": None}
    turn.patch.setattr(msg, "engineer_unit_change", change)
    turn.patch.setattr(msg, "arm_for_press", _armed(turn))
    await turn.live.press()
    assert record == [("mm", "plan's card")] and len(turn.live.jobs) == 1


def _armed(turn):
    async def arm(*_a, plan=None, **_kw):
        assert plan["record"]["unit"] == "mm"
        return "", turn.live.repo.row
    return arm


async def test_the_assumed_unit_is_changed_on_the_card_like_any_row(turn):
    _no_unit(turn)
    card = await turn.part.up({**CAR, **_guess("high")})
    await turn.part.save(card, [_set("part.unit", "in")])
    assert turn.part.unit["unit"] == "in"
    now = await turn.part.up({**CAR, **_guess("high")})
    unit = next(r for r in now["form"]["settings"] if r["key"] == "part.unit")
    assert unit["value"] == "in" and not unit["assumed"]


async def test_a_unit_that_cannot_be_recorded_starts_nothing(turn):
    _no_unit(turn)
    await turn.part.up({**CAR, **_guess("high")})

    async def change(sid, want, **kw):
        return {"refused": "nothing changed: the check could not be read"}
    turn.patch.setattr(msg, "engineer_unit_change", change)
    with pytest.raises(HTTPException) as no:
        await turn.live.press()
    assert "the check could not be read" in no.value.detail["message"] and turn.live.jobs == []
    assert no.value.detail["card"]["can_approve"]


async def test_a_study_of_a_part_with_no_unit_waits_for_it_too(turn):
    _no_unit(turn)
    await turn.part.up({**CAR, **_guess("low")})
    _study(turn.live, 2, name="Base size")
    card = await turn.live.card()
    assert card["kind"] == "study" and not card["can_approve"] and card["missing"] == CP.UNIT_TO_OPUS
    assert CP.OPUS_UNIT in await turn.told()


@pytest.mark.parametrize("confidence,unit,assumed", [("high", "mm", True), ("medium", "mm", True), ("low", "mm", False),
                                                     ("high", "in", False)])
def test_opus_says_the_guess_whatever_it_is_and_asks_only_when_it_cannot_stand(confidence, unit, assumed):
    """Assumed only when every size is read in it already; a guess of another unit is the user's to confirm."""
    facts = {"scale_to_m": 0.001, "size_mm": [1054.6, 428.8, 343.42], **_guess(confidence, unit)}
    got = unit_reading(facts)
    assert got["assumed"] is assumed and "The file states no unit" in got["say"]
    assert ("ask them to tell you the unit" in got["say"]) is not assumed
    assert ("Proceed takes it" in got["say"]) is assumed
    assert "say" not in unit_reading({**facts, "unit_by_user": "mm"})          # (the user's own is never asked again)
