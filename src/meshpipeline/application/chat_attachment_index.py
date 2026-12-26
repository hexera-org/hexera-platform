# Responsibility: The session's attachment index read as a message or note reads it (application/chat_attachments, NOTE-16): which ids the session holds, and their public rows in the order sent.
# Owns: nothing of its own - each definition is chat_attachments' own, moved here unchanged so the Rust front door can run the same rule (rust/chat-attachment-index-rs; chat_attachments imports them back, and every caller reads them there).
# Boundaries: pure - no store, no database, no clock; the index is the session's `attachments` column as read.
# Collaborates with: application/chat_attachments (the reads, the keeping), application/chat_attachment_rules (the public row), rust/app units/chat_message_files.rs.
"""THE SESSION'S ATTACHMENT INDEX AS A MESSAGE READS IT (docs/RULES.md NOTE-16), moved unchanged out of
application/chat_attachments."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any

from meshpipeline.application.chat_attachment_rules import public

_ID = re.compile(r"^[0-9a-f]{16}$")


def index_of(session: Any) -> dict:
    raw = getattr(session, "attachments", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def resolve(session: Any, ids: Iterable[Any]) -> list[dict]:
    """The public rows of the ids this session holds, in the order sent, each once; an id it does not hold is
    dropped (never another session's file)."""
    index, out, seen = index_of(session), [], set()
    for raw in ids or ():
        aid = str(raw.get("id") if isinstance(raw, Mapping) else raw or "")
        if aid in index and aid not in seen and _ID.match(aid):
            seen.add(aid)
            out.append(public(aid, index[aid]))
    return out


def resolved(attachments: Any, ids: Any) -> list[dict]:
    """resolve() over a session whose attachment index (its `attachments` column, as read) is `attachments`."""
    return resolve(SimpleNamespace(attachments=attachments), ids)


__all__ = ["resolved"]
