# Responsibility: What an owner's cancel decides and writes, as plain data: the reason it keeps, the part the job
#   belongs to, the terminal `cancelled` record with its closing message, and the closing line an outbox row announces.
# Boundaries: no database, store, broker or clock: application/job_cancel.py reads the row, writes these, and gives
#   the time; application/outbox_publisher.py sends the line. Moved out of those two (they import it back) so the
#   Rust front door makes the same decisions (rust/cancel-record-rs).
from __future__ import annotations

import dataclasses
from typing import Any

from meshpipeline.application import final_result as _fr

#: How much of the owner's reason is kept. The route's schema refuses more; this is the durable
#: bound the column was sized for, applied again here so no caller can exceed it.
REASON_MAX = 500


def kept_reason(reason: str | None) -> str:
    """The owner's reason as the job keeps it ("" when none)."""
    return (reason or "").strip()[:REASON_MAX]


def part_of(payload: Any) -> str:
    """The part this job belongs to, from its dispatch payload ("" for a job of no part)."""
    return str(payload.get("session_id") or "") if isinstance(payload, dict) else ""


def cancelled_record(job_id: str, owner_id: str, dispatch_payload: Any, current_attempt: int | None,
                     finalized_at: str) -> dict[str, Any]:
    """The durable verdict of a cancel: {"final_result": the record, "closing_message": its closing line,
    "schema_version": the outbox row's schema version}, finalized at the time given."""
    # 3. THE DURABLE VERDICT, from what is durable: the approved intent on the dispatch
    #    payload and the row's own attempt counter. Rendered by the same vocabulary the
    #    worker's terminal record uses, so the status page and the socket read one truth.
    facts = _fr.merge_durable_facts(approved=dispatch_payload or {},
                                    db_attempt=current_attempt)
    result = _fr.build_cancelled_result(
        job_id=job_id, owner_id=owner_id, engine=facts["engine"],
        purpose=facts["purpose"], dimensionality=facts["dimensionality"],
        approved_snapshot_id=facts["approved_snapshot_id"], attempts=facts["attempts"])
    result = dataclasses.replace(result, finalized_at=finalized_at)
    result_dict = result.to_dict()
    return {"final_result": result_dict, "closing_message": _fr.render_message(result),
            "schema_version": int(result_dict.get("schema_version", 1))}


def closing_of(event_payload: Any) -> str:
    """The closing line an outbox row announces: its payload as `TerminalOutboxRepository.claim_pending` copies it
    (`dict(...)`), then what `outbox_publisher.publish_pending` sends."""
    payload = dict(event_payload or {})
    return str((payload or {}).get("closing_message") or "")


__all__ = ["REASON_MAX", "cancelled_record", "closing_of", "kept_reason", "part_of"]
