# Responsibility: Tell a question about the summary from a request to change it.
# Owns: the words that make a question a change, and the questions that are about the user's own tool.
# Boundaries: it reads one message; what the answer does to the summary is agents/intake/approval.py's.
from __future__ import annotations

import re

from meshpipeline.agents.intake import vocabulary as _vocab

#: Words that make a question a request for a change ("can you make it finer?", "could we use
#: cfMesh instead?"): such a message is a correction, as before, and the summary is redone.
_CHANGE_WORDS = frozenset({
    "make", "change", "set", "switch", "increase", "decrease", "raise", "lower", "add",
    "remove", "drop", "refine", "finer", "coarser", "instead", "rather", "replace", "move",
    "rename", "turn", "enable", "disable", "include", "exclude", "more", "less", "fewer",
    "bigger", "smaller", "larger", "different", "another", "other", "try", "redo", "edit",
})


#: A QUESTION ABOUT WHAT THE USER THEMSELVES SHOULD DO in their own tool ("which parts should I set
#: as bonded contacts in my solver?", "do I need to add a load case?"): its change word is the user's
#: own action, never a change to the summary. The demo dry run of 2 Nov read the stud punch's "Which
#: tool parts should I set as bonded contacts?" as a change: the summary was thrown away, and the
#: "Yes, go ahead." after it was asked to confirm the same summary again. "Can I ...?" is not here -
#: "can I add more layers?" is a request.
_SELF_DIRECTED = re.compile(r"\b(?:should|do|does|must)\s+i\b|\bi\s+(?:need|have)\s+to\b")
#: Change words that are a change only in some phrases: "turn" in "how did the mesh turn out?"
#: asks, "turn the layers off" changes.
_PHRASED_CHANGE = {"turn": re.compile(r"\bturn(?:s|ed)?\s+(?:\w+\s+){0,2}(?:on|off|up|down)\b")}


def is_question(message: str, engine: str = "") -> bool:
    """Whether the answer to a summary only ASKS something about it: it has a question mark, no
    word that asks for something to be different, and names no engine but the summary's own
    ("which mesher will you use?" asks; "could we use cfMesh?" changes). A question about what the
    user should do in their own solver asks, whatever verb it uses."""
    text = str(message or "")
    if "?" not in text:
        return False
    low = text.casefold()
    words = re.findall(r"[a-z]+", low)
    if not words or _vocab.engines_named_in(text, (engine or "").strip().lower()):
        return False
    if _SELF_DIRECTED.search(low):
        return True
    for w in words:
        if w in _CHANGE_WORDS:
            phrased = _PHRASED_CHANGE.get(w)
            if phrased is None or phrased.search(low):
                return False
    return True


__all__ = ["is_question"]
