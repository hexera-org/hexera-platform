# Responsibility: Verify the part check's rerun (geometry_hold.run_check_again) hands the naming the route Opus set on
#   Opus's part - read with no word pattern - so a later message naming another analysis never takes Opus's route line
#   away (re-audit 10 application_a R1, wave 11); the kept route still reads its words.
# Boundaries: the store and the worker queue stood in for; the ownership check is the real one.
from __future__ import annotations

import pytest
from tests.unit.agents.intake import kept_part

from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check

FEA_LINE = pm.SET_ANALYSES["fea"][2]


@pytest.fixture
def queued(monkeypatch):
    got: list = []
    monkeypatch.setattr(gc, "naming_requested", lambda sid: {"purpose_text": ""})     # Opus's naming stored no words
    monkeypatch.setattr(gc, "run_again", lambda sid, owner, step, **k: got.append(k["purpose_text"]) or True)
    return got


def _talk(opus: bool) -> list:
    said = pm.with_route_set([{"role": "user", "content": "stress analysis of this bracket"}], "fea", opus=opus)
    return [*said, {"role": "assistant", "content": "Noted."},
            {"role": "user", "content": "actually it is CFD, air flowing through it"}]


@pytest.mark.asyncio
async def test_on_opus_s_part_the_rerun_keeps_the_route_opus_set(monkeypatch, queued):
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    session = kept_part.session(messages=_talk(opus=True), geometry_interpretation_id=None)
    assert EC.owns(session)
    assert await gh.run_check_again(None, session, str(session.id), "alice", "", gc.RETRY_NAMING, auto=False)
    assert queued and queued[0].endswith(FEA_LINE)


@pytest.mark.asyncio
async def test_on_the_kept_route_the_rerun_still_reads_its_words(monkeypatch, queued):
    kept_part.settle_a_shell(monkeypatch)
    said = kept_part.opus_off([{"role": "user", "content": "FEA of this sheet bracket as a shell"}])
    session = kept_part.session(messages=[*said, {"role": "assistant", "content": "Noted."},
                                          {"role": "user", "content": "thickness 2 mm"}],
                                geometry_interpretation_id=None)
    kept_part.assert_kept(session)
    assert await gh.run_check_again(None, session, str(session.id), "alice", "", gc.RETRY_NAMING, auto=False)
    assert queued == [gh.purpose_from(session.messages)]       # (the kept naming's words, as before)
