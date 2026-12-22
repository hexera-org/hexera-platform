# Responsibility: Say the closing line of a job that ended without one in its event log.
# Owns: that line, from the job's stored result record and its status.
# Boundaries: plain data in and out (the record as stored, the status's value): the socket that sends it is api/v1/ws.py.
from __future__ import annotations

from typing import Any

__all__ = ["terminal_closing_text_of"]


def terminal_closing_text_of(final_result: Any, status: Any) -> str:
    """The closing line for a job that is already terminal when a socket connects and whose
    event log carries no closing (crash-dropped, then reaped; or the log has expired).

    The durable application-rendered verdict when there is one - a reaped job now carries a
    `worker_lost` or `never_started` record, so it renders what happened and how to go again.
    Without a
    record the line still says what is true and what to do, never the bare "Job already failed."
    that read as a shrug."""
    _frd = final_result
    if _frd:
        try:
            from meshpipeline.application.final_result import FinalResult, render_message
            return render_message(FinalResult.from_dict(_frd))
        except Exception:  # noqa: BLE001 - an unreadable record must not break the close
            pass
    _value = status
    # (api R3: never "say run it again" - a typed go starts nothing; the card's Proceed does: final_result.GO_AGAIN)
    if _value == "failed":
        from meshpipeline.application.final_result import GO_AGAIN
        return f"This run was marked failed before a result record was written. {GO_AGAIN}"
    if _value == "cancelled":
        from meshpipeline.application.final_result import CANCELLED_MESSAGE, GO_AGAIN
        return f"{CANCELLED_MESSAGE} No mesh was delivered. {GO_AGAIN}"
    if _value == "succeeded":
        return "This run already succeeded; the result and its downloads are on the job record."
    return "This run has ended; what happened is on the job record."
