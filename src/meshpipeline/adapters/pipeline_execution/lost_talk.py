# Responsibility: Ask a chat turn, or a part's reading, again whenever the machine running it was taken away.
# Owns: the turns in flight (one Redis hash: task id -> its kwargs and attempt), the attempt fence a re-asked turn's
#   earlier message is refused by, and the sweep that finds a turn whose running mark stopped and asks it again.
# Boundaries: an adapter (it talks to Redis). The liveness it reads is the running mark geometry_running.running keeps
#   for every talk turn (refreshed every RUNNING_REFRESH_S, gone RUNNING_TTL_S after its process stops): measured, never
#   a guess of how long a turn takes. What a turn does is application/engineer_chat's; this only queues it again. A
#   reading's own record (application/engineer_part) says how it goes on; this only tells that its machine went away.
# Collaborates with: adapters/pipeline_execution/celery.engineer_talk (claimed, superseded), geometry_running.py (the
#   mark), runtime/celery_worker.py (runs sweep on every worker), application/engineer_chat.py (tell_lost).
"""A LOST TALK TURN IS ASKED AGAIN (20 Dec). The talk task is acknowledged late, but the broker gives an unacknowledged
message back only after its visibility window (celery_app.BROKER_VISIBILITY_TIMEOUT_SECONDS: hours), so a turn whose
machine was preempted sat "thinking" until its slot read as overdue, and was never answered. Each running turn is now
recorded here beside its running mark; a turn recorded here whose mark has expired lost its process, and the first
sweep to take its record (HDEL: exactly one sweeper wins) queues it again as the next attempt, as often as it takes (Areen,
22 Dec: no message of the user's is lost). An earlier attempt's message, if the broker ever hands it back, finds a later one
recorded and is refused.

A LOST TURN KEEPS ITS PLACE (21 Dec). A later turn of the same conversation, waiting in talk_order, used to drop a turn
whose running mark was gone after talk_order.GONE_S, then run; the re-asked attempt 2 then found nothing ahead of it
and ran beside or after the later turn, from the same record. A turn now holds its place in the line (holds_place)
while its claim is still recorded (the sweep has not reached it yet) and, once asked again, until its next attempt
starts.

A RECORD SAYS SINCE WHEN IT STANDS (23 Dec: from 21 Dec the sweep never began, so turns lost in between were never asked
again). One that does not say is from before that was mended: it is left as it is - not asked again days later, in a
conversation that went on without it - and it holds no place in its line."""
from __future__ import annotations

import contextlib
import json
import logging
import time
from collections.abc import Callable, Iterator
from typing import Any

from meshpipeline.adapters.pipeline_execution.geometry_running import (
    RUNNING_TALK_KEY_TEMPLATE,
    _default_client,
    _prefix,
    running_key,
)

logger = logging.getLogger(__name__)

#: every talk turn running now: field = its task id, value = {"kwargs", "attempt", "at": since when}
CLAIMS_KEY = "fleet:talk-claims"
#: every reading of a part running now, kept the same way (its running mark is a check's, as the fleet counts it)
READINGS_KEY = "fleet:reading-claims"
#: the newest attempt of a re-asked turn (its earlier attempts are refused)
ATTEMPT_KEY_TEMPLATE = "fleet:talk-attempt:{task_id}"
#: how long the fence is kept: past the broker's visibility window, the longest an old message can come back after
ATTEMPT_TTL_S = 3 * 24 * 3600
#: the task argument that carries the attempt (run_talk never sees it)
ATTEMPT_ARG = "talk_attempt"
#: a re-asked turn's hold on its place in its conversation's line, from the sweep until its next attempt starts, however long
#: a worker takes to come (kept as long as the fence)
REASKED_KEY_TEMPLATE = "fleet:talk-reasked:{task_id}"


def _client(client_factory: Callable[[], Any] | None) -> Any:
    return (client_factory or _default_client)()


def _text(v: Any) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def _record(kwargs: dict, attempt: int) -> str:
    return json.dumps({"kwargs": kwargs, "attempt": int(attempt), "at": time.time()}, default=str)


def _kept(raw: Any) -> dict | None:
    """A record as it was written, or None for none and for one from before (it does not say since when it stands)."""
    rec = json.loads(_text(raw)) if raw else {}
    return dict(rec) if rec.get("at") else None


@contextlib.contextmanager
def claimed(task_id: str, kwargs: dict, attempt: int = 1, *, among: str = CLAIMS_KEY,
            client_factory: Callable[[], Any] | None = None, prefix: str | None = None) -> Iterator[None]:
    """Record the turn (`among` READINGS_KEY: the reading) as in flight for the block (inside its running mark, so while the
    record exists the mark is kept fresh by the same process). Never raises."""
    pre = _prefix() if prefix is None else prefix
    client = None
    try:
        client = _client(client_factory)
        client.hset(pre + among, task_id, _record(kwargs, attempt))
    except Exception as exc:  # noqa: BLE001 - the turn runs whatever Redis says (it is then not re-asked if lost)
        logger.info("lost talk: the turn was not recorded (%s)", type(exc).__name__)
        client = None
    if client is not None:
        with contextlib.suppress(Exception):          # this attempt started: it holds its place by its own mark now
            client.delete(pre + REASKED_KEY_TEMPLATE.format(task_id=task_id))
    try:
        yield
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.hdel(pre + among, task_id)


def superseded(task_id: str, attempt: int, *, client_factory: Callable[[], Any] | None = None,
               prefix: str | None = None) -> bool:
    """Whether a later attempt of this turn was queued (this one's machine was taken as lost). Never raises."""
    pre = _prefix() if prefix is None else prefix
    try:
        got = _client(client_factory).get(pre + ATTEMPT_KEY_TEMPLATE.format(task_id=task_id))
        return got is not None and int(_text(got)) > int(attempt)
    except Exception:  # noqa: BLE001 - unknown: run it
        return False


def left_behind(task_id: str, *, client_factory: Callable[[], Any] | None = None, prefix: str | None = None) -> bool:
    """Whether this turn began before, on a machine that went away while nothing looked for it (its record is from before): the
    broker hands its message back hours later, and it is not answered any more. Never raises."""
    pre = _prefix() if prefix is None else prefix
    try:
        raw = _client(client_factory).hget(pre + CLAIMS_KEY, task_id)
        return bool(raw) and _kept(raw) is None
    except Exception:  # noqa: BLE001 - unknown: run it
        return False


def holds_place(client: Any, task_id: str, *, prefix: str | None = None) -> bool:
    """Whether a turn with no running mark still holds its place in its conversation's line (talk_order): its machine
    was lost and the sweep has not asked it again yet (its claim is still recorded), or it was asked again and the next
    attempt has not started. Never raises (False: the line goes on as before)."""
    pre = _prefix() if prefix is None else prefix
    try:
        return bool(_kept(client.hget(pre + CLAIMS_KEY, task_id))
                    or client.exists(pre + REASKED_KEY_TEMPLATE.format(task_id=task_id)))
    except Exception:  # noqa: BLE001 - unknown: the turn is taken as gone after GONE_S, as before
        return False


def lost_readings(*, client_factory: Callable[[], Any] | None = None, prefix: str | None = None) -> list[dict]:
    """The arguments of every recorded reading whose running mark is gone, each given to one sweep only. Never raises."""
    pre = _prefix() if prefix is None else prefix
    out: list[dict] = []
    try:
        client = _client(client_factory)
        for field, raw in (client.hgetall(pre + READINGS_KEY) or {}).items():
            task_id, rec = _text(field), _kept(raw)
            if rec and not client.exists(running_key(pre, task_id)) and client.hdel(pre + READINGS_KEY, task_id):
                out.append(dict(rec.get("kwargs") or {}))
    except Exception as exc:  # noqa: BLE001 - the next sweep reads again, and the page asks too (read_again_if_lost)
        logger.info("lost readings: the readings in flight were not read (%s)", type(exc).__name__)
    return out


def sweep(*, enqueue: Callable[[dict, int, str], None], client_factory: Callable[[], Any] | None = None,
          prefix: str | None = None) -> dict:
    """Every recorded turn whose running mark is gone, queued again as the next attempt (`enqueue(kwargs, attempt,
    task_id)`); one that could not be queued stays recorded for the next sweep. {"retried": [...]}. Never raises."""
    pre = _prefix() if prefix is None else prefix
    out: dict[str, list[str]] = {"retried": []}
    try:
        client = _client(client_factory)
        claims = client.hgetall(pre + CLAIMS_KEY) or {}
    except Exception as exc:  # noqa: BLE001 - the next sweep reads again
        logger.info("lost talk: the turns in flight were not read (%s)", type(exc).__name__)
        return out
    for field, raw in claims.items():
        task_id = _text(field)
        try:
            rec = _kept(raw)
            if rec is None or client.exists(running_key(pre, task_id, RUNNING_TALK_KEY_TEMPLATE)):
                continue                                   # from before, or alive: its process refreshes the mark
            if not client.hdel(pre + CLAIMS_KEY, task_id):
                continue                                   # another sweep took it, or the turn just ended
            kwargs, attempt = dict(rec.get("kwargs") or {}), int(rec.get("attempt") or 1)
            client.set(pre + ATTEMPT_KEY_TEMPLATE.format(task_id=task_id), str(attempt + 1), ex=ATTEMPT_TTL_S)
            client.set(pre + REASKED_KEY_TEMPLATE.format(task_id=task_id), "1", ex=ATTEMPT_TTL_S)
            try:
                enqueue(kwargs, attempt + 1, task_id)
            except Exception:
                client.hset(pre + CLAIMS_KEY, task_id, _record(kwargs, attempt + 1))
                raise
            out["retried"].append(task_id)
            logger.warning("lost talk: turn %s lost its machine - asked again as attempt %s", task_id, attempt + 1)
        except Exception:  # noqa: BLE001 - one turn never stops the sweep of the others
            logger.warning("lost talk: turn %s was not handled", task_id, exc_info=True)
    return out


__all__ = ["ATTEMPT_ARG", "ATTEMPT_KEY_TEMPLATE", "ATTEMPT_TTL_S", "CLAIMS_KEY", "READINGS_KEY", "REASKED_KEY_TEMPLATE", "claimed", "holds_place", "left_behind",
           "lost_readings", "superseded", "sweep"]
