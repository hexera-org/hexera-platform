# Responsibility: THE NOTES' READER'S RULES (docs/RULES.md NOTE-7..14): the model's one `mesh_requirements` answer checked
#   against the user's own words into the typed requirement set (`check`), with what was dropped and why and what fits
#   no field told; the words its lines are said in (`section`, `limit_words`, `strictness_words`, `not_applied_line`,
#   `not_mesh_words`).
# Owns: nothing new. Moved here unchanged from engines/mesh_requirements.py, which imports it back (every caller keeps
#   reading these names there).
# Boundaries: pure over plain data - no model, no store, no settings. `notes_text` reads the user's own words
#   (cad/part_words), `_quads_held_strictly` the shell's switch (engines/shell_requirements), `counts_before_in` the
#   notes' context mark (contracts/user_notes): each a pure read.
# Collaborates with: engines/notes_question (the question these rules check the answer to), contracts/mesh_controls
#   (the controls' checks); rust/notes-rules-rs ports it.
from __future__ import annotations

import bisect
import json
import logging
import math
import re
from collections.abc import Mapping, Sequence

from meshpipeline.contracts import mesh_controls as _MC
from meshpipeline.engines.notes_question import (
    _STRICT_TARGETS,
    COUNTS,
    KINDS,
    LAYERS,
    LOCAL,
    MEASURES,
    MESH_KINDS,
    SHAPES,
    SIZE_UNITS,
    SIZES,
    SPEEDS,
    STRICT_ANGLES,
    STRICT_SIZES,
    STRICTNESS,
    UNITS_MM,
)

#: the reader's own log, as it was before these rules moved here
logger = logging.getLogger("meshpipeline.engines.mesh_requirements")


#: SHMESH-43: the mesh's PATTERN (a shell's): "free_mesh" (no washers, no mapped faces), "no_washers", "structured"
#: (washers and mapped quads: what the shell mesh does anyway) - one slot, kind["structure"]
PATTERNS = {"free_mesh": "free", "no_washers": "no_washers", "structured": "structured"}
#: SHMESH-149: what each level is, in plain words (the feature's smallest element as a share of the global size)
FEATURE_WORDS = {"strict": "detail at features: strict - every element between your shortest and longest edge",
                 "low": "detail at features: low - elements at fillets and holes down to 0.4 x the global size",
                 "medium": "detail at features: medium - elements at fillets and holes down to 0.3 x the global size",
                 "high": "detail at features: high - elements at fillets and holes down to 0.2 x the global size"}
#: SHMESH-149: the shell's DETAIL AT FEATURES (fillets, bends, holes, slots) - how far under the global size a
#: feature's elements may go - one slot, kind["feature_detail"]
FEATURE_LEVELS = {"features_strict": "strict", "features_low": "low", "features_medium": "medium",
                  "features_high": "high"}
#: the route whose meshes are cells of a flow: its words say "cell", and it alone reads the flow fields (the
#: solid and shell routes have their own steps for a count and for sizes in a place, and no boundary layers)
FLOW = "flow"
#: a cell or element count anyone means, a layer count, a y+ and a layer growth
COUNT_RANGE = (1_000.0, 1e11)
LAYER_COUNT_MAX = 60
Y_PLUS_RANGE = (0.01, 1000.0)
LAYER_GROWTH_RANGE = (1.0, 3.0)

#: the measures whose sane range includes its ends (a Jacobian of 1, a taper of 0, a volume over 0)
_ENDS_SANE = ("jacobian", "taper", "min_volume", "determinant")
#: the share of elements a limit may allow past its target, in percent, at most
MAX_ALLOWED_PERCENT = 50.0

#: sizes: an element size anyone means (mm), a growth ratio, a multiple of the global size
SIZE_RANGE_MM = (1e-4, 1e5)
GROWTH_RANGE = (1.0, 3.0)
#: a growth written as a percent ("grow by no more than 25%", "20 percent"): the ratio is 1 + p / 100, for p up to this
GROWTH_PERCENT_MAX = 200.0
_PERCENT = re.compile(r"%|\bper\s*cent\b", re.I)


def _percent_growth(value: float | None, quote: str, numbers: list[float]) -> tuple[float | None, bool]:
    """(the growth ratio, whether it was written as a percent) for a growth the model read: a percent sign or the word
    percent in the user's words makes a number past the ratio range p% (25 -> 1.25), and a ratio the model already
    turned into one (1.25) is the user's when its percent (25) is in their words. Else the value as read."""
    if value is None or not _PERCENT.search(quote or ""):
        return value, False
    if GROWTH_RANGE[1] < value <= GROWTH_PERCENT_MAX and _in_quote(value, numbers):
        return 1.0 + value / 100.0, True
    if GROWTH_RANGE[0] < value <= GROWTH_RANGE[1] and not _in_quote(value, numbers) \
            and _in_quote(round((value - 1.0) * 100.0, 6), numbers):
        return value, True
    return value, False


MULTIPLE_RANGE = (0.01, 100.0)


def _f(v) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _g(v: float) -> str:
    """A number as the user reads it: at most 4 significant digits, no trailing zeros."""
    return f"{float(f'{float(v):.4g}'):g}"


def notes_text(state: Mapping) -> str:
    """THE USER'S OWN WORDS, and only those (NOTE-7): what they typed in the notes box and their own chat messages
    as kept, word for word (cad/part_words.notes_text, contracts/user_notes.own_notes). Never the intake's summary
    of the request (request_txt, a model's rewrite: on a shell run it read "Generate a quadratic tetrahedral
    structural mesh ...", and was told back to the user as a note "not applied"), the geometry declaration, the
    confirmation card or any text the application wrote - so a "Not applied" line can only ever quote the user."""
    from meshpipeline.cad.part_words import notes_text as _words

    return _words(state)


# #
# the answer, checked (NOTE-7)
# #

_DASHES = re.compile(r"[‐-―−]")


_NUM = re.compile(r"(?<![\w.])(?:\d+(?:[.,]\d+)?|\.\d+)")
#: numbers people write as words, for the "every number is in the quote" check
_WORDS = {"zero": 0.0, "no": 0.0, "half": 0.5, "quarter": 0.25, "one": 1.0, "two": 2.0, "twice": 2.0, "double": 2.0,
          "three": 3.0, "four": 4.0, "five": 5.0, "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0,
          "twelve": 12.0, "fifteen": 15.0, "twenty": 20.0, "thirty": 30.0, "forty": 40.0, "fifty": 50.0,
          "sixty": 60.0, "ninety": 90.0, "hundred": 100.0}

#: NOTE-54: the number words that say a share of a size already there, never a size of their own
_RELATIVE_WORDS = re.compile(r"\b(?:half|quarter|twice|double)\b", re.I)


def _relative_only(value: float, quote: str) -> bool:
    """NOTE-54: a size read off a share word alone ("about half the size there" -> 0.5) - no digit in the words is that
    number. Pure."""
    q = str(quote or "")
    if not _RELATIVE_WORDS.search(q):
        return False
    digits = [float(m.group(0).replace(",", ".")) for m in _NUM.finditer(q)]
    return not any(abs(d - float(value)) <= 1e-9 * max(1.0, abs(d)) for d in digits)


def _norm(text: str) -> str:
    t = _DASHES.sub("-", str(text or "")).replace("×", "x").replace("’", "'")
    return " ".join(t.casefold().split())


def _squash(text: str) -> str:
    return re.sub(r"[^\w.]+", "", _norm(text)).replace("_", "")


_FRACTION = re.compile(r"(?<![\w./])(\d+)\s*/\s*(\d+)(?![\w./])")
#: a length unit written right after a number, as people write it -> the unit this step converts
_UNIT_AFTER = {"mm": "mm", "millimetres": "mm", "millimeters": "mm", "millimetre": "mm", "millimeter": "mm",
               "cm": "cm", "um": "um", "µm": "um", "μm": "um", "microns": "um", "micron": "um",
               "inches": "in", "inch": "in", '"': "in", "”": "in", "metres": "m", "meters": "m"}


def _unit_beside(value: float, quote: str) -> str | None:
    """The length unit the user wrote right after `value` in their own words ("0.4 in", "3/8 inch", "10mm"), or
    None when none is written there. The user's unit, never the model's guess."""
    t = _DASHES.sub("-", str(quote or "")).casefold()
    for m in re.finditer(r"(?<![\w.])(\d+\s*/\s*\d+|\d+(?:[.,]\d+)?|\.\d+)[\s-]*([a-zµμ]+|[\"”])?", t):
        raw = m.group(1)
        if "/" in raw:
            a, b = raw.split("/")
            num = float(a) / float(b) if float(b) else None
        else:
            num = float(raw.replace(",", "."))
        if num is None or abs(num - value) > 1e-9 * max(1.0, abs(value)):
            continue
        unit = _UNIT_AFTER.get(m.group(2) or "")
        if unit:
            return unit
    return None


#: a number in scientific notation as people write it: 1e-5, 2.5E6, 1x10^-5, 1×10-5, 1*10^6
_SCI = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)\s*(?:[eE]|[x*]\s*10\s*\^?|\*\*)\s*([-+]?\d+)(?![\w.])")
#: a count's multiplier written after its number ("8 million", "500k", "2.5M cells", "3 mio")
_COUNT = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?|\.\d+)\s*(k|thousand|m|mio|mn|mln|million|millions|millionen|millones|"
                    r"millón|millon|milioni|milione|milhões|milhoes|b|bn|billion|万|億)?(?![a-zà-ÿ])", re.I)
_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mio": 1e6, "mn": 1e6, "mln": 1e6, "million": 1e6, "millions": 1e6,
         "millionen": 1e6, "millones": 1e6, "millón": 1e6, "millon": 1e6, "milioni": 1e6, "milione": 1e6,
         "milhões": 1e6, "milhoes": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9, "万": 1e4, "億": 1e8}


def _sci(text: str) -> list[float]:
    t = _DASHES.sub("-", str(text or "")).replace("×", "x")
    out = []
    for a, e in _SCI.findall(t):
        try:
            out.append(float(a) * 10.0 ** int(e))
        except (ValueError, OverflowError):
            continue
    return out


def _counts(text: str) -> list[float]:
    """The counts written in the user's words, with their multipliers and thousands marks ("8 million", "500k",
    "8,000,000", "2.5M", "1e6")."""
    t = re.sub(r"(?<=\d)[,' _](?=\d{3}(?!\d))", "", _DASHES.sub("-", str(text or "")))
    out = [float(n.replace(",", ".")) * _MULT.get(m.casefold(), 1.0) for n, m in _COUNT.findall(t)]
    return out + _sci(t) + _numbers(t)


def _numbers(text: str) -> list[float]:
    t = _DASHES.sub("-", str(text or ""))
    # a fraction is its value ("3/8 inch" is 0.375, and neither 3 nor 8)
    out = [float(a) / float(b) for a, b in _FRACTION.findall(t) if float(b)]
    out += _sci(t)
    t = _FRACTION.sub(" ", t)
    out += [float(m.replace(",", ".")) for m in _NUM.findall(t)]
    # "4,5" may be the European 4.5 or a list "4, 5": both readings count as written
    for m in re.findall(r"(?<![\w.])(\d+),(\d+)(?![\w.])", t):
        out += [float(m[0]), float(m[1])]
    out += [v for w, v in _WORDS.items() if re.search(rf"\b{w}\b", t.casefold())]
    return out


def _in_quote(value: float, numbers: list[float]) -> bool:
    return any(abs(value - n) <= 1e-9 * max(1.0, abs(n)) for n in numbers)


def _quoted(quote: str, said: str, said_squashed: str) -> bool:
    """Whether the quote is the user's own words: found in the notes as written (spacing and case aside), or
    letter for letter once punctuation is set aside."""
    q = _norm(quote)
    return bool(q) and (q in said or (len(_squash(quote)) >= 4 and _squash(quote) in said_squashed))


#: a quote this close to a line or sentence of the notes is read as that line (a model that copies a long line
#: can slip a character); the entry is then checked against the USER's line, never the model's copy
QUOTE_ALIKE = 0.9


def _locate(quote: str, notes: str) -> str | None:
    """The user's own line, sentence or clause nearest the quote, when it is at least QUOTE_ALIKE like it."""
    from difflib import SequenceMatcher

    q = _norm(quote)
    if len(q) < 6:
        return None
    best, score = None, QUOTE_ALIKE
    for piece in re.split(r"\n+|(?<=[.!?;。；])\s*", str(notes or "")):
        piece = " ".join(piece.split())
        if not piece:
            continue
        r = SequenceMatcher(None, q, _norm(piece), autojunk=False).ratio()
        if r >= score:
            best, score = piece, r
    return best


#: words that make a left-over clause one about the mesh (NOTE-8's floor) - "cell", "mesh", "size" and "patch" too
#: (NOTE-12: "keep the wake cells uniform", left in no field by the model, was told nothing)
_MESH_WORDS = re.compile(r"\b(?:elements?|nodes?|quads?|trias?|triangles?|tets?|tetrahedr\w+|hex\w*|"
                         r"layers?|refine\w*|coarse\w*|jacobian|warp\w*|aspect|skew\w*|taper|washers?|"
                         r"cells?|mesh|sizes?|patch(?:es)?)\b", re.I)
#: NOTE-12: words that make a left-over clause an ask AROUND the mesh - the files, their units and numbering, the
#: run's time or cost, the user's data - told as "not a mesh setting" with what to do instead
_AROUND_WORDS = re.compile(r"\b(?:export\w*|files?|formats?|decks?|units?|fluent|openfoam|nastran|abaqus|ansys|"
                           r"calculix|cgns|ls-?dyna|optistruct|star-?ccm\+?|su2|numbering|ids?|offsets?|minutes?|"
                           r"hours?|cost|credits?|price|delete|erase|confidential|nda)\b", re.I)

#: NOTE-12: WHAT TO DO INSTEAD, for an ask that is not a mesh setting - the first that fits, in this order (a file's
#: units before its format: "export to Fluent in mm" is about the units)
_NOT_MESH_HINTS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"\b(?:delete|remove|erase|wipe)\b.*\b(?:files?|cad|models?|uploads?|data|geometry)\b", re.I),
     "deleting one file on request is not offered yet"),
    (re.compile(r"\b(?:train\w*|confidential|nda|privacy)\b", re.I),
     "how your data is kept is set for your whole organisation, not run by run"),
    (re.compile(r"\b(?:cost|credits?|price|spend\w*|dollars?|euros?|pounds)\b|[$€£]\s*\d", re.I),
     "a cost limit is not a setting yet; the run costs what the mesh needs"),
    (re.compile(r"\b(?:minutes?|hours?|mins?|hrs?|seconds?|deadline)\b", re.I),
     "a time limit is not a setting yet; the run takes as long as the mesh needs"),
    (re.compile(r"\b(?:ids?|numbering)\b|\b(?:node|element|cell|grid)s?\b.*\b(?:numbers?|offset|start\w*)\b", re.I),
     "node and element numbers start at 1; an offset is not a setting yet"),
    (re.compile(r"\b(?:mm|millimet\w+|cm|centimet\w+|metres?|meters?|inch\w*|units?)\b", re.I),
     "every file is written in metres and says so"),
    (re.compile(r"\b(?:cgns|ls-?dyna|optistruct|star-?ccm\+?|su2|exodus|med|unv|radioss|\.k)\b", re.I),
     "that format is not written yet; the formats that are written are offered at download"),
    (re.compile(r"\b(?:export\w*|files?|formats?|decks?|fluent|openfoam|nastran|abaqus|ansys|calculix|bdf|inp|cdb|"
                r"ensight|solver)\b", re.I),
     "every solver file comes with the mesh; pick the one you want at download"),
    (re.compile(r"\b(?:load\w*|forces?|pressure|supports?|fixed|clamp\w*|constrain\w*|materials?|steel|alumin\w*|"
                r"modulus|densit\w*|temperature|heat|inlet|outlet|velocity|speed|turbulen\w*|k-?omega|k-?epsilon|"
                r"sst|wall functions?|boundary conditions?|reynolds|viscosit\w*)\b", re.I),
     "it is a setting of your solver, not of the mesh: set it there (every face is a named group in the files)"),
)
#: ...and when none fits
NOT_MESH_DEFAULT = "it asks nothing of the mesh, so the mesh does not change for it"


def _notes_unit(text: str, stated: str) -> bool:
    """Whether a line only gives the unit of the notes' own numbers ("Units: mm", "all dimensions in inches"), read as
    stated_unit - never an ask about the files' units."""
    return (stated in UNITS_MM and bool(re.search(r"\b(?:units?|dimensions?|lengths?|numbers?)\b", str(text), re.I))
            and not re.search(r"\b(?:export\w*|files?|decks?|writ\w*|output\w*|deliver\w*)\b", str(text), re.I))


def instead_for(quote: str) -> str:
    """NOTE-12: what the user can do instead, for an ask that is not a mesh setting (_NOT_MESH_HINTS)."""
    for rx, said in _NOT_MESH_HINTS:
        if rx.search(str(quote or "")):
            return said
    return NOT_MESH_DEFAULT


#: ... but a clause about WHAT to mesh the part as (shell or solid, FEA or CFD, the analysis) is another reader's
#: (SHSTAGE, the purpose map), never a setting left out: "FEA shell mesh of this part" is not told as not applied
_MESH_AS = re.compile(r"\b(?:shell|mid-?surface|solid|fea|cfd|structural|static|modal|buckling|analysis)\b", re.I)
_MARKER = re.compile(r"^(?:\[n\d+\]\s*\(.*\)|<<<|>>>|\.\.\. \(cut here.*)$")


def _left_over(notes: str, quotes: list[str], *, words: re.Pattern = _MESH_WORDS, least: int = 4) -> list[str]:
    """The clauses of the user's words that no quote of the reading covers and that speak of the mesh (`words`) - at
    least `least` words, as written. The model is told to list everything; this holds it to that."""
    text = "\n".join(line for line in str(notes or "").splitlines() if not _MARKER.match(line.strip()))
    mask = bytearray(len(text))
    for q in sorted({" ".join(str(q).split()) for q in quotes if str(q).strip()}, key=len, reverse=True):
        pattern = r"\s+".join(re.escape(w) for w in q.split())
        for m in re.finditer(pattern, text, re.I):
            mask[m.start():m.end()] = b"\x01" * (m.end() - m.start())
    out, start = [], None
    runs = []
    for i in range(len(text) + 1):
        free = i < len(text) and not mask[i] and text[i] != "\n"
        if free and start is None:
            start = i
        elif not free and start is not None:
            runs.append(text[start:i])
            start = None
    for run in runs:
        for piece in re.split(r"[.;!?。；]+\s+|[.;!?。；]+$", run):
            piece = re.sub(r"^(?:[\s,:\-–]+|(?:but|and|also|then)\b)+", "", piece.strip(), flags=re.I).strip(" ,:-–")
            if (len(piece.split()) >= least and words.search(piece) and not _MESH_AS.search(piece)
                    and piece not in out):
                out.append(piece[:400])
    return out


#: THE VALUE BEING REPLACED (NOTE-7): "3 prism layers instead of 8", "3 layers, not 8", "2 mm rather than 5 mm", "in
#: place of 8", "replacing the 8" - the number after these words is the one the user is changing, never a second
#: request. Founder's run, 14 Nov: "3 prism layers instead of 8" was read as two layer counts and the 8 told back as
#: "a second layer count". "from N to M" is read by _FROM_TO: a change, or a range.
_REPLACED = re.compile(
    r"\b(?:instead\s+of|rather\s+than|in\s+place\s+of|replacing|not)\s+(?:the\s+|a\s+|an\s+|your\s+|our\s+)?"
    r"(?:(?:current|planned|proposed|suggested|default|usual|old|original|earlier)\s+)?"
    r"(\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mio|mn|million|millions)?)(?![\w.])", re.I)
_AMOUNT = r"\d+(?:[.,]\d+)?\s*(?:k|thousand|m|mio|mn|million|millions)?"
#: "from N to M": N is the value being replaced only when the words CHANGE something ("change the layers from 8 to
#: 3", "go from 8 mm to 3 mm", "bring it down from 10 to 4") or the value goes down ("from 8 to 3 layers" - a range
#: is written low to high). "element sizes from 2 to 5 mm" or "cells ranging from 2 to 5 mm" is a RANGE: both ends
#: are asked for (review on #465: the 2 mm minimum was thrown away as an old value).
_FROM_TO = re.compile(rf"\bfrom\s+({_AMOUNT})\s+(?:[a-z]+\s+){{0,2}}?to\s+({_AMOUNT})(?![\w.])", re.I)
#: the words that make "from N to M" a change - a verb that moves a setting, or a direction it moves in
_CHANGE_WORDS = frozenset("""
    change changed changes changing go goes going went move moved moving switch switched switching reduce reduced
    reducing increase increased increasing decrease decreased decreasing drop dropped dropping raise raised raising
    lower lowered lowering bump bumped cut cutting bring brought take took adjust adjusted update updated modify
    modified alter altered up down back
    """.split())
#: ...and the words that make it a range whatever comes before them ("change the sizes to range from 2 to 5 mm")
_RANGE_WORDS = frozenset("range ranges ranging ranged vary varies varying varied anywhere span spans spanning "
                         "grade graded grading".split())


def _from_to_replaced(text: str, m: re.Match) -> list[float]:
    """The replaced value of one "from N to M", or [] when the words give a range (_FROM_TO)."""
    clause = re.split(r"[.;:!?\n]|,\s", text[:m.start()])[-1]
    before = re.findall(r"[a-z]+", clause.casefold())
    if before and before[-1] in _RANGE_WORDS:
        return []
    old, new = _counts(m.group(1)), _counts(m.group(2))
    goes_down = bool(old and new) and old[0] > new[0]
    if any(w in _CHANGE_WORDS for w in before) or goes_down:
        return old
    return []


def replaced_numbers(quote: str) -> list[float]:
    """The numbers the user's words name as the value being replaced (_REPLACED, and "from N to M" when it is a
    change), as written and with a count's multiplier ("instead of 8 million" is both 8 and 8,000,000): an entry of
    one of these is not a request. Both ends of a range are requests."""
    text = _DASHES.sub("-", str(quote or ""))
    out: list[float] = []
    for m in _REPLACED.finditer(text):
        out += _counts(m.group(1) or "")
    for m in _FROM_TO.finditer(text):
        out += _from_to_replaced(text, m)
    return out


#: THE WORDS A CLAUSE THAT ASKS NOTHING IS MADE OF (NOTE-8's floor): a yes, a verdict on what was proposed, and the
#: small words that hold them together. Founder's run, 14 Nov: "the rest looks good" was told back as "Not applied:
#: ... no mesh setting of ours matches it yet". A clause is a requirement only when it carries a quantity, a mesh term
#: or a word outside this closed vocabulary (a part, a place, a feature) - so this is the vocabulary of a clause, not
#: a list of phrases.
_FILLER_WORDS = frozenset("""
    a about all also am and any anything are as at be been but by can could did do does doing done else even every
    everything for from go going good great had has have here i i'd i'm id im in is it it's its just keep let let's
    lets like look looking looks me more my nice no nothing now of ok okay on only or other otherwise our perfect
    please really rest right same seem seems so sound sounds still sure than that that's thats the them then there
    these thing things this those to too us very was we well were what whatever which with yes yeah yep you your
    agree agreed approve approved fine correct cool lovely excellent awesome happy thanks thank cheers proceed
    continue carry ahead stay stays remain remains want wanted should would will can't cannot don't dont
    """.split())
#: ...and the words that make a clause about the mesh, whatever else it holds (wider than _MESH_WORDS, which only
#: decides which left-over words are told)
_MESH_TERMS = re.compile(r"\b(?:mesh\w*|cells?|elements?|nodes?|sizes?|sized|layers?|prism\w*|inflation|y\+|yplus|"
                         r"wall|walls|boundary|grid|resolution|resolve\w*|refine\w*|finer|coarser|coarse|detail\w*|"
                         r"quality|skew\w*|orthogonal\w*|aspect|jacobian|warp\w*|quads?|trias?|triangles?|tets?|hex\w*|"
                         r"gaps?|thickness|edges?|growth|count|budget)\b", re.I)
_NUMBER_WORDS = tuple(w for w in _WORDS if w != "no")
#: ...and A CALL FOR RESTRAINT about the mesh's size as a whole, with nothing to measure it by (NOTE-8's floor, a real
#: FEA run, 16 Nov: "try not to overdo it with the number of cells", beside "Aim for 800k", was told back as "Not
#: applied: ... no mesh setting of ours matches it yet"). Such a clause is made of the vocabulary above, the mesh's
#: size as a whole (_AMOUNT_WORDS) and words of moderation (_RESTRAINT_WORDS), with at least one of those. A clause
#: that names a number, a part, a place, a feature or any other mesh term ("sizes", "layers", "finer") or a plain
#: direction ("fewer", "more", "low") still asks something - this is a vocabulary, not a list of phrases.
_AMOUNT_WORDS = frozenset("cell cells element elements node nodes count counts number numbers amount total mesh meshes "
                          "budget".split())
_RESTRAINT_WORDS = frozenset("""
    not too overly overdo overdoes overdoing overdid overdone overboard crazy mad wild nuts insane silly excessive
    excessively extreme extremely huge enormous massive giant reasonable reasonably sensible sensibly sane moderate
    moderately modest manageable lot lots much many try trying tried careful mindful avoid light lean bloated
    """.split())


def _restraint(words: list[str]) -> bool:
    """Whether a clause's words only ask for restraint about the mesh's size as a whole (_RESTRAINT_WORDS)."""
    return (any(w in _RESTRAINT_WORDS for w in words)
            and all(w in _FILLER_WORDS or w in _RESTRAINT_WORDS or w in _AMOUNT_WORDS for w in words))


def asks_nothing(text: str) -> bool:
    """Whether a clause of the user's words asks nothing of the mesh: no quantity (a digit or a number written as a
    word), and either no mesh term with every word of it from the vocabulary a yes or a verdict is made of
    (_FILLER_WORDS) - "the rest looks good", "yes that's right", "looks good" - or only a call for restraint about the
    mesh's size as a whole (_restraint) - "try not to overdo it with the number of cells". A whole quote asks nothing
    when each of its clauses does."""
    t = _norm(text).replace("’", "'")
    clauses = [c for c in re.split(r"[,.;:!?()]+|\s+-\s+|\b(?:and|but)\b", t) if c.strip()]
    if not clauses:
        return False
    for c in clauses:
        if re.search(r"\d", c) or any(re.search(rf"\b{w}\b", c) for w in _NUMBER_WORDS):
            return False
        words = re.findall(r"[a-z][a-z']*", c)
        if not words:
            return False
        if not _MESH_TERMS.search(c) and all(w in _FILLER_WORDS for w in words):
            continue
        if _opener(words):
            continue
        if not _restraint(words):
            return False
    return True


#: NOTE-8 / NOTE-xx: the words of a sentence's OPENING about the mesh as a whole, cut from what it asked ("I want the
#: mesh to be" from "I want the mesh to be fine around all the edges": told back as "Not applied: ..." on 3 Dec) -
#: never a word that asks something itself ("fine", "more", "good" are not here)
_OPENER_WORDS = frozenset("""
    i i'd id i'm im we we'd want wanted would like need needs needed the a an my our this that it its for to be is
    please so mesh meshes meshed meshing make made let let's lets should could can will just
    """.split())


def _opener(words: list[str]) -> bool:
    """Whether a clause is only the opening of a sentence about the mesh ("I want the mesh to be", "make the mesh",
    "for this mesh") - the mesh named, nothing asked of it."""
    return any(w.startswith("mesh") for w in words) and all(w in _OPENER_WORDS for w in words)


#: "no triangles", "without quads", "avoid trias": the user's words say which kind is NOT wanted
_NO_KIND = re.compile(r"\b(?:no|without|avoid|zero|never|not)\s+(?:\w+\s+){0,2}?(tri\w*|quad\w*)", re.I)


def _kind_said(what: str, quote: str) -> str:
    """The element kind the user's words say, when they name one they do NOT want: "no triangles" is quads only
    and "no quads" triangles only, whatever the model read (it read "no triangles" as triangles only on 3 of 10
    tries). NOTE-28: words that PREFER quads ("mostly quads", "use triangles where they fit better") are quads -
    never triangles only, whatever the model read. Any other entry is left as read."""
    if what in ("quads_only", "triangles_only") and prefers_quads(quote):
        return "quads_only"
    m = _NO_KIND.search(str(quote or ""))
    if m is None or what not in ("quads_only", "triangles_only"):
        return what
    return "quads_only" if m.group(1).lower().startswith("tri") else "triangles_only"


#: NOTE-11: THE FEW FIXED PHRASES THAT NAME A SHELL'S ELEMENT KIND in anyone's words - "triangles only", "tria mesh",
#: "tri mesh", "all quads", "no triangles", "Shell elements: triangles", "use triangles for shells". The stage's
#: control starts on what they say (application/shell_elements), and the reading takes one the model left in no field
#: (_kind_by_words). A share of triangles ("at most 5% trias") is the model's to read: it carries a number.
_TRIA = r"(?:triangles?|triangular|trias?|tris?)"
_QUAD = r"(?:quads?|quadrilaterals?)"
_SAID_TRIANGLES = re.compile(
    rf"\b(?:{_TRIA}\s+(?:elements?\s+|mesh\s+)?only|only\s+{_TRIA}|all[- ]{_TRIA}|(?:tria|tri|triangle|triangular)\s+"
    rf"(?:shell\s+)?mesh(?:es|ing)?|no\s+{_QUAD}|without\s+{_QUAD}|avoid\s+{_QUAD}|"
    rf"(?:shell\s+)?elements?\s*(?:[:=]|are|as)\s*{_TRIA}|use\s+{_TRIA})\b", re.I)
_SAID_QUADS = re.compile(
    rf"\b(?:{_QUAD}\s+(?:elements?\s+|mesh\s+)?only|only\s+{_QUAD}|all[- ]{_QUAD}|pure\s+{_QUAD}|no\s+{_TRIA}|"
    rf"without\s+{_TRIA}|avoid\s+{_TRIA}|(?:shell\s+)?elements?\s*(?:[:=]|are|as)\s*{_QUAD}|use\s+(?:only\s+)?{_QUAD})\b",
    re.I)

#: NOTE-27: A SIZE NAMED AS THE ELEMENT SIZE FOR THE WHOLE MESH - "nominal element size", "target element size",
#: "average element size", "typical element length", "global mesh size" - is the global size, whatever field the model
#: put it in; with no bound word (min, max, shortest, ...) beside it
_NOMINAL = re.compile(r"\b(?:nominal|target|average|mean|typical|global|base|overall)\s+(?:(?:mesh|element|elem\.?|"
                      r"cell|shell)\s+)*(?:size|length)\b", re.I)
#: the names the rules read a global size from by themselves when the model read none: the less common ones (a
#: "global mesh size" the model reads; a reading the model got wrong stays nothing applied, said - NOTE-9)
_NOMINAL_RESCUE = re.compile(r"\b(?:nominal|target|average|mean|typical)\s+(?:(?:mesh|element|elem\.?|cell|shell)\s+)*"
                             r"(?:size|length)\b", re.I)
_BOUND_WORDS = re.compile(r"\b(?:min\w*|max\w*|shortest|longest|smallest|largest|least|most|at\s+least|at\s+most)\b"
                          r"|[<>≤≥]", re.I)
_NOMINAL_VALUE = re.compile(r"\s*[:=]?\s*(?:of\s+|is\s+|about\s+|around\s+|approx\w*\s+|~\s*)?(\d+(?:\.\d+)?|\.\d+)\s*"
                            r"(mm|millimet(?:er|re)s?|cm|m|in|inch(?:es)?|\"|um|µm|microns?)?(?![\w.])", re.I)
_NOMINAL_UNITS = {"millimeter": "mm", "millimetre": "mm", "millimeters": "mm", "millimetres": "mm", "inch": "in",
                  "inches": "in", '"': "in", "µm": "um", "micron": "um", "microns": "um"}


def _nominal_sizes(entries: list[dict], notes: str, taken: Sequence[str] = ()) -> list[dict]:
    """NOTE-7: the model's size entries with a size named as THE element size ("Nominal element size = 5 mm") read as
    the global size, whatever field the model gave it; and, when no entry is the global size, one read by the rules
    from the first line of the notes that names it with one number and that no other field read (`taken`: the quotes
    of a size in a place, a control, a count, layers). Every number is still checked against the quote."""
    out = []
    for e in entries:
        q = str(e.get("quote") or "")
        if (str(e.get("what")) in ("min_edge", "max_edge") and _NOMINAL.search(q) and not _BOUND_WORDS.search(q)
                and str(e.get("unit") or "") != "x_global"):
            e = {**e, "what": "global"}
        out.append(e)
    if any(str(e.get("what")) == "global" for e in out):
        return out
    for piece in re.split(r"\n+|(?<=[.!?;])\s+", str(notes or "")):
        piece = " ".join(piece.split())
        m = _NOMINAL_RESCUE.search(piece)
        if not m or _BOUND_WORDS.search(piece) or re.search(r"\bx\s*global|times\b", piece, re.I):
            continue
        if any(t and (_squash(t) in _squash(piece) or _squash(piece) in _squash(t)) for t in taken):
            continue
        v = _NOMINAL_VALUE.match(piece, m.end())
        if v is None:
            continue
        unit = (v.group(2) or "none").lower()
        unit = _NOMINAL_UNITS.get(unit, unit)
        if unit not in SIZE_UNITS:
            continue
        out.append({"what": "global", "value": float(v.group(1)), "unit": unit, "quote": piece[:400]})
        break
    return out


#: NOTE-28: THE WORDS THAT PREFER QUADS - quads as much as possible, a triangle where it fits better: "mostly
#: quads", "quad-dominant", "quads preferred", "quads where possible", "a few triangles", "triangles where needed /
#: where they fit better / where a quad can't be well shaped". Read as quads (the Quads choice), never triangles only
_PREFER_QUADS = re.compile(
    rf"\b(?:(?:mostly|mainly|largely|predominantly|primarily|preferably|ideally|prefer(?:red|ably)?)\s+(?:4[- ]node\s+)?"
    rf"{_QUAD}|{_QUAD}[- ]dominant|{_QUAD}\s+(?:are\s+)?(?:preferred|where(?:ver)?\s+possible|as\s+much\s+as\s+possible|"
    rf"mostly|first)|(?:a\s+few|some|occasional|fewest)\s+{_TRIA}|{_TRIA}\s+(?:only\s+)?(?:where|when|if)\s+(?:they(?:'re|\s+"
    rf"are)?\s+|it\s+is\s+|it's\s+)?(?:needed|necessary|required|unavoidable|better|fit|fits|fitting|suit|suits|"
    rf"appropriate|a\s+quad\s+(?:can(?:no|')?t|cannot|would|does(?:n't|\s+not)))\w*)", re.I)


def prefers_quads(text: str) -> bool:
    """NOTE-28: the words prefer quads, a triangle where it fits better (_PREFER_QUADS)."""
    return bool(_PREFER_QUADS.search(str(text or "")))


#: the words a preferred-quads row says (NOTE-28)
PREFERRED_WORDS = "shell elements: mostly quads, triangles where they fit better"


def kind_words(want: str, quote: str) -> str:
    """The words a shell element-kind row says: PREFERRED_WORDS for words that prefer quads - and (WORD-tmp8, S04-11)
    for any quads ask not held strictly, as the mesher holds it (shell_requirements.kind_of, SHMESH-87c): "5 mm quads"
    read "quads only, no triangles" and the mesh then rightly kept 14 triangles - else KIND_WORDS."""
    if want == "quads" and (prefers_quads(quote) or not _quads_held_strictly(quote)):
        return PREFERRED_WORDS
    return KIND_WORDS[want]


def _quads_held_strictly(quote: str) -> bool:
    from meshpipeline.engines.shell_requirements import QUADS_PREFERRED, STRICT_KIND
    return not QUADS_PREFERRED or bool(STRICT_KIND.search(str(quote or "")))


def kind_in_words(text: str) -> str:
    """NOTE-11: the shell element kind a piece of words names - "quads" (quads only, or quads preferred: NOTE-28),
    "triangles" or "" - the FIRST one written when it names both; words that prefer quads are quads."""
    t = str(text or "")
    if prefers_quads(t):
        return "quads"
    q, r = _SAID_QUADS.search(t), _SAID_TRIANGLES.search(t)
    if q and r:
        return "quads" if q.start() < r.start() else "triangles"
    return "quads" if q else "triangles" if r else ""


def _kind_by_words(notes: str) -> tuple[str, str] | None:
    """NOTE-11: (kind, the user's line) for the first line or sentence of the notes that names a shell element kind
    by the fixed phrases, a share of triangles aside; None with none."""
    for piece in re.split(r"\n+|(?<=[.!?;])\s+", str(notes or "")):
        piece = " ".join(piece.split())
        if not piece or "%" in piece or _MARKER.match(piece):
            continue
        got = kind_in_words(piece)
        if got:
            return got, piece[:400]
    return None


#: the words a shell element-kind row says (the settings page's "What we understood" shows them too)
KIND_WORDS = {"quads": "shell elements: quads only, no triangles", "triangles": "shell elements: triangles only"}


def _short(quote: str) -> str:
    """The user's words as told back: whole, on one line - never cut with "..." (CHAT-new3: a cut quote hid what was
    asked, and a reader of the line could not tell which of their words it meant)."""
    return " ".join(str(quote or "").split())


def _own_unit(unit: str, value: float) -> str:
    return "" if unit in ("mm", "x_global", "none") else f" ({_g(value)} {'inch' if unit == 'in' else unit})"


def _size_words(what: str, mm: float, multiple: float | None, unit: str, value: float, *, cells: bool = False) -> str:
    own = _own_unit(unit, value)
    tail = f" ({_g(multiple)} x the global size)" if multiple is not None else own
    if cells:
        # the flow route's words: a mesh of cells, sized by a cell's edge
        if what == "global":
            return f"cell size {_g(mm)} mm{tail}"
        if what == "min_edge":
            return f"no cell smaller than {_g(mm)} mm{tail}"
        if what == "max_edge":
            return f"no cell larger than {_g(mm)} mm{tail}"
        if what == "near_wall":
            return f"cells of {_g(mm)} mm at the walls{tail}"
        if what == "thickness":
            return f"wall thickness {_g(mm)} mm{tail}"
        return f"cell sizes grow by at most {_g(value)} from one cell to the next"
    if what == "global":
        return f"global element size {_g(mm)} mm{tail}"
    if what == "min_edge":
        return f"shortest element edge over {_g(mm)} mm{tail}"
    if what == "max_edge":
        return f"longest element edge under {_g(mm)} mm{tail}"
    if what == "thickness":
        return f"wall thickness {_g(mm)} mm{tail}"
    if what == "near_wall":
        return f"elements of {_g(mm)} mm at the walls{tail}"
    return f"sizes grow by at most {_g(value)} from one element to the next"


def _count_words(what: str, n: float, *, cells: bool = True) -> str:
    said, noun = _count(n), "cells" if cells else "elements"
    return {"target": f"about {said} {noun}", "ceiling": f"at most {said} {noun}",
            "floor": f"at least {said} {noun}"}[what]


def _count(n: float) -> str:
    """A cell count as people say it: 8 million, 2.5 million, 500,000."""
    n = float(n)
    if n >= 1e6:
        return f"{_g(n / 1e6)} million"
    return f"{int(round(n)):,}"


def _layer_words(what: str, value: float, mm: float | None = None, unit: str = "none") -> str:
    if what == "count":
        return "no boundary layers" if int(value) == 0 else (
            f"{int(value)} boundary layer{'' if int(value) == 1 else 's'}")
    if what == "first_height":
        return f"first boundary layer {_g(mm or 0.0)} mm thick{_own_unit(unit, value)}"
    if what == "total_thickness":
        return f"boundary layers {_g(mm or 0.0)} mm thick in all{_own_unit(unit, value)}"
    if what == "growth":
        return f"each boundary layer at most {_g(value)} times the one under it"
    return f"y+ estimate of about {_g(value)} at the walls"


def _local_words(where: str, what: str, mm: float | None, unit: str = "none", value: float = 0.0, *,
                 cells: bool = True) -> str:
    noun = "cells" if cells else "elements"
    at = "in" if re.search(r"\b(wake|gap|region|zone|box|volume)\b", where, re.I) else "at"
    if what == "size":
        return f"{noun} of {_g(mm or 0.0)} mm {at} {where}{_own_unit(unit, value)}"
    return f"{'finer' if what == 'finer' else 'coarser'} {noun} {at} {where}"


def limit_words(lim: Mapping, *, cells: bool = False) -> str:
    """One limit in plain words: "warpage under 15° (up to 1% of elements between 15° and 30°)" ("of cells" on the
    flow route)."""
    _d, _r, unit, name = MEASURES[str(lim["measure"])]
    shape = {"quad": "quad ", "tria": "triangle ", "tet": "tetrahedron ", "cell": "cell "}.get(str(lim.get("shape")), "")
    if name.startswith("cell ") and shape == "cell ":
        shape = ""
    of = "cells" if cells else "elements"
    side = "under" if lim["op"] == "<=" else "over"
    said = f"{shape}{name} {side} {_g(lim['target'])}{unit}"
    share, outer = float(lim.get("share") or 0.0), lim.get("outer")
    if share > 0 and outer is not None:
        lo, hi = sorted((float(lim["target"]), float(outer)))
        said += f" (up to {_g(100 * share)}% of {of} between {_g(lo)}{unit} and {_g(hi)}{unit})"
    elif share > 0:
        said += f" (up to {_g(100 * share)}% of {of} may be past it)"
    return said


def empty() -> dict:
    """The set with nothing asked (NOTE-9): every route runs exactly as it does with no notes. The flow fields
    (NOTE-10: `cells`, `layers`, `local`, the size at the walls) are filled on the flow route only."""
    return {"sizes": {"global_mm": None, "min_edge_mm": None, "max_edge_mm": None, "growth": None,
                      "thickness_mm": None, "near_wall_mm": None},
            "kind": {"shell": None, "tria_percent_max": None, "order": None},
            "cells": {"target": None, "ceiling": None, "floor": None},
            "layers": {"count": None, "first_mm": None, "total_mm": None, "growth": None, "y_plus": None},
            "local": [],
            # context for a y+, never a requirement (is_empty does not read it)
            "physics": {"velocity_ms": None, "length_m": None, "nu_m2s": None, "reynolds": None, "fluid": None},
            "limits": [], "rows": []}


def check(arguments: str, notes: str, route: str = "") -> tuple[dict, list[str], list[str]]:
    """(the requirement set, what was dropped and why in plain words, what the user wrote about the mesh that
    fits no field). Never raises: an answer of any other shape gives an empty set, said. `route` "flow" fills the
    flow fields and says "cells" (NOTE-10); any other route keeps its own steps for a count and for sizes in a
    place, and a boundary layer or a size at the walls is told as not applied there."""
    try:
        return _check(arguments, notes, route=str(route or ""))
    except Exception as exc:  # noqa: BLE001 - a malformed answer is the model's, never the run's
        return empty(), [f"the reading did not fit the schema ({type(exc).__name__}): nothing applied"], []


#: a count of elements through or across something ("3 elements through the thickness", "two rows across the flange")
_COUNTED = re.compile(r"\b(?:\d+|one|two|three|four|five|six)\s+(?:\w+\s+)?(?:elements?|rows?|layers)\b[^.;\n]{0,24}?"
                      r"\b(?:through|across)\b", re.I)


def _length_mm(value: float, unit: str, quote: str, stated: str) -> tuple[float, str]:
    """(millimetres, the unit used) for a length the user wrote: the unit beside the number in their words, else
    the model's, else the notes' once for all, else millimetres ("none": said)."""
    used = _unit_beside(value, quote) or (unit if unit in UNITS_MM else stated)
    return value * UNITS_MM[used if used in UNITS_MM else "mm"], used if used in UNITS_MM else "none"


def _replaced_only(swapped: Mapping[str, tuple[str, str]], kept, dropped: list[str]) -> None:
    """An entry read only as the value the user is replacing ("instead of 8"), with nothing else read for its field:
    told, so the user's line is never silently left out (NOTE-8). `swapped`: field -> (what it was, the quote)."""
    for field, (said, quote) in swapped.items():
        if field not in kept:
            dropped.append(f'"{_short(quote)}": {said} is the value your words replace, and nothing else was read '
                           "from them: not applied")


def _seq(e: Mapping) -> int:
    """The rank of an entry in the order the user wrote it (set by _check's `order`)."""
    try:
        return int(e.get("_seq") or 0)
    except (TypeError, ValueError):
        return 0


def _later(earlier: str, quote: str) -> None:
    """THE LATEST ONE WINS (NOTE-7): the user changed their mind, so the later value is the one in force and the
    earlier one is not told back as a fault - only kept in the log."""
    logger.info("mesh requirements: %r replaced by the later %r", _short(earlier), _short(quote))


def counts_before_in(block: str) -> list[float]:
    """NOTE-60: the counts a rendered note's context line gives (contracts/user_notes COUNTS_BEFORE_MARK)."""
    from meshpipeline.contracts.user_notes import COUNTS_BEFORE_MARK, OLD_COUNTS_BEFORE_MARK

    block = str(block or "")
    for mark in (COUNTS_BEFORE_MARK, OLD_COUNTS_BEFORE_MARK):     # notes files rendered before 21 Dec carry the old mark
        at = block.find(mark)
        if at >= 0:
            break
    else:
        return []
    line = block[at + len(mark):].split("]", 1)[0]
    return [float(v.replace(",", "")) for v in re.findall(r"\d[\d,]*", line)]


def read_by_turn_before(value: float | None, quote: str, before: Sequence[float]) -> float | None:
    """NOTE-60: A SHORT COUNT READ WITH THE TURN BEFORE IT. Our message proposed "about 800,000 elements" and the
    answer was "okay, so tagret 800 cells": 800 is no mesh size, and 800 thousand is the count just named. The count
    is that one when the user's own figure, times a thousand or a million, is a count our message just before named
    and the reader's value is either; else None (the count is read as written, and told as it is)."""
    if value is None or not before:
        return None
    for q in _counts(quote):
        if q >= COUNT_RANGE[0]:
            continue
        for n in before:
            for mult in (1e3, 1e6):
                if abs(q * mult - n) <= 1e-6 * n and (abs(value - n) <= 1e-6 * n or abs(value - q) <= 1e-9 * max(q, 1)):
                    return float(n)
    return None


def _flow_fields(raw: Mapping, out: dict, quoted, row, dropped: list[str], stated: str, *, cells: bool,
                 order=None, before_of=None) -> None:
    """NOTE-10: the flow fields of the reading, checked like the sizes - the quote is the user's, every number is in
    it, the unit is theirs, ranges are sane, the LATEST of two is kept (`order` puts the entries in the order the
    user wrote them), a number named as the one being replaced is no request, contradictions are told."""
    order = order or (lambda rows: rows)
    # a cell count: a target, a ceiling, a floor
    counts: dict[str, tuple[float, str, int, int]] = {}
    swapped: dict[str, tuple[str, str]] = {}
    for e in order(_rows_of(raw, "counts")):
        got = quoted(e)
        if got is None:
            continue
        quote = got[0]
        what, value, tag = str(e.get("what") or ""), _f(e.get("value")), f'"{_short(quote)}"'
        by_turn = read_by_turn_before(value, quote, before_of(int(e.get("_note") or 0)) if before_of else [])
        if by_turn is not None and what in COUNTS:
            # NOTE-60: "800 cells" right after we named 800,000 is that count, as the chat took it
            logger.info("mesh requirements: %r read as %s cells with the turn before it", _short(quote), _count(by_turn))
            if what in counts:
                _later(counts[what][1], quote)
            counts[what] = (float(round(by_turn)), quote, _seq(e), int(e.get("_note") or 0))
            continue
        if what not in COUNTS:
            dropped.append(f"{tag}: not a cell count this step reads: not applied")
        elif value is None or not _in_quote(value, _counts(quote)):
            dropped.append(f"{tag}: the count {e.get('value')!r} is not in those words: not applied")
        elif _in_quote(value, replaced_numbers(quote)):
            swapped.setdefault(what, (_count(value), quote))
        elif not (COUNT_RANGE[0] <= value <= COUNT_RANGE[1]):
            dropped.append(f"{tag}: {_count(value)} cells is not a mesh size anyone means: not applied")
        else:
            if what in counts:
                _later(counts[what][1], quote)
            counts[what] = (float(round(value)), quote, _seq(e), int(e.get("_note") or 0))
    _replaced_only(swapped, counts, dropped)

    def later_of(a: str, b: str) -> str | None:
        """Of two count fields that disagree, written in DIFFERENT notes, the one written later (the user changed
        their mind); None when one note says both (a contradiction in one breath, told)."""
        if counts[a][1] == counts[b][1] or counts[a][3] == counts[b][3]:
            return None
        return a if counts[a][2] > counts[b][2] else b

    lo, hi, mid = (counts.get(k, (None, "", 0, 0))[0] for k in ("floor", "ceiling", "target"))
    if lo is not None and hi is not None and lo >= hi:
        keep = later_of("floor", "ceiling")
        if keep is None:
            dropped.append(f"at least {_count(lo)} and at most {_count(hi)} cells cannot both hold: neither is applied")
            counts.pop("floor"), counts.pop("ceiling")
        else:
            gone = "ceiling" if keep == "floor" else "floor"
            _later(counts[gone][1], counts[keep][1])
            counts.pop(gone)
        lo, hi = (counts.get(k, (None, "", 0, 0))[0] for k in ("floor", "ceiling"))
    for bound, off in (("ceiling", mid is not None and hi is not None and mid > hi),
                       ("floor", mid is not None and lo is not None and mid < lo)):
        if not off or "target" not in counts or bound not in counts:
            continue
        if later_of("target", bound) == bound or later_of("target", bound) is None:
            if later_of("target", bound) is None:
                dropped.append(f"about {_count(float(mid or 0.0))} cells is outside the range the notes give: the "
                               "range is applied")
            else:
                _later(counts["target"][1], counts[bound][1])
            counts.pop("target")
        else:
            _later(counts[bound][1], counts["target"][1])
            counts.pop(bound)
    for what in COUNTS:
        if what in counts:
            out["cells"][what] = counts[what][0]
            row(f"cells:{what}", counts[what][1], _count_words(what, counts[what][0], cells=cells))

    # the boundary layers
    lay: dict[str, tuple[float, float | None, str, str]] = {}
    swapped = {}
    for e in order(_rows_of(raw, "layers")):
        got = quoted(e)
        if got is None:
            continue
        quote, numbers = got
        what, value, tag = str(e.get("what") or ""), _f(e.get("value")), f'"{_short(quote)}"'
        unit = str(e.get("unit") or "none").strip().lower()
        if what not in LAYERS:
            dropped.append(f"{tag}: not a boundary-layer setting this step reads: not applied")
            continue
        # a layer growth written as a percent is the ratio 1 + p / 100 ("each layer 20% thicker" -> 1.2)
        value, as_pct = _percent_growth(value, quote, numbers) if what == "growth" else (value, False)
        if value is None or value < 0 or not (as_pct or _in_quote(value, numbers) or (what == "count" and value == 0
                                                                          and re.search(r"\b(no|without|zero)\b",
                                                                                        quote, re.I))):
            dropped.append(f"{tag}: the number {e.get('value')!r} is not in those words: not applied")
            continue
        if value and _in_quote(value, replaced_numbers(quote)):
            swapped.setdefault(what, (_g(value), quote))
            continue
        mm = None
        if what == "count":
            if value != int(value) or value > LAYER_COUNT_MAX:
                dropped.append(f"{tag}: {_g(value)} is not a layer count anyone means: not applied")
                continue
        elif what in ("first_height", "total_thickness"):
            mm, unit = _length_mm(value, unit, quote, stated)
            if not (SIZE_RANGE_MM[0] <= mm <= SIZE_RANGE_MM[1]) or value <= 0:
                dropped.append(f"{tag}: {_g(mm)} mm is not a layer thickness anyone means: not applied")
                continue
        elif what == "growth":
            if not (LAYER_GROWTH_RANGE[0] < value <= LAYER_GROWTH_RANGE[1]):
                dropped.append(f"{tag}: a layer growth of {_g(value)} is not between {_g(LAYER_GROWTH_RANGE[0])} and "
                               f"{_g(LAYER_GROWTH_RANGE[1])}: not applied")
                continue
        elif not (Y_PLUS_RANGE[0] <= value <= Y_PLUS_RANGE[1]):
            dropped.append(f"{tag}: a y+ target of {_g(value)} is not one anyone aims at: not applied")
            continue
        if what in lay:
            _later(lay[what][3], quote)
        lay[what] = (float(value), mm, unit, quote)
    _replaced_only(swapped, lay, dropped)
    if "count" in lay and int(lay["count"][0]) == 0 and len(lay) > 1:
        dropped.append("the notes ask for no boundary layers and also set them: no layers is kept, the rest is not "
                       "applied")
        lay = {"count": lay["count"]}
    first_mm = lay["first_height"][1] if "first_height" in lay else None
    total_mm = lay["total_thickness"][1] if "total_thickness" in lay else None
    if first_mm is not None and total_mm is not None and first_mm >= total_mm:
        dropped.append(f"the first layer ({_g(first_mm)} mm) is not thinner than the whole stack ({_g(total_mm)} mm): "
                       "the stack's thickness is not applied")
        lay.pop("total_thickness")
    keys = {"count": "count", "first_height": "first_mm", "total_thickness": "total_mm", "growth": "growth",
            "y_plus": "y_plus"}
    for what in LAYERS:
        if what not in lay:
            continue
        value, mm, unit, quote = lay[what]
        out["layers"][keys[what]] = int(value) if what == "count" else float(mm if mm is not None else value)
        words = _layer_words(what, value, mm, unit)
        if what in ("first_height", "total_thickness") and unit == "none":
            words += " (no unit was written: read as millimetres)"
        row(f"layers:{what}", quote, words)

    # a size or a refinement in one named place
    for e in _rows_of(raw, "local"):
        got = quoted(e)
        if got is None:
            continue
        quote, numbers = got
        where = " ".join(str(e.get("where") or "").split())[:120]
        what, value, tag = str(e.get("what") or ""), _f(e.get("value")), f'"{_short(quote)}"'
        unit = str(e.get("unit") or "none").strip().lower()
        if not where or what not in LOCAL:
            dropped.append(f"{tag}: no place named for it: not applied")
            continue
        mm = None
        if what == "size" and value is not None and _relative_only(value, quote):
            # NOTE-54: "about half the size there" is no size: "half" passed the every-number check as 0.5, and the row
            # read "Elements of 0.5 mm at the bolt holes" with no source (exercise_jion, dev 11 Dec). It is finer
            # (coarser for "twice"), measured against the mesh the user was looking at (VER-9)
            what = "finer" if value < 1.0 else "coarser"
        if what == "size":
            if value is None or value <= 0 or not _in_quote(value, numbers):
                dropped.append(f"{tag}: the number {e.get('value')!r} is not in those words: not applied")
                continue
            mm, unit = _length_mm(value, unit, quote, stated)
            if not (SIZE_RANGE_MM[0] <= mm <= SIZE_RANGE_MM[1]):
                dropped.append(f"{tag}: {_g(mm)} mm is not a cell size anyone means: not applied")
                continue
        words = _local_words(where, what, mm, unit, value or 0.0, cells=cells)
        if what == "size" and unit == "none":
            words += " (no unit was written: read as millimetres)"
        rid = row("local", quote, words)
        out["local"].append({"id": rid, "where": where, "what": what, "mm": mm, "quote": quote})

    # the flow's own numbers (a y+ needs them): kept only as written, never a row
    ph = out["physics"]
    for e in _rows_of(raw, "physics"):
        quote = " ".join(str(e.get("quote") or "").split())[:400]
        what, value = str(e.get("what") or ""), _f(e.get("value"))
        unit = str(e.get("unit") or "none").strip().lower()
        got = quoted(e) if quote else None
        if got is None:
            continue
        if what in ("air", "water"):
            ph["fluid"] = ph["fluid"] or what
            continue
        if value is None or value <= 0 or not _in_quote(value, got[1] + (_counts(got[0]) if what == "reynolds" else [])):
            continue
        if what == "velocity" and unit in SPEEDS and ph["velocity_ms"] is None:
            ph["velocity_ms"] = float(value) * SPEEDS[unit]
        elif what == "length" and ph["length_m"] is None:
            ph["length_m"] = _length_mm(value, unit, got[0], stated)[0] / 1000.0
        elif what == "kinematic_viscosity" and unit in ("m2/s", "none") and 1e-8 < value < 1e-2 \
                and ph["nu_m2s"] is None:
            ph["nu_m2s"] = float(value)
        elif what == "reynolds" and ph["reynolds"] is None and value >= 1.0:
            ph["reynolds"] = float(value)


def _squash_gaps(text: str) -> frozenset[int]:
    """The places in _squash(text) where the original had a space or a mark between two kept characters: "5 layers"
    after "message 1" is a number of its own, although the squashed text runs "message15layers"."""
    gaps, n, dropped = set(), 0, False
    for ch in _norm(text):
        if ch == "_":
            continue
        if re.match(r"[\w.]", ch):
            if dropped and n:
                gaps.add(n)
            n, dropped = n + 1, False
        else:
            dropped = True
    return frozenset(gaps)


def _occurrences(q: str, text: str, gaps: frozenset[int] | None = None) -> list[int]:
    """Every place the squashed words `q` stand in the squashed notes as words of their own: a number is never read
    inside another one ("5mm" is not in "0.5mm" or "15mm", "under70" not in "under700"). `gaps` (_squash_gaps)
    says where the original text was apart; without it no number is cut."""
    def joined(k: int) -> bool:
        return gaps is not None and k not in gaps

    out, i = [], text.find(q) if q else -1
    while i >= 0:
        j = i + len(q)
        cut_before = (q[:1].isdigit() and i > 0 and joined(i)
                      and (text[i - 1].isdigit() or (text[i - 1] == "." and i > 1 and joined(i - 1)
                                                     and text[i - 2].isdigit())))
        cut_after = (q[-1:].isdigit() and j < len(text) and joined(j)
                     and (text[j].isdigit() or (text[j] == "." and j + 1 < len(text) and joined(j + 1)
                                                and text[j + 1].isdigit())))
        if not cut_before and not cut_after:
            out.append(i)
        i = text.find(q, i + 1)
    return out


def _written_at(quotes: list[str], text: str, gaps: frozenset[int] | None = None) -> list[int]:
    """WHERE EACH ENTRY WAS WRITTEN (NOTE-7), by its own words: one place per entry in the squashed notes, so of two
    the later is kept. The same words said twice are two places ("mesh at 5 mm", "mesh at 8 mm", "mesh at 5 mm":
    the second 5 mm is the latest word, review on #465): the entries that share words take their places in the
    order the model listed them, and the last of them the last place - a value said again is in force from its last
    saying, also when the model listed it once. The longest words are placed first and keep their place, so the
    words of an earlier ask inside a later sentence ("make it 10 layers, not 5 layers") are not where that ask was
    written. An entry whose words are not found sorts after the rest."""
    end = len(text) + 1
    at = [end] * len(quotes)
    claimed: list[tuple[int, int]] = []
    groups: dict[str, list[int]] = {}
    for k, q in enumerate(quotes):
        if q:
            groups.setdefault(q, []).append(k)
    for q in sorted(groups, key=lambda q: (-len(q), groups[q][0])):
        found = _occurrences(q, text, gaps)
        free = [i for i in found if not any(i < b and a < i + len(q) for a, b in claimed)]
        places = free or found
        if not places:
            continue
        members = groups[q]
        if len(members) >= len(places):
            picked = [places[min(n, len(places) - 1)] for n in range(len(members))]
        else:
            picked = places[:len(members) - 1] + [places[-1]]
        for k, i in zip(members, picked):
            at[k] = i
            claimed.append((i, i + len(q)))
    return at


def _rows_of(raw: Mapping, key: str) -> list[dict]:
    v = raw.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        raise TypeError(f"{key} is not a list")
    return [x for x in v if isinstance(x, dict)]


def _check(arguments: str, notes: str, route: str = "") -> tuple[dict, list[str], list[str]]:
    try:
        raw = json.loads(arguments or "")
    except ValueError:
        return empty(), ["the reading was not JSON: nothing applied"], []
    if not isinstance(raw, dict):
        return empty(), ["the reading was not an object: nothing applied"], []
    flow = route == FLOW
    said, squashed = _norm(notes), _squash(notes)
    out = empty()
    dropped: list[str] = []
    covered: list[str] = []          # every quote that was read: what is left of the notes is looked at below
    stated = str(raw.get("stated_unit") or "none").strip().lower()
    stated = stated if stated in UNITS_MM else "none"

    def quoted(e: Mapping) -> tuple[str, list[float]] | None:
        quote = " ".join(str(e.get("quote") or "").split())[:400]
        if not _quoted(quote, said, squashed):
            near = _locate(quote, notes) if quote else None
            if near is None:
                dropped.append(f'"{_short(quote)}" is not in your words as written: not applied' if quote
                               else "an entry with no quote: not applied")
                return None
            quote = near[:400]
        covered.append(quote)
        return quote, _numbers(quote)

    made = [0]

    def row(field: str, quote: str, asked: str) -> str:
        made[0] += 1
        rid = f"r{made[0]}"
        out["rows"].append({"id": rid, "field": field, "quote": quote, "asked": asked})
        return rid

    def unrow(*fields: str, rid: str = "") -> None:
        """A value replaced by a later one (NOTE-7, the latest wins): its row goes (ids are never reused)."""
        out["rows"] = [r for r in out["rows"] if r["field"] not in fields and r["id"] != rid]

    gaps = _squash_gaps(notes)

    def squashed_quote(e: Mapping) -> str:
        q = _squash(" ".join(str(e.get("quote") or "").split()))
        if len(q) >= 2 and _occurrences(q, squashed, gaps):
            return q
        near = _locate(str(e.get("quote") or ""), notes)
        return _squash(near) if near else ""

    # where each of the user's notes starts, in the same squashed text (a note is one message or one box entry)
    starts, run = [], 0
    blocks = re.split(r"(?=\[n\d+\] \()", str(notes or ""))

    def before_of(k: int) -> list[float]:
        """NOTE-60: the cell counts our message just before note `k` named (its context line), [] for none."""
        return counts_before_in(blocks[k]) if 0 <= k < len(blocks) else []

    for block in blocks:
        starts.append(run)
        run += len(_squash(block))

    def order(rows: list[dict]) -> list[dict]:
        """The entries in the order the user wrote them (ties: the model's order), each marked with that rank and
        the note it was written in. Each entry is placed where ITS words were written (_written_at), so the same
        words said again later are the later ask."""
        at = _written_at([squashed_quote(e) for e in rows], squashed, gaps)
        ranked = sorted(enumerate(rows), key=lambda p: (at[p[0]], p[0]))
        for n, (i, e) in enumerate(ranked):
            e["_seq"] = n
            e["_note"] = bisect.bisect_right(starts, at[i]) - 1
        return [e for _i, e in ranked]

    # sizes: the global size first (the others may be multiples of it), each kind in the order written
    sizes = order(_nominal_sizes(_rows_of(raw, "sizes"), notes,
                                 [str(x.get("quote") or "") for k in ("local", "controls", "counts", "layers")
                                  for x in _rows_of(raw, k)]))
    sizes_swapped: dict[str, tuple[str, str]] = {}
    pending: list[tuple[str, float, float | None, str, float, str]] = []
    for e in sorted(sizes, key=lambda e: 0 if str(e.get("what")) == "global" else 1):
        got = quoted(e)
        if got is None:
            continue
        quote, numbers = got
        what, value, unit = str(e.get("what") or ""), _f(e.get("value")), str(e.get("unit") or "none").strip().lower()
        tag = f'"{_short(quote)}"'
        if what not in SIZES or unit not in SIZE_UNITS:
            dropped.append(f"{tag}: not a size this step reads: not applied")
            continue
        if _COUNTED.search(quote):
            # "3 elements through the thickness" counts elements; it is no length (read once as a 3 inch wall) - told
            # unless the same words were read as a control (NOTE-13: wall_elements)
            if not any(_squash(quote) == _squash(str(x.get("quote") or "")) for x in _rows_of(raw, "controls")):
                dropped.append(f"{tag}: a count of elements through or across a wall is not a size: not applied")
            continue
        # a growth written as a percent is the ratio 1 + p / 100 ("no more than 25%" -> 1.25), never "a growth of 25"
        value, as_pct = _percent_growth(value, quote, numbers) if what == "growth" else (value, False)
        if value is None or value <= 0 or not (as_pct or _in_quote(value, numbers)):
            dropped.append(f"{tag}: the number {e.get('value')!r} is not in those words: not applied")
            continue
        if not as_pct and _in_quote(value, replaced_numbers(quote)):
            sizes_swapped.setdefault(what, (_g(value), quote))
            continue
        key = {"global": "global_mm", "min_edge": "min_edge_mm", "max_edge": "max_edge_mm", "growth": "growth",
               "thickness": "thickness_mm", "near_wall": "near_wall_mm"}[what]
        if what == "growth":
            if not (GROWTH_RANGE[0] < value <= GROWTH_RANGE[1]):
                dropped.append(f"{tag}: a growth of {_g(value)} is not between {_g(GROWTH_RANGE[0])} and "
                               f"{_g(GROWTH_RANGE[1])}: not applied")
                continue
            if out["sizes"]["growth"] is not None:
                _later(next((r["quote"] for r in out["rows"] if r["field"] == "growth"), ""), quote)
                unrow("growth")
            out["sizes"]["growth"] = float(value)
            row("growth", quote, _size_words("growth", 0.0, None, "none", value, cells=flow))
            continue
        multiple = None
        if unit == "x_global":
            if what in ("global", "thickness"):
                dropped.append(f"{tag}: a {what} size cannot be a multiple of the global size: not applied")
                continue
            if out["sizes"]["global_mm"] is None:
                dropped.append(f"{tag}: it is a multiple of the global size, and no global size was given: not applied")
                continue
            if not (MULTIPLE_RANGE[0] <= value <= MULTIPLE_RANGE[1]):
                dropped.append(f"{tag}: {_g(value)} times the global size is not a size anyone means: not applied")
                continue
            multiple, mm = value, value * float(out["sizes"]["global_mm"])
        else:
            # THE UNIT IS THE USER'S: the one written right beside the number in their words; else the one the
            # model read; else the one the notes give once for all; else millimetres, and said
            used = _unit_beside(value, quote) or (unit if unit != "none" else stated)
            mm = value * UNITS_MM[used if used != "none" else "mm"]
            if not (SIZE_RANGE_MM[0] <= mm <= SIZE_RANGE_MM[1]):
                dropped.append(f"{tag}: {_g(mm)} mm is not an element size anyone means: not applied")
                continue
            unit = used
        earlier = next((p for p in pending if p[0] == what), None)
        if earlier is not None:
            # THE LATEST ONE WINS (NOTE-7): "mesh at 5 mm. actually mesh at 8 mm" is 8 mm
            _later(earlier[5], quote)
            pending.remove(earlier)
        out["sizes"][key] = float(mm)
        pending.append((what, mm, multiple, unit, value, quote))
    _replaced_only(sizes_swapped, {p[0] for p in pending} | ({"growth"} if out["sizes"]["growth"] is not None
                                                              else set()), dropped)
    s = out["sizes"]
    # contradictions: the shortest edge over the longest, or the global size outside them
    lo, hi, glob = s["min_edge_mm"], s["max_edge_mm"], s["global_mm"]
    bad: set[str] = set()
    if lo is not None and hi is not None and lo >= hi:
        dropped.append(f"the shortest edge ({_g(lo)} mm) is not under the longest ({_g(hi)} mm): neither is applied")
        bad |= {"min_edge", "max_edge"}
    if glob is not None and lo is not None and "min_edge" not in bad and lo > glob:
        dropped.append(f"the shortest edge ({_g(lo)} mm) is over the global size ({_g(glob)} mm): the shortest "
                       "edge is not applied")
        bad.add("min_edge")
    if glob is not None and hi is not None and "max_edge" not in bad and hi < glob:
        dropped.append(f"the longest edge ({_g(hi)} mm) is under the global size ({_g(glob)} mm): the longest "
                       "edge is not applied")
        bad.add("max_edge")
    for what in bad:
        s[f"{what}_mm"] = None
    for what, mm, multiple, unit, value, quote in pending:
        if what in bad:
            continue
        words = _size_words(what, mm, multiple, unit, value, cells=flow)
        if unit == "none":
            words += " (no unit was written: read as millimetres)"
        row(what, quote, words)
    # NOTE-10: the count, the boundary layers and the sizes in a place - read the same on every route (the route
    # that applies the set says what it does with each, and what it cannot)
    _flow_fields(raw, out, quoted, row, dropped, stated, cells=flow, order=order, before_of=before_of)

    # the element kind - of two, the one written later (NOTE-7)
    for e in order(_rows_of(raw, "element_kind")):
        got = quoted(e)
        if got is None:
            continue
        quote, numbers = got
        what, tag = _kind_said(str(e.get("what") or ""), quote), f'"{_short(quote)}"'
        k = out["kind"]
        if what not in KINDS:
            dropped.append(f"{tag}: not an element kind this step reads: not applied")
        elif what in ("quads_only", "triangles_only"):
            want = "quads" if what == "quads_only" else "triangles"
            if k["shell"] != want:
                if k["shell"] is not None:
                    _later(next((r["quote"] for r in out["rows"] if r["field"] in ("quads_only", "triangles_only")),
                                ""), quote)
                    unrow("quads_only", "triangles_only")
                k["shell"] = want
                row(what, quote, kind_words(want, quote))
        elif what in FEATURE_LEVELS:
            # SHMESH-149: the detail at features - the one written later
            if k.get("feature_detail") not in (None, FEATURE_LEVELS[what]):
                _later(next((r["quote"] for r in out["rows"] if r["field"] in FEATURE_LEVELS), ""), quote)
                unrow(*FEATURE_LEVELS)
            k["feature_detail"] = FEATURE_LEVELS[what]
            row(what, quote, FEATURE_WORDS[FEATURE_LEVELS[what]])
        elif what in PATTERNS:
            # SHMESH-43: the pattern - the one written later; "no washers" beside a free mesh is part of it
            if k.get("structure") == "free" and PATTERNS[what] == "no_washers":
                continue
            if k.get("structure") != PATTERNS[what]:
                if k.get("structure") is not None:
                    _later(next((r["quote"] for r in out["rows"] if r["field"] in PATTERNS), ""), quote)
                    unrow(*PATTERNS)
                k["structure"] = PATTERNS[what]
                row(what, quote, {"free": "a free mesh: no washers round holes, no mapped faces",
                                  "no_washers": "no washers round holes",
                                  "structured": "washers round holes and mapped quads where a face allows"}[PATTERNS[what]])
        elif what == "max_triangle_percent":
            p = _f(e.get("value"))
            if p is None or not (0.0 <= p <= 100.0) or not _in_quote(p, numbers):
                dropped.append(f"{tag}: the percent {e.get('value')!r} is not in those words: not applied")
            elif _in_quote(p, replaced_numbers(quote)):
                continue
            else:
                if k["tria_percent_max"] is not None:
                    _later(next((r["quote"] for r in out["rows"] if r["field"] == what), ""), quote)
                    unrow(what)
                k["tria_percent_max"] = float(p)
                row(what, quote, f"at most {_g(p)}% triangles")
        elif k["order"] != what:
            if k["order"] is not None:
                _later(next((r["quote"] for r in out["rows"] if r["field"] in ("linear", "quadratic")), ""), quote)
                unrow("linear", "quadratic")
            k["order"] = what
            row(what, quote, f"{what} elements")
    rescued = ""
    if out["kind"]["shell"] is None and out["kind"]["tria_percent_max"] is None:
        # NOTE-11: a shell element kind the user plainly wrote ("Shell elements: triangles", "tri mesh") that the
        # model put in no field is read by the fixed phrases - the same field, from the user's own line
        got_kind = _kind_by_words(notes)
        if got_kind is not None:
            want, rescued = got_kind
            out["kind"]["shell"] = want
            covered.append(rescued)
            row("quads_only" if want == "quads" else "triangles_only", rescued, kind_words(want, rescued))
    if out["kind"]["shell"] == "quads" and out["kind"]["tria_percent_max"] is not None:
        # "quads, triangles under 5%": the share is the ask, said once (quads only would read as none at all)
        out["rows"] = [r for r in out["rows"] if r["field"] != "quads_only"]
        out["kind"]["shell"] = None
    if out["kind"]["shell"] == "triangles" and out["kind"]["tria_percent_max"] is not None:
        dropped.append("triangles only and a most share of triangles were both asked: the share is not applied")
        out["rows"] = [r for r in out["rows"] if r["field"] != "max_triangle_percent"]
        out["kind"]["tria_percent_max"] = None

    # the quality limits - of two for the same elements, the one written later (NOTE-7)
    seen: dict[tuple[str, str, str], dict] = {}
    limits_swapped: dict = {}
    for e in order(_rows_of(raw, "limits")):
        got = quoted(e)
        if got is None:
            continue
        quote, numbers = got
        tag = f'"{_short(quote)}"'
        measure, shape, direction = str(e.get("measure") or ""), str(e.get("shape") or "any"), str(e.get("direction") or "")
        target = _f(e.get("target"))
        if measure not in MEASURES or shape not in SHAPES or direction not in ("max", "min"):
            dropped.append(f"{tag}: not a quality limit this step reads: not applied")
            continue
        directions, (low, high), unit, name = MEASURES[measure]
        if target is None or not _in_quote(target, numbers):
            dropped.append(f"{tag}: the limit {e.get('target')!r} is not in those words: not applied")
            continue
        if measure == "min_volume" and re.search(r"mm\s*(?:\^\s*3|³|3\b)", quote, re.I):
            target = target * 1e-9           # the user's cubic millimetres, in the cubic metres the meshers hold
        if direction not in directions:
            dropped.append(f"{tag}: {name} can only be held {'under' if directions[0] == 'max' else 'over'} a value, "
                           f"and this asks for it {'under' if direction == 'max' else 'over'} one: not applied")
            continue
        if not (low <= target <= high) or (target in (low, high) and measure not in _ENDS_SANE
                                           and not (measure == "aspect_ratio" and target > low)):
            dropped.append(f"{tag}: {_g(target)}{unit} is not a {name} limit anyone means: not applied")
            continue
        if _in_quote(float(_f(e.get("target")) or 0.0), replaced_numbers(quote)):
            # "warpage under 10 instead of 15": the 15 is the value being replaced
            limits_swapped.setdefault((measure, shape, direction), (f"{_g(target)}{unit}", quote))
            continue
        prior = seen.get((measure, shape, direction))
        if prior is not None:
            _later(str(prior.get("quote") or ""), quote)
            unrow(rid=str(prior.get("id") or ""))
            out["limits"].remove(prior)
        share, outer = 0.0, None
        pct = _f(e.get("allowed_percent")) or 0.0
        has_outer = bool(e.get("has_outer")) and _f(e.get("outer")) is not None
        if pct:
            # the share is in the user's words, as written or as its complement ("for 99% of elements" allows 1%)
            if not (0.0 < pct <= MAX_ALLOWED_PERCENT) or not (_in_quote(pct, numbers)
                                                              or _in_quote(100.0 - pct, numbers)):
                dropped.append(f"{tag}: the allowed share {_g(pct)}% is not in those words (or not a share anyone "
                               "means): the limit is applied with no allowance")
                has_outer = False
            else:
                share = pct / 100.0
        if has_outer and share > 0:
            o = float(e["outer"])
            past = o > target if direction == "max" else o < target
            if not _in_quote(o, numbers) or not past or not (low <= o <= high):
                dropped.append(f"{tag}: the outer limit {_g(o)}{unit} is not past the target {_g(target)}{unit} (or "
                               "not in those words): the limit is applied with no allowance")
                share = 0.0
            else:
                outer = o
        lim = {"measure": measure, "shape": shape, "op": "<=" if direction == "max" else ">=", "target": float(target),
               "share": float(share), "outer": outer, "quote": quote}
        lim["id"] = row(f"limit:{measure}", quote, limit_words(lim, cells=flow))
        out["limits"].append(lim)
        seen[(measure, shape, direction)] = lim
    _replaced_only(limits_swapped, seen, dropped)

    # NOTE-13: THE CONTROLS the registry declares (contracts/mesh_controls) - one generic branch, the same checks as
    # every field: the quote is the user's, the number is in it (not the one being replaced), the unit is theirs, the
    # range is sane, a choice is named in their words, a whole-mesh control is not asked for one place, the latest wins
    controls: dict[str, dict] = {}
    for e in order(_rows_of(raw, "controls")):
        c = _MC.CONTROLS.get(str(e.get("key") or ""))
        got_q = quoted(e) if c is not None and not c.field else None
        if c is None or c.field:
            dropped.append(f'"{_short(str(e.get("quote") or ""))}": not a setting this step reads: not applied')
            continue
        if got_q is None:
            continue
        quote, numbers = got_q
        tag = f'"{_short(quote)}"'
        # A `where` that only restates the control's own subject ("each wall", "the wall thickness", "everywhere",
        # "the inlet passage", "the bore": contracts/mesh_controls.place_of) IS the whole-mesh ask. Only one place among
        # several makes it a place-specific one, and then it is still applied - to the whole mesh, the nearest we
        # have, and said on its row - never dropped to our default (jobs bfdc60b1, f2c6fc7d: 2 through for 4 and 5)
        place = _MC.place_of(c, " ".join(str(e.get("where") or "").split())[:120]) if c.where == ("mesh",) else ""
        if c.kind == "choice":
            choice = str(e.get("choice") or "")
            said_it = {"mm": r"\bmm\b|millimet", "m": r"\bm\b|\bmetres?\b|\bmeters?\b"}.get(choice, re.escape(choice))
            if choice not in c.choices or not re.search(said_it, quote, re.I):
                dropped.append(f"{tag}: {choice or 'the choice'} is not in those words: not applied")
                continue
            entry: dict = {"choice": choice}
            words = _MC.asked_words(c, choice=choice)
        else:
            value = _f(e.get("value"))
            if value is None or not _in_quote(value, numbers):
                dropped.append(f"{tag}: the number {e.get('value')!r} is not in those words: not applied")
                continue
            if _in_quote(value, replaced_numbers(quote)):
                continue
            if c.kind == "length":
                value = _length_mm(value, str(e.get("unit") or "none"), quote, stated)[0]
            if (c.integer and value != int(value)) or (c.sane and not (c.sane[0] <= value <= c.sane[1])):
                dropped.append(f"{tag}: {_g(value)} is not a value anyone means for this: not applied")
                continue
            entry = {"value": int(value) if c.integer else float(value)}
            words = _MC.asked_words(c, value=value)
        if c.key in controls:
            _later(controls[c.key]["quote"], quote)
            unrow(f"control:{c.key}")
        if place:
            entry["place"] = place
            words += f" (asked for {place}: set on the whole mesh, the nearest there is)"
        entry.update(quote=quote, strict=bool(e.get("strict")), id=row(f"control:{c.key}", quote, words))
        controls[c.key] = entry
    if controls:
        out["controls"] = controls

    # NOTE-14: how strict the user says a limit is - each checked as every field is (the quote is the user's), kept in
    # the order written so a later sentence refines an earlier one, and put on the rows it names (apply_strictness)
    strict: list[dict] = []
    for e in order(list(_rows_of(raw, "strictness"))):
        s_target, s_how = str(e.get("target") or ""), str(e.get("strictness") or "")
        # A STRICTNESS IS NO ASK: one that does not hold (words not the user's - the notes block's own "Use them as
        # GUIDANCE" read as "flexible" - or no limit or group) is set aside silently, never told as a thing not applied
        # nor counted in the tally (m483 round 11: 8c and 2c each read "1 other thing ... could not be applied")
        s_quote = " ".join(str(e.get("quote") or "").split())[:400]
        if not s_quote or not _quoted(s_quote, said, squashed):
            near = _locate(s_quote, notes) if s_quote else None
            if near is None:
                continue
            s_quote = near[:400]
        covered.append(s_quote)
        if s_target not in _STRICT_TARGETS or s_how not in STRICTNESS:
            continue
        strict.append({"target": s_target, "strictness": s_how, "quote": s_quote})
    if strict:
        out["strictness"] = strict
        apply_strictness(out)

    # STD-5: the kinds of mesh the words speak to (read for a saved standard; the job's own notes apply as typed) - each
    # line's quote checked as every field's; kept only when it says more than "any"
    raw_told = raw.get("applies_to")
    kinds_told: Mapping = raw_told if isinstance(raw_told, Mapping) else {}
    kinds_whole = [k for k in kinds_told.get("whole") or [] if k in MESH_KINDS]
    kinds_lines = []
    for ke in [x for x in kinds_told.get("lines") or [] if isinstance(x, Mapping)]:
        kinds = [k for k in ke.get("kinds") or [] if k in MESH_KINDS]
        quote = " ".join(str(ke.get("quote") or "").split())[:400]
        if kinds and quote and _quoted(quote, said, squashed):
            kinds_lines.append({"quote": quote, "kinds": kinds})
    if (kinds_whole and set(kinds_whole) != {"any"}) or kinds_lines:
        out["applies_to"] = {"whole": kinds_whole or ["any"], "lines": kinds_lines}

    def kind_read(text: str) -> bool:
        """NOTE-11 / NOTE-28: words already read as the element kind - by the fixed phrases, or words that prefer
        quads where quads were read (never told again as not applied or as guidance)."""
        return bool(kind_in_words(text)) and bool(rescued or (prefers_quads(text) and out["kind"]["shell"] == "quads"))

    # what fits no field (NOTE-8): told, never silently dropped
    not_applied: list[str] = []
    not_mesh: list[str] = []             # NOTE-12: asks that are no mesh setting, told with what to do instead
    typed = list(covered)                # the quotes read into a field: a line told "not applied" is what is left
    for e in _rows_of(raw, "other"):
        quote = " ".join(_unmarked(str(e.get("quote") or "")).split())[:400]
        if not quote:
            continue        # only a note's label ("[n1] (typed in the notes box)"): the application's words, no ask
        covered.append(quote)
        if kind_read(quote):
            continue        # NOTE-11: read above as the element kind
        if asks_nothing(quote):
            continue        # NOTE-8: a yes or a verdict ("the rest looks good") asks nothing, so nothing is left out
        kind = str(e.get("kind"))
        if kind not in ("mesh", "not_mesh") or not _quoted(quote, said, squashed):
            continue        # "elsewhere" (shell or solid) is the stage's reader's; a quote not the user's is no ask
        over = [t for t in typed if t and (_squash(t) in _squash(quote) or _squash(quote) in _squash(t))]
        if kind == "mesh" and quote not in not_applied:
            if over and not _left_over(quote, over):
                continue                 # every mesh word of it was read into a field already
            not_applied.append(quote)
        elif (kind == "not_mesh" and quote not in not_mesh and not over and not quote.rstrip().endswith(":")
              and not _notes_unit(quote, stated)):
            # read into no field (the flow's speed for a y+ is read: it is not told again); a heading asks nothing
            not_mesh.append(quote)
    # NOTE-8's floor: words about the mesh that the reading listed NOWHERE are told too, as the user wrote them (the
    # notes' own labels and fences are the application's words, never told back as the user's)
    bare = _unmarked(notes)
    for piece in _left_over(bare, covered):
        if piece not in not_applied and not kind_read(piece) and not asks_nothing(piece):
            not_applied.append(piece)
    # NOTE-12's floor: an ask AROUND the mesh (the files, their units, numbering, time, cost, the data) that the reading
    # listed nowhere is told as not a mesh setting - two words are enough ("export CGNS")
    for piece in _left_over(bare, [*covered, *not_applied], words=_AROUND_WORDS, least=2):
        if piece not in not_mesh and not asks_nothing(piece) and not _notes_unit(piece, stated):
            not_mesh.append(piece)
    if not_mesh:
        out["not_mesh"] = [{"quote": q, "instead": instead_for(q)} for q in not_mesh[:20]]
    return out, dropped, not_applied[:20]


# #
# the section, its words and its why-record entries
# #

UNREAD_WORDS = ("If your notes asked for element sizes or quality limits for the whole mesh, they were not applied "
                "this run: the step that reads them gave no answer. This mesh is built to the rules' own sizes.")


def section(status: str, *, requirements: Mapping | None = None, dropped=None, not_applied=None, note: str = "",
            key: str = "", source: str = "") -> dict:
    """The reading as every route carries it: status "none" (no words, or the step off), "used" (the checked set,
    maybe empty), or why nothing was applied ("failed", "invalid", "no_time")."""
    return {"status": status, "requirements": dict(requirements) if requirements else empty(),
            "dropped": list(dropped or []), "not_applied": list(not_applied or []), "note": note, "key": key,
            "source": source}


#: the application's own marks in a notes block (contracts/user_notes.render): "[n1] (typed in the notes box)", the
#: fences round each note - never the user's words
_NOTE_MARKS = re.compile(r"\[n\d+\]\s*\([^)\n]*\)|<<<|>>>")


def _unmarked(text: str) -> str:
    """The text with the notes block's labels and fences taken out (each left as a line break)."""
    return _NOTE_MARKS.sub("\n", str(text or ""))


#: NOTE-14: the one line for a note on how strict the limits are that names no limit the user set (A6: "These limits
#: are flexible." and nothing else) - plain and fixed, never a model's sentence, never "not applied" or a count
NO_LIMIT_WORDS = "From your notes: your note set no limit, so nothing in the mesh changed because of it."

#: NOTE-12: how a line that is no mesh setting starts
NOT_MESH_LEAD = "Not a mesh setting"
#: WORDS NO MESH SETTING MATCHES, told back (wave 6 J, decision 3: plain, no product "ours" and no "yet" promise). The
#: readers of these lines match the 'Not applied: "<quote>"' head only (not_applied_words, model_route), so a stored
#: line in the older wording ("- no mesh setting of ours matches it yet.") still reads the same.
NO_SETTING_MATCHES = "no mesh setting matches it"


def not_applied_line(quote) -> str:
    """The one line that tells back words no mesh setting matches: 'Not applied: "<quote>" - no mesh setting matches
    it.'"""
    return f'Not applied: "{_short(str(quote))}" - {NO_SETTING_MATCHES}.'


#: STD-6: how a line of the team's standard that is no setting is told (engines/meshing_standard.guidance_line)
GUIDANCE_WORDS = "kept as guidance for the mesh planning"
GUIDANCE_LEAD = f"From your settings, {GUIDANCE_WORDS}"


def not_mesh_words(entries) -> list[str]:
    """NOTE-12: one line per ask that is no mesh setting, with what to do instead."""
    return [f'{NOT_MESH_LEAD}: "{_short(str(e.get("quote") or ""))}" - {e.get("instead") or NOT_MESH_DEFAULT}.'
            for e in entries or [] if isinstance(e, Mapping)]


def _strict_members(target: str, req: Mapping) -> list[dict]:
    """NOTE-14: the requirement rows a strictness target names - one limit, or a group of them."""
    ops = {str(lim.get("id")): str(lim.get("op") or "") for lim in req.get("limits") or []}
    out = []
    for r in req.get("rows") or []:
        f = str(r.get("field") or "")
        lim = f.split(":", 1)[1] if f.startswith("limit:") else ""
        if not (f in STRICT_SIZES or lim or f.startswith("cells:")):
            continue
        lower = f == "min_edge" or f == "cells:floor" or ops.get(str(r.get("id"))) == ">="
        upper = f == "max_edge" or f == "cells:ceiling" or ops.get(str(r.get("id"))) == "<="
        if (target == f or (lim and target == lim) or (target == "count" and f.startswith("cells:"))
                or (target == "minimums" and lower) or (target == "maximums" and upper)
                or (target == "sizes" and f in STRICT_SIZES) or (target == "quality" and lim)
                or (target == "angles" and lim in STRICT_ANGLES) or (target == "counts" and f.startswith("cells:"))
                or target == "all"):
            out.append(r)
    return out


def apply_strictness(req: dict) -> list[dict]:
    """NOTE-14: each strictness the user gave (req["strictness"], in the order written) on the rows it names: a later
    one refines an earlier one. A quote with a number names only the rows whose own words hold that number ("flexible
    around the 5 mm minimum" is the 5 mm minimum's, not a 15 mm maximum's). Returns the entries that named no row
    (told, never silently lost); rows no entry names keep no strictness of their own (STRICT_DEFAULT)."""
    for r in req.get("rows") or []:
        r.pop("strictness", None)
        r.pop("strictness_quote", None)
    unmatched = []
    for e in req.get("strictness") or []:
        hits = _strict_members(str(e.get("target") or ""), req)
        nums = _numbers(str(e.get("quote") or ""))
        if nums:
            hits = [r for r in hits if any(_in_quote(v, nums) for v in _numbers(str(r.get("quote") or "")))]
        if not hits:
            # SOFT WORDS ON A SETTING'S OWN LINE ("aim for y+ around 1"): the row read from the same words takes it
            q = _squash(str(e.get("quote") or ""))
            hits = [r for r in req.get("rows") or [] if q and _squash(str(r.get("quote") or ""))
                    and (_squash(str(r.get("quote"))) in q or q in _squash(str(r.get("quote"))))]
        for r in hits:
            r["strictness"] = str(e["strictness"])
            r["strictness_quote"] = str(e["quote"])
        e["rows"] = [str(r["id"]) for r in hits]
        if not hits:
            unmatched.append(e)
    return unmatched


def strictness_words(req: Mapping | None) -> list[str]:
    """NOTE-14 before meshing, one line per strictness the user gave: the limits it is on and how strict; a note naming
    no limit they set gets one fixed plain line (NO_LIMIT_WORDS), never "not applied" and never counted."""
    out: list[str] = []
    by_id = {str(r.get("id")): r for r in (req or {}).get("rows") or []}
    for e in (req or {}).get("strictness") or []:
        lead = "From your settings" if e.get("from") == "settings" else "From your notes"
        mine = [by_id[i] for i in e.get("rows") or [] if i in by_id
                and by_id[i].get("strictness_quote") == e.get("quote")]
        # NOTE-new6: a count's "around" is its own band (said with the count), never a flexible limit
        named = [str(r["asked"]) for r in mine if not str(r.get("field") or "").startswith("cells:")]
        if mine and not named:
            continue
        if named:
            how = ("a loose limit: the mesh may go past it in places, and the result says how many"
                   if e["strictness"] == "flexible" else "a hard limit: held before anything else")
            out.append(f"{lead}: {', '.join(named)} - {how}.")
        elif e.get("from") != "settings" and NO_LIMIT_WORDS not in out:
            # (a strictness is no ask, so it is never told "not applied": said once, plainly)
            out.append(NO_LIMIT_WORDS)
    return out


#: STD-4: how a row this route cannot take is said before meshing (never "From your ...: ...", as if applied)
NOT_HERE_LEAD = "Not for this mesh"


__all__ = ["apply_strictness", "asks_nothing", "check", "counts_before_in", "empty", "instead_for", "kind_in_words",
           "kind_words", "limit_words", "not_applied_line", "not_mesh_words", "notes_text", "prefers_quads",
           "read_by_turn_before", "replaced_numbers", "section", "strictness_words"]
