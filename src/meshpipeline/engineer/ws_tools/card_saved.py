# Responsibility: THE USER'S SAVES ON THE CARD, AS OPUS'S NEXT-TURN CONTEXT (Areen, 21 Dec: "Save, then Proceed"): what
#   the user changed on the card and saved since Opus's last turn, said once at the start of its next turn.
# Owns: the turn_context hook that carries those lines.
# Boundaries: no turn is started for a Save and nothing is written in the chat; the lines were made when the Save was
#   taken into the record (application/card_form.take) and are cleared once said. A hook that fails is logged by the
#   registry and skipped.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/card_form.py.
from __future__ import annotations

from meshpipeline.engineer import ws_registry as REG


@REG.hook("turn_context")
def card_saved(session) -> str | None:
    from meshpipeline.application import card_form as CF
    return CF.next_turn_words(session) or None
