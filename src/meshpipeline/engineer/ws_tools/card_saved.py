# Responsibility: THE USER'S SAVES ON THE CARD, AS OPUS'S NEXT-TURN CONTEXT (Areen, 21 Dec: "Save, then Proceed"): what
#   the user changed on the card and saved since Opus's last turn, said once at the start of its next turn.
# Owns: the turn_context hook that carries those lines; the reply_check hook that keeps the plan's line on the card and
#   the commands saying the same (a card said 5 layers in its line and 7 in its row).
# Boundaries: no turn is started for a Save and nothing is written in the chat; the lines were made when the Save was
#   taken into the record (application/card_form.take) and are cleared once said. A hook that fails is logged by the
#   registry and skipped.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/card_form.py.
from __future__ import annotations

from typing import Any

from meshpipeline.engineer import ws_registry as REG


@REG.hook("turn_context")
def card_saved(session) -> str | None:
    from meshpipeline.application import card_form as CF
    return CF.next_turn_words(session) or None


@REG.hook("reply_check")
def plan_line_agrees(session: Any, message: str) -> dict[str, Any] | None:
    """The reply goes back once when it leaves a line on the card that its commands have changed under: Opus writes the
    line again, or sets the commands it meant. Said twice, the card shows its rows alone (card_form.plan_line)."""
    from meshpipeline.application import card_form as CF
    s, t = session.s, session.t
    # (a line given with this reply is written beside the commands as they stand: Opus's own, checked by Opus)
    if t.get("running") or t.get("plan_line_sent_back") or t.get("reply_plan") or not s.get("plan_to_build"):
        return None
    off = CF.plan_line_off(s.get("card_plan"), s.get("controls"), s.get("card_plan_controls"), s.get("card_plan_since"))
    if not off:
        return None
    t["plan_line_sent_back"] = True
    return {"refused": f"the plan's line on the card and what is set say different things: {off}. Give `plan` again as "
                       "the card and the commands are now, or set the commands you meant first."}
