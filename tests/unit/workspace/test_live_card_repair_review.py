# Responsibility: Verify that a reviewed repair starts its mesh from the card alone (22 Dec): the review's button puts the
#   answers on the part's one live card, with what will be built, and starts nothing; no words and no other request of the
#   review start it; the card's Proceed lets the run that waited go on, once, with exactly those answers; an answer changed
#   since is a new revision; a launch that fails leaves the card and the review as they were; a review closed another way
#   gives the started card back; and the plan can still be changed for the next run.
# Boundaries: the harness is test_study_lead_proceed_route's (the real chat, card, press and gate), with the real routes of
#   the review; the review's tables and the queue are in memory, and the queue stands behind the real gate.
# ruff: noqa: F811 - the fixtures `live` and `route` are imported from the harness
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.api.v1 import repair_review as rr
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import repair_review_run as REVIEW
from meshpipeline.contracts import start_gate
from meshpipeline.persistence.job_state import TransitionResult
from meshpipeline.persistence.models import JobStatus
from meshpipeline.settings import cad_repair as rcfg

from .test_live_card_rule import GO, _up, live  # noqa: F401
from .test_study_lead_proceed_route import JOB, SID, plan_up, route  # noqa: F401


def _item(n: int, code: str = "close_faces", state: str = "open", origin: str = "triage") -> SimpleNamespace:
    """One defect of the review: a change that waits (origin change_review) names the repair it would accept."""
    return SimpleNamespace(
        id=uuid.UUID(int=n), group_key=f"g:{code}", defect_code=code, severity="warning", entity_type="face",
        entity_index=n, fingerprint=f"face:{n}", measurements={}, message="m", origin=origin, pairing_key="", camera={},
        proposal={"op": "accept_change" if origin == "change_review" else "sew_faces", "targets": [f"face:{n}"]},
        state=state, decision=None, decided_at=None)


@pytest.fixture
def parked(live, monkeypatch):  # noqa: F811
    """The plan was approved with its Proceed; its run waits for its repair to be reviewed."""
    monkeypatch.setattr(rcfg, "CAD_REPAIR_REVIEW_ENABLED", True)
    at = datetime.now(UTC)
    job = SimpleNamespace(id=JOB, owner_id="alice", status=JobStatus.succeeded, started_at=at, ended_at=at,
                          final_result={}, dispatch_payload={"session_id": str(SID), "repair_goal": "meshing"})
    park = SimpleNamespace(id=uuid.uuid4(), geometry_session_id=str(SID), kept_operations=[], status="closed")
    w = SimpleNamespace(live=live, job=job, review=park, items=[_item(1), _item(2), _item(3, "low_quality")], launched=[],
                        broken=False, on_launch=None)

    class Reviews:
        async def open_park(self, db, job_id, lock=False):
            return park if park.status == "open" else None

        async def latest_park(self, db, job_id):
            return park

        async def items_for(self, db, job_id, park_id=None):
            return list(w.items)

        async def record_decision(self, db, item_id, state, decision):
            it = next(i for i in w.items if i.id == item_id)
            it.state, it.decision, it.decided_at = state, decision, datetime.now(UTC)

        async def record_group_decision(self, db, job_id, group_key, state, decision):
            mine = [i for i in w.items if i.group_key == group_key and i.state == "open"]
            for it in mine:
                await self.record_decision(db, it.id, state, decision)
            return len(mine)

        async def close_park(self, db, park_id, by):
            park.status = "closed"

        async def reopen_park(self, db, park_id):
            park.status = "open"

        async def restore_open(self, db, ids):
            for it in w.items:
                if it.id in ids:
                    it.state, it.decision = "open", None

    class Jobs:
        async def get_internal(self, db, job_id):
            return job

        async def transition(self, db, job_id, to, allow=None):
            if job.status not in (allow or {JobStatus.pending_review}):
                return None
            job.status = to
            return TransitionResult.applied

        async def reset_for_review_rerun(self, db, job_id, **kw):
            return None

        async def set_dispatch_payload(self, db, job_id, payload):
            job.dispatch_payload = payload

    class Leases:
        async def confirm_requeued(self, db, job_id, at):
            return True

    @asynccontextmanager
    async def db():
        async def commit():
            return None
        yield SimpleNamespace(commit=commit)

    async def dispatch(_db, job_id, payload):
        """The queue, behind the real gate (as pipeline_run.dispatch asks it)."""
        start_gate.require_job(str(payload.get("session_id") or ""), str(job_id))
        if w.broken:
            raise RuntimeError("broker down")
        w.launched.append((job_id, payload))

    async def mine(_self, _db, job_id, owner_id, **kw):
        return job if owner_id == "alice" and str(job_id) == str(JOB) else None

    from meshpipeline.agents.repair_review import interpreter
    from meshpipeline.application.job_service import JobService

    async def interpret(text, item, group, job_id=""):
        return SimpleNamespace(kind="directive", playback="i will fill it", reason="", scope="item", directive={
            "op": "fill_planar_hole", "targets": [item["fingerprint"]], "source": "engineer"})
    monkeypatch.setattr(interpreter, "interpret", interpret)
    monkeypatch.setattr("meshpipeline.capture.logger.TrainingLogger.log", lambda *a, **k: None)
    monkeypatch.setattr(JobService, "get_job", mine)
    monkeypatch.setattr("meshpipeline.persistence.repositories.job_repository.JobRepository.get_internal",
                        lambda _self, db, job_id: Jobs().get_internal(db, job_id))        # (the card asks if it still runs)
    monkeypatch.setattr(rr, "get_db", db)
    monkeypatch.setattr(rr, "repo", Reviews())
    monkeypatch.setattr(REVIEW, "repo", rr.repo)
    monkeypatch.setattr(REVIEW, "job_repo", Jobs())
    monkeypatch.setattr(REVIEW, "lease_repo", Leases())
    monkeypatch.setattr("meshpipeline.application.pipeline_run.dispatch", dispatch)
    app = FastAPI()
    app.include_router(rr.router, prefix="/s")
    app.dependency_overrides = {rr.owner_dep: lambda: "alice", rr.org_dep: lambda: ""}

    async def call(method: str, path: str, **body):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            return await c.request(method, f"/s/{JOB}{path}", **({"json": body} if body else {}))

    async def answer(n: int, action: str, **more):
        got = await call("POST", "/review/decision", item_id=str(uuid.UUID(int=n)), action=action, **more)
        assert got.status_code == 200, got.text
    w.call, w.answer = call, answer

    async def park_it():
        """The plan's Proceed, and its run parked with the review open."""
        await _up(live, "plan")
        got = await live.press()
        assert live.jobs == [SID] and got.job_id == JOB
        live.repo.row.job_id = JOB
        job.status, park.status = JobStatus.pending_review, "open"
        return got.card
    w.park = park_it
    return w


async def _on_card(w) -> dict:
    got = await w.call("POST", "/review/card")
    assert got.status_code == 200 and got.json()["status"] == "on_card", got.text
    return await w.live.card()


def _waits(w) -> None:
    """Nothing went on: the run is parked and its review open."""
    assert w.launched == [] and w.job.status == JobStatus.pending_review and w.review.status == "open"


# ------------------------------------------------------------------------------------------- the answers go on the card
async def test_finishing_the_review_puts_the_answers_on_the_one_card_and_starts_nothing(parked):
    plan = await parked.park()
    await parked.answer(1, "accept")
    await parked.answer(3, "leave")
    card = await _on_card(parked)
    assert (card["kind"], card["ref"], card["title"]) == ("repair", str(JOB), "After the repair · Single mesh")
    assert card["id"] != plan.id and card["revision"] == 1
    assert card["state"] == "waiting" and card["can_approve"] is True and card["button"] == "Proceed"
    rows = dict(card["rows"])
    assert rows["Accepted"] == "thin gap" and rows["Left as it is"] == "tiny or sliver feature"
    assert rows["Not answered, so left"] == "thin gap"
    assert [r for r in card["rows"] if r in [list(x) for x in plan.rows]], "what will be built is not on the card"
    assert card["repair"]["locked"] is True
    _waits(parked)
    assert (await parked.call("GET", "/review")).json()["on_card"] is True
    # the same again changes nothing
    assert await _on_card(parked) == card


async def test_a_change_review_says_whether_the_repaired_part_is_used(parked):
    await parked.park()
    parked.items = [_item(1, origin="change_review"), _item(2, origin="change_review")]
    held = {"step_key": "a", "step_sha256": "b", "record_key": "c", "record_sha256": "d", "suffix": ".step"}
    for it in parked.items:
        it.proposal["candidate"] = held
    await parked.answer(1, "accept")
    assert (await _on_card(parked))["rows"][0] == ["Repaired part used", REVIEW.NO]      # (one is not answered)


async def test_what_the_user_asked_for_instead_is_on_the_card_in_their_words(parked):
    await parked.park()
    await parked.answer(1, "redirect", text="close it flat")
    assert ["Changed your way", "thin gap: “close it flat”"] in (await _on_card(parked))["rows"]


async def test_no_words_start_it(parked):
    await parked.park()
    before = await _on_card(parked)
    for words in GO:
        got = await parked.live.send(words)
        assert got.job_id is None and not got.done, words
        assert await parked.live.card() == before
    _waits(parked)
    with pytest.raises(start_gate.NotPressed):
        start_gate.require_job(str(SID), str(JOB))


async def test_no_other_request_of_the_review_starts_the_run(parked):
    """THE GUARD: every route of the review, called whichever way, with the real gate in front of the queue. Only the card's
    approve route may start work from a repair review; a new route here that does fails this test."""
    await parked.park()
    routes = [(m, r.path.replace("/{job_id}", "")) for r in rr.router.routes for m in sorted(r.methods)]
    assert set(routes) == {("GET", "/review"), ("POST", "/review/decision"), ("POST", "/review/card")}
    for _again in range(2):                               # (before the answers are on the card, and after)
        for method, path in routes:
            await parked.call(method, path)
            for action in ("accept", "leave", "apply_all"):
                await parked.call(method, path, item_id=str(uuid.UUID(int=1)), action=action,
                                  group_key="g:close_faces")
            _waits(parked)
    assert (await parked.call("POST", "/review/run")).status_code in (404, 405)
    _waits(parked)
    # an answer cannot go on outside the press either
    row = CR.front(str(SID))
    with pytest.raises(REVIEW.Refused):
        await REVIEW.resume_reviewed(row, "alice", organization_id="", changed="", db_factory=rr.get_db)
    _waits(parked)
    # ...nor under another card's press, nor this card's for another run
    for kind, ref in (("study", "st"), ("repair", str(uuid.uuid4()))):
        with start_gate.pressed(start_gate.CARD, session_id=str(SID), card_id="c", revision=1, kind=kind, ref=ref), \
                pytest.raises(start_gate.NotPressed):
            start_gate.require_job(str(SID), str(JOB))
    assert (await parked.live.press()).job_id == JOB and len(parked.launched) == 1


# ------------------------------------------------------------------------------------------------------- the press
async def test_proceed_lets_the_run_go_on_once_with_exactly_the_answers(parked):
    await parked.park()
    await parked.answer(1, "accept")
    await parked.answer(3, "leave")
    await _on_card(parked)
    parked.live.repo.row.job_id = None              # (a message sent while it waited had let the parked run go)
    got = await parked.live.press()
    assert got.job_id == JOB and got.card.state == "approved" and got.change_of is None
    (job_id, payload), = parked.launched
    assert job_id == str(JOB) and payload["review_continuation"] is True and payload["session_id"] == str(SID)
    assert [(d["op"], d["targets"], d["source"]) for d in payload["repair_directives"]] == [
        ("sew_faces", ["face:1"], "engineer")]
    assert [i.state for i in parked.items] == ["accepted", "unreviewed", "left"] and parked.review.status == "closed"
    assert str(parked.live.repo.row.job_id) == str(JOB)
    # a second click, a lost answer: the same run, nothing more
    again = await parked.live.press(got.card.id, got.card.revision)
    assert again.job_id == JOB and len(parked.launched) == 1
    assert parked.live.jobs == [SID]                                # (and no new run beside it)


async def test_an_answer_changed_after_the_card_is_its_next_revision_and_the_old_one_is_refused(parked):
    await parked.park()
    await parked.answer(1, "accept")
    old = await _on_card(parked)
    await parked.answer(1, "leave")
    with pytest.raises(HTTPException) as no:
        await parked.live.press(old["id"], old["revision"])
    now = no.value.detail["card"]
    assert no.value.detail["message"] == CP.OLD_CARD and now["id"] == old["id"] and now["revision"] == old["revision"] + 1
    assert dict(now["rows"])["Left as it is"] == "thin gap" and "Accepted" not in dict(now["rows"])
    _waits(parked)
    await parked.live.press()
    assert parked.launched[0][1]["repair_directives"] == []


async def test_a_launch_that_fails_leaves_the_review_and_the_card_to_press_again(parked):
    await parked.park()
    await parked.answer(1, "accept")
    card = await _on_card(parked)
    parked.broken = True
    with pytest.raises(HTTPException) as no:
        await parked.live.press()
    assert no.value.status_code == 409 and no.value.detail["message"] == REVIEW.NOT_NOW
    _waits(parked)
    assert [i.state for i in parked.items] == ["accepted", "open", "open"]
    assert no.value.detail["card"]["can_approve"] is True and await parked.live.card() == card
    parked.broken = False
    assert (await parked.live.press()).job_id == JOB and len(parked.launched) == 1


async def test_no_second_mesh_while_another_run_of_the_part_is_going(parked, monkeypatch):
    await parked.park()
    await _on_card(parked)

    async def going(session, db_factory):
        return True
    monkeypatch.setattr(CP, "_run_going", going)
    assert (await parked.live.card())["missing"] == CP.RUN_GOING
    with pytest.raises(HTTPException):
        await parked.live.press()
    _waits(parked)


# ------------------------------------------------------------------------------------------- what comes after, or instead
async def test_a_cancelled_run_gives_the_started_card_back(parked):
    plan = await parked.park()
    await _on_card(parked)
    parked.job.status, parked.review.status = JobStatus.cancelled, "closed"
    card = await parked.live.card()
    assert card["id"] == plan.id and card["kind"] == "plan" and card["state"] == "approved"
    assert parked.launched == []


async def test_a_new_plan_takes_the_cards_place_and_the_review_can_be_put_on_it_again(parked):
    await parked.park()
    was = await _on_card(parked)
    plan_up("2 mm hexahedra", size=2.0)
    new = await parked.live.card()
    assert new["kind"] == "plan" and new["id"] == was["id"] and new["revision"] == was["revision"] + 1
    back = await _on_card(parked)
    assert back["kind"] == "repair" and back["revision"] == new["revision"] + 1
    # cancelled now: the plan that waited comes back
    parked.job.status, parked.review.status = JobStatus.cancelled, "closed"
    again = await parked.live.card()
    assert again["kind"] == "plan" and again["state"] == "waiting" and again["revision"] == back["revision"] + 1
    assert again["rows"] == new["rows"] and parked.launched == []


async def test_the_plan_can_be_changed_for_the_next_run_once_this_one_is_over(parked):
    from meshpipeline.api.v1 import chat_card
    await parked.park()
    await _on_card(parked)
    got = await parked.live.press()
    parked.job.status = JobStatus.succeeded
    now = await parked.live.card()
    assert now["id"] == got.card.id and now["kind"] == "repair" and now["can_change"] is bool(CR.front(str(SID))["data"]["was"].get("form"))
    if now["can_change"]:
        out = await chat_card.change_card(SID, chat_card.ChangeIn(id=now["id"], revision=now["revision"]),
                                          owner_id="alice", organization_id="")
        assert out.card.kind == "plan" and out.card.state == "waiting" and out.card.revision == 1
        assert out.card.title == "Single mesh"


async def test_a_run_that_no_longer_waits_puts_nothing_on_the_card(parked):
    plan = await parked.park()
    parked.job.status, parked.review.status = JobStatus.cancelled, "closed"
    got = await parked.call("POST", "/review/card")
    assert got.status_code == 409 and got.json()["detail"] == REVIEW.NOT_WAITING
    assert (await parked.live.card())["id"] == plan.id
