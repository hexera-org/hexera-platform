# Responsibility: Lead decision (wave 13), "words nobody typed are never the user's words", for messages sent while a
#   run goes: a turn nobody typed (a send-back card's press, a turn the app asks itself) that engineer_chat.run_talk
#   keeps as a mid-run note is still kept - the run must see the request - but marked (engineer/record.TOLD) with a
#   "told" chat row, and every reader of mid-run notes gives it to Opus as a fact of the turn: never in the record's
#   said list (the quote and numbers checks, fea_engineer.turn_input's already_said), never as "the user wrote", never
#   quoted back to the user as their message.
# Boundaries: the real run_talk (Opus's own turn stood in), the real record with an in-memory object store, real
#   engineer sessions on a synthetic part with recorded model replies.
# Collaborates with: meshpipeline.application.engineer_chat, meshpipeline.engineer.record,
#   meshpipeline.engineer.session, meshpipeline.application.engineer_followup.
from __future__ import annotations

import asyncio
import json
import time

import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer.recorded import Recorded, checker_passes, reply, session  # noqa: E402
from tests.unit.engineer.test_engineer_review_3 import SID, _a_record, _Store  # noqa: E402

PRESSED = "[They pressed Proceed on the send-back card] make the fillet finer at mark 1"


def _told_note(words=PRESSED, nid="m7", about="fits_plan"):
    """A message nobody typed, as run_talk keeps it (record.TOLD, a "told" chat row) with Opus's answer."""
    from meshpipeline.engineer.record import TOLD
    return {"id": nid, "time": 5.0, "words": words, "picks": [], "pictures": [], "answer": "Kept.", "about": about,
            TOLD: True, "chat": [{"role": "told", "text": words, "time": 5.0},
                                 {"role": "assistant", "text": "Kept.", "time": 5.1}]}


def _wired_talk(tmp_path, monkeypatch, store):
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.engineer import record as REC
    monkeypatch.setattr(rtcfg, "JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setattr(REC, "_store", lambda s=None: store)
    monkeypatch.setattr(EC, "_write_owed", lambda *a, **k: None)
    monkeypatch.setattr(EC, "owed", lambda *a, **k: {})

    async def talk(here, **k):          # (Opus's own turn: what it is told is tested on the session below)
        return "Kept: it goes on the card when this run ends.", "", None, False
    monkeypatch.setattr(EC, "_talk", talk)
    return EC, REC


def test_run_talk_keeps_a_turn_nobody_typed_sent_during_a_run_marked_never_as_the_users_words(tmp_path, monkeypatch):
    store = _Store()
    _a_record(tmp_path, store)
    EC, REC = _wired_talk(tmp_path, monkeypatch, store)
    # the send-back card's press while the run goes (api/v1/simulation._to_opus, pressed=True): its slot says so
    EC._write_slot(SID, "k1", {"since": time.time(), "status": EC.QUEUED, EC.NOBODY_TYPED: True, "job_id": "jobA"})
    EC.run_talk(session_id=SID, owner_id="u1", key="k1", text=PRESSED, running=True, job_id="jobA")
    # and a message the user typed, for contrast
    EC._write_slot(SID, "k2", {"since": time.time(), "status": EC.QUEUED, "job_id": "jobA"})
    EC.run_talk(session_id=SID, owner_id="u1", key="k2", text="and keep the holes as they are", running=True,
                job_id="jobA")
    left = {n["words"]: n for n in REC.read_midrun(SID, tmp_path / "slots", store=store)}
    # STILL KEPT (the run must see the request), but marked, its chat row the app's
    told = left[PRESSED]
    assert told.get(REC.TOLD) is True
    assert [c["role"] for c in told["chat"]] == ["told"], told["chat"]
    typed = left["and keep the holes as they are"]
    assert not typed.get(REC.TOLD) and [c["role"] for c in typed["chat"]] == ["user"]
    # THE RECORD TAKES THEM IN: the typed words join the said list, the told text never does; the mark goes with it
    assert REC.restore(SID, tmp_path / "back", store=store)
    rec = json.loads((tmp_path / "back" / "session.json").read_text())
    assert rec["said"] == ["and keep the holes as they are"], rec["said"]
    kept = {n["words"]: n for n in rec["midrun"]}
    assert kept[PRESSED].get(REC.TOLD) is True and not kept["and keep the holes as they are"].get(REC.TOLD)
    assert not [c for c in rec["chat"] if c["role"] == "user" and c["text"] == PRESSED]
    # ...so a run's turn_input never counts it as words the engineer was given by the user
    from meshpipeline.engines import fea_engineer as FE
    words, _picks = FE.turn_input({"user_notes": [{"text": PRESSED}]}, rec["said"])
    assert words == PRESSED, "the told text was counted among the user's words already said"


def test_the_next_talk_takes_a_told_message_up_as_a_fact_never_as_the_user_writing(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP

    from meshpipeline.engineer import session as S
    eng = Recorded([reply(("reply", {"message": "Noted: I will plan the finer fillet."}))])
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes())
    s.s["midrun"] = [{k: v for k, v in _told_note().items() if k != "chat"}]
    asyncio.run(s.talk("what happens next?"))
    sent = json.dumps(eng.requests[0][0])
    assert json.dumps(S.MIDRUN_TOLD + f'"{PRESSED}"')[1:-1] in sent, "not told as a fact of the turn"
    assert "[The app tells this with their message; they did not type it.]" in sent
    assert "WHILE THE LAST RUN WAS GOING the user wrote" not in sent
    assert s.s["said"] == ["what happens next?"], s.s["said"]
    assert s.s["midrun"][0]["taken"], "taken up once"


def test_a_told_message_taken_into_the_running_build_is_a_fact_and_not_quoted_as_theirs(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP

    from meshpipeline.engineer import record as REC
    from meshpipeline.engineer import session as S
    s = session(tmp_path, SP.two_blocks(tmp_path), Recorded([]), checker_passes())
    s.t = {"mode": "build", "locked": "", "phase": "working", "builds": [], "lines": []}
    s.live = []
    s.inbox = lambda: [_told_note()]
    s.claim_this = lambda nid: True
    assert asyncio.run(s._take_inbox()) == 1
    text = json.dumps(s.live)
    assert S.INBOX_TOLD.strip()[:40] in text and "THE USER WROTE DURING THIS RUN" not in text
    assert PRESSED not in s.s["said"]
    assert s.s["midrun"][0].get(REC.TOLD) is True
    said = [c["text"] for c in s.s["chat"] if c["role"] == "assistant"]
    assert said[-1] == S.INBOX_TOLD_SAID and not [t for t in said if t.startswith("Your message is going")], said
    assert not [c for c in s.s["chat"] if c["role"] == "user"]


def test_the_change_run_for_a_told_message_tells_it_as_a_fact(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP

    from meshpipeline.engineer import session as S
    eng = Recorded([])
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes())
    try:
        asyncio.run(s.turn("", notes=[_told_note()],
                           pressed="The change run for the messages sent during the last run: build them now."))
    except Exception:  # noqa: BLE001 - no model replies after the first request: only what it was given is read
        pass
    sent = json.dumps(eng.requests[0][0])
    assert "[Nobody typed this turn.] The change run for the messages" in sent
    assert json.dumps(S.MIDRUN_TOLD)[1:-1] in sent
    assert "THE USER WROTE THESE DURING THE LAST RUN" not in sent
    assert PRESSED not in s.s["said"]


def test_the_kept_card_and_its_change_run_never_quote_a_told_message_as_theirs():
    from meshpipeline.application import engineer_followup as EF
    typed = {"id": "m1", "words": "finer holes"}
    assert EF.quoted([typed, _told_note()]) == "“finer holes”"
