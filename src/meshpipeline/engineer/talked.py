# Responsibility: THE PART'S CHAT AS TEXT, for an Opus that was not there for it (the_pipeline step 4: the building Opus has
#   the whole chat): a study's or family's worker, and a new thread on a part already talked about (another analysis or flow).
# Boundaries: pure over the record's chat (engineer/session: s["chat"]). Every message of the user and every answer they were
#   given, whole and in order; nothing is shortened, picked out or read for meaning. What the app told Opus is not chat.
# Collaborates with: engineer/session.py (_turn), application/study_workers.py (brief_words).
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

WHO = {"user": "USER", "assistant": "OPUS"}
HEAD = ("THE CHAT ABOUT THIS PART SO FAR, every message as it was written, oldest first (USER: the user's own words; OPUS: what "
        "they were answered):")


def _picked(e: dict[str, Any]) -> str:
    names = [str(p.get("label") or p.get("face") or p.get("edge") or "") for p in e.get("picks") or [] if isinstance(p, dict)]
    return f" [with {', '.join(n for n in names if n)} picked]" if any(names) else ""


def text(chat: Iterable[Any] | None) -> str:
    """The chat as text; "" when nobody said anything."""
    lines = [f"{WHO[e['role']]}: {str(e.get('text') or '').strip()}{_picked(e)}" for e in chat or []
             if isinstance(e, dict) and e.get("role") in WHO and str(e.get("text") or "").strip()]
    return HEAD + "\n" + "\n".join(lines) if lines else ""


__all__ = ["HEAD", "text"]
