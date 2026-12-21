# Responsibility: The rules every sentence the intake's model writes is held to, whichever step asks for it.
# Owns: the reply's length and time limits, where a reply came from, the voice and language blocks of its prompt, and the
#       readings the guards share: the numbers in a text, a rule id, banned words and filler.
# Boundaries: pure over text. What a sentence must say is each guard's own (plan_reply, step_ack, conditions_reply).
"""THE SHARED HALF OF THE GUARDS. A reply the model writes at the plan step (plan_reply), after a typed answer (step_ack) or for the
flow conditions (conditions_reply) speaks in one voice and never cites a rule, exclaims or promises to keep things in mind."""
from __future__ import annotations

import re

#: the longest a reply may be, in characters (CHAT-new1: room for every ask of a message, three or four of them)
MAX_CHARS = 400
#: how long the model may take before the plain sentence is said
TIMEOUT_S = 6.0
#: where a reply came from (logged for debugging, never shown)
SOURCE_MODEL, SOURCE_FALLBACK = "model", "fallback"


def block_voice() -> str:
    return ("You write the meshing app's chat line to an engineer while they set up a mesh. Answer THE PERSON in "
            "plain notices about the plan, never in the first person: no 'I', 'me', 'my', 'we' or 'our' ('Face 23 "
            "gets 1 mm elements', 'finer at that hole', 'taken as the 22 mm hole'), contractions, everyday words. "
            "Open with what is set, not with filler: never 'Noted', 'Got it', 'Sounds good' or 'kept in mind'. Only "
            "a question like 'can you do X?' may get a one-word 'Yes,' or 'Sure,' first. When something could NOT "
            "be done, or the place is not clear, say it straight ('where the lip is isn't clear', 'two rows round "
            "the holes can't be set'). Never tell them to type, say, tell or send anything again. Say what is set "
            "and where, as short as it can be said: the fewest sentences that hold every ask. No exclamation marks, "
            "no emoji, no 'Certainly', no 'Great question', no 'As an AI'.\n")


def block_language() -> str:
    return ("Answer in the language the user wrote in. Plain text only: no markdown, no lists, no quotes around the "
            f"whole reply. At most {MAX_CHARS} characters.\n")


_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_RULE_ID = re.compile(r"\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)*-\d+\b")
_BANNED = re.compile(r"!|\bcertainly\b|\bas an ai\b|\bgreat question\b|[\U0001F300-\U0001FAFF☀-➿]", re.I)
#: CHAT-new2: filler and the empty promise - never said in a reply to a mesh ask ("Noted. I'll keep 5 mm quads and two
#: rows around every hole in mind", 3 Dec, then "no mesh setting of ours matches it" one line later)
_FILLER = re.compile(r"\b(?:noted|got it|sounds good|in mind|bear (?:that|it) in mind)\b", re.I)


def cites_a_rule(text: str) -> bool:
    """Whether a reply holds a rule id ("NOTE-19"): those are ours, never said."""
    return bool(_RULE_ID.search(text))


def is_banned(text: str) -> bool:
    """An exclamation, a stock phrase or an emoji."""
    return bool(_BANNED.search(text))


def is_filler(text: str) -> bool:
    """Filler or the empty promise ("noted", "in mind")."""
    return bool(_FILLER.search(text))


def numbers(text: str) -> set[str]:
    """The numbers a text holds, each written one way (\"2,50\" is \"2.5\")."""
    return {n.replace(",", ".").rstrip("0").rstrip(".") if "." in n.replace(",", ".") else n
            for n in _NUM.findall(str(text or ""))}


__all__ = ["MAX_CHARS", "SOURCE_FALLBACK", "SOURCE_MODEL", "TIMEOUT_S", "block_language", "block_voice",
           "cites_a_rule", "is_banned", "is_filler", "numbers"]
