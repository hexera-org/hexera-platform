# Responsibility: THE CHAT PUSH'S PAYLOADS: the shapes a pushed message has ({key, status, doing?, unasked?}, the live
#   {key, status: live, text, plan, lines, thought_s} and a workspace event {status, **body}) and the states and fields
#   they may carry.
# Owns: the status names, FIELDS / LIVE_FIELDS / EVENT_FIELDS, LIVE_TEXT_CHARS, payload, live_payload, event_payload.
# Boundaries: pure. No publishing, no port binding, no socket (contracts/chat_push.py publishes and re-exports these).
# Collaborates with: contracts/chat_push.py (publishes them), contracts/engine_text.py (tool names written out),
#   api/v1/ws.py (forwards FIELDS only).
from __future__ import annotations

import re
from typing import Any

#: the states a payload may carry. ONE TURN PER MESSAGE, IN ORDER (20 Dec): "thinking" with no words is the first sign
#: the worker is on message `key` (the page moves its one mark under it); "thinking" with `doing` is one of its steps;
#: "live" its text so far; "retrying" its model call failed and is asked once more; "done" | "failed" | "stopped" its
#: end (the page then fetches the checked reply). A turn nobody typed carries `unasked: true` on its first push.
THINKING, DONE, FAILED, LIVE, RETRYING, STOPPED = "thinking", "done", "failed", "live", "retrying", "stopped"
#: THE WORKSPACE'S PUSHES (contract workspace-v1 8.7): Opus opens a view, a card lands in the chat, a study and its
#: workers move. Sent with publish_event; each may carry its turn's `key`, so the page puts it where its event began.
VIEW, CARD, STUDY, WORKER = "view", "card", "study", "worker"
#: the part's one live card has changed ({id, revision, state}): the page reads it again (GET /chat/card/{sid})
LIVE_CARD = "live_card"
EVENT_FIELDS = ("show", "card", "study", "worker", "study_id", "live_card")
#: the fields a live payload may carry, and the most text one carries (a reply is one short chat message)
LIVE_FIELDS = ("text", "plan", "lines", "thought_s")
LIVE_TEXT_CHARS = 8000
#: every field a pushed payload may have (api/v1/ws.py forwards nothing else)
FIELDS = frozenset({"key", "status", "doing", "unasked", *LIVE_FIELDS, *EVENT_FIELDS})


def payload(key: str, status: str, doing: str = "", *, unasked: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"key": str(key), "status": status}
    if doing:
        out["doing"] = str(doing)[:120]
    if unasked:
        out["unasked"] = True
    return out


#: a code name in running text (the engineer's own tools: set_size, look_views): written as words before it is shown
_CODE_NAME = re.compile(r"\b([a-z]+(?:_[a-z0-9]+)+)\b")


def _plain(text: str) -> str:
    from meshpipeline.contracts.engine_text import without_tool_names
    return _CODE_NAME.sub(lambda m: m.group(1).replace("_", " "), without_tool_names(text))


def live_payload(key: str, live: dict[str, Any]) -> dict[str, Any]:
    """{key, status: live, text, plan, lines, thought_s} - as the page reads them, tool and code names written out of
    the text (the checked reply that follows is held to the same)."""
    out: dict[str, Any] = {"key": str(key), "status": LIVE}
    for f in ("text", "plan"):
        if isinstance(live.get(f), str) and live[f]:
            out[f] = _plain(live[f])[:LIVE_TEXT_CHARS]
    lines = live.get("lines")
    if isinstance(lines, list):
        out["lines"] = [_plain(str(x))[:200] for x in lines[-12:]]
    if isinstance(live.get("thought_s"), (int, float)):
        out["thought_s"] = round(float(live["thought_s"]), 1)
    return out


def event_payload(status: str, body: dict[str, Any]) -> dict[str, Any] | None:
    """{"status": status, **body}, or None when a field is one the page's socket does not forward (FIELDS)."""
    out: dict[str, Any] = {"status": str(status)}
    for f, v in (body or {}).items():
        if f not in FIELDS or f == "status":
            return None
        out[f] = v
    return out


__all__ = ["CARD", "DONE", "EVENT_FIELDS", "FAILED", "FIELDS", "LIVE", "LIVE_CARD", "LIVE_FIELDS", "LIVE_TEXT_CHARS",
           "RETRYING", "STOPPED", "STUDY", "THINKING", "VIEW", "WORKER",
           "event_payload", "live_payload", "payload"]
