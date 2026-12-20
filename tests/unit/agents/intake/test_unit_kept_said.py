"""UNIT-6: "Units are mm" typed on a file that states inches re-reads nothing, and its one sentence with both sizes is
said on that turn - as the geometry hold's note while the part is being checked (the hold used to swallow it), or
alone when the message only states the unit.
The part is a kept route's by the real ownership check (re-audit 3 tests ROUTE 4; wave 3 decision 10): a STEP upload of a
2D section whose flow is written. On a part Opus owns the unit is Opus's set_unit and this rule never reads its words."""
from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import message as M
from meshpipeline.application import unit_change as uch
from meshpipeline.contracts.geometry_units import LengthUnit


def _inbound(text):
    return SimpleNamespace(content=text, owner_id="o", organization_id="", session_id="s1")


def _locked():
    row = KP.session(purpose="external_cfd", dimensionality="2D")
    KP.assert_kept(row)
    return row


def _wire(monkeypatch, hold):
    async def _kept(*a, **k):
        raise uch.FileUnitKept(LengthUnit.inch, LengthUnit.millimetre, 17.4)
    monkeypatch.setattr(uch, "change_unit", _kept)
    seen = {}

    async def _hold(*a, note="", **k):
        seen["note"] = note
        return hold
    monkeypatch.setattr(M, "_settle_geometry_hold", _hold)
    monkeypatch.setattr(M.uc, "needs_confirmation", lambda locked: False)
    repo = SimpleNamespace(set_intake_gate=AsyncMock(), append_message=AsyncMock())
    return repo, seen


@pytest.mark.asyncio
async def test_the_kept_unit_sentence_rides_on_the_geometry_hold(monkeypatch):
    hold = object()
    repo, seen = _wire(monkeypatch, hold)
    text = "2D CFD mesh for external air flow around this blade section. Units are mm."
    out = await M._settle_unit_change(_inbound(text), None, locked=_locked(), messages=[], revision="r",
                                      session_repo=repo, logger=logging.getLogger("t"))
    assert out is hold
    assert seen["note"].startswith("Your file states its unit as inches") and "The file's inches is kept" in seen["note"]
    gate = repo.set_intake_gate.await_args.args[2]
    assert gate["unit_said"] == {"unit": "mm", "file_unit": "in", "rule": "UNIT-6"}


@pytest.mark.asyncio
async def test_without_a_hold_the_sentence_is_the_reply(monkeypatch):
    repo, _ = _wire(monkeypatch, None)
    out = await M._settle_unit_change(_inbound("units are mm"), None, locked=_locked(), messages=[], revision="r",
                                      session_repo=repo, logger=logging.getLogger("t"))
    assert out.reply.startswith("Your file states its unit as inches")
    repo.append_message.assert_awaited()
