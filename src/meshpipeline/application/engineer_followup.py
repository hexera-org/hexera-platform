# Responsibility: A message the user sent while a run was going that the run did not build (it changes the plan they approved, or it came after the first build started) is handed to Opus when the job ends, the finished mesh handed over first: Opus reads it, plans the change and puts its plan on the part's one card (application/engineer_chat._plan_card). Only the card's Proceed builds it.
# Boundaries: the job's row and the session's chat (its own database engine: it runs inside a worker's event loop); the engineer's record and its mid-run slots (engineer/record). Never raises: a step that fails is logged, and the message stays in the record for the next conversation turn.
# Collaborates with: application/pipeline_run.py (the job's end), application/engineer_chat.py (ask: the turn nobody typed; followup: the console's wait; a talk that keeps a message after the run's end), application/card_press.py (the older card's Proceed calls start_change), application/change_request.py (that change run's payload), engines/fea_engineer.py (a change run takes up messages it was claimed for).
"""NOTHING SENT DURING A RUN IS THROWN AWAY, AND NOTHING STARTS BY ITSELF (Areen, 18 Dec: "The chat will never go on to
mesh unless u click the approve/proceed button").

A message that fits the approved plan goes into that mesh before its first build (engineer.session._take_inbox). Any
other change waits for the run's end: the mesh is handed over as it is, and the message goes to Opus. This module is
that second step, run once the job has ended: by the worker whose final write went through, by the owner's cancel, and
by a talk worker that keeps a message after the run's end (the run's "over" mark says so). Each message is claimed once
(engineer/record.claim_midrun), so Opus is asked about it once. A question asks for nothing and asks nobody. A run
parked on a repair question has not ended: its messages wait.

ON OPUS'S PART (engineer_chat.owns; re-audit end_to_end R5, 20 Dec): Opus is asked a turn nobody typed (RUN_ENDED_KIND).
That turn takes the messages up from the record (engineer.session._midrun_taken_up), and Opus writes the reply and the
plan; its plan is the card (engineer_chat._plan_card), so the card is Opus's plan, never the user's raw words under a
title code chose. When Opus cannot be queued, even asked twice, the user is told plainly and the messages stay in the
record for their next message. ON A ROUTE WITH NO OPUS PATH (a shell, say: engineer_chat.owns is False) the messages go
on the card as they were sent (_on_the_card), and that card's Proceed starts a change run with them (start_change).
"""
from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)

#: THE TURN NOBODY TYPED at a run's end, on Opus's part: its kind (chat_extras.mark_unasked) and its words. The messages
#: themselves follow in the turn (engineer.session._midrun_taken_up), with their answers and pictures.
RUN_ENDED_KIND = "run ended"
RUN_ENDED_TEXT = ("[Nobody typed this. The run has ended: {how}. The user sent the messages below while it was building, "
                  "and that run did not build them. Read them now. Where they ask for a change, plan it on {base}, set "
                  "it and state the plan: your plan is the part's card, and only its Proceed builds it - never say it "
                  "has started. Answer anything still open. One or two short sentences; repeat nothing they were told.]")
#: how the run ended, as Opus is told it (by the job's status)
ENDED_HOW = {"succeeded": "it delivered its mesh", "cancelled": "the user stopped it, so it delivered no new mesh"}
ENDED_OTHER = "it delivered no mesh"
#: when Opus could not be asked, even twice: said to the user, plainly (the messages stay in the record)
OPUS_NOT_ASKED = ("Opus isn't answering right now, so it has not read what you sent while the run was building. Your "
                  "message is kept: Opus reads it with your next message.")

# ---- the older card, on a route with no Opus path (a shell, a thermal model): the messages as they were sent
#: what the user reads when their message waits on the card (their words follow, then PRESS)
HANDED_OVER = "Here's the mesh. The change you sent while it was building is on the card: "
#: ... when the run delivered no mesh
NO_MESH = "This run did not deliver a mesh. The change you sent while it was building is on the card, to build it with: "
#: ... when the run was stopped
STOPPED = "The run was stopped, so the change you sent while it was building was not made. It is on the card: "
#: ... and how it starts
PRESS = " Press Proceed to start it."
#: what is said once that Proceed was pressed (their words follow)
CHANGING = "Now making the change you sent: "


def _typed(n: dict[str, Any]) -> str:
    """A message's own words as the user typed them: "" for one nobody typed (engineer/record.TOLD: the app's text,
    never quoted back to the user as theirs, nor made a note in their name)."""
    from meshpipeline.engineer.record import typed_words
    return typed_words(n).strip()


def quoted(notes: list[dict[str, Any]]) -> str:
    return "; ".join(f"“{_typed(n)}”" for n in notes if _typed(n))


@asynccontextmanager
async def _own_db():
    """A database session on an engine of this event loop's own (a worker's loop: never the process's shared one)."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import meshpipeline.settings.providers as provcfg
    engine = create_async_engine(provcfg.POSTGRES_DSN, echo=False, pool_size=1, max_overflow=1, pool_pre_ping=True)
    try:
        make = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
        async with make() as db:
            yield db
    finally:
        await engine.dispose()


async def _job(db, job_id: str):
    from meshpipeline.persistence.models import SimulationJob
    return await db.get(SimulationJob, uuid.UUID(str(job_id)))


async def start_change(db, parent, notes: list[dict[str, Any]]) -> str:
    """The change run of `parent`'s part with these messages as its notes: the same checks as a change typed on a
    finished mesh (the tenant can pay, the owner's limits), the same payload (change_request.change_payload), queued.
    Returns the new job's id; raises ValueError with the plain reason when it may not start."""
    from meshpipeline.application import change_request as CR
    from meshpipeline.application import spend_gate
    from meshpipeline.application.job_service import JobService
    from meshpipeline.application.pipeline_run import dispatch
    from meshpipeline.application.run_facts import mesher_of_job
    from meshpipeline.contracts import user_notes as UN
    from meshpipeline.persistence.repositories.job_repository import JobRepository

    owner, org = str(parent.owner_id), str(getattr(parent, "organization_id", "") or "")
    payload = parent.dispatch_payload if isinstance(parent.dispatch_payload, dict) else {}
    if not (payload.get("job_id") and payload.get("owner_id")):
        raise ValueError("the finished run's setup is no longer kept")
    try:
        plan = await spend_gate.admit(db, owner_id=owner, organization_id=org)
        await JobService().check_quotas(db, owner, plan=plan)
    except spend_gate.OutOfCredits as exc:
        raise ValueError(str(exc)) from exc
    new = await JobRepository().create(db, owner_id=owner, organization_id=org)
    new.geometry_source_id = parent.geometry_source_id
    new.geometry_interpretation_id = parent.geometry_interpretation_id
    # (only what the user typed becomes their notes: a message nobody typed - engineer/record.TOLD - is the app's text)
    words = "; ".join(_typed(n) for n in notes if _typed(n))
    made = [UN.make(_typed(n), source=UN.SOURCE_CONSOLE, change_of=str(parent.id)) for n in notes if _typed(n)]
    new_payload = CR.change_payload(payload, job_id=str(new.id), notes=made,
                                    brief=CR.brief_line(words, [], of_job_id=str(parent.id)),
                                    engine=mesher_of_job(parent))
    await db.commit()
    try:
        await dispatch(db, str(new.id), new_payload)
    except Exception as exc:
        await JobRepository().mark_launch_failed(db, new.id, f"{type(exc).__name__}: {exc}"[:2000])
        await db.commit()
        raise ValueError("it could not be queued") from exc
    return str(new.id)


async def keep_in_chat(db, session_id: str, owner_id: str, text: str, extra: dict[str, Any] | None = None) -> None:
    """One line said to the user in the session's chat, kept by the one place that keeps a change's reply
    (agents/intake/message.keep_change_request: the session's row lock, and the session pointed at the new run),
    with the new run's id and the run it follows, so the console draws its box after it."""
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    marks = dict(extra or {})
    job = str(marks.pop("job_id", "") or "")

    @asynccontextmanager
    async def this_db():
        yield db
    await msg.keep_change_request(uuid.UUID(str(session_id)), str(owner_id), said="", reply=text, job_id=job,
                                  also=marks or None, session_repo=SessionRepository(), db_factory=this_db)


def _on_the_card(session_id: str, job_id: str, notes: list[dict[str, Any]], delivered: bool) -> None:
    """ON A ROUTE WITH NO OPUS PATH ONLY: these messages are what the part's card says now - one change run of the same
    part, started by its Proceed."""
    from meshpipeline.application import card_rule as CR
    CR.put_up(session_id, "change", job_id,
              CR.title("change", "the delivered mesh" if delivered else "the last run, again"),
              rows=[["Change", _typed(n)] for n in notes if _typed(n)],
              what=CR.finger([n.get("id") for n in notes]),
              data={"of_job": job_id, "notes": [{"id": n.get("id"), "words": n.get("words")} for n in notes]})


def _asked_key(session_id: str, job_id: str) -> str:
    from meshpipeline.artifact_keys import engineer_midrun_key
    return engineer_midrun_key(str(session_id), f"asked/{job_id}.json")


def _keep_asked(session_id: str, job_id: str, key: str, note_ids: list[str], *, store: Any = None) -> None:
    """The turn Opus was asked at this run's end, and the messages it was asked about (the console waits for its
    reply: engineer_chat.followup reads asked)."""
    from meshpipeline.engineer import record as REC
    REC._put_json(REC._store(store), _asked_key(session_id, job_id), {"key": key, "notes": note_ids, "at": time.time()})


def asked(session_id: str, job_id: str, *, store: Any = None) -> dict[str, Any] | None:
    """{"key": the turn's key, "notes": the message ids} when Opus was asked about run `job_id`'s messages at its end;
    None otherwise. Never raises."""
    from meshpipeline.engineer import record as REC
    try:
        st = REC._store(store)
        key = _asked_key(session_id, job_id)
        got = REC._get_json(st, key) if st.exists(object_key=key) else None
    except Exception:  # noqa: BLE001 - unread: the console's wait ends on the settled mark
        logger.info("engineer followup: the turn asked at job %s's end was not read", job_id, exc_info=True)
        return None
    return got if isinstance(got, dict) and got.get("key") else None


async def _opus_session(db, session_id: str) -> Any:
    """The session row when the part is Opus's (engineer_chat.owns), else None."""
    from meshpipeline.application.engineer_chat import owns
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    row = await SessionRepository().get_internal(db, uuid.UUID(str(session_id)))
    return row if row is not None and owns(row) else None


async def _session_row(db, session_id: str) -> Any:
    """The session row, or None when it is gone (or cannot be read). Never raises."""
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    try:
        return await SessionRepository().get_internal(db, uuid.UUID(str(session_id)))
    except Exception:  # noqa: BLE001 - unread: the run's own owner decides (after_run)
        logger.info("engineer followup: the session row was not read - session=%s", session_id, exc_info=True)
        return None


def _ask_opus(row: Any, status: str) -> str:
    """The turn nobody typed that hands the run's leftover messages to Opus: its key, asked twice when it could not be
    queued; "" when it still could not be."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.persistence.models import JobStatus
    how = ENDED_HOW.get(str(status), ENDED_OTHER)
    base = ("the mesh just delivered" if status == JobStatus.succeeded.value
            else "the last mesh delivered, or from scratch when none was")
    text = RUN_ENDED_TEXT.format(how=how, base=base)
    for _ in range(2):
        key = EC.ask(row, owner_id=str(row.owner_id), kind=RUN_ENDED_KIND, text=text)
        if key:
            return str(key)
    return ""


async def after_run(job_id: str, *, db_factory: Callable[[], Any] | None = None, store: Any = None,
                    keep: Callable[..., Awaitable[None]] | None = None) -> dict[str, Any]:
    """The job has ENDED (succeeded, failed or stopped: never one still going, or parked on a repair question that
    waits for the user - its messages stay queued for when it goes on or ends): its messages that no build took up go
    to Opus, whose plan is the card (or, on a route with no Opus path, on the card as sent). NOTHING IS STARTED HERE.
    Called by the worker whose final write went through, by the cancel, and by a talk that keeps a message after the
    end. Returns what was done ({"asked": key} / {"said": line} / {"said": line, "card": True} / {}). Never raises."""
    import asyncio

    from meshpipeline.engineer import record as REC
    from meshpipeline.persistence.job_state import TERMINAL_STATES
    from meshpipeline.persistence.models import JobStatus
    from meshpipeline.pipeline import opus_run
    keep = keep or keep_in_chat
    sid = ""
    try:
        async with (db_factory() if db_factory is not None else _own_db()) as db:
            job = await _job(db, job_id)
            payload = (job.dispatch_payload if job is not None and isinstance(job.dispatch_payload, dict) else {})
            sid = str(payload.get("session_id") or "")
            status = getattr(getattr(job, "status", None), "value", getattr(job, "status", None))
            if job is None or not sid or status not in {s.value for s in TERMINAL_STATES}:
                sid = ""
                return {}
            delivered = status == JobStatus.succeeded.value
            await asyncio.to_thread(REC.mark_run_over, sid, str(job_id), store=store)
            left = [n for n in await asyncio.to_thread(REC.leftovers, sid, store=store)
                    if n.get("about") != "question" and str(n.get("words") or "").strip()]
            mine = [n for n in left
                    if await asyncio.to_thread(REC.claim_midrun, sid, str(n.get("id")), str(job_id),
                                               delivered=delivered, store=store)]
            if not mine:
                return {}
            ids = [str(n.get("id")) for n in mine]
            row = await _opus_session(db, sid)
            raw = await _session_row(db, sid) if row is None else row
            if row is None and raw is not None and opus_run.owns(payload):
                # A RUN RECORDED AS OPUS'S IS OPUS'S (lead decision 2, wave 11 - as api/v1/simulation._to_opus): the
                # part moved to a kept route after the run started (no shell hand-off), but the messages are about
                # Opus's run, so Opus reads them in the conversation that is still there
                row = raw
            if row is not None:
                # OPUS READS THEM AND WRITES THE CARD (R5): a turn nobody typed; its reply and its plan are Opus's
                key = await asyncio.to_thread(_ask_opus, row, str(status))
                if key:
                    await asyncio.to_thread(_keep_asked, sid, str(job_id), key, ids, store=store)
                    return {"asked": key}
                logger.warning("engineer followup: Opus could not be asked about job %s's messages - session=%s",
                               job_id, sid)
                await keep(db, sid, str(job.owner_id), OPUS_NOT_ASKED, {"followup_of": str(job_id), "followup": ids})
                return {"said": OPUS_NOT_ASKED}
            # NOT OPUS'S BY ITS SESSION ROW NOR BY THE RUN. A ROW THAT IS GONE (or unread) reads the run's own owner
            # (wave 6: unknown is Opus's once there is an upload, pipeline/opus_run.owns): Opus's run gets no kept card -
            # there is no conversation left to ask Opus in, so its messages stay in the record
            if raw is None and opus_run.owns(payload):
                logger.warning("engineer followup: job %s's session row is gone and the run is Opus's - no kept card "
                               "for its messages - session=%s", job_id, sid)
                return {}
            await asyncio.to_thread(opus_run.never_on_opus, "the kept card after a run (engineer_followup.after_run)",
                                    raw if raw is not None else payload)
            # A ROUTE WITH NO OPUS PATH: the card holds every message of this run still to be built, one put there a
            # moment ago included
            ours = [n for n in left if n in mine or str(((await asyncio.to_thread(
                REC.claimer, sid, str(n.get("id")), store=store)) or {}).get("by") or "") == str(job_id)]
            await asyncio.to_thread(_on_the_card, sid, str(job_id), ours, delivered)
            line = (STOPPED if status == JobStatus.cancelled.value else HANDED_OVER if delivered else NO_MESH) \
                + quoted(mine) + "." + PRESS
            await keep(db, sid, str(job.owner_id), line, {"followup_of": str(job_id), "followup": ids})
            return {"said": line, "card": True}
    except Exception:  # noqa: BLE001 - the messages stay in the record: the next run takes them in
        logger.warning("engineer followup: the messages sent during job %s were not taken up", job_id, exc_info=True)
        return {}
    finally:
        if sid:
            # the console stops waiting for this run's line (engineer_chat.followup)
            try:
                await asyncio.to_thread(REC.mark_settled, sid, str(job_id), store=store)
            except Exception:  # noqa: BLE001 - the console's wait then ends on the run's age
                logger.warning("engineer followup: job %s was not marked settled", job_id, exc_info=True)
