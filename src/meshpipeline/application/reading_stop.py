# Responsibility: Stop the reading of an uploaded part because the user asked to: the check, the naming and Opus's own reading of
#   it, with every program they started; and say on the stored check that it was stopped, with the way on (Check again).
# Boundaries: it stops no mesh (application/job_cancel does) and deletes nothing the user uploaded.
# Collaborates with: contracts/geometry_check.stop_reading (the worker's side, adapters/pipeline_execution/stop_reading),
#   application/geometry_check and application/engineer_part (the two records it closes), api/v1/geometry (the request).
from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

# what the stop writes, decided from what it read (the message, the failed check, the closed marker)
from meshpipeline.application.reading_stop_rules import (  # noqa: E402 - pure; the old address of STOPPED stands
    STOPPED,
    reads_naming,
    stopped_check,
    stopped_marker,
)


def _key(session_id: str) -> str:
    from meshpipeline.application.geometry_check import check_object_key
    return check_object_key(str(session_id), "stopped.json")


def stopped(session_id: str) -> bool:
    """Whether the user stopped this part's reading: a task still in the queue ends at once. False when it can't be read."""
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        return bool(get_object_store().exists(object_key=_key(session_id)))
    except Exception:  # noqa: BLE001 - not known: the part is read
        return False


def clear(session_id: str) -> None:
    """The part is read again (Check again, or a message about it)."""
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        store = get_object_store()
        if store.exists(object_key=_key(session_id)):
            store.delete_object(object_key=_key(session_id))
    except Exception:  # noqa: BLE001 - the reading says for itself how it went
        logger.warning("reading stop: the mark was not cleared - session=%s", session_id, exc_info=True)


def stop(session_id: str) -> int:
    """Stop the reading: marked first, so a task not begun yet never begins; then the ones at work; then both records say
    so. The number of tasks stopped at work. Raises when the mark could not be stored: nothing was stopped then."""
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.contracts.geometry_check import stop_reading
    from meshpipeline.contracts.object_storage import get_object_store

    sid = str(session_id)
    GC._store_json(_key(sid), {"at": round(time.time(), 3)})
    n = stop_reading(sid)
    try:
        from meshpipeline.application.chat_extras import request_stop
        request_stop(sid)                  # (a turn waiting on the part)
    except Exception:  # noqa: BLE001 - that turn ends by itself
        logger.info("reading stop: the chat turn was not stopped - session=%s", sid, exc_info=True)
    stored = GC.read_check(sid) or {}
    fields = stopped_check(stored, GC.naming_requested(sid) if reads_naming(stored) else None)
    if fields is not None:
        GC.write_status(sid, GC.STATUS_FAILED, **fields)
    store = get_object_store()
    m = EP._marker(store, sid) or {}
    marker = stopped_marker(m)
    if marker is not None:
        EP._put_marker(store, sid, marker)
    logger.info("reading stop: %d task(s) stopped - session=%s", n, sid)
    return n


__all__ = ["STOPPED", "clear", "stop", "stopped"]
