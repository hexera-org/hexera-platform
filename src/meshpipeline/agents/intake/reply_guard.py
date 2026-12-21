# Responsibility: THE TRUTH CHECK of a chat reply (CHAT-llm1): what in it claims the app did something it did not, and the
#       app's internal record kept out of what is said.
# Boundaries: pure over the reply, the turn's note and the conversation; it words no reply.
# Collaborates with: agents/intake/reply_did.py (the did-list's statuses), agents/intake/reply_writer.py (which
#                    re-exports it and asks the model once more when it finds something).
"""THE TRUTH CHECK: mechanical and narrow - a claim that something was set when nothing was, a size said as set that the
turn did not set, an element or cell count given for this mesh that nobody holds."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake.reply_did import SET, SET_DIFFERENTLY, SETS

#: the app's internal record of a stage (application/geometry_confirmation, the console's geometry form): read by the
#: intake, never words for the user
INTERNAL_MARKS = ("GEOMETRY CHECK (confirmed by the user):", "GEOMETRY CHECK (drawing your part):")
_INTERNAL = re.compile(r"GEOMETRY CHECK \((?:confirmed by the user|drawing your part)\)|\binput_kind\b|"
                       r"\bmesh_fidelity\b|\b(?:solid|fluid|body)-(?:body|assembly|domain|surface)\b", re.I)


def is_internal(m: Any) -> bool:
    """A stored message that is the app's own record of a stage, not words anyone said. Pure."""
    return isinstance(m, Mapping) and str(m.get("content") or "").lstrip().startswith(INTERNAL_MARKS)


def leaks(text: str) -> str:
    """The app's internal record quoted in a reply ("" when none is): the stage marks, its enum words. Pure."""
    m = _INTERNAL.search(str(text or ""))
    return m.group(0) if m else ""


def without_internal(text: str) -> str:
    """`text` with any paragraph that quotes the app's internal record left out (the intake loop's answer, which reads
    that record and has no correction ask). Pure."""
    paras = re.split(r"\n\s*\n", str(text or ""))
    return "\n\n".join(p for p in paras if not leaks(p)).strip()


_UNIT = (r"mm|millimet(?:re|er)s?|cm|µm|um|microns?|m/s|met(?:re|er)s?|m|inch(?:es)?|%|°\s*c|deg(?:rees)?|"
         r"sec(?:onds?)?|min(?:utes?)?|hours?|k|thousand|million|elements?|cells?|tets?|hexes|nodes?")
#: a number with its unit ("0.5 mm", "360k", "1.2 million elements", "20 m/s")
_WITH_UNIT = re.compile(rf"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(?:x\s*\d+(?:[.,]\d+)?\s*)*({_UNIT})(?![\w/])", re.I)
_LENGTH = re.compile(r"^(?:mm|millimet|cm|µm|um|micron|m$|met|in$|inch)", re.I)
_MAGNITUDE = re.compile(r"^(?:k|thousand|million)$", re.I)
_COUNT_NOUN = re.compile(r"^(?:elements?|cells?|tets?|hexes|nodes?)$", re.I)
#: "2 elements through the wall" is talk about a wall, not a mesh size: a count is a size from here up
COUNT_FROM = 100.0


def _countish(num: str, unit: str) -> bool:
    """A number that states a mesh size: a magnitude ("360k", "1.2 million") or a count of elements from COUNT_FROM."""
    u = unit.strip()
    if _MAGNITUDE.match(u):
        return True
    try:
        return bool(_COUNT_NOUN.match(u)) and float(num) >= COUNT_FROM
    except ValueError:
        return False


#: a claim that the app DID something to this mesh (first person, or "is now set")
_CLAIM = re.compile(r"\b(?:i(?:'| ha)ve (?:set|put|applied|added|changed|made|refined|coarsened)|i set|i applied|"
                    r"i changed|i refined|(?:is|are) now (?:set|applied)|(?:is|are) (?:set|applied)(?! (?:when|once|at|"
                    r"during|by|in|later|before))|has been (?:set|applied|changed)|have been (?:set|applied|changed))\b",
                    re.I)
_NEGATED = re.compile(r"(?:n't|n’t|\bnot|\bnever|\bno|\bnothing|\bnone|\bcannot|\byet to)\b[^.;]{0,30}$", re.I)
_CONDITION = re.compile(r"(?:\bwhether|\bif|\bonce|\bwhen|\bwant me to|\bshall i|\bcould|\bwould)\b[^.;,]{0,40}$",
                        re.I)
#: a sentence about THIS mesh's size (not a textbook figure): "the plan has", "your mesh", "that comes to"
_THIS_MESH = re.compile(r"\b(?:the plan|this mesh|your mesh|the mesh will|it(?:'ll| will) (?:be|have|come)|"
                        r"that(?:'ll| will) (?:be|give|come)|comes? to|you(?:'ll| will) get|planned|we(?:'ll| will) "
                        r"get)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.?!])\s+")


def _norm_num(n: str) -> str:
    n = n.replace(",", ".")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n or "0"


def _numbers(text: str) -> set[str]:
    return {_norm_num(n) for n in re.findall(r"\d+(?:[.,]\d+)?", str(text or ""))}


def _set_values(b: Mapping) -> set[str]:
    """The numbers really set this turn: all of a set item's; of an item set differently, only those of what was set
    instead (its why and place) - never the value asked for."""
    out: set[str] = set()
    for i in b.get("did_this_turn") or ():
        if i.get("status") == SET:
            out |= _numbers(json.dumps(i, ensure_ascii=False))
        elif i.get("status") == SET_DIFFERENTLY:
            out |= _numbers(f"{i.get('why') or ''} {i.get('where') or ''}")
    return out


def _claims(sentence: str) -> bool:
    return any(not (_NEGATED.search(sentence[:m.start()]) or _CONDITION.search(sentence[:m.start()]))
               for m in _CLAIM.finditer(sentence))


def check(reply: str, b: Mapping, *, conversation: Sequence[Any] = ()) -> str:
    """THE TRUTH CHECK, and only that (CHAT-llm1): what in the reply claims the app DID something it did not, in
    words the model can act on ("" when nothing does). A claim that something was set when did_this_turn set nothing;
    a size claimed as set that did_this_turn does not hold as set; an element or cell count stated for THIS mesh that
    the note, the conversation or their words do not hold. Recommendations, general knowledge and textbook numbers are
    not claims and are never checked; nor is style, length or wording."""
    text = " ".join(str(reply or "").split())
    if not text:
        return "the reply was empty"
    leaked = leaks(text)
    if leaked:
        # CHAT-llm11: the app's internal record is never words for the user
        return (f"it quotes the app's internal record ('{leaked}'), which the user never sees - say what it means in "
                "your own words (part.part_check and part.each_part hold it)")
    did = list(b.get("did_this_turn") or ())
    set_values = _set_values(b)
    any_set = any(i.get("status") in SETS for i in did)
    held = _numbers(json.dumps(b, ensure_ascii=False))
    held |= _numbers(" ".join(str(m.get("content") or "") for m in conversation or () if isinstance(m, Mapping)))
    for sentence in _SENTENCE.split(text):
        claim = _claims(sentence)
        if claim and not any_set:
            return (f"'{sentence.strip()}' says the app set or changed something, but nothing was set by this "
                    "message (did_this_turn)")
        for m in _WITH_UNIT.finditer(sentence):
            num, unit = _norm_num(m.group(1)), m.group(2)
            if claim and _LENGTH.match(unit) and num not in set_values:
                return (f"'{m.group(0)}' is said as set, but the values set this turn are "
                        f"{sorted(set_values) or 'none'} (did_this_turn)")
            if num not in held and _countish(num, unit) and _THIS_MESH.search(sentence):
                return (f"'{m.group(0)}' is given as this mesh's count, but the note does not hold that number (the "
                        "plan's own count, if any, is in plan)")
    return ""


__all__ = ["INTERNAL_MARKS", "is_internal", "leaks", "without_internal", "COUNT_FROM", "check"]
