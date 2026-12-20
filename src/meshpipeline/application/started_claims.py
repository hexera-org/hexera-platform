# Responsibility: Words start nothing (Areen, 18 Dec): whether a reply of Opus's says a run starts or has started, when
#   only the card's Proceed starts one - read by the reply_check hook that sends such a reply back to Opus to rewrite
#   (engineer/ws_tools/words_start_nothing). Opus's words are never cut here.
# Boundaries: it reads OPUS'S reply only, never the user's words (the model reads meaning: engineer rules); it starts
#   and stops nothing, and changes no text.
# Collaborates with: engineer/ws_tools/words_start_nothing.py (the hook), engineer/session.py (_t_reply runs it).
from __future__ import annotations

import re

_DOES = (r"(?:start(?:ing|ed|s)?|kick(?:ing|ed)?\s+off|launch(?:ing|ed)?|re-?mesh(?:ing|ed)?|mesh(?:ing)?|"
         r"build(?:ing)?|run(?:ning)?)")
_WHAT = r"(?:(?:the|a|your|this|that)\s+)?(?:new\s+|finer\s+|refined\s+)?(?:build|mesh|run|re-?mesh|meshing|it|job)\b"
_STARTED = re.compile(
    rf"\b(?:i'?m|i\s+am|i'?ll|i\s+will|i'?ve|i\s+have|we'?re|i)\s+(?:now\s+)?{_DOES}\s+{_WHAT}"
    rf"|(?:^|[.!?]\s*)\s*{_DOES}\s+(?:{_WHAT}\s*)?now\b"
    r"|\b(?:build|run|mesh|re-?mesh|job)\s+(?:has|is)\s+(?:started|starting|under\s?way|queued|running)\b",
    re.IGNORECASE)


def started_said(reply: str) -> list[str]:
    """WORDS START NOTHING (18 Dec, Areen on dev: Opus said "I'm starting the build now" after a typed yes, and nothing
    had): each sentence of the reply that says a run starts or has started and does not send the user to Proceed. []
    when there is none."""
    parts = re.split(r"(?<=[.!?])\s+", str(reply or ""))
    return [p.strip() for p in parts if _STARTED.search(p) and "proceed" not in p.lower()]


__all__ = ["started_said"]
