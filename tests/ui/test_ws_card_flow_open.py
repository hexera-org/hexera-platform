# Responsibility: Verify the shipped page with the server's own answer for a flow round a part (af2b, 24 Dec): a card on which up,
#   the direction, the ground or the far field is not set comes with Proceed closed and its line says which of them; what Opus
#   sets opens it; the same reason on two rows is said once, and again where the first row is the user's now.
# Boundaries: the card is made by the server's own code (test_card_part's `part`: the real card record over the memory store) and
#   handed to the page as the push does; nothing of it is written by hand here.
# ruff: noqa: F811 - the fixtures are imported from their harnesses
from __future__ import annotations

import asyncio

import pytest
from conftest import assert_clean
from test_ws_chat_live_card import _pick, _push, chat  # noqa: F401
from tests.unit.workspace.conftest import fake_ledger, fake_session  # noqa: F401
from tests.unit.workspace.test_card_part import CAR, LIES, SEEN, live, part, route  # noqa: F401

from meshpipeline.application import card_part as CARD

pytestmark = pytest.mark.ui

OPENS = "Only Proceed starts the mesh."
SAID = """[...document.querySelectorAll('#live-card .lc-because')].filter((e) => e.checkVisibility()).map((e) => e.textContent.trim())"""


@pytest.fixture(autouse=True)
def store(monkeypatch):
    """The part's record is kept in memory (the page itself is answered by the harness)."""
    from tests.object_store_double import InMemoryObjectStore

    from meshpipeline.contracts import object_storage
    monkeypatch.setattr(object_storage, "_store", InMemoryObjectStore())


@pytest.mark.parametrize("lies,open_", [((), "Up, Direction, On the ground and Far field"), (LIES[:2], "Far field"),
                                        (LIES[1:], "Direction"), (LIES[::2], "Up and On the ground")],
                         ids=["nothing set", "no far field", "no direction", "no up"])
def test_the_server_s_card_with_the_flow_open_closes_proceed_and_says_what_is_missing(chat, part, lies, open_):
    card = asyncio.run(part.up(CAR, lies=lies))
    got = _push(chat, card)
    assert got["mode"] == "card" and got["off"] and got["word"] == "Waits for you", got
    assert got["foot"] == CARD.SET_FLOW_HERE.format(rows=open_), got
    # (the page closes it by itself too, whatever else the card says)
    got = _push(chat, {**card, "revision": card["revision"] + 1, "can_approve": True, "missing": "", "missing_row": None})
    assert got["off"] and got["word"] == "Waits for you" and got["foot"].startswith("Not set yet: "), got
    got = _push(chat, asyncio.run(part.up(CAR)))
    assert not got["off"] and got["foot"] == OPENS, got
    assert_clean(chat, "the server's card with the flow open")


def test_the_same_reason_on_two_rows_is_said_once(chat, part):
    _push(chat, asyncio.run(part.up(CAR)))
    why = SEEN["why"][0].upper() + SEEN["why"][1:]
    assert chat.evaluate(SAID) == [why]
    # (the row it stands under is the user's now: the next one with that reason says it)
    _pick(chat, '#live-card [data-pick="part.up"]', "+y")
    assert chat.evaluate(SAID) == [why]


def test_a_row_to_check_says_its_own_reason_beside_the_others(chat, part):
    unsure = [{**c, "sources": {k: {**SEEN, "why": "the feet are at -z", "sure": False} for k in c["sources"]}} if c["op"] == "ground" else c
              for c in LIES]
    _push(chat, asyncio.run(part.up(CAR, lies=unsure)))
    assert chat.evaluate(SAID) == ["Please check. The feet are at -z", "The nose is at -x and the feet are at -z"]
