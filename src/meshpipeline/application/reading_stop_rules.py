# Responsibility: What stopping a part's reading writes, decided from what was read (application/reading_stop): the failed
#   check's record and the reading's closed marker, and how many tasks the geometry workers' answers say they ended.
# Boundaries: pure. Reads, writes and the workers' broadcast stay in application/reading_stop, application/geometry_check,
#   application/engineer_part and adapters/pipeline_execution/stop_reading, which import these names back.
from __future__ import annotations

#: pending -> scouted (measured, pictured, code names) -> ready (named with the user's words);
#: failed and unsupported are terminal and say why.
STATUS_PENDING, STATUS_SCOUTED, STATUS_READY = "pending", "scouted", "ready"
STATUS_FAILED, STATUS_UNSUPPORTED = "failed", "unsupported"
RETRY_SCOUT, RETRY_NAMING = "scout", "naming"
#: What write_status stamps on every record; what a re-store of a record leaves out.
_STAMPED_KEYS = ("status", "written_at", "seconds", "session_id")
#: What a failure adds to a record; what a retry takes off it again.
_FAILURE_KEYS = ("reason", "retry", "step", "timed_out")


#: A PREVIEW is the part as first drawn, stored before it is measured: "running" while the scout
#: is still measuring it, "kept" when the full reading never came and the preview stands.
PREVIEW_RUNNING, PREVIEW_KEPT = "running", "kept"

STOPPED = "You stopped reading this part."


def _failed_record(reason: str, step: str, current: dict | None) -> dict:
    """What a failed step stores: the reason, the step, and which step a retry runs - and, for a
    naming that failed, everything the scout had stored, so the stage keeps the part and its
    labels for the user to fix by hand and a retry has facts to name."""
    record = {"reason": reason, "named": False, "step": step,
              "retry": RETRY_NAMING if step == RETRY_NAMING else RETRY_SCOUT}
    if step == RETRY_NAMING and current is not None and current.get("status") == STATUS_SCOUTED:
        record = {**{k: v for k, v in current.items() if k not in _STAMPED_KEYS + _FAILURE_KEYS}, **record}
    return record


def naming_pending(requested: dict | None) -> bool:
    """Whether a naming is on its way: asked for, and not withdrawn."""
    return requested is not None and not requested.get("withdrawn")


def is_preview(stored: dict | None) -> bool:
    """Whether the stored check is a preview the scout is still measuring."""
    return bool(stored) and (stored or {}).get("preview") == PREVIEW_RUNNING


def reads_naming(stored: dict) -> bool:
    """Whether stopping reads the naming's marker: a check scouted in full (a pending one, or a preview, is the scout's
    to stop, whatever the naming)."""
    return not (stored.get("status") == STATUS_PENDING or is_preview(stored)) and stored.get("status") == STATUS_SCOUTED


def stopped_check(stored: dict, requested: dict | None) -> dict | None:
    """The fields of the failed check the stop stores (`write_status(sid, STATUS_FAILED, **fields)`), the way on with
    them; None when the check was past being read (`requested`: the naming's marker, read when `reads_naming`)."""
    if stored.get("status") == STATUS_PENDING or is_preview(stored):
        return _failed_record(STOPPED, RETRY_SCOUT, stored)
    elif stored.get("status") == STATUS_SCOUTED and naming_pending(requested):
        return _failed_record(STOPPED, RETRY_NAMING, stored)
    return None


def stopped_marker(m: dict) -> dict | None:
    """The reading's marker closed by the stop; None when it was not on its way."""
    if m.get("state") in ("queued", "reading", "waits_check"):
        return {**m, "state": "failed", "why": STOPPED, "stopped": True}
    return None


def ended_count(got: list) -> int:
    """How many tasks the geometry workers' answers to `stop_reading` say they ended."""
    return sum(len((r or {}).get("ended") or []) for node in got for r in node.values() if isinstance(r, dict))


__all__ = ["ended_count", "reads_naming", "stopped_check", "stopped_marker"]
