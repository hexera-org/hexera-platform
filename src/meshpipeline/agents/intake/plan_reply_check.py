# Responsibility: The guard on the plan step's model-written replies (NOTE-19, NOTE-20): why a reply to a requirement, or
#       an answer to a question, may not be said, against the facts it was written from.
# Owns: the checks and the patterns they read a reply with.
# Boundaries: nothing here calls the model or knows where the facts came from (agents/intake/plan_reply_facts).
"""THE GUARD ON A MODEL-WRITTEN REPLY. Pure: "" when the reply may be said, else the reason it may not."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping

from meshpipeline.agents.intake.reply_rules import MAX_CHARS, cites_a_rule, is_banned, is_filler, numbers

# #
# the guard
# #

#: a claim that something is set - allowed only when something was (first person included: "I've set", "I'll go")
_CLAIM = re.compile(r"\b(?:applied|applying|added|in place|done|i(?:'| ha)ve (?:set|made|added|put|gone|applied|"
                    r"noted|got)|i set|i(?:'| wi)ll (?:go|use|set|make|hold|keep|put|add|apply)|is set|are set|"
                    r"now set|set to|set at|set on|will use|now using|now uses|sized|gets?|getting)\b", re.I)
#: CHAT-new1: an ask that can't be applied, said as such
_CANT = re.compile(r"\b(?:can'?t|cannot|can not|won'?t|isn'?t|aren'?t|not|no)\b", re.I)
#: words that name no ask by themselves (the ask's own words beside them do)
_GENERIC = frozenset("""mesh meshes element elements cell cells size sizes global whole part every around about first
    from with your notes shell solid each where they this that them than into only fit better""".split())
#: a guessed place said as one: the reply says it is a guess, or how to correct it
_GUESS_SAID = re.compile(r"\b(?:click|pick|guess\w*|took (?:that|it|this) as|assum\w*|another (?:spot|place|one)|"
                         r"somewhere else|elsewhere|different (?:spot|place|one)|meant)\b", re.I)
#: NOTE-21: one place among several is asked for by a click
_CLICK = re.compile(r"\b(?:click|pick|select)\w*\b", re.I)
#: NOTE-23: a kind of place the part has none of, said as none found
_NONE_SAID = re.compile(r"\b(?:couldn'?t find|could not find|can'?t find|cannot find|didn'?t find|did not find|"
                        r"found no|find no|doesn'?t have|does not have|has no|have no|there (?:are|is) no|"
                        r"there aren'?t|there isn'?t|no \w+(?: \w+)? (?:on|in) (?:this|the) part|none)\b", re.I)
#: a requirement kept for the run is said as kept, never as unreadable
_UNREAD = re.compile(r"\b(?:couldn'?t|could not|can'?t|cannot|unable|didn'?t|did not)\b", re.I)
_KEPT = re.compile(r"\b(?:kept|keep(?:ing)?|noted|noting|saved|hold(?:ing)? on to|held|remember\w*|in mind|"
                   r"made a note|take note|taken note)\b", re.I)
_COUNT_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}
#: the picked faces, named the way people name them
_PICKED_FACES = re.compile(r"\b(?:th(?:at|is|ose|ese|e) faces?|faces? you (?:picked|selected|clicked|chose)|"
                           r"(?:picked|selected|clicked) faces?|both faces|each face|all \w+ faces)\b", re.I)
_WHOLE = re.compile(r"\b(?:whole|everywhere|entire|all over|overall|global\w*|throughout|rest of)\b", re.I)


def _places(f: Mapping) -> list[str]:
    """The words that name where each applied fact is, in their natural short forms: a face id ("Face 23"), a
    feature's noun ("hole" of "the hole (22 mm across)") or the feature itself, its size ("22 mm")."""
    out: list[str] = []
    for a in f.get("applied") or ():
        where = str(a.get("where") or "")
        out += re.findall(r"\bFace \d+\b", where)
        for piece in re.split(r",\s*|\s+and\s+", re.sub(r"\([^)]*\)", "", where)):
            piece = re.sub(r"^(?:the|a|an)\s+", "", piece.strip(), flags=re.I).strip()
            if len(piece) >= 3:
                out.append(piece)
                noun = piece.split()[-1]
                if len(noun) >= 3 and not noun.isdigit():
                    out.append(noun)
        out += [f"{m} mm" for m in re.findall(r"\((?:[^)]*?)(\d+(?:\.\d+)?) ?mm", where)]
    for label in (f.get("message") or {}).get("faces_picked") or ():
        out += re.findall(r"\bFace \d+\b", str(label))
    return out


def _place_named(text: str, f: Mapping) -> bool:
    low = text.casefold()
    if any(p.casefold() in low for p in _places(f)):
        return True
    applied = list(f.get("applied") or ())
    picked = (f.get("message") or {}).get("faces_picked") or []
    if picked and any("faces you picked" in str(a.get("where") or "") or re.search(r"\bFace \d+", str(a.get("where")))
                      for a in applied):
        n = len(picked)
        if _PICKED_FACES.search(text) or (n > 1 and re.search(rf"\b(?:{n}|{_COUNT_WORDS.get(n, n)})\b", low)
                                          and "face" in low):
            return True
    if any(str(a.get("place") or "") == "the whole model" for a in applied) and _WHOLE.search(text):
        return True
    return False


#: NOTE-24: a count's bound in the reply's words
_BOUND_WORDS = {
    "at most": re.compile(r"\b(?:under|below|at most|no more than|max\w*|less than|fewer than|cap\w*|within|"
                          r"limit\w*|ceiling)\b", re.I),
    "at least": re.compile(r"\b(?:at least|over|above|more than|min\w*|no fewer|no less|floor)\b", re.I),
    "about": re.compile(r"\b(?:about|around|roughly|approximately|close to|near|aim\w*|target\w*)\b", re.I),
}
#: a count that may not hold, said as sure
_SURE = re.compile(r"\b(?:guarantee\w*|promise\w*|for sure|definitely|no matter what|whatever happens)\b", re.I)
#: ... and said as one that may give way: a condition, or who wins, or that the result tells it
_MAY = re.compile(r"\b(?:if|may|might|could|can'?t|cannot|won'?t|unless|depend\w*|result|wins?|first|"
                  r"gives? way|gave way|priority)\b", re.I)


#: NOTE-25: a claim that kept words were set (first person included), unless a negation stands just before it
_SET_CLAIM = re.compile(r"\b(?:applied|applying|in place|locked in|i(?:'| ha)ve (?:set|made|added|put|applied|gone)|"
                        r"i set|i(?:'| wi)ll (?:set|use|apply|make|put|add|go|hold)|is set|are set|now set|set to|"
                        r"set at|set on|sized|guarantee\w*|will be (?:applied|set|used)|done)\b", re.I)
_NEGATED = re.compile(r"(?:n't|n’t|\bnot|\bnever|\bno|\bcannot)\b[^.;]{0,25}$", re.I)
#: NOTE-25: words kept for the planning are answered like a person: none of our form words, no menu of what can be set
_FORM_WORDS = re.compile(r"\b(?:checklist|lock(?:ed)? (?:it |that |this )?in)\b", re.I)
_MENU = re.compile(r"\b(?:(?:i|you) can (?:set|give|type|click|pick|add)|click\w*|quality limit|element count|"
                   r"if you want something)\b", re.I)
_RESULT = re.compile(r"\bresults?\b", re.I)
_QUOTED = re.compile(r"[\"“”]([^\"“”]+)[\"“”]")
#: the most sentences a kept reply has (one more when a picture came, for its one clause)
KEPT_SENTENCES = 2


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.?])\s+", text.strip()) if s.strip()])


def _quotes_them(text: str, f: Mapping) -> bool:
    """Their words quoted back: a quoted span of three words or more that is their own sentence (or most of it)."""
    said = " ".join(str((f.get("message") or {}).get("words") or "").casefold().split())
    for m in _QUOTED.finditer(text):
        span = " ".join(m.group(1).casefold().strip(" .,!?").split())
        if len(span.split()) >= 3 and span in said:
            return True
    return False


#: CHAT-new2: words that set nothing, said as such ("doesn't set anything", "nothing on the plan changes", "no setting
#: of ours matches")
_NOTHING_SAID = re.compile(r"\b(?:nothing|doesn'?t|does not|don'?t|do not|won'?t|will not|can'?t|cannot|isn'?t|"
                           r"no (?:\w+ ){0,3}(?:setting|change))\b", re.I)


def _kept_check(text: str, f: Mapping) -> str:
    """NOTE-25 / CHAT-new2: a reply to words that set nothing reads like a person: short, their words not quoted
    back, no form words, no menu, and no promise about the result. "" when it may be said."""
    if _FORM_WORDS.search(text):
        return "our form words ('checklist', 'lock in')"
    if _MENU.search(text):
        return "a list of what can be set"
    if _sentences(text) > KEPT_SENTENCES + (1 if (f.get("message") or {}).get("pictures") else 0):
        return "words that set nothing said in more than two sentences"
    if _quotes_them(text, f):
        return "their sentence quoted back"
    if _RESULT.search(text):
        return "a promise about the result for words that set nothing"
    return ""


#: ... or said as a condition, not as done: "whether it could apply", "will say if it was applied", "may be applied"
_IF_BEFORE = re.compile(r"(?:\bwhether|\bif)\b[^.;,]{0,40}$|"
                        r"\b(?:may|might|could|would|can)(?:\s+not)?(?:\s+(?:be|have been|get|have))?\s*$", re.I)
_IF_AFTER = re.compile(r"^[^.;,]{0,30}\b(?:if|whether|unless)\b", re.I)


def _claims_set(text: str) -> bool:
    """A claim that it IS or WAS set, applied, done or guaranteed (or a firm promise that it will be) - not one that
    is negated ("it wasn't applied") or said as a condition ("the result will say if it was applied")."""
    return any(not (_NEGATED.search(text[:m.start()]) or _IF_BEFORE.search(text[:m.start()])
                    or _IF_AFTER.search(text[m.end():])) for m in _SET_CLAIM.finditer(text))


def _count_check(text: str, f: Mapping) -> str:
    """NOTE-24: a count is said with its own number and bound, and - beside sizes it may not fit with - never as
    sure. "" when the reply may be said."""
    for a in f.get("applied") or ():
        c = a.get("count")
        if not isinstance(c, Mapping):
            continue
        if not numbers(str(c.get("number_as_typed") or "")) <= numbers(text):
            return "the count not said as typed"
        bound = str(c.get("bound") or "")
        said = {k for k, pattern in _BOUND_WORDS.items() if re.search(pattern, text)}
        if bound in _BOUND_WORDS and bound not in said and said:
            return "a count said with another bound"
    if f.get("count_may_not_hold") and (_SURE.search(text) or not _MAY.search(text)):
        return "a count that may not hold said as sure"
    return ""


#: NOTE-xx: "finer ... whole part" (or "whole part ... finer") said as a setting of its own
_FINER_WHOLE = re.compile(r"\b(?:finer|coarser)\b[^.]{0,40}\b(?:whole|entire|everywhere|all over)\b|"
                          r"\b(?:whole|entire)\b[^.]{0,40}\b(?:finer|coarser)\b", re.I)
_BIGGER = re.compile(r"\b(?:bigger|larger|faster|more powerful)\s+machine\b", re.I)


def _cost_check(text: str, f: Mapping) -> str:
    """NOTE-26: a cost worth saying is said - the element count after, as the facts word it - and a bigger machine is
    said only when it is needed. "" when the reply may be said."""
    cost = f.get("what_it_costs")
    if not isinstance(cost, Mapping):
        return ""
    if not numbers(str(cost.get("elements_after") or "")) <= numbers(text):
        return "the cost not said"
    if _BIGGER.search(text) and not cost.get("needs_a_bigger_machine"):
        return "a bigger machine said when none is needed"
    return ""


def _key_words(what: str) -> set[str]:
    """The words that name an ask ("two rows of elements around every hole" -> rows, hole), as 4-letter stems."""
    return {w[:4] for w in re.findall(r"[a-z]{4,}", str(what or "").casefold()) if w not in _GENERIC}


def _asks_check(text: str, f: Mapping) -> str:
    """CHAT-new1: EVERY ASK IN THE MESSAGE IS ANSWERED - each one's numbers (or, with none, its own words) are in the
    reply, and one that is NOT applied is said as not possible, never promised. "" when the reply may be said."""
    low = text.casefold()
    stems = {w[:4] for w in re.findall(r"[a-z]{4,}", low)}
    for a in f.get("asks_in_this_message") or ():
        what = str(a.get("what") or "")
        nums = numbers(what)
        if nums and not nums <= numbers(text):
            return f"an ask left out ({what})"
        keys = _key_words(what)
        if not nums and keys and not keys & stems:
            return f"an ask left out ({what})"
        if a.get("will_be") != "applied as a setting" and not _CANT.search(text):
            return f"an ask that is not applied, not said as such ({what})"
    return ""


def check(reply: str, f: Mapping, *, last_reply: str = "") -> str:
    """Why a model-written reply may not be said ("" when it may), against the facts `f`. The checks, in order:
    empty; longer than MAX_CHARS; a rule id; an exclamation, filler or emoji; a number the facts do not hold; something
    applied but no place named (in any natural short form); a guessed place not said as a guess; a claim when nothing
    was applied. (`last_reply` is kept for callers; variety is asked of the prompt, not refused here.)"""
    text = " ".join(str(reply or "").split())
    if not text:
        return "empty"
    if len(text) > MAX_CHARS:
        return "too long"
    if cites_a_rule(text):
        return "a rule id"
    if is_banned(text):
        return "an exclamation, filler or emoji"
    if is_filler(text):
        return "filler or an empty promise ('noted', 'got it', 'in mind')"
    allowed = numbers(json.dumps(f, ensure_ascii=False))
    allowed |= {str(len(a)) for a in ((f.get("message") or {}).get("faces_picked") or [],) if a}
    stray = sorted(numbers(text) - allowed)
    if stray:
        return f"a number not in the facts ({', '.join(stray)})"
    why = _asks_check(text, f)
    if why:
        return why
    applied = (list(f.get("applied") or ()) or list(f.get("flow_lines") or ())
               or [a for a in f.get("asks_in_this_message") or () if a.get("will_be") == "applied as a setting"])
    if f.get("applied"):
        # (NOTE-24: a count is the whole mesh's by nature - it names no place)
        if any(not a.get("count") for a in f["applied"]) and not _place_named(text, f):
            return "no place named"
        why = _count_check(text, f) or _cost_check(text, f)
        if why:
            return why
        if f.get("the_count_sets_how_fine") and _FINER_WHOLE.search(text):
            return "a finer mesh on the whole part said beside a count (the count sets how fine)"
        if any(str(a.get("place") or "").startswith("YOUR guess") for a in f["applied"]) \
                and not _GUESS_SAID.search(text):
            return "a guessed place not said as a guess"
    if f.get("sets_nothing") or f.get("not_by_meshing"):
        # NOTE-25 / CHAT-new2: words that set nothing are said as setting nothing - never as set, applied or
        # guaranteed, never as "kept in mind"
        if _claims_set(text):
            return "claims something was applied when nothing was (words that set nothing)"
        if not _NOTHING_SAID.search(text):
            return "words that set nothing, not said as setting nothing"
        why = _kept_check(text, f) if f.get("sets_nothing") else ""
        if why:
            return why
    elif f.get("kept_for_the_run") and not applied:
        # kept for a run that reads it when the mesh is built: "noted", "the result will show whether it could apply
        # it" are not claims - only that it is (or was) set, applied, done or guaranteed is
        if _claims_set(text):
            return "claims something was applied when nothing was (kept for the run)"
    elif not applied and _CLAIM.search(text):
        return "claims something was applied when nothing was"
    if f.get("kept_for_the_run") and (_UNREAD.search(text) or not _KEPT.search(text)):
        return "a kept requirement not said as kept"
    if f.get("which_one") and not _CLICK.search(text):
        return "one place among several, and no click asked for"
    if f.get("none_found"):
        # NOTE-23: a kind of place the part has none of - said as none found, a click asked for, nothing said as set
        if not _NONE_SAID.search(text):
            return "a kind the part has none of, not said as none found"
        if not _CLICK.search(text):
            return "a kind the part has none of, and no click asked for"
        if not f.get("applied") and _claims_set(text):
            return "claims something was applied when nothing was (none found)"
    return ""


# #
# NOTE-20: the answer to a question
# #

#: an answer may say a little more than a requirement's reply (the sizes, the requirements so far, what is not known)
MAX_ANSWER_CHARS = 500

#: a count said in words ("a million", "a few thousand"): only when the facts say one
_BIG_WORDS = re.compile(r"\b(?:hundreds?|thousands?|millions?|billions?|dozens?)\b", re.I)
_SMALL_WORDS = {w: str(n) for n, w in _COUNT_WORDS.items()}
#: "I've set..." in an answer: only when there is a requirement to speak of
_SET_NOW = re.compile(r"\bi(?:'| ha)ve (?:set|added|put|applied|made)\b|\bi(?:'| wi)ll (?:set|add|apply)\b", re.I)


def check_answer(reply: str, f: Mapping) -> str:
    """NOTE-20: why a model-written answer may not be said ("" when it may), against the facts `f`: empty; longer than
    MAX_ANSWER_CHARS; a rule id; an exclamation, filler or emoji; a number the facts do not hold, in figures or in
    words ("a million", "six"); a claim that something is set when no requirement is."""
    text = " ".join(str(reply or "").split())
    if not text:
        return "empty"
    if len(text) > MAX_ANSWER_CHARS:
        return "too long"
    if cites_a_rule(text):
        return "a rule id"
    if is_banned(text):
        return "an exclamation, filler or emoji"
    held = json.dumps(f, ensure_ascii=False)
    stray = sorted(numbers(text) - numbers(held))
    if stray:
        return f"a number not in the facts ({', '.join(stray)})"
    low, held_low = text.casefold(), held.casefold()
    big = sorted({w.casefold().rstrip("s") for w in _BIG_WORDS.findall(text)} - {
        w.casefold().rstrip("s") for w in _BIG_WORDS.findall(held)})
    small = sorted(w for w, n in _SMALL_WORDS.items() if re.search(rf"\b{w}\b", low)
                   and n not in numbers(held) and not re.search(rf"\b{w}\b", held_low))
    if big or small:
        return f"a number not in the facts ({', '.join(big + small)})"
    if not f.get("your_requirements") and _SET_NOW.search(text):
        return "claims something is set when nothing is"
    return ""


__all__ = ["KEPT_SENTENCES", "MAX_ANSWER_CHARS", "check", "check_answer"]
