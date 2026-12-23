# Responsibility: HOW A RUN STANDS, FOR OPUS, FROM THE RECORDS THE PAGE SHOWS (own run, 22 Dec: in the review step the chat said
#   the mesh was delivered while the page said Running and offered nothing): the job's row in the build ledger says whether it
#   goes on and whether anything was handed over; the run's event log says which step it is in, since when; the run's trace says
#   which mesh Opus chose for it.
# Owns: the facts of one run as Opus is given them (state_of), and reading them (read, row_of).
# Boundaries: facts only: it words nothing for the user and decides nothing. "Handed over" comes from the job's end alone,
#   never from Opus's own record or the trace, which are written before the checks, the review and the upload. A record that
#   cannot be read is said as not known, never guessed.
# Collaborates with: application/build_ledger.py (the row the Builds list shows), application/build_graph.py (the log and the
#   trace), contracts/run_rows.py (the page's steps), engineer/session.py and engineer/ws_tools/take_ready.py (a message sent
#   during a run), engineer/handover.py (what the record calls delivered).
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from meshpipeline.contracts import run_rows as RR

logger = logging.getLogger(__name__)

#: the ledger's status of a build whose job has not ended
GOING = "building"
#: the job's own status while it waits on the user's answer about a repair (persistence/job_state)
PARKED = "pending_review"


def _m(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def _epoch(v: Any) -> float | None:
    try:
        if isinstance(v, int | float) and not isinstance(v, bool):
            return float(v)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() if v else None
    except ValueError:
        return None


def spell(seconds: float) -> dict[str, Any]:
    """A length of time in seconds and in minutes, as Opus may say either."""
    s = max(0.0, float(seconds))
    return {"seconds": round(s), "minutes": round(s / 60.0, 1)}


def chosen_mesh(trace: Mapping[str, Any]) -> dict[str, Any]:
    """The mesh Opus chose for this run with what it measured, from the run's trace; {} while Opus still works on it."""
    bid = str(trace.get("delivered") or "") if trace.get("done") else ""
    if not bid:
        return {}
    b = next((_m(b) for b in trace.get("builds") or [] if _m(b).get("id") == bid), {})
    n = _m(b.get("numbers"))
    missed = [str(c.get("says") or c.get("id")) for c in b.get("checklist") or [] if _m(c).get("passed") is False]
    return {k: v for k, v in {"build": bid, "elements": b.get("elements"), "engine": b.get("engine"),
                              "quality": n.get("quality"), "size_mm": n.get("size_mm"), "under_floor": n.get("under_floor"),
                              "asked_and_not_met": missed}.items() if v not in (None, "", [], {})}


def _older(trace: Mapping[str, Any], than: Any) -> bool:
    """Whether the run's trace was written before `than`."""
    at, written = _epoch(than), _epoch(trace.get("written_at"))
    return at is not None and written is not None and written < at


def state_of(row: Mapping[str, Any] | None, *, events: Iterable[Any] = (), trace: Mapping[str, Any] | None = None,
             now: float | None = None, job_status: str = "") -> dict[str, Any]:
    """The run as the page has it: {going, handed_over, their_build, status, running_for | took, why, step, in_review,
    sent_back, waits, waiting_for, started_over, waits_for_them, waits_for_opus}. `going` is None when the job's row could not be read: then nothing is said of an
    end or a hand-over. `in_review`: the mesh Opus chose, while the checks and the review go over it. Pure."""
    from meshpipeline.application.build_mesh import WITH_MESH
    row, trace = _m(row), _m(trace)
    now = time.time() if now is None else now
    status = str(row.get("status") or "")
    going = None if not status else status == GOING
    out: dict[str, Any] = {"going": going}
    if status:
        out["handed_over"] = status in WITH_MESH
        out["status"] = row.get("status_words") or status
        if row.get("number") is not None:
            out["their_build"] = f"#{row['number']}"
        began, ended = _epoch(row.get("started_at")), _epoch(row.get("ended_at"))
        if began is not None and (going or ended is not None):
            out["running_for" if going else "took"] = spell((now if going or ended is None else ended) - began)
        if row.get("how_it_ended") or (row.get("summary") and status != "stopped"):
            # (a stopped build's own summary is written to the user; its status says who ended it)
            out["why"] = row.get("how_it_ended") or row["summary"]
    if going is False:
        return out
    step = RR.step_of(events)
    if job_status == PARKED:
        out["waits_for_them"] = "it has stopped to ask them about a change to their CAD, and goes on when they answer"
    if step.get("waits"):
        out["waits"] = step["waits"]
        if (at := _epoch(step.get("begun_again_at"))) is not None:
            out["waiting_for"] = spell(now - at)
    elif step.get("moved"):
        at = _epoch(step.get("moved_at"))
        out["started_over"] = {"why": step["moved"], **({"ago": spell(now - at)} if at is not None else {})}
    if step.get("name"):
        since = _epoch(step.get("since"))
        out["step"] = {"name": step["name"], **({"for": spell(now - since)} if since is not None else {}),
                       **({"doing": step["doing"]} if step.get("doing") else {})}
    if away := RR.away_of(events):
        at = _epoch(away["since"])
        out["waits_for_opus"] = {"said": away["words"], **({"for": spell(now - at)} if at is not None else {})}
    if step.get("sent_back"):
        out["sent_back"] = step["sent_back"]
    if (step.get("key") == RR.REVIEW or not _older(trace, step.get("begun_again_at"))) and (mesh := chosen_mesh(trace)):
        # (a new attempt, or another machine, since Opus chose: that mesh is no longer the one being gone over, until the
        # run is in its review again)
        out["in_review"] = mesh
    return out


# ------------------------------------------------------------------------------------------------------ the readers
async def row_of(session_id: str, job_id: str) -> dict[str, Any] | None:
    """The job's build as the Builds list shows it; None when there is none or it cannot be read."""
    from meshpipeline.application import build_ledger as BL
    if not session_id or not job_id:
        return None
    try:
        builds = await BL.alist_builds(str(session_id))
    except Exception:  # noqa: BLE001 - said as not known
        logger.warning("run state: the builds were not read - job=%s", job_id, exc_info=True)
        return None
    for b in builds or []:
        d = b.model_dump(mode="json", by_alias=True) if hasattr(b, "model_dump") else dict(b)
        if str(d.get("job_id") or "") == str(job_id):
            return d
    return None


async def _job_status(job_id: str) -> str:
    """The job's own status, for the one thing the Builds list does not tell apart: a run that waits on the user."""
    import uuid

    from meshpipeline.persistence.repositories.job_repository import JobRepository
    from meshpipeline.persistence.session import get_db
    try:
        async with get_db() as db:
            job = await JobRepository().get_internal(db, uuid.UUID(str(job_id)))
    except Exception:  # noqa: BLE001 - said without it
        logger.info("run state: the job's status was not read - job=%s", job_id, exc_info=True)
        return ""
    return str(getattr(getattr(job, "status", None), "value", getattr(job, "status", "")) or "")


async def read(session_id: str, job_id: str) -> tuple[dict[str, Any], dict[str, Any], list[Any]]:
    """The run `job_id` of this part as it stands now (state_of over the records the page reads), with the trace and the
    log it was read from. Never raises."""
    from meshpipeline.application import build_graph as BG
    row = await row_of(session_id, job_id)
    going = _m(row).get("status") == GOING
    events = await BG.aevents(str(job_id))
    trace = await asyncio.to_thread(BG.read_trace, str(job_id)) or {}
    step = RR.step_of(events) if going else {}
    if step.get("waits") or _older(trace, step.get("up_at")):
        # (that trace is the machine's it moved from - it may write it once more as it goes: what it was building and the
        # meshes it had ready went with it)
        trace = {}
    return (state_of(row, events=events, trace=trace, job_status=await _job_status(job_id) if going else ""), trace, events)


async def has_mesh_to_give(job_id: str) -> bool:
    """Whether the run `job_id` has a mesh the user could be given now: one that is ready, or the one Opus chose. Not one of a
    machine the run has moved away from (the trace is older than its new start): that one is not on the machine it runs on."""
    from meshpipeline.application import build_graph as BG
    trace = _m(await asyncio.to_thread(BG.read_trace, str(job_id)))
    if not trace.get("ready") and not chosen_mesh(trace):
        return False
    again = _epoch(RR.step_of(await BG.aevents(str(job_id))).get("begun_again_at"))
    written = _epoch(trace.get("written_at"))
    return again is None or (written is not None and written >= again)


__all__ = ["chosen_mesh", "has_mesh_to_give", "read", "row_of", "spell", "state_of"]
