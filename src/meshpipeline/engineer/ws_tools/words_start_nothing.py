# Responsibility: WORDS START NOTHING (Areen, 18 Dec: Opus said "I'm starting the build now" after a typed yes, and
#   nothing had started): the reply_check hook that sends a reply saying a run starts or has started back to Opus to
#   rewrite, when only the card's Proceed starts one (application.md 17: it used to cut the sentence by regex).
# Boundaries: words only; nothing here starts, stops or changes a build, and Opus's words are never cut or added to:
#   the reply is sent back with the plain reason, at most SEND_BACKS times a turn; past that it goes as Opus wrote it
#   and the turn record says so (t["unchecked_started"]). Lead replies with no run going only (a run that is going did
#   start).
# Collaborates with: engineer/session.py (_t_reply runs the reply_check hook point), engineer/ws_registry.py,
#   application/started_claims.py (the reader of Opus's reply), application/card_rule.py (PRESS_ONLY).
from __future__ import annotations

import logging
from typing import Any

from meshpipeline.application import started_claims as SC
from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

#: how many times one turn's reply is sent back for saying a run started
SEND_BACKS = 2


@REG.hook("reply_check")
def reply_check(session: Any, message: str) -> dict[str, Any] | None:
    """{"refused": why} to send the reply back for Opus to rewrite; None when it goes as it is."""
    if getattr(session, "role", "lead") != "lead":
        return None
    t = getattr(session, "t", None)
    t = t if isinstance(t, dict) else {}
    if t.get("running"):
        return None
    found = SC.started_said(message)
    if not found:
        return None
    sent_back = t.setdefault("reply_sent_back", [])
    if sent_back.count("started") >= SEND_BACKS:
        logger.info("words start nothing: the reply still says a run started after %d send-backs; it goes as Opus "
                    "wrote it: %s", SEND_BACKS, found)
        t.setdefault("unchecked_started", []).append({"message": message, "sentences": found})
        return None
    sent_back.append("started")
    from meshpipeline.application.card_rule import PRESS_ONLY
    return {"refused": f"nothing has started: no run starts from words, {PRESS_ONLY}. Rewrite the reply without saying "
                       f"a build or run starts or has started ({'; '.join(found)})."}


__all__ = ["SEND_BACKS", "reply_check"]
