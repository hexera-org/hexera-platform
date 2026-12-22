# Responsibility: Lead decisions 1 and 3 (wave 13), "words nobody typed are never the user's words": a press's or the
#   app's text is never kept as the user's answer to Opus's question (engineer_chat.ask -> chat_extras.keep_answer), and
#   the change run of messages sent during the run it changes keeps the run's facts after its own line
#   (fea_engineer.followup_told, used by drive_with).
# Boundaries: the real engineer_chat.ask with its queue faked (enqueue_engineer_talk) and the last turn's pointer read
#   as one that ended on a question.
from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests._geometry_support import source_ref, source_row

from meshpipeline.application import chat_extras as CX
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm

STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="22222222-2222-4222-8222-222222222222")


@pytest.fixture
def asked_on_a_question(monkeypatch):
    """The last turn ended on Opus's question; what keep_answer is handed is recorded."""
    kept: list[tuple[str, str]] = []
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "q1", "status": EC.DONE})
    monkeypatch.setattr(CX, "keep_answer", lambda sid, key, text: kept.append((key, text)) or True)
    from meshpipeline.contracts import geometry_check as CGK
    monkeypatch.setattr(CGK, "enqueue_engineer_talk", lambda **kw: True)
    session = SimpleNamespace(id="44444444-4444-4444-8444-444444444444", owner_id="alice", job_id=None,
                              purpose="structural", dimensionality="3D",
                              messages=pm.with_route_set([{"role": "user", "content": "FEA of this bracket"}], "fea"),
                              geometry_source=source_row(STEP), intake_gate={}, intake_patches=[], user_notes=[])
    return session, kept


def test_a_press_is_never_kept_as_the_users_answer_to_opus_question(asked_on_a_question):
    session, kept = asked_on_a_question
    text = "[They pressed Proceed on a change card put up for this part before you had it; it starts nothing]"
    assert EC.ask(session, owner_id="alice", text=text, pressed=True)
    assert kept == [], "a press's text was kept as the user's answer"


def test_typed_words_still_answer_opus_question_and_the_told_facts_never_do(asked_on_a_question):
    session, kept = asked_on_a_question
    assert EC.ask(session, owner_id="alice", text="yes, 2 mm there", told="[Sent back on the delivered mesh (run x)]")
    assert kept == [("q1", "yes, 2 mm there")]


def test_the_change_run_of_mid_run_messages_keeps_the_runs_facts_after_its_line():
    from meshpipeline.engines import fea_engineer as FE
    facts = FE.named_said([{"name": "fixed_base", "role": "support"}]) + "\n[the part was read again]"
    got = FE.followup_told(facts, back="[a check refused the last mesh]")
    assert got.startswith(FE.FOLLOWUP_TOLD)
    assert "fixed_base" in got and "[the part was read again]" in got and "[a check refused the last mesh]" in got
    assert FE.followup_told("") == FE.FOLLOWUP_TOLD
