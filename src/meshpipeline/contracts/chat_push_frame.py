# Responsibility: THE CHAT SOCKET'S FRAME: what the page's socket (api/v1/ws.chat_stream) sends for one message read off a
#   conversation's push channel - the message as JSON again when it is a dict of the page's fields only, else nothing.
# Owns: frame_of.
# Boundaries: pure. No socket, no Redis; json.loads raising anything but a decode error (an int past Python's digit limit,
#   nesting past the recursion limit) is the socket's to handle, as before.
# Collaborates with: api/v1/ws.py (sends the frame), contracts/chat_push_payloads.py (FIELDS).
from __future__ import annotations

import json

from meshpipeline.contracts.chat_push_payloads import FIELDS


def frame_of(got: str) -> str | None:
    """The text the page's socket sends for `got`, one message off the conversation's channel, or None (not JSON, or
    not a dict of the page's fields only: api/v1/ws.py forwards nothing else)."""
    try:
        data = json.loads(got)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, dict) and set(data) <= FIELDS:
        return json.dumps(data)
    return None


__all__ = ["frame_of"]
