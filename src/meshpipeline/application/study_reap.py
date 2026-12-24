# Responsibility: THE STUDY ENGINE'S REAP RULES (text moved out of application/study_service.py, which imports them back):
#   which working workers a read of the study settles - the silent ones (no heartbeat, quiet past the stall rule) and the
#   lost ones (a heartbeat that stopped) - from the rows and the clock's reading handed in.
# Boundaries: no store, ledger, queue, clock or push: `now_s` is handed in; settling the workers is study_service.reap's.
# Collaborates with: application/study_service.py (the only caller), engineer/routes/base.py (STALL_S).
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from meshpipeline.engineer.routes.base import STALL_S

#: a working worker that has said nothing for this long is stalled: the engineer's own stall rule (STALL_S) doubled - a
#: build may be quiet for a whole stall window and still be alive. Only for a worker row WITHOUT a heartbeat (one
#: started before the heartbeat below existed); a worker with one is judged by it.
WORKER_SILENT_S = 2 * STALL_S
#: a worker whose heartbeat is this many beats old is lost: one late beat is a slow write, three in a row is a process
#: that is no longer running. Measured on the row's own beat period, never a guess of how long a build takes.
LOST_AFTER_BEATS = 3


def _stamp_s(stamp: Any) -> float | None:
    try:
        return datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except (TypeError, ValueError):
        return None


def lost(w: Mapping[str, Any], now_s: float) -> bool:
    """Whether a working worker's process is gone, by its MEASURED heartbeat: its beat older than LOST_AFTER_BEATS of
    its own beat period. A row without a heartbeat (`beat_s`) is never judged lost here - the silence rule
    (WORKER_SILENT_S) still covers it."""
    if w.get("state") != "working" or not w.get("beat_s"):
        return False
    t = _stamp_s(w.get("beat") or w.get("since"))
    return t is not None and now_s - t > LOST_AFTER_BEATS * float(w["beat_s"])


def reaped(rounds: list[dict[str, Any]], now_s: float, *, restart: bool = True) -> tuple[list[int], list[Any]]:
    """The working workers reap settles at `now_s`: (the builds of the silent ones, (round, worker) of the lost ones).
    The lost are judged only where a starter is installed (`restart`)."""
    limit = now_s - WORKER_SILENT_S
    stale, gone = [], []
    for r in rounds:
        for w in r["workers"]:
            if w.get("state") != "working":
                continue
            if w.get("beat_s"):
                if restart and lost(w, now_s):
                    gone.append((r["n"], dict(w)))
                continue
            t = _stamp_s(w.get("beat") or w.get("since"))
            if t is not None and t < limit:
                stale.append(int(w["build"]))
    return stale, gone


__all__ = ["_stamp_s", "lost", "reaped"]
