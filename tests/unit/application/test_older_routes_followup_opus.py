# Responsibility: Verify the follow-ups and the sizing facts Opus is given (wave 2, D2): a message sent during a run that the
#   run did not build is handed to Opus at the job's end - a turn nobody typed, whose reply and plan are the card - never
#   a card of the user's raw words under a title code chose (re-audit end_to_end R5); Opus not reachable then is said
#   plainly, the messages kept; the console waits for that turn's reply; the gmsh routes tell Opus the volume mesher the build really uses (R11) and every number the sizer chooses of its own,
#   sized on this part (R8).
# Boundaries: the job's row, the session and Opus's queue are stand-ins; the object store is the suite's in-memory one;
#   no gmsh, no model.
# Collaborates with: application/engineer_followup, application/engineer_chat, api/v1/chat, engineer/gmsh_sizes,
#   engineer/routes/gmsh_fea.
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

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


def _opus_row():
    """The job's session as the run left it: its upload, an external flow Opus set and planned (its approval on the
    gate), the job on it - the real engineer_chat.owns says Opus's part (at the plan step or after a run: applies)."""
    from tests.unit.agents.intake import kept_part

    from meshpipeline.application import purpose_map as pm
    row = kept_part.session(sid=uuid.UUID(SID), owner_id="u1", job_id="jobA", purpose="external_cfd",
                            dimensionality="3D",
                            messages=pm.with_route_set([{"role": "user", "content": "air round this car"}],
                                                       "external_cfd"),
                            intake_gate={"approval": {"payload": {"mesh_engine": "gmsh"}}})
    assert EC.owns(row) and EC.applies(row)
    return row


def _wired(monkeypatch, job, *, keys):
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    row = _opus_row()
    asked, kept = [], []

    @asynccontextmanager
    async def db():
        yield SimpleNamespace()

    async def get(_db, _id):
        return job

    async def get_internal(_self, _db, sid):
        return row if sid == row.id else None

    def ask(session, **kw):
        asked.append(kw)
        return keys.pop(0) if keys else ""

    async def keep(_db, sid, owner, text, extra=None):
        kept.append((text, extra))
    monkeypatch.setattr(FU, "_job", get)
    monkeypatch.setattr(SessionRepository, "get_internal", get_internal)   # the real FU._opus_session reads owns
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
    # (message k1's own reply slot: sent during run jobA, kept there as note m7)
    monkeypatch.setattr(EC, "slot", lambda sid, key: {"key": "k1", "job_id": "jobA", "note": "m7", "status": "done"}
                        if key == "k1" else None)
    FU._keep_asked(SID, "jobA", "kU", ["m7"])
    got = asyncio.run(EC.followup(SID, "k1", messages=[], db_factory=None))
    assert got == {"line": "", "reply_key": "kU", "job_id": None, "change_of": None}


# ----------------------------------------------------------- 2. what Opus is told of the gmsh routes (R8, R11)
def test_the_fea_route_says_the_volume_mesher_the_build_uses():
    from meshpipeline.engineer.routes import gmsh_fea as GF
    d = GF.GmshFea.defaults(None, SimpleNamespace(diag=200.0))
    # (none set: the measured table's pick for this kind of part - HXT where its quality held, 21 Dec - and gmsh's
    # Delaunay only when the table cannot say)
    assert d["volume_mesher"]["value"] == GF.default_mesher(None) == "hxt"
    assert GF.DEFAULT_VOLUME_MESHER == "delaunay" and GF.VOLUME_MESHERS[GF.DEFAULT_VOLUME_MESHER] == 1
    src = (__import__("pathlib").Path(GF.__file__)).read_text(encoding="utf-8")
    assert 'setNumber("Mesh.Algorithm3D", 1)' not in src                 # (the build reads the same constant)


def test_every_number_the_sizer_chooses_is_told_sized_on_this_part():
    from meshpipeline.engineer import gmsh_sizes as GS
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    for d in (GmshFea.defaults(None, SimpleNamespace(diag=200.0)),):
        auto = d["automatic_refinement"]
        assert auto["finest_share_of_part_size"] == GS.AUTO_FLOOR_SHARE
        assert auto["skips_face_at_share_of_size_around"] == GS.AUTO_SKIP_SHARE
        assert auto["points_per_circle"] == GS.POINTS_PER_CIRCLE
        assert d["growth"]["rate"] == GS.DEFAULT_GROWTH and "set_growth" in d["growth"]["words"]
        assert d["base_size"]["value_mm"] == 200.0 / GS.BASE_DIVISIONS and "20 mm here" in d["base_size"]["words"]


def test_the_sizer_uses_the_numbers_told():
    from meshpipeline.engineer import gmsh_sizes as GS
    sizer = GS.Sizer.__new__(GS.Sizer)
    sizer.base, sizer.face, sizer.edge, sizer.scene = {}, {}, {}, {"diag_mm": 300.0}
    assert sizer._owner_base() == GS.unset_base_mm(300.0) == 30.0


# ------------------------------------------- wave 9 (application R2): a session row gone reads the run's own owner
def _gone_row(monkeypatch, job):
    db, keep, asked, kept = _wired(monkeypatch, job, keys=["kG"])

    async def none(_db, _sid):
        return None
    monkeypatch.setattr(FU, "_opus_session", none)
    monkeypatch.setattr(FU, "_session_row", none)
    return db, keep, asked, kept


def test_a_run_whose_session_row_is_gone_and_whose_kind_is_opus_s_gets_no_kept_card(tmp_path, monkeypatch):
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.pipeline import opus_run as OR
    _ended(tmp_path, _note("make the holes 1 mm", "m7"))
    job = _job()
    # the run's own payload: its upload, no purpose written - Opus's (wave 9 decision 3: unknown is Opus's)
    job.dispatch_payload = {**job.dispatch_payload, "geometry": {"ref": KP.upload_ref()}}
    assert OR.owns(job.dispatch_payload)
    db, keep, asked, kept = _gone_row(monkeypatch, job)
    assert asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep)) == {}
    assert asked == [] and kept == [] and CR.front(SID) is None       # no kept card, no canned line
    assert [n["id"] for n in REC.leftovers(SID)] == ["m7"]             # the message stays in the record


def test_a_kept_run_whose_session_row_is_gone_still_puts_its_card_up(tmp_path, monkeypatch):
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.pipeline import opus_run as OR
    _ended(tmp_path, _note("finer at the rim", "m8"))
    job = _job()
    job.dispatch_payload = {**job.dispatch_payload, "geometry": {"ref": KP.upload_ref()},
                            "purpose": "structural", "fea_mesh_as": "shell"}
    assert not OR.owns(job.dispatch_payload)
    db, keep, asked, kept = _gone_row(monkeypatch, job)
    got = asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep))
    assert got.get("card") is True and asked == [] and len(kept) == 1
    assert OR.FIRED == []


def test_a_run_recorded_as_opus_s_goes_to_opus_though_the_session_now_reads_kept(tmp_path, monkeypatch):
    """application_a R2 (wave 11, lead decision 2): the part moved to a kept route after Opus's run started (no shell
    hand-off); the run's own owner is Opus, so its leftover messages go to Opus - no older fixed-line card, no
    start_change - as api/v1/simulation._to_opus decides a send-back."""
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    from meshpipeline.pipeline import opus_run as OR
    _ended(tmp_path, _note("make the holes 1 mm", "m9"))
    job = _job()
    job.dispatch_payload = {**job.dispatch_payload, "geometry": {"ref": KP.upload_ref()},
                            OR.RUN_OWNER: OR.OWNER_OPUS}
    assert OR.owns(job.dispatch_payload)
    db, keep, asked, kept = _wired(monkeypatch, job, keys=["kR"])
    KP.settle_a_shell(monkeypatch)                 # the stage settled a shell since: the row now reads kept
    row = KP.session(sid=uuid.UUID(SID), owner_id="u1", job_id=None,
                     messages=KP.opus_off([{"role": "user", "content": "FEA of this sheet bracket as a shell"}]))
    KP.assert_kept(row)

    async def get_internal(_self, _db, sid):
        return row
    monkeypatch.setattr(SessionRepository, "get_internal", get_internal)
    got = asyncio.run(FU.after_run("jobA", db_factory=db, keep=keep))
    assert got == {"asked": "kR"} and asked[0]["kind"] == FU.RUN_ENDED_KIND
    assert kept == [] and CR.front(SID) is None                      # no kept card, no canned line
    assert OR.FIRED == []
