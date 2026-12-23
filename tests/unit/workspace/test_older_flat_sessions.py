# Responsibility: Verify that a thin sheet, mix or 2D part an older version kept still opens and is planned and started again
#   (Areen, 22 Dec: "thin sheet isn't separate from FEA"): those parts were another intake's then - its own plan, its words'
#   settled shell, its marks on the messages - and are Opus's now. Its card opens and starts nothing old, what it settled
#   reaches no run, and the next plan of Opus's is the card and the run.
# Boundaries: tests/fixtures/older_flat_sessions.json is what the code of #654 itself kept, by its own part check, card and
#   press (each kind before and after its Proceed); the card, the press and the approval record are today's own, over the
#   harness of test_plan_is_the_card.
# ruff: noqa: F811 - the fixtures are imported from the harness
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import geometry_confirmation as CONF
from meshpipeline.contracts.workspace import LiveCard

from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import KIND, WORDS, chat, tube  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

KEPT = json.loads((Path(__file__).parents[2] / "fixtures" / "older_flat_sessions.json").read_text(encoding="utf-8"))
#: what each is planned as now
NOW = {"sheet": "sheet", "mix": "sheet", "2d-stress": "plane", "2d-flow": "flow_2d"}


@pytest.fixture
def older(chat):
    """older(name): the session as that version left it."""
    def put(name):
        was = copy.deepcopy(KEPT[name])
        for k, v in was["row"].items():
            setattr(chat.row, k, v)
        for f, body in was["files"].items():
            gc._store_json(gc.check_object_key(str(SID), f), body)
        assert CR._write(str(SID), was["card"])
        return chat
    return put


@pytest.mark.parametrize("name", list(KEPT))
async def test_it_opens_is_opus_s_and_starts_nothing_old(older, name):
    it = older(name)
    assert EC.owns(it.row)
    card = await it.card()
    CR.said_to_opus(str(SID))
    if card is not None:
        LiveCard.model_validate(card)
    if KEPT[name]["card"]["state"] == CR.APPROVED:
        assert card["state"] == "approved" and card["rows"] == KEPT[name]["card"]["rows"]
        return
    assert card is None or (not card["can_approve"] and card["missing"])
    was = KEPT[name]["card"]
    with pytest.raises(HTTPException):
        await it.live.press(was["id"], was["revision"])
    assert not it.live.jobs


@pytest.mark.parametrize("name", list(KEPT))
async def test_the_next_plan_is_the_card_and_the_run(older, name):
    it = older(name)
    kind = NOW[name.rsplit("-", 1)[0]]
    if it.row.job_id:
        it.row.job_id = None                                     # (that run ended)
    rounds, is_kind = KIND[kind]
    await it.say(WORDS[kind], *rounds())
    card = await it.card()
    is_kind(card)
    payload = await it.press()
    is_kind(card, payload)
    # nothing the older check settled is left for the run to read
    sid = str(SID)
    assert CONF.confirmed_check_said(sid) in ("", []) and "fea_mesh_as" not in payload


async def test_another_kind_can_be_asked_for_too(older):
    """An older sheet part that is now wanted as a solid, and as a flow round it."""
    it = older("sheet-waiting")
    for kind in ("fea", "external"):
        rounds, is_kind = KIND[kind]
        await it.say(WORDS[kind], *rounds())
        is_kind(await it.card())
    is_kind(await it.card(), await it.press())
