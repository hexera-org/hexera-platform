# Responsibility: Read what the user's words say about the unit a file is in.
# Boundaries: pure text in, a unit or a yes / no out. Nothing here asks: on every CAD and triangle file Opus asks and
# records the unit (its set_unit, application/unit_change), and a whole thermal model's is fixed by its format
# (application/geometry_hold.ensure_fixed_unit).
from __future__ import annotations

import re

from meshpipeline.contracts.geometry_units import LengthUnit, UnitResolutionError, parse_unit

#: A unit named anywhere in a sentence: "the coordinates are in millimetres", "mm I think". The
#: bare "m" and "in" are too common as words to count here; as the whole answer parse_unit
#: reads them.
_UNIT_WORD = r"(?:millimet(?:er|re)s?|mm|centimet(?:er|re)s?|cm|met(?:er|re)s?|inch(?:es)?)"
_UNIT_ANYWHERE = re.compile(r"\b(" + _UNIT_WORD + r")\b")
#: A unit word typed with one slip ("metrees", "metrse", "milimetres", "inchs") is that unit. Only
#: the long spellings are repaired: "mm", "cm", "m" and "in" are too short to tell a slip from
#: another word.
_UNIT_SPELLINGS = ("millimetres", "millimeters", "millimetre", "millimeter", "centimetres", "centimeters",
                   "centimetre", "centimeter", "metres", "meters", "metre", "meter", "inches", "inch")
_LONG_WORD = re.compile(r"[a-z]{4,}")


#: Real words one slip from a unit spelling, never read as one.
_NOT_UNITS = frozenset({"inched", "matters", "meteors", "centres", "centred", "metes", "meres", "mites"})


def _respelled(low: str) -> str:
    """The text with each word one slip from a unit spelling written as that spelling."""
    from meshpipeline.agents.intake.consent import one_slip

    def slip(w: str, u: str) -> bool:
        # a letter too many only when it doubles one ("metrees"): "meteor" is not "meter"
        if len(w) == len(u) + 1:
            return any(w[:i] + w[i + 1:] == u and w[i] == w[i - 1] for i in range(1, len(w)))
        # two neighbours swapped ("metrse") at any length; a letter dropped or changed only in a
        # word of six letters or more - "mere", "metro" and "inched" are words, not slips
        if len(w) == len(u) and sorted(w) == sorted(u):
            return one_slip(w, u)
        if len(w) == len(u) - 1:                      # a letter dropped: "inchs", "metrs", not "mere"
            return len(w) >= 5 and one_slip(w, u) and w not in _NOT_UNITS
        return len(w) >= 6 and one_slip(w, u) and w not in _NOT_UNITS     # one changed: not "metro"

    def fix(m: re.Match) -> str:
        w = m.group(0)
        if w in _UNIT_SPELLINGS:
            return w
        hits = [u for u in _UNIT_SPELLINGS if len(u) >= 5 and slip(w, u)]
        return hits[0] if hits else w
    return _LONG_WORD.sub(fix, low)


def mentions_unit(message: str) -> bool:
    """Whether the message names any unit at all - to take, to reject or to doubt."""
    low = _respelled(str(message or "").lower())
    return bool(_UNIT_ANYWHERE.search(low))


def needs_confirmation(session) -> bool:
    return bool(getattr(session, "geometry_source_id", None)) and not getattr(
        session, "geometry_interpretation_id", None)


#: A sentence that says what unit the FILE is in, unasked: "the file is in metres", "it's in
#: inches", "the units are mm", "the model was drawn in cm". The subject has to be the file, its
#: numbers or "it"; a speed ("metres per second") and a size ("117 metres long") are not a unit.
#: "The file uses metres" says it as plainly as "the file is in metres".
_SUBJECT = (r"(?:file|geometry|model|cad|step|stl|obj|vtp|iges|part|drawing|coordinates?|numbers|"
            r"dimensions|sizes|units?|scale|it|everything|this|that|they)")
_FILLER = r"(?:all|actually|really|definitely|drawn|modell?ed|exported|saved|given|written|made)"
_STATES = re.compile(r"\b" + _SUBJECT + r"(?:'s|'re|\s+(?:is|are|was|were|uses|used))?\s+(?:" + _FILLER + r"\s+)*"
                     r"(?:in\s+)?(?:the\s+)?(" + _UNIT_WORD + r")\b(?!\s*(?:per\b|/))")
_WORD = re.compile(r"[a-z0-9']+")
_UNIT_ONLY = re.compile(_UNIT_WORD)
#: A message that opens like a question ("is the file in metres", "what if it's inches").
_ASKS = re.compile(r"^\W*(?:is|are|was|were|am|do|does|did|can|could|should|would|will|shall|may|might|has|"
                   r"have|what|which|how|why|where|when|who|isn'?t|aren'?t|wasn'?t|doesn'?t|don'?t)\b")
#: A message that doubts rather than says ("not sure if it's in metres", "maybe inches"), or
#: opens on a condition ("if it's in metres, use snappy"). An "if" later in a statement ("the
#: file is in metres if that helps") is not a doubt about the unit.
_UNSURE = re.compile(r"^\W*if\b|\b(?:not sure|unsure|maybe|perhaps|probably not|might be|could be|whether|"
                     r"wonder|don'?t know|no idea)\b"
                     # a statement that asks to be checked is tentative, wherever it sits: "... if
                     # that's correct", "... if I'm not mistaken", "I guess ..."
                     r"|\bif\s+(?:that'?s|that\s+is|this\s+is|it'?s|it\s+is)\s+(?:correct|right|ok|okay|true|"
                     r"the\s+case|possible|fine|allowed)\b"
                     r"|\bif\s+i'?m\s+(?:not\s+)?(?:mistaken|right|correct|wrong|remembering)\b"
                     r"|\bif\s+i\s+(?:remember|recall)\b|\bi\s+(?:guess|suppose)\b")
#: The little words a reply that is only a unit may carry around it.
_REPLY_FILLER = frozenset({"no", "nope", "not", "sorry", "oh", "ah", "actually", "really", "it", "it's", "its",
                           "is", "in", "the", "all", "they're", "theyre", "are", "that's", "thats", "wait",
                           "i", "mean", "meant", "rather", "than", "instead", "of", "definitely", "yes", "ok"})


def stated_unit(message: str) -> LengthUnit | None:
    """The unit the user says the file is in, when nobody asked: after the unit was settled, a
    later "the file is in metres" is a change of unit, not a size. A bare unit or a short reply
    naming exactly one ("metres, not millimetres") counts too. A question ("is it in metres?"),
    a negation, a speed or a size names nothing."""
    text = str(message or "").strip()
    low = _respelled(text.lower())
    # A QUESTION OR A DOUBT CHANGES NOTHING, with or without its question mark: "is the file in
    # metres", "not sure if it's in metres" - this reply records a unit and re-reads every size.
    if not text or "?" in text or _ASKS.match(low) or _UNSURE.search(low):
        return None
    try:
        return parse_unit(low)
    except UnitResolutionError:
        pass
    rejected = {parse_unit(w) for w in re.findall(r"\b(?:not|no|isn'?t|aren'?t|never|rather than|instead of)\s+"
                                                  r"(?:in\s+|the\s+)?(" + _UNIT_WORD + r")\b", low)}
    stated = {parse_unit(m.group(1)) for m in _STATES.finditer(low)} - rejected
    if len(stated) == 1:
        return stated.pop()
    if stated:
        return None
    # A SHORT REPLY THAT IS ONLY A UNIT - "no, metres", "metres, not mm", "actually inches": every
    # word a unit or a little word around one. "use snappy with mm" is about something else.
    rest = [w for w in _WORD.findall(low) if w not in _REPLY_FILLER and not _UNIT_ONLY.fullmatch(w)]
    named = {parse_unit(w) for w in _UNIT_ANYWHERE.findall(low)} - rejected
    if not rest and len(named) == 1 and not re.search(r"\b" + _UNIT_WORD + r"\s*(?:per\b|/)", low):
        return named.pop()
    return None


#: UNIT-6: words that say the FILE's own unit is wrong ("the file says inches but it is mm", "the unit in the file
#: is wrong", "it was exported with the wrong unit") - not merely what unit the user works in.
_FILE_WRONG = re.compile(r"\b(?:wrong|incorrect|mis-?labell?ed)\b"
                         r"|\b(?:says?|states?|declares?|claims?|is\s+marked|is\s+labell?ed)\b[^.?!]*\bbut\b")


#: UNIT-6: a sentence whose subject is the FILE itself (its geometry, its numbers, "it") and says what unit it is in:
#: "the file is in metres", "the model was drawn in inches", "the coordinates are in mm". Not "units are mm", "the
#: sizes are in mm" or "use mm": those name the unit the person works in.
_FILE_SUBJECT = (r"(?:file|geometry|model|cad|step|stl|obj|vtp|iges|part|drawing|coordinates?|numbers|it|everything|"
                 r"this|that|they)")
_FILE_STATES = re.compile(r"\b" + _FILE_SUBJECT + r"(?:'s|'re|\s+(?:is|are|was|were|uses|used))?\s+(?:"
                          + _FILLER + r"\s+)*(?:in\s+)?(?:the\s+)?(" + _UNIT_WORD + r")\b(?!\s*(?:per\b|/))")


def says_file_unit_wrong(message: str, file_unit: LengthUnit) -> bool:
    """UNIT-6: whether the message plainly says the file's own unit is not the one it states, so a unit it names
    re-reads the file: it says what unit the FILE is in ("the file is in metres", "the model was drawn in inches"),
    rejects the file's unit by name ("mm, not inches", "it isn't inches"), or says the file's unit is wrong or that
    the file states one unit but is another. "Units are mm" never does: on a file that states its unit, that is the
    unit the person works in, not a correction of the file."""
    low = _respelled(str(message or "").lower())
    if not low.strip():
        return False
    rejected = {parse_unit(w) for w in re.findall(r"\b(?:not|no|isn'?t|aren'?t|never|rather than|instead of)\s+"
                                                  r"(?:in\s+|the\s+)?(" + _UNIT_WORD + r")\b", low)}
    if file_unit in rejected:
        return True
    if any(parse_unit(m.group(1)) is not file_unit for m in _FILE_STATES.finditer(low)):
        return True
    return bool(_FILE_WRONG.search(low)) and mentions_unit(low)


#: The words a sentence that only says what unit the file is in is made of, besides the unit.
_UNIT_SENTENCE_WORDS = _REPLY_FILLER | frozenset({
    "file", "geometry", "model", "cad", "step", "part", "drawing", "coordinate", "coordinates",
    "numbers", "dimensions", "sizes", "unit", "units", "scale", "everything", "this", "that",
    "they", "was", "were", "uses", "used", "drawn", "modelled", "modeled", "exported", "saved",
    "given", "written", "made", "ecxml", "a", "an", "please", "just", "think", "says", "say",
    # courtesy carries no request: "the file is in metres, thanks"
    "thanks", "thank", "you", "cheers", "fyi", "btw", "hi", "hello"})


def only_states_unit(message: str) -> bool:
    """Whether the message says what unit the file is in and nothing else ("metres", "the file
    is in metres, not mm"). "The file is in metres, and make the mesh finer" asks for more: a
    turn that answers only the unit must not swallow the rest."""
    low = _respelled(str(message or "").lower())
    rest = [w for w in _WORD.findall(low)
            if w not in _UNIT_SENTENCE_WORDS and not _UNIT_ONLY.fullmatch(w)]
    return not rest and bool(_UNIT_ANYWHERE.search(low))
