# Responsibility: WHAT THE REPLY WRITER READS, MADE PLAIN (text moved out of agents/intake/reply_writer.py and
#       application/model_spec.py, which import it back): the true facts about the app a reply may be asked for (the
#       part read once or being read, how long this message has waited), the bodies' names the user sees, the one-body
#       facts a check with no parts table gives, and the run's real state for a reply.
# Owns: PART_READ_ONCE, PART_BEING_READ, NOT_KNOWN, RUNNING_NEXT, RUNNING_FALLBACK, about_of, running_note, names_of, proposal_facts, run_facts, run_facts_data.
# Boundaries: pure - the stored check, the clock and the job's fields are handed in; no store, no session, no model.
# Collaborates with: agents/intake/reply_writer.py (about_this_app, part_names, run_facts),
#                    application/model_spec.py (facts_of), rust/reply-reads-rs (its Rust port).
"""What the chat's reply writer reads of the part and the run, as plain data in and out."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from meshpipeline.agents.intake.reply_did import NOTHING, item
from meshpipeline.agents.intake.reply_note import _PART_ID, brief

PART_READ_ONCE = ("the part's file was read and measured once, after the upload. The measurements are kept and used for "
                  "every reply: a message does not read, measure or check the part again")
PART_BEING_READ = ("the part's file is being read and measured now. This happens once for an upload, not again for each "
                   "message")
NOT_KNOWN = "not known"
RUNNING_NEXT = ("watch the run in the box above; once it finishes they can ask about the result or ask for a change "
                "on it")
#: said to a message while a run is going, when the model cannot write the reply (no ids: CHAT-llm5)
RUNNING_FALLBACK = ("The mesh is still being made, so nothing can change in this run now. Watch it in the box above; "
                    "the result shows there when it finishes.")


def about_of(check: Any, at: float | None, now: float) -> dict:
    """THE TRUE FACTS ABOUT ITSELF a reply may be asked for (reply_writer.about_this_app, with the stored check, the
    time the message reached the app and the clock handed in): the part is read once, what the app is doing now, how
    long this message has waited. What is not known is said as not known. Never raises."""
    out: dict[str, Any] = {"this_reply": "you are writing it now, from the conversation and this note"}
    out["seconds_this_message_has_waited"] = max(0, round(now - at)) if at else NOT_KNOWN
    out["why_an_earlier_reply_took_long"] = NOT_KNOWN
    try:
        if isinstance(check, Mapping) and check.get("status"):
            working = check.get("status") in ("pending", "scouted")
            out["the_part"] = PART_BEING_READ if working else PART_READ_ONCE
            step = (check.get("progress") or {}).get("current") if isinstance(check.get("progress"), Mapping) else ""
            if working and step:
                out["happening_now"] = str(step)
    except Exception:  # noqa: BLE001 - said without it
        pass
    return out


def names_of(facts: Mapping) -> dict[str, str]:
    """CHAT-llm12: each body's id and the name the user sees for it ({"Part_6": "Block"}) in the model's facts
    (reply_writer.part_names); only real names (never an id for itself)."""
    out = {}
    for b in facts.get("bodies") or ():
        if not isinstance(b, Mapping):
            continue
        bid, name = str(b.get("id") or ""), " ".join(str(b.get("name") or "").split())
        if bid and name and not _PART_ID.fullmatch(name) and name.casefold() != bid.casefold():
            out[bid] = name
    return out


def proposal_facts(check: Mapping | None) -> dict | None:
    """The model's facts when the check has not measured the parts (model_spec.facts_of with no parts table): the one
    body the check's proposal sizes, or None when it gives no size of three."""
    prop = (check or {}).get("proposal") or {}
    size = [float(v) for v in prop.get("size_mm") or [] if isinstance(v, (int, float))]
    if len(size) != 3:
        return None
    body = {"id": "Part_1", "name": str(prop.get("part") or ""), "size_mm": sorted(size, reverse=True)}
    return {"bodies": [body], "neighbours": [], "up": str(prop.get("up_axis") or "z").lower()[-1:] or "z"}


def running_note(text: str, run: Mapping | None = None) -> dict:
    """CHAT-llm5: the note of a message sent while the run is going (reply_writer.while_running): what they said,
    that nothing in this run can change now, where the run really is (`run`: run_facts) and what they can do."""
    return brief(words=text, stage="the mesh is being made now",
                 did=[item(text, NOTHING, why="the run is already going; nothing in it can change now")],
                 facts={"the_run": dict(run)} if run else None, next_step=RUNNING_NEXT, plain=RUNNING_FALLBACK)


def run_facts(job: Any, *, now: Any = None) -> dict:
    """The run's real state for a reply (the job's own row): waiting to start or being made, and for how many minutes.
    {} when there is no row. Pure; never raises."""
    if job is None:
        return {}
    from datetime import UTC, datetime
    raw = getattr(job, "status", None)
    status = str(getattr(raw, "value", raw) or "")
    started = getattr(job, "started_at", None)
    out: dict[str, Any] = {"state": "being made" if started is not None and status == "running" else "waiting to start"}
    try:
        since = started or getattr(job, "created_at", None)
        if since is not None:
            mins = ((now or datetime.now(UTC)) - since).total_seconds() / 60.0
            out["minutes_so_far"] = max(0, int(round(mins)))
    except Exception:  # noqa: BLE001 - no clock: the state alone
        pass
    if int(getattr(job, "current_attempt", 0) or 0) > 1:
        out["note"] = "this is a second try of the run (the first stopped early)"
    return out


def run_facts_data(job: Mapping | None, now: int) -> dict:
    """`run_facts` over the job's fields as plain data: {"status", "started_at", "created_at" (times as microseconds
    since 1970-01-01 UTC, or None), "current_attempt"}, at `now` (microseconds since then), None for no row."""
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    if job is None:
        return run_facts(None, now=epoch + timedelta(microseconds=now))
    at = {k: epoch + timedelta(microseconds=job[k]) if job.get(k) is not None else None
          for k in ("started_at", "created_at")}
    return run_facts(SimpleNamespace(status=job.get("status"), current_attempt=job.get("current_attempt"), **at),
                     now=epoch + timedelta(microseconds=now))


__all__ = ["about_of", "names_of", "proposal_facts", "running_note", "run_facts_data"]
