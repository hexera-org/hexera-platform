# Responsibility: Push a chat reply's live state to the page the moment it changes: the AI mesh engineer's status line while it works ("Building mesh 2…"), its thinking lines and reply text as they stream, and the word that its checked reply is ready.
# Owns: the payload shapes (built in contracts/chat_push_payloads.py: {key, status, doing?, unasked?} and {key, status: live, text, plan, lines, thought_s}) and the port the runtime binds (set_chat_push); publishing never raises.
# Boundaries: the streamed text is not the kept reply - the page still fetches the checked reply from its route and replaces what streamed (saying so when it differs); no socket handling (api/v1/ws.py); no Redis (adapters/event_stream/redis.py binds it).
# Collaborates with: application/engineer_chat.py (publishes), api/v1/ws.py (the page's socket), runtime/composition.py (binds the Redis side).
"""THE CHAT'S PUSH (Areen, 15 Dec: a reply shows the moment it is ready, the 10 s poll only as the fallback).

A message to the AI mesh engineer is answered by a worker. While it works, each tool it runs is said as a short status
line in plain words from the tool itself (never a number not measured); once its reply has passed the number check,
the page is told it is ready and fetches it. Both go over this port when the runtime has bound one; with none bound,
publishing does nothing and the page's poll carries the same states.

LIVE (Areen, 17 Dec: the chat should feel like Claude; this replaces the 15 Dec "no reply text early" rule): while a
talk reply is written, its own thinking lines and the reply text so far go here too (status "live"). The page shows
them at once; the checked reply it fetches at the end takes their place. With no push bound, the poll shows the checked
reply only, as before.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, Protocol

from meshpipeline.contracts.chat_push_payloads import (  # noqa: F401 - re-exported
    CARD,
    DONE,
    EVENT_FIELDS,
    FAILED,
    FIELDS,
    LIVE,
    LIVE_CARD,
    LIVE_FIELDS,
    LIVE_TEXT_CHARS,
    RETRYING,
    STOPPED,
    STUDY,
    THINKING,
    VIEW,
    WORKER,
    event_payload,
    live_payload,
    payload,
)

logger = logging.getLogger(__name__)


class ChatListener(Protocol):
    async def open(self) -> None: ...

    async def next(self, timeout: float) -> str | None: ...

    async def close(self) -> None: ...


_publish: Callable[[str, str], None] | None = None
_listen: Callable[[str], ChatListener] | None = None


def set_chat_push(publish: Callable[[str, str], None] | None, listen: Callable[[str], ChatListener] | None) -> None:
    global _publish, _listen
    _publish, _listen = publish, listen


def publish(session_id: str, key: str, status: str, doing: str = "", *, unasked: bool = False) -> None:
    """Tell a page watching this conversation what its reply is doing. Never raises: the poll is the fallback."""
    if _publish is None:
        return
    try:
        _publish(str(session_id), json.dumps(payload(key, status, doing, unasked=unasked)))
    except Exception:  # noqa: BLE001 - a push that fails is caught up by the page's poll
        logger.info("chat push: not sent - session=%s", session_id, exc_info=True)


def publish_live(session_id: str, key: str, live: dict[str, Any]) -> None:
    """What the reply's writer has written so far. Never raises: a page that misses it gets the checked reply."""
    if _publish is None:
        return
    try:
        _publish(str(session_id), json.dumps(live_payload(key, live)))
    except Exception:  # noqa: BLE001 - the checked reply comes all the same
        logger.info("chat push: live text not sent - session=%s", session_id, exc_info=True)


def publish_event(session_id: str, status: str, body: dict[str, Any]) -> None:
    """A workspace push on /ws/chat/{sid}/stream: {"status": status, **body} - a view, a card, a study or a worker
    (contract 8.7; engineer/ws_registry.emit_card / emit_view build the first two). Never raises: the page reads the same
    from the history and the study read."""
    if _publish is None:
        return
    got = event_payload(status, body)
    if got is None:
        logger.warning("chat push: a %s event was not sent (a field the socket does not forward: %s) - session=%s",
                       status, sorted(set(body or {}) - FIELDS), session_id)
        return
    try:
        _publish(str(session_id), json.dumps(got, default=str))
    except Exception:  # noqa: BLE001
        logger.info("chat push: %s event not sent - session=%s", status, session_id, exc_info=True)


def listener(session_id: str) -> ChatListener | None:
    """The page's side: this conversation's pushes, or None when the runtime bound no push (the page polls)."""
    return _listen(str(session_id)) if _listen is not None else None


__all__ = ["CARD", "DONE", "EVENT_FIELDS", "FAILED", "FIELDS", "LIVE", "LIVE_CARD", "RETRYING", "STOPPED", "STUDY",
           "THINKING", "VIEW", "WORKER",
           "ChatListener", "event_payload", "listener", "live_payload", "payload", "publish", "publish_event",
           "publish_live", "set_chat_push"]
