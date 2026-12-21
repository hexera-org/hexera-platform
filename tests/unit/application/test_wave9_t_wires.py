# Responsibility: Verify wave 9 group T (decisions 1 and 3): Opus's route line is read with no word pattern on its part
#   (application R1: a later message naming another analysis never wipes it, at the stage before the plan step), the
#   unit-assumed note names no internal step (application R10), and the new tripwires at kept entries fire when an
#   Opus part reaches them - the plan-step and revision replies, the worker's notes reading, the card's plan sync, the
#   dispute seed and the shell-or-solid word reader. (A kept part passes them: the suites of each module.)
# Boundaries: real sessions from tests/unit/agents/intake/kept_part (an upload, nothing set: Opus's); stores stubbed.
from __future__ import annotations

import asyncio
import uuid

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.pipeline import opus_run as OR

FEA_LINE = pm.SET_ANALYSES["fea"][2]


def _opus_route_then_other_words() -> list:
    said = pm.with_route_set([{"role": "user", "content": "stress check of this bracket"}], "fea")
    return [*said, {"role": "assistant", "content": "Planning the FEA solid."},
            {"role": "user", "content": "actually can you check the airflow around it"}]


def test_on_opus_s_part_a_later_message_naming_an_analysis_keeps_opus_s_route_line():
    msgs = _opus_route_then_other_words()
    assert pm.opus_route(msgs)[0] == pm.OPUS_FEA
    assert pm.set_analysis_line(msgs, opus=True) == FEA_LINE
    # (off Opus's part the kept route's word rule still reads the later words, as it always did)
    assert pm.set_analysis_line(msgs) == ""
    from meshpipeline.application import geometry_hold as gh
    assert gh.purpose_from(msgs, opus=True).splitlines()[-1] == FEA_LINE


def test_the_naming_queued_before_the_plan_step_on_opus_s_part_carries_opus_s_route(monkeypatch):
    from meshpipeline.agents.intake import message as M
    from meshpipeline.application import geometry_hold as gh
    msgs = _opus_route_then_other_words()
    session = KP.session(messages=msgs)
    assert EC.owns(session)                       # an upload, Opus's route set: Opus's part before its plan step
    queued: list[str] = []
    monkeypatch.setattr(gh, "hold_applies", lambda sid: "queue")
    monkeypatch.setattr(M.uc, "needs_confirmation", lambda locked: False)

    async def interp(*_a, **_k):
        return {}
    monkeypatch.setattr(gh, "interpretation_payload", interp)
    monkeypatch.setattr(gh, "queue_naming", lambda sid, owner, text, interpretation: queued.append(text) or True)
    assert asyncio.run(M._part_check_bookkeeping(None, session, owner_id="alice", organization_id="",
                                                 messages=msgs)) is True
    assert queued and queued[0].splitlines()[-1] == FEA_LINE


def test_the_unit_assumed_note_names_no_internal_step_and_old_notes_still_go():
    from meshpipeline.application import geometry_check as gc
    assert "intake" not in gc.UNIT_ASSUMED_NOTE_END
    assert "until the intake confirms" in gc.UNIT_ASSUMED_NOTE_ENDS
    import inspect
    # (the old ending is only ever matched, never written into a note)
    assert inspect.getsource(gc).count("until the intake confirms") == 1


# ------------------------------------------------------------------------------------- the new tripwires (decision 1)
def _opus_session():
    s = KP.session(messages=[{"role": "user", "content": "how fine will the mesh be at the fillet?"}])
    assert EC.owns(s)
    return s


def test_the_older_plan_step_question_reply_trips_on_an_opus_part():
    from meshpipeline.agents.intake import plan_reply as PR
    with pytest.raises(OR.OpusTripwire, match="plan_reply.answer_question"):
        asyncio.run(PR.answer_question(_opus_session(), None, None, owner_id="alice", session_repo=None,
                                       db_factory=None))
    OR.FIRED.clear()


def test_the_older_revision_reply_trips_on_an_opus_part(monkeypatch):
    from meshpipeline.agents.intake import reply_writer as RW
    row = _opus_session()
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))
    msgs = [{"role": "user", "content": "make it finer at the hole"}]
    assert asyncio.run(RW.revision_reply(msgs, row)) == ""
    assert [w for w, _sid in OR.FIRED] == ["the older revision reply (intake/reply_writer.revision_reply)"]
    OR.FIRED.clear()


def test_the_worker_s_notes_reading_trips_when_the_marker_lags_behind_the_owner(monkeypatch):
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import part_matches as PM
    row = _opus_session()
    monkeypatch.setattr(GC, "read_opus_stage", lambda sid: None)       # the marker says kept ...
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))      # ... the session row says Opus's
    with pytest.raises(OR.OpusTripwire, match="part_matches.run_reading"):
        PM.run_reading(session_id=str(row.id), key="k1")
    OR.FIRED.clear()


def test_the_card_s_plan_sync_trips_when_its_guard_lets_an_opus_part_through(monkeypatch):
    from meshpipeline.application import card_press as CP
    monkeypatch.setattr(CP, "_opus", lambda session: False)             # a guard that lost its way
    with pytest.raises(OR.OpusTripwire, match="card_press.sync_plan"):
        asyncio.run(CP._row(_opus_session()))
    OR.FIRED.clear()


def test_the_dispute_seed_trips_on_opus_s_run():
    from meshpipeline.application import job_service as JS
    state = {"job_id": "j9", "session_id": "s9", "purpose": "structural", "geometry": {"ref": KP.upload_ref()}}
    assert OR.owns(state)

    async def publish(_n):
        return None
    with pytest.raises(OR.OpusTripwire, match="seed_dispute_run"):
        asyncio.run(JS.seed_dispute_run(state, {"of_job_id": ""}, job_id="j9", jlog=None, publish=publish))
    OR.FIRED.clear()


def test_the_shell_or_solid_word_reader_trips_on_an_opus_part(monkeypatch):
    from meshpipeline.application import mesh_as
    row = _opus_session()
    monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))
    with pytest.raises(OR.OpusTripwire, match="mesh_as.read_mesh_as_sync"):
        mesh_as.read_mesh_as_sync("a shell please", session_id=str(uuid.uuid4()))
    OR.FIRED.clear()
