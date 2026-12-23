# Responsibility: THE REPAIR'S REVIEW ON THE PART'S ONE CARD (22 Dec: only the card's Proceed starts a mesh): what the
#   person answered goes on the card, and the card's Proceed lets the run that waited go on with exactly those answers.
# Owns: the card's words for the answers, the mark that ties a card to them, the directives the run goes on with, the
#   resume of the parked run (once, under the park's row lock) and its compensation when the launch fails.
# Boundaries: it starts nothing by itself: resume_reviewed runs inside the card's press (application/card_press.py, whose grant
#   pipeline_run.dispatch asks for). Recording an answer is api/v1/repair_review.py; the repair is cad/repair and
#   pipeline/repair_attempt.py. No HTTP here. The re-run is the SAME job, so it is not admitted or charged again: its
#   ending charges once. A run approved here that nobody claimed is launched again by the stalled-job reaper
#   (application/unclaimed_requeue.py) without a new press.
# Collaborates with: application/card_rule.py (the card), application/repair_held.py (the repair an approval names),
#   persistence/repositories/repair_review_repository.py (the park and its items).
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from meshpipeline.persistence.models import JobStatus
from meshpipeline.settings import cad_repair as rcfg

logger = logging.getLogger(__name__)

#: why the answers did not go on the card, or the run did not go on, in plain words
DISABLED = "Per-defect repair review is not enabled"
NOT_WAITING = "This run is not waiting for a review"
MOVED_ON = "This run is no longer waiting for a review"
DELIVERED = "This run was delivered; its review is an offer. To apply it, run it again from the chat."
STARTING = "This part's card is starting its mesh right now. Try again in a moment."
NOT_NOW = "The repair run could not go on just now. Your answers are kept; try again in a moment."


class Refused(Exception):
    """Nothing was put on the card, or nothing went on: the plain reason, and the HTTP status that says it."""

    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status


class _Lazy:
    """A repository built on first use."""

    def __init__(self, loader):
        self._loader, self._obj = loader, None

    def __getattr__(self, name):
        if self._obj is None:
            self._obj = self._loader()
        return getattr(self._obj, name)


def _review_repo():
    from meshpipeline.persistence.repositories.repair_review_repository import RepairReviewRepository
    return RepairReviewRepository()


def _job_repo():
    from meshpipeline.persistence.repositories.job_repository import JobRepository
    return JobRepository()


def _lease_repo():
    from meshpipeline.persistence.lease import LeaseRepository
    return LeaseRepository()


repo = _Lazy(_review_repo)
job_repo = _Lazy(_job_repo)
lease_repo = _Lazy(_lease_repo)


def _park_closed() -> type[Exception]:
    from meshpipeline.persistence.repositories.repair_review_repository import ParkClosedError
    return ParkClosedError


def status_of(job: Any) -> str:
    status = getattr(job, "status", None)
    return str(getattr(status, "value", status) or "")


async def open_park(db: Any, job: Any, job_id: uuid.UUID, *, lock: bool = False) -> Any:
    """The open review the job is parked on; Refused when it is not waiting for one."""
    park = await repo.open_park(db, job_id, lock=lock) if status_of(job) == JobStatus.pending_review.value else None
    if park is None:
        raise Refused(409, NOT_WAITING)
    return park


# ------------------------------------------------------------------------------------------- what the card says of it
#: the older check's defect codes, as the review screen names them (review/review.js CODE_WORDS)
_CODE_WORDS = {"self_intersection": "intersecting surfaces", "small_edge": "tiny or sliver feature",
               "small_face": "tiny or sliver feature", "sliver_face": "tiny or sliver feature",
               "free_edge": "hole or open surface", "open_shell": "hole or open surface", "gap": "thin gap",
               "invalid_tolerance": "damaged geometry", "seam": "seam problem"}
YES, NO = "Yes, you approved every change", "No, your original part is used: not every change was approved"
AS_PLANNED = "As this run was planned"


def _name(item: Any) -> str:
    """The defect or change in the words the review screen used."""
    from meshpipeline.cad.repair.result import PROBLEM_TYPES
    from meshpipeline.pipeline.repair_result import WHOLE_PART_ID
    code = str(item.defect_code or "").lower()
    if code == WHOLE_PART_ID:
        return "the whole part"
    return PROBLEM_TYPES[code][1] if code in PROBLEM_TYPES and code != "unknown" else _CODE_WORDS.get(code, "problem")


def _named(items: list) -> str:
    """ "thin gap (3), seam problem": each once, with how many."""
    count: dict[str, int] = {}
    for item in items:
        count[_name(item)] = count.get(_name(item), 0) + 1
    return ", ".join(f"{name} ({n})" if n > 1 else name for name, n in count.items())


def _is_change(item: Any) -> bool:
    from meshpipeline.pipeline.repair_result import REVIEW_ORIGIN
    return getattr(item, "origin", "") == REVIEW_ORIGIN


def answer_rows(items: list) -> list[list[str]]:
    """THE ANSWERS, FOR THE CARD: whether the repair is used (a waiting change left keeps the whole part as it was:
    pipeline/repair_result.accepted_by_person), what was accepted, what the user asked for instead in their own words,
    what was left, and what was never answered - which counts as left."""
    rows: list[list[str]] = []
    changes = [i for i in items if _is_change(i)]
    if changes:
        rows.append(["Repaired part used", YES if all(i.state == "accepted" for i in changes) else NO])
    accepted = [i for i in items if i.state == "accepted"]
    if accepted:
        rows.append(["Accepted", _named(accepted)])
    said: dict[str, list] = {}
    own = {str(i.id): str((i.decision or {}).get("text") or "").strip() for i in items if i.state == "redirected"}
    for i in items:
        if i.state == "redirected":
            d = i.decision or {}
            words = own.get(str(i.id)) or own.get(str(d.get("covered_by") or d.get("from_item") or "")) or ""
            said.setdefault(words, []).append(i)
    rows += [["Changed your way", _named(its) + (f": “{words[:200]}”" if words else "")] for words, its in said.items()]
    left = [i for i in items if i.state == "left"]
    if left:
        rows.append(["Left as it is", _named(left)])
    unanswered = [i for i in items if i.state in ("open", "unreviewed")]
    if unanswered:
        rows.append(["Not answered, so left", _named(unanswered)])
    return rows


def mark(items: list) -> str:
    """The mark of the answers as they stand: a card holds it, and only a run with these very answers starts from it."""
    from meshpipeline.application import card_rule as CR
    return CR.finger("repair review", sorted([str(i.id), "open" if i.state == "unreviewed" else str(i.state),
                                              i.decision if i.state in ("accepted", "redirected") else None]
                                             for i in items))


def _put_up(session_id: str, job: Any, items: list, seen: dict[str, Any] | None = None) -> bool:
    """The answers on the part's card. `seen`: the review's card as it was read, when this only brings that one up to
    date: nothing is written once it is another one, or was pressed. False while a press is starting."""
    from meshpipeline.application import card_rule as CR
    sid, job_id = str(session_id), str(job.id)
    now = CR.front(sid)
    if seen is not None and not CR.same_waiting(now, seen):
        return True
    if now is not None and CR.is_starting(now):
        return False
    # WHAT THE CARD TAKES THE PLACE OF: the started card this run is from (its plan is what goes on being built), or a
    # plan that waited, which comes back if the review is closed another way (card_rule.put_back)
    was = (now.get("data") or {}).get("was") if now is not None and now.get("kind") == "repair" else now
    was = was if isinstance(was, dict) and (was.get("state") == CR.APPROVED or was.get("kind") == "plan"
                                            and was.get("state") == CR.WAITING) else None
    planned = was if was is not None and str((was.get("started") or {}).get("job_id") or "") == job_id else None
    only = str((getattr(job, "dispatch_payload", None) or {}).get("repair_goal") or "") == "standalone"
    rows = [r for r in ((planned or {}).get("record") or planned or {}).get("rows") or [] if len(r) == 2]
    CR.put_up(sid, "repair", job_id,
              CR.title("repair", "repaired CAD only" if only else str((planned or {}).get("title") or "")),
              rows=[*answer_rows(items), *(rows or [["Then", AS_PLANNED]])], what=mark(items),
              data={"answers": mark(items), "was": was})
    return True


async def put_on_card(db: Any, job: Any, *, session_repo: Any, db_factory: Any) -> None:
    """THE REVIEW IS DONE: its answers go on the part's one live card, with what the run builds. Nothing starts and the
    review stays open, so an answer can still be changed (as_answered). Refused in plain words when the run no longer
    waits, or when the repair that was approved is no longer kept."""
    if status_of(job) == JobStatus.succeeded.value:
        raise Refused(409, DELIVERED)
    park = await open_park(db, job, job.id)
    items = await repo.items_for(db, job.id, park.id)
    await _approved_repair(items)
    sid = session_of(job, park)
    if not sid:
        raise Refused(409, NOT_WAITING)
    from meshpipeline.agents.intake import message as msg
    if not await msg.under_session_lock(uuid.UUID(sid), lambda: _put_up(sid, job, items), session_repo=session_repo,
                                        db_factory=db_factory):
        raise Refused(409, STARTING)


def session_of(job: Any, park: Any) -> str:
    """The conversation the run belongs to: its card is there."""
    return str((getattr(job, "dispatch_payload", None) or {}).get("session_id")
               or getattr(park, "geometry_session_id", "") or "")


async def on_card(session_id: str, job_id: uuid.UUID) -> bool:
    """Whether this review's answers wait on the part's card."""
    from meshpipeline.application import card_rule as CR
    return bool(session_id) and await asyncio.to_thread(CR.waiting, session_id, "repair", str(job_id))


async def as_answered(session_id: str, row: dict[str, Any], db_factory: Any) -> dict[str, Any] | None:
    """THE REVIEW'S CARD AS ITS ANSWERS ARE NOW: one changed since is on the card at its next revision, so a press is
    always of what is drawn; a review that was closed another way (the run was cancelled) takes its card back. The card
    as it is when that cannot be read."""
    from meshpipeline.application import card_rule as CR
    try:
        job_id = uuid.UUID(str(row.get("ref")))
        async with db_factory() as db:
            job = await job_repo.get_internal(db, job_id)
            park = await repo.open_park(db, job_id) if status_of(job) == JobStatus.pending_review.value else None
            items = await repo.items_for(db, job_id, park.id) if park is not None else []
        if park is None:
            await asyncio.to_thread(CR.put_back, session_id, row)
        elif mark(items) != (row.get("data") or {}).get("answers"):
            await asyncio.to_thread(_put_up, session_id, job, items, row)
        else:
            return row
        return await asyncio.to_thread(CR.front, session_id)
    except Exception:  # noqa: BLE001 - the card stays as it was; its press checks the answers again
        logger.warning("repair review: the card was not brought up to date - session=%s", session_id, exc_info=True)
        return row


# ---------------------------------------------------------------------------------------- what the run goes on with
def _replay_directives(kept: list) -> list[dict]:
    out = []
    for op in kept or []:
        if not isinstance(op, dict):
            continue
        name = op.get("name") or op.get("op")
        targets = [t for t in (op.get("targets") or []) if t]
        if not name or not targets:
            continue
        # AN ENGINEER-APPROVED OPERATION REPLAYS AS THE ENGINEER'S, with its item: re-labelled
        # "replay" it would meet the rim guard as corrupt state (an approved fill came back
        # fill_refused next cycle) and its outcome would never reach the item it answers.
        engineer = op.get("source") == "engineer" and bool(op.get("item_id"))
        out.append({"op": name, "targets": targets, "defect_code": op.get("defect_code", ""),
                    "defect_fingerprint": targets[0],
                    "source": "engineer" if engineer else "replay",
                    "item_id": str(op["item_id"]) if engineer else ""})
    return out


def _engineer_directives(item, items: list) -> list[dict]:
    """The directives an item's answer sends: one, except a GROUP FILL, which is one per hole.

    Every fill (`operations.FILL_OPS`: the planar and the non-planar one) patches exactly one
    hole, while the session's progress rule needs every target's defect gone - so one fill aimed
    at "all these holes" patched the first, left the rest, and rolled back whole (the non-planar
    fill declines a second loop outright). Each hole gets its own fill, owned by the member it
    answers (so the outcome writes back onto that member), and marked `group` so it still meets
    the rim guard: the engineer looked at one defect, not at each of these.
    """
    fill_ops = frozenset({"fill_planar_hole", "fill_nonplanar_hole"})

    directive = _engineer_directive(item)
    if directive is None:
        return []
    targets = [t for t in directive.get("targets") or () if t]
    # EVERY DIRECTIVE BORN FROM A GROUP-SCOPE DECISION IS `group`, even one that ended up naming
    # a single target (a group redirect whose members were all answered or paired): it is still
    # one decision over many, not a person's look at that hole, so it must meet the rim guard.
    grouped = item.state == "redirected" and (item.decision or {}).get("scope") == "group"
    if (item.state != "redirected" or directive.get("op") not in fill_ops
            or len(targets) < 2):
        return [{**directive, "group": True} if grouped else directive]
    owners = {m.fingerprint: m for m in items
              if m.fingerprint and (m.decision or {}).get("covered_by") == str(item.id)}
    if item.fingerprint:
        owners[item.fingerprint] = item
    out = []
    for fp in targets:
        owner = owners.get(fp, item)
        out.append({**directive, "targets": [fp], "defect_fingerprint": fp,
                    "defect_code": owner.defect_code or directive.get("defect_code", ""),
                    "item_id": str(owner.id), "group": True})
    return out


def _engineer_directive(item) -> dict | None:
    if item.state == "redirected":
        directive = (item.decision or {}).get("directive")
        return {**directive, "source": "engineer"} if isinstance(directive, dict) else None
    proposal = item.proposal if isinstance(item.proposal, dict) and item.proposal.get("op") \
        else (item.decision or {}).get("proposal")
    if item.state != "accepted" or not isinstance(proposal, dict) or not proposal.get("op"):
        return None
    own = item.proposal if isinstance(item.proposal, dict) else {}
    targets = list(own.get("targets") or ([item.fingerprint] if item.fingerprint else []))
    out = {"op": proposal["op"], "targets": targets, "defect_code": item.defect_code,
           "defect_fingerprint": item.fingerprint, "source": "engineer",
           "item_id": str(item.id)}
    # AN APPROVED CHANGE NAMES THE HELD REPAIR it approves (application/repair_held.py): the run
    # resumes with that repair, never a second one
    if isinstance(own.get("candidate"), dict):
        out["candidate"] = dict(own["candidate"])
    return out


def _held_ref(items: list) -> dict | None:
    """The held repair a change review's items name (application/repair_held.py), or None."""
    from meshpipeline.application.repair_held import reference
    for item in items:
        proposal = item.proposal if isinstance(item.proposal, dict) else {}
        if _is_change(item) and reference(proposal.get("candidate")):
            return reference(proposal.get("candidate"))
    return None


async def _approved_repair(items: list) -> dict | None:
    """When the person APPROVED every waiting change, the held repair they approved must still be
    there: the resumed run delivers it and never repairs again, so a missing one is said plainly
    (410, the park stays open and the original can still be kept) rather than discovered by the
    run. Returns the held reference, or None when this is not an approval of a change review."""
    from meshpipeline.application import repair_held

    changes = [i for i in items if _is_change(i)]
    if not changes or any(i.state != "accepted" for i in changes):
        return None
    ref = _held_ref(changes)
    try:
        there = ref is not None and await asyncio.to_thread(repair_held.present, ref)
    except Exception as exc:  # noqa: BLE001 - not knowing is not "gone"
        logger.warning("repair review: the held repair could not be checked (%s)", type(exc).__name__)
        raise Refused(503, NOT_NOW) from exc
    if not there:
        raise Refused(410, repair_held.LOST_TEXT)
    return ref


def _directives(park: Any, items: list, held: dict | None) -> list[dict]:
    """WHAT THE RUN GOES ON WITH: the repairs it had kept, then each answer in the order it was given."""
    from meshpipeline.pipeline.repair_result import LEAVE_OP
    decided = sorted((i for i in items if i.state in ("accepted", "redirected")),
                     key=lambda i: (i.decided_at is None, i.decided_at))
    out = _replay_directives(park.kept_operations)
    out += [d for item in decided for d in _engineer_directives(item, items)]
    # A WAITING REPAIR CHANGE NOT ACCEPTED - left, or never answered - travels as a leave
    # (pipeline/repair_result.py), so the re-run applies the repair only when the person
    # accepted every change, and does not ask them again about one they declined
    out += [{"op": LEAVE_OP, "targets": [str(i.fingerprint)], "item_id": str(i.id),
             "source": "engineer", **({"candidate": held} if held else {})}
            for i in items if _is_change(i) and i.state != "accepted"]
    return out


# ------------------------------------------------------------------------------------------------- the card's Proceed
async def resume_reviewed(row: dict[str, Any], owner_id: str, *, organization_id: str, changed: str, db_factory: Any) -> str:
    """THE CARD'S PROCEED ON A REPAIR REVIEW: the run that waited goes on, once, with the answers this card holds (`row`:
    the claimed card). Refused with nothing changed when it no longer waits, when an answer changed since the card
    (`changed`: the words for that), or when the launch failed (it waits for its review again, every answer as it was).
    Returns the run's id."""
    from meshpipeline.application import pipeline_run
    from meshpipeline.application.job_service import JobService
    from meshpipeline.persistence.job_state import TransitionResult
    if not rcfg.CAD_REPAIR_REVIEW_ENABLED:
        raise Refused(409, DISABLED)
    job_id = uuid.UUID(str(row.get("ref")))
    async with db_factory() as db:
        job = await JobService().get_job(db, job_id, owner_id, organization_id=organization_id)
        if job is None:
            raise Refused(409, NOT_WAITING)
        # THE PARK'S ROW LOCK, held to the commit that closes it: a decision route answering
        # meanwhile waits for it, then finds the park closed (409) - never read stale, never
        # overwritten as `unreviewed` below.
        park = await open_park(db, job, job_id, lock=True)
        items = await repo.items_for(db, job_id, park.id)
        if mark(items) != (row.get("data") or {}).get("answers"):
            raise Refused(409, changed)
        # an approval checks the repair it approves is still held BEFORE anything changes
        held = await _approved_repair(items) or _held_ref(items)
        directives = _directives(park, items, held)

        # The status CAS first: of two racing runs only one wins, and only it closes the park.
        if await job_repo.transition(db, job_id, JobStatus.pending) != TransitionResult.applied:
            raise Refused(409, MOVED_ON)
        # THE RE-RUN REUSES THIS ROW: the parked execution's lease, execution id, deadline and
        # billed span are reset beside the CAS, so the re-run claims cleanly, gets its own budget
        # and is charged for execution time only (job_repository.review_rerun_reset).
        # `released_at` is the release mark the reset leaves (lease_expires_at): the stalled-job
        # reaper relaunches a pending job still carrying it, and a confirmed dispatch clears it.
        released_at = datetime.now(UTC)
        await job_repo.reset_for_review_rerun(db, job_id,
                                              started_at=getattr(job, "started_at", None),
                                              ended_at=getattr(job, "ended_at", None),
                                              now=released_at)
        unanswered = [i.id for i in items if i.state == "open"]
        try:
            for item_id in unanswered:
                await repo.record_decision(db, item_id, "unreviewed", {"action": "unreviewed"})
        except _park_closed() as exc:
            raise Refused(409, MOVED_ON) from exc
        await repo.close_park(db, park.id, "run")
        payload = {**dict(job.dispatch_payload or {}), "repair_directives": directives,
                   "review_continuation": True}
        # THE RE-RUN'S PAYLOAD IS WRITTEN IN THIS TRANSACTION, so a reaper relaunch after a crash
        # before the dispatch carries the directives, not the original payload.
        await job_repo.set_dispatch_payload(db, job_id, payload)
        await db.commit()

    # NOT admitted again: this is the parked run's own purchase, and the park deliberately did
    # not charge it - the re-run's ending does, once.
    #
    # THE STATUS FLIP COMMITS BEFORE THE DISPATCH, on purpose: dispatching first would let the
    # worker race a still-pending_review row into an illegal pending_review -> running. So a failed
    # dispatch is COMPENSATED below instead. A CRASH between the commit above and the dispatch
    # leaves a pending, unowned job carrying the release mark and the re-run's payload - the
    # stalled-job reaper's "released but never confirmed queued" rule relaunches it.
    try:
        async with db_factory() as db:
            await pipeline_run.dispatch(db, str(job_id), payload)
    except Exception as exc:
        logger.error("review re-run of job %s could not be dispatched", job_id, exc_info=True)
        await _compensate(job_id, park.id, unanswered, db_factory)
        raise Refused(503, NOT_NOW) from exc
    # THE LAUNCHER TOOK IT: clear the release mark so the reaper does not launch it a second
    # time. Best effort - a mark left behind costs at most one refused duplicate claim.
    try:
        async with db_factory() as db:
            await lease_repo.confirm_requeued(db, job_id, released_at)
            await db.commit()
    except Exception:  # noqa: BLE001 - the run is launched; this is bookkeeping
        logger.warning("review re-run of job %s: release mark not cleared", job_id, exc_info=True)
    logger.info("repair review: the run goes on with %d directives - job_id=%s", len(directives), job_id)
    return str(job_id)


async def _compensate(job_id: uuid.UUID, park_id: uuid.UUID, unanswered: list, db_factory: Any) -> None:
    """Put a job whose dispatch failed back where the engineer left it: parked and decidable."""
    from meshpipeline.persistence.job_state import TransitionResult
    try:
        async with db_factory() as db:
            # PINNED to `pending`: only the job resume_reviewed itself flipped and nothing claimed. A
            # job a worker already took (running) is never pulled back into review.
            back = await job_repo.transition(db, job_id, JobStatus.pending_review,
                                             allow={JobStatus.pending})
            if back == TransitionResult.applied:
                await repo.reopen_park(db, park_id)
                await repo.restore_open(db, unanswered)
            await db.commit()
    except Exception:  # noqa: BLE001 - the refusal is still the honest answer
        logger.error("review compensation for job %s failed", job_id, exc_info=True)


__all__ = ["Refused", "answer_rows", "as_answered", "resume_reviewed", "mark", "on_card", "open_park", "put_on_card", "session_of",
           "status_of"]
