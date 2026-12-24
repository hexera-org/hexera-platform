# Responsibility: WHAT AN OLDER CHANGE CARD'S PRESS SAYS ON A PART OPUS OWNS NOW (split out of
#   application/card_press._change_to_opus): the turn nobody typed that hands the card's messages to Opus, and the line
#   the user reads at that press.
# Owns: change_words.
# Boundaries: pure - values in, values out; no store, no session (card_press asks Opus with the turn's text through
#   engineer_chat.ask and keeps the line in the chat). Its words are application/card_view.py's; a message's own words
#   are application/followup_card.quoted's.
# Collaborates with: application/card_press.py, rust/change-press-rs (its Rust port).
from __future__ import annotations

from typing import Any

from meshpipeline.application.card_view import CHANGE_PRESSED_TEXT, CHANGE_TO_OPUS
from meshpipeline.application.followup_card import quoted


def change_words(notes: list[dict[str, Any]]) -> tuple[str, str]:
    """(the turn's text Opus reads, the line the user reads) for an older change card holding these messages."""
    said = quoted(notes) or "(no words)"
    return CHANGE_PRESSED_TEXT.format(said=said), CHANGE_TO_OPUS.format(said=said)


__all__ = ["change_words"]
