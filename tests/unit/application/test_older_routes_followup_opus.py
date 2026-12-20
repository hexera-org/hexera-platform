# Responsibility: Verify the follow-ups and the sizing facts Opus is given (wave 2, D2): a message sent during a run that the
#   run did not build is handed to Opus at the job's end - a turn nobody typed, whose reply and plan are the card - never
#   a card of the user's raw words under a title code chose (re-audit end_to_end R5); Opus not reachable then is said
#   plainly, the messages kept; the console waits for that turn's reply; a message kept because Opus was down before
#   the plan step is tried again by the page's poll, never answered "couldn't answer" in between (R15); the gmsh
#   routes tell Opus the volume mesher the build really uses (R11) and every number the sizer chooses of its own,
#   sized on this part (R8).
# Boundaries: the job's row, the session and Opus's queue are stand-ins; the object store is the suite's in-memory one;
#   no gmsh, no model.
# Collaborates with: application/engineer_followup, application/engineer_chat, api/v1/chat, engineer/gmsh_sizes,
#   engineer/routes/gmsh_fea, engineer/routes/gmsh_cfd, engineer/count_estimate.
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.unit.workspace.test_older_routes_chat_opus_turn import _outcome, _turn, part  # noqa: F401

from meshpipeline.agents.intake import message as msg
from meshpipeline.api.v1 import chat
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import engineer_followup as FU
from meshpipeline.engineer import record as REC

SID = "00000000-0000-0000-0000-0000000000d2"


@pytest.fixture(autouse=True)
def _store():
    """The suite's in-memory store, with the real store's create-if-absent (the mid-run slots and claims need it)."""
    from tests.object_store_double import InMemoryObjectStore

    from meshpipeline.contracts import object_storage

    class Store(InMemoryObjectStore):
        def create_object_if_absent(self, *, local_path, object_key, content_type=None):
            if self.exists(object_key=object_key):
                return False
            self.upload_file(local_path=local_path, object_key=object_key)
            return True
    object_storage.set_object_store(Store())


# ------------------------------------------------------------------ 1. the job's end: Opus reads it, Opus's card
def _note(words, nid, about="changes_plan"):
    return {"id": nid, "time": 5.0, "words": words, "picks": [], "pictures": [], "answer": "Kept.", "about": about,
            "chat": [{"role": "user", "text": words, "time": 5.0}]}


def _ended(tmp_path, *notes):
    """A record the run left, with these messages sent after its first build (none taken up)."""
    import json
    run = tmp_path / "run"
    run.mkdir()
    (run / "session.json").write_text(json.dumps({"chat": [], "said": [], "builds": {}, "turns": []}))
    assert REC.save(run, SID)
    for n in notes:
        assert REC.add_midrun(tmp_path, SID, n)


def _job(status="succeeded"):
    from meshpipeline.persistence.models import JobStatus
    return SimpleNamespace(id="jobA", status=getattr(JobStatus, status), owner_id="u1",
                           dispatch_payload={"session_id": SID, "job_id": "jobA", "owner_id": "u1"})


def _wired(monkeypatch, job, *, keys):
    row = SimpleNamespace(id=uuid.UUID(SID), owner_id="u1")
    asked, kept = [], []

    @asynccontextmanager
    async def db():
        yield SimpleNamespace()

    async def get(_db, _id):
        return job

    async def opus_session(_db, _sid):
        return row

    def ask(session, **kw):
        asked.append(kw)
        return keys.pop(0) if keys else ""

    async def keep(_db, sid, owner, text, extra=None):
        kept.append((text, extra))
    monkeypatch.setattr(FU, "_job", get)
    monkeypatch.setattr(FU, "_opus_session", opus_session)
    monkeypatch.setattr(EC, "ask", ask)
    return db, keep, asked, kept


def test_the_runs_leftover_message_goes_to_opus_and_code_puts_up_no_card(tmp_path, monkeypatch):
    _ended(tmp_path, _note("make the holes 1 mm", "m7"))
    db, keep, asked, kept = _wired(monkeypatch, _job(), keys=["kU"])
    got = asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep))
    assert got == {"asked": "kU"}
    # a turn nobody typed, told how the run ended; the messages themselves follow from the record in that turn
    assert asked[0]["kind"] == FU.RUN_ENDED_KIND and "it delivered its mesh" in asked[0]["text"]
    assert "only its Proceed builds it" in asked[0]["text"] and "make the holes" not in asked[0]["text"]
    # NO CODE CARD, NO CANNED LINE: the card is Opus's plan (engineer_chat._plan_card), the words Opus's reply
    assert CR.front(SID) is None and kept == []
    assert FU.asked(SID, "jobA")["key"] == "kU" and FU.asked(SID, "jobA")["notes"] == ["m7"]
    # the messages stay in the record for that turn to take up (engineer.session._midrun_taken_up)
    assert [n["id"] for n in REC.leftovers(SID)] == ["m7"]
    assert REC.settled(SID, "jobA")
    # asked once: the same end looked at again (another worker, the cancel) asks nobody
    assert asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep)) == {} and len(asked) == 1


def test_a_stopped_run_tells_opus_it_was_stopped(tmp_path, monkeypatch):
    _ended(tmp_path, _note("finer fillets", "m8"))
    db, keep, asked, _kept = _wired(monkeypatch, _job("cancelled"), keys=["kS"])
    asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep))
    assert "the user stopped it" in asked[0]["text"] and "the last mesh delivered" in asked[0]["text"]


def test_a_question_left_over_asks_opus_nothing(tmp_path, monkeypatch):
    _ended(tmp_path, _note("how long is left?", "m9", about="question"))
    db, keep, asked, kept = _wired(monkeypatch, _job(), keys=["kQ"])
    assert asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep)) == {}
    assert asked == [] and kept == []


def test_opus_not_reachable_at_the_runs_end_is_said_plainly_and_the_message_kept(tmp_path, monkeypatch):
    _ended(tmp_path, _note("make it 2 mm", "m7"))
    db, keep, asked, kept = _wired(monkeypatch, _job(), keys=["", ""])
    got = asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep))
    assert len(asked) == 2                                              # (asked once more)
    assert got == {"said": FU.OPUS_NOT_ASKED}
    assert kept == [(FU.OPUS_NOT_ASKED, {"followup_of": "jobA", "followup": ["m7"]})]
    assert CR.front(SID) is None                                        # (no code card in Opus's place)
    assert [n["id"] for n in REC.leftovers(SID)] == ["m7"]              # (the next message takes it up)


def test_the_console_waits_for_the_turn_opus_was_asked(monkeypatch):
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k1", "job_id": "jobA", "note": "m7", "status": "done"})
    FU._keep_asked(SID, "jobA", "kU", ["m7"])
    got = asyncio.run(EC.followup(SID, "k1", messages=[], db_factory=None))
    assert got == {"line": "", "reply_key": "kU", "job_id": None, "change_of": None}


# --------------------------------------------- 2. Opus down before the plan step: the page's poll tries again (R15)
async def test_opus_down_before_the_plan_step_keeps_the_message_and_gives_the_page_its_key(part):  # noqa: F811
    part.keys = ["", ""]
    part.outcome = _outcome()
    got = await _turn(part, "Mesh it for FEA")
    assert got.reply == EC.OPUS_DOWN and part.said == [EC.OPUS_DOWN]
    # the page shows the line and polls the kept message: each poll sends it to Opus again
    assert got.engineer_reply == "k-held" and got.reply_later is True


def _held_session():
    return SimpleNamespace(id=uuid.UUID(SID), owner_id="alice", job_id=None, geometry_source=None)


async def test_a_message_kept_while_opus_was_down_is_tried_again_until_it_goes(monkeypatch):
    # before the plan step: no plan, no card; the first turn could not be queued and its slot says failed
    EC._write_owed(SID, {"key": "k0", "status": "failed", "reply": EC.NO_ANSWER, "since": 1.0})
    key = EC.hold(SID, text="Mesh it for FEA", down=True)
    assert key
    got = await EC.collect(SID, key, session_repo=None, db_factory=None)
    assert got == {"status": "thinking", "doing": EC.DOWN_WORDS}

    tries = []

    def ask(session, **kw):
        tries.append(kw)
        if len(tries) == 1:
            EC._write_owed(SID, {"key": kw["key"], "status": "failed", "reply": EC.NO_ANSWER})   # (_not_queued)
            return ""
        return kw["key"]

    async def take(session_id, **kw):
        return EC.take_waiting(str(session_id))

    class Repo:
        async def get_for_owner(self, db, sid, owner, organization_id=None):
            return _held_session()

    @asynccontextmanager
    async def db():
        yield SimpleNamespace()
    monkeypatch.setattr(EC, "ask", ask)
    monkeypatch.setattr(EC, "owns", lambda row: True)
    monkeypatch.setattr(msg, "take_waiting_message", take)
    monkeypatch.setattr(chat, "get_db", db)
    monkeypatch.setattr(chat, "_after_reply", AsyncMock(return_value={}))
    # the page's poll: Opus still down - the message waits again, never "couldn't answer"
    await chat._send_waiting(uuid.UUID(SID), Repo(), "alice")
    assert len(tries) == 1 and tries[0]["text"] == "Mesh it for FEA" and tries[0]["key"] == key
    got = await EC.collect(SID, key, session_repo=None, db_factory=None)
    assert got == {"status": "thinking", "doing": EC.DOWN_WORDS}
    assert EC.owed(SID)["key"] == "k0"                                   # (the slot as it was before the try)
    # the next poll: Opus answers now - the same message, the same key, once
    await chat._send_waiting(uuid.UUID(SID), Repo(), "alice")
    assert len(tries) == 2 and tries[1]["key"] == key
    await chat._send_waiting(uuid.UUID(SID), Repo(), "alice")
    assert len(tries) == 2


def test_a_second_message_while_opus_is_down_keeps_the_first():
    EC._write_owed(SID, {"key": "k0", "status": "failed"})
    EC.hold(SID, text="first", down=True)
    EC._write_owed(SID, {"key": "k1", "status": "failed"})
    EC.hold(SID, text="second", down=True)
    assert [r["text"] for r in EC.waiting(SID)["rows"]] == ["first", "second"]


# ----------------------------------------------------------- 3. what Opus is told of the gmsh routes (R8, R11)
def test_the_fea_route_says_the_volume_mesher_the_build_uses():
    from meshpipeline.engineer.routes import gmsh_fea as GF
    d = GF.GmshFea.defaults(None, SimpleNamespace(diag=200.0))
    assert d["volume_mesher"]["value"] == GF.DEFAULT_VOLUME_MESHER == "delaunay"
    assert GF.VOLUME_MESHERS[GF.DEFAULT_VOLUME_MESHER] == 1               # (gmsh's Delaunay, Mesh.Algorithm3D=1)
    src = (__import__("pathlib").Path(GF.__file__)).read_text(encoding="utf-8")
    assert 'setNumber("Mesh.Algorithm3D", 1)' not in src                 # (the build reads the same constant)


def test_every_number_the_sizer_chooses_is_told_sized_on_this_part():
    from meshpipeline.engineer import gmsh_sizes as GS
    from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    for d in (GmshFea.defaults(None, SimpleNamespace(diag=200.0)), GmshCfd.defaults(None, SimpleNamespace(diag=200.0))):
        auto = d["automatic_refinement"]
        assert auto["finest_share_of_part_size"] == GS.AUTO_FLOOR_SHARE
        assert auto["skips_face_at_share_of_size_around"] == GS.AUTO_SKIP_SHARE
        assert auto["points_per_circle"] == GS.POINTS_PER_CIRCLE
        assert d["growth"]["rate"] == GS.DEFAULT_GROWTH and "set_growth" in d["growth"]["words"]
        assert d["base_size"]["value_mm"] == 200.0 / GS.BASE_DIVISIONS and "20 mm here" in d["base_size"]["words"]
    # the CFD route is not told the FEA route's element order, and is told its own far field and layers
    cfd = GmshCfd.defaults(None, SimpleNamespace(diag=200.0))
    assert "element_order" not in cfd and cfd["far_field"]["upstream_body_lengths"] == 3.0
    assert cfd["layers"]["growth"] == 1.2 and cfd["layers"]["count"] == 0


def test_the_sizer_and_the_count_estimate_use_the_numbers_told():
    from meshpipeline.engineer import count_estimate as CE
    from meshpipeline.engineer import gmsh_sizes as GS
    sizer = GS.Sizer.__new__(GS.Sizer)
    sizer.base, sizer.face, sizer.edge, sizer.scene = {}, {}, {}, {"diag_mm": 300.0}
    assert sizer._owner_base() == GS.unset_base_mm(300.0) == 30.0
    facts = {"diag_mm": 300.0, "parts": [{"id": "P1", "volume_mm3": 1.0e6}], "faces": []}
    assert abs(CE.density(facts, []) - 1.0e6 / 30.0 ** 3) < 1e-6
