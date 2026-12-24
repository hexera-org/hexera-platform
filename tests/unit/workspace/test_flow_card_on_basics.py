# Responsibility: Verify A FLOW CARD MADE ON THE PART'S BASICS IS THAT FLOW CARD WHEN THE REST IS MEASURED: its kind, its
#   rows, its openings and their values stand, and Proceed gives the run that flow plan - whatever the part check guessed.
# Boundaries: the real reader in its two stages (engineer_part._read_and_keep), the turns that take them, the card's routes
#   and the press; test_plan_is_the_card's conversation stands in for the page and the model.
# ruff: noqa: F811 - the fixtures are imported from the harness
from __future__ import annotations

import shutil

import pytest

from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import engineer_part as EP
from meshpipeline.contracts.object_storage import get_object_store
from meshpipeline.engineer import kept_reading as KEPT

from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import KIND, WORDS, _facts, _plan, chat, tube  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401


@pytest.fixture
def stages(chat, tmp_path, monkeypatch):
    """The tube read as the worker reads it, handed to the chat one stage at a time: at("basics"), at("done")."""
    kept: dict = {}

    def basics(folder, read):
        shutil.copytree(folder, tmp_path / "basics")
        kept["waiting"] = list(read.get("waiting") or [])
    (tmp_path / "read").mkdir()
    end, _loaded = EP._read_and_keep(get_object_store(), str(SID), "alice", None, tmp_path / "read", basics=basics,
                                     step=lambda words: None)
    assert end["state"] == "done" and kept["waiting"], (end, kept)
    assert KEPT.fetch(get_object_store(), str(SID), tmp_path / "all")

    def at(stage):
        def take(here, *_a, **_k):
            shutil.rmtree(here / "scene", ignore_errors=True)
            shutil.copytree(tmp_path / "basics" if stage == "basics" else tmp_path / "all" / "scene", here / "scene")
            return {"state": "done"} if stage == "done" else {"state": "running", "basics": True, "waiting": kept["waiting"]}
        monkeypatch.setattr(EP, "take_reading", take)
    return at


def _set(card):
    return [(r["key"], r.get("where"), r["value"]) for r in card["form"]["settings"]]


@pytest.mark.parametrize("guess", ["external", "internal"])
@pytest.mark.parametrize("said", ["external", "internal", "fea"])
async def test_the_rest_of_the_facts_leaves_the_kind_of_card_and_its_rows(chat, stages, tmp_path, monkeypatch, said, guess):
    chat.check(_facts(guess))
    rounds, is_kind = KIND[said]
    stages("basics")
    await chat.say(WORDS[said], *rounds())
    first = await chat.card()
    is_kind(first)
    stages("done")
    purpose, flow = EC._route_now(str(SID), EC.purpose_of(chat.row), EC.flow_of(chat.row) or None)
    took, real = [], EC._facts_on_card
    monkeypatch.setattr(EC, "_facts_on_card", lambda sid, session: (took.append(session.purpose), real(sid, session)))
    chat.model.rounds = [_plan(first["form"]["goal"]["text"])]
    await EC._talk(tmp_path / "chat", session_id=str(SID), owner_id="alice", text="", faces=[], source=None, purpose=purpose,
                   flow=flow, nobody_typed=True, again=True, seen={})
    assert took == ["fea" if said == "fea" else "cfd"], "the later facts were taken in as another analysis"
    now = await chat.card()
    is_kind(now)
    assert now["id"] == first["id"] and CR.front(str(SID))["state"] == CR.WAITING
    assert _set(now) == _set(first) and now["form"]["goal"] == first["form"]["goal"]
    is_kind(now, await chat.press())
