# Responsibility: WHAT KEEPS PROCEED CLOSED, TOLD TO OPUS (22 Dec, real Opus on a file that states no unit: "press Proceed
#   to start it" to a user whose Proceed was closed until the unit was set): every reason there is, with what Opus does
#   about it, as a fact of the turn - at its start and again when a step of it opens or closes something.
# Boundaries: facts only: the reasons are application/card_press.held's, the same the page says beside the button, and
#   Opus's words are its own. Conversations only: a build turn is the run itself, and a study worker answers nobody.
# Collaborates with: application/card_press.py (told_to_opus), engineer/session.py (_part_news says each item the first
#   time and when it changes), engineer/ws_registry.py.
from __future__ import annotations

import logging
from typing import Any

from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

KEY = "proceed"
CLOSED = ("PROCEED IS CLOSED for this part, and its button does nothing while it is: {why}. Your reply says what it waits "
          "for and asks for what only the user can give; it never tells them to press Proceed while this stands.")
OPEN = "PROCEED IS OPEN NOW: nothing holds the card's button back any more."


@REG.hook("turn_facts")
async def proceed_fact(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the reasons Proceed is closed; that it is open again, once it was said to be closed; else []."""
    sid, t = str(getattr(session, "session_id", "") or ""), getattr(session, "t", None) or {}
    if not sid or t.get("mode") != "talk" or getattr(session, "role", "lead") != "lead":
        return []
    from meshpipeline.application import card_press as CP
    try:
        held = await CP.told_to_opus(sid)
    except Exception:  # noqa: BLE001 - the turn goes on; a press still says its reason
        logger.warning("proceed closed: what holds it was not read - session=%s", sid, exc_info=True)
        return []
    if held:
        return [{"key": KEY, "text": CLOSED.format(why="; ".join(h.opus for h in held))}]
    return [{"key": KEY, "text": OPEN}] if KEY in (getattr(session, "s", None) or {}).get("facts_said", {}) else []


__all__ = ["CLOSED", "KEY", "OPEN", "proceed_fact"]
