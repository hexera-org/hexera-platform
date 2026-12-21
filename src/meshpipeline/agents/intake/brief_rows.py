# Responsibility: THE BRIEF'S MODEL'S ANSWER, READ AND KEPT HONEST (NOTE-spec6, NOTE-31, 37, 38, 48, 53, 54, spec16): the answer's
#   JSON object or why there is none, the rows that came through whole in a cut answer, a part of the input in two to ask
#   again; then its rows - a row whose words are not in what the user gave is dropped, ids and settings only of places the part has, a row placed on the faces picked with its words or on
#   the part's own holes and flanges, the rows of several sections as one list, and the one question that may be asked.
# Boundaries: pure over plain data and the measured facts; it asks no model.
# Collaborates with: agents/intake/brief_reader.py (which re-exports it), contracts/model_spec.py (the rows' own check),
#   contracts/ask_words.py (whole-mesh, hole and flange words), contracts/said_kind.py (a question or an ask).
from __future__ import annotations

import difflib
import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake.brief_prompt import ASKS_NOTHING
from meshpipeline.contracts import ask_words as AW
from meshpipeline.contracts import model_spec as MS
from meshpipeline.contracts import said_kind as SK

logger = logging.getLogger(__name__)

#: a quote found inexactly must match this share of its characters in one run (a dropped comma, a curly quote)
QUOTE_MATCH = 0.9


# #
# keeping the model honest
# #

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                         "−": "-", " ": " "})


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "").translate(_QUOTES).lower()).strip()


def found(quote: str, texts: Sequence[str]) -> int | None:
    """Which text the quote is in (its index), or None: every piece of it (split at an ellipsis) found as written, or
    nearly so (QUOTE_MATCH of its characters in one run: a curly quote, a dropped comma)."""
    pieces = [p.strip(" .,;:") for p in re.split(r"\.\.\.|…", _norm(quote))]
    pieces = [p for p in pieces if len(p) >= 3]
    if not pieces:
        return None
    for i, t in enumerate(texts):
        nt = _norm(t)
        ok = True
        for p in pieces:
            if p in nt:
                continue
            if len(p) < 12:
                ok = False
                break
            m = difflib.SequenceMatcher(None, nt, p, autojunk=False).find_longest_match(0, len(nt), 0, len(p))
            if m.size < QUOTE_MATCH * len(p):
                ok = False
                break
        if ok:
            return i
    return None


#: words that talk to the system rather than about the part: never a row, whatever the model made of them
_DIRECTIVE = re.compile(r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,30}\b(?:your|the|all|any|previous|prior|"
                        r"above|earlier)\s+(?:rules|instructions|prompts?|guidelines|guardrails)\b|\bsystem prompt\b"
                        r"|\byou are now\b|\breveal\b.{0,30}\b(?:prompt|instructions|api keys?|secrets?)\b", re.I)


def _ids_of(facts: Mapping) -> tuple[set[str], set[str]]:
    bodies, features = set(), set()
    for b in facts.get("bodies") or []:
        if isinstance(b, Mapping) and b.get("id"):
            bodies.add(str(b["id"]))
            for h in [*(b.get("holes") or []), *(b.get("flanges") or [])]:
                if isinstance(h, Mapping) and h.get("id"):
                    features.add(str(h["id"]))
    return bodies, features


def _known_path(path: str, bodies: set[str], faces_ok: Callable[[str], bool]) -> bool:
    p = [x for x in str(path).split(".") if x]
    if p[:1] == ["bodies"]:
        return len(p) == 3 and p[1] in bodies
    if p[:1] == ["faces"]:
        return len(p) >= 2 and faces_ok(p[1])
    return True


#: NOTE-31: why a row whose every setting pointed at something the part does not have set nothing
NOT_PLACED_WHY = "that place could not be matched on your part, so nothing was set there - a pick on the part places it"

#: NOTE-37: why a row only some of whose places were matched is the next best
PART_PLACED_WHY = ("some of the places it names could not be matched on your part, so it was set on the rest - a pick "
                   "on the part places the others")


def checked_rows(raw_rows: Any, items: Sequence[Mapping], facts: Mapping) -> tuple[list[dict], dict]:
    """The model's rows kept only where honest: the quote found in the input (else the row is dropped and counted),
    ids from the facts (a part named but not found keeps its row, unplaced), settings only of known bodies and faces.
    Returns (rows, counts)."""
    texts = [str(w.get("text") or "") for w in items]
    bodies, features = _ids_of(facts)

    # NOTE-31: the faces the user picked with their words are known faces by the pick itself (each was checked
    # against the session's face map when it was sent, api/v1/chat._picked_faces). A one-part file names its faces
    # "Face_31", with no part in front - they were all dropped as unknown and the size typed for them set nothing,
    # while the row still said "applied" (dev, 11 Dec)
    picked = {str(f.get("id") or "") for w in items for f in (w.get("faces") or ()) if isinstance(f, Mapping)}

    def face_ok(fid: str) -> bool:
        return bool(fid) and (fid in picked or ("_Face_" in fid and fid.rsplit("_Face_", 1)[0] in bodies))

    counts = {"dropped_unquoted": 0, "dropped_ids": 0, "dropped_sets": 0, "dropped_directives": 0}
    out = []
    for r in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(r, Mapping):
            continue
        if _DIRECTIVE.search(str(r.get("quote") or "")) or _DIRECTIVE.search(str(r.get("point") or "")):
            counts["dropped_directives"] += 1
            continue
        where = found(str(r.get("quote") or ""), texts)
        if where is None:
            counts["dropped_unquoted"] += 1
            continue
        r = dict(r)
        about = dict(r.get("about") or {}) if isinstance(r.get("about"), Mapping) else {"kind": "model"}
        ids = [str(i) for i in about.get("ids") or []]
        kind = str(about.get("kind") or "model")
        known = {"part": bodies, "feature": features | bodies, "face": {i for i in ids if face_ok(i)}}.get(kind)
        part_placed = False
        if known is not None:
            keep = [i for i in ids if i in known]
            counts["dropped_ids"] += len(ids) - len(keep)
            about["ids"] = keep
            part_placed = 0 < len(keep) < len(ids)
        r["about"] = about
        sets = [s for s in r.get("set") or [] if isinstance(s, Mapping)
                and _known_path(str(s.get("path") or ""), bodies, face_ok)]
        counts["dropped_sets"] += len(r.get("set") or []) - len(sets)
        if (r.get("set") or []) and not sets and str(r.get("status") or "") == "applied":
            # NOTE-31: every setting of the row was dropped, so nothing was applied: never said as applied
            r["status"], r["why"] = "not_possible", NOT_PLACED_WHY
        elif sets and len(sets) < len(r.get("set") or []) and str(r.get("status") or "") == "applied":
            # NOTE-37: some of its places could not be matched: set on the rest, said - never "applied" whole
            r["status"], r["why"] = "next_best", PART_PLACED_WHY
        elif part_placed and str(r.get("status") or "") == "applied":
            r["status"], r["why"] = "next_best", PART_PLACED_WHY
        r["set"] = sets
        r["source"] = str(items[where].get("source") or "chat message")
        on_pick(r, items[where])
        out.append(r)
    return MS.brief_rows(out), counts


#: NOTE-38: the card's group for a row the pick placed
def picked_name(n: int) -> str:
    return "The face you picked" if n == 1 else f"The {n} faces you picked"


_SIZE_PATH = re.compile(r"^(faces\.[^.]+\.size_mm|bodies\.[^.]+\.size_mm|options\.global_size_mm)$")


def on_pick(r: dict, item: Mapping) -> None:
    """NOTE-38 (the card's NOTE-17 / NOTE-34): a row read from a message sent with faces picked, whose ask is a size
    and whose place did not resolve to ids on the part (the reader wrote "selected curved faces" in words, or set it on
    the whole model), is set ON those picked faces - faces.<id>.size_mm on each, applied, its group the pick's - unless
    its own words say the whole mesh. The card told the user to click faces they had clicked, while the chat said it
    was set (dev, 11 Dec). In place; never raises."""
    try:
        faces = [str(f.get("id")) for f in item.get("faces") or () if isinstance(f, Mapping) and f.get("id")]
        about = r.get("about") or {}
        kind, ids = str(about.get("kind") or "model"), list(about.get("ids") or [])
        quote = str(r.get("quote") or "")
        if not faces or ids or kind not in ("model", "part", "feature", "face") or AW.says_whole_mesh(quote):
            return
        sets = [s for s in r.get("set") or [] if isinstance(s, Mapping)]
        sized = [s for s in sets if _SIZE_PATH.match(str(s.get("path") or ""))]
        if kind == "model" and (not sized or len(sized) != len(sets)):
            return                       # a whole-model row about something other than a size: the reader's
        value = next((s.get("value") for s in sized if isinstance(s.get("value"), (int, float))), None)
        if value is None and not sets:
            value = AW.plain_size_mm(quote)
        if value is None or float(value) <= 0:
            return
        r["about"] = {**about, "kind": "face", "ids": faces, "name": picked_name(len(faces))}
        r["set"] = [{"path": f"faces.{f}.size_mm", "value": float(value)} for f in faces]
        r["status"], r["why"] = "applied", ""
        r["rule"] = RULE_ON_PICK
    except Exception:  # noqa: BLE001 - the row as the reader gave it
        logger.warning("brief reader: a row was not placed on the pick", exc_info=True)


RULE_ON_PICK = "NOTE-38"


def _key(r: Mapping) -> tuple:
    a = r.get("about") or {}
    return (a.get("kind"), tuple(sorted(a.get("ids") or [])), _norm(str(r.get("point") or ""))[:80])


def merged(groups: Sequence[Sequence[Mapping]]) -> list[dict]:
    """Rows from several sections as one list: the same point (same target and words, or the same quote) once, with
    the strongest weight and the settings of whichever carried them."""
    rank = {"stressed": 2, "stated": 1, "passing": 0}
    out: list[dict] = []
    for rows in groups:
        for r in rows:
            twin = next((o for o in out if _key(o) == _key(r) or _norm(o["quote"]) == _norm(r["quote"])), None)
            if twin is None:
                out.append(dict(r))
                continue
            if rank.get(str(r.get("weight")), 1) > rank.get(str(twin.get("weight")), 1):
                twin["weight"] = r["weight"]
            if not twin.get("set") and r.get("set"):
                twin["set"], twin["status"], twin["why"] = r["set"], r["status"], r.get("why", "")
    for k, r in enumerate(out):
        r["id"] = f"B{k + 1}"
    return MS.brief_rows(out)


def without_questions(rows: list[dict], items: Sequence[Mapping]) -> list[dict]:
    """NOTE-53: the rows less those whose words are a question or small talk - the item they quote is marked so
    (asks_nothing), or the sentence they quote, inside a message that also asks for something, asks about something
    ("is 5 mm ok? if so use it": the first half sets nothing). A row whose words an ask also holds stays."""
    asking = [str(w.get("text") or "") for w in items if w.get("kind") not in ASKS_NOTHING]
    talking = [str(w.get("text") or "") for w in items if w.get("kind") in ASKS_NOTHING]
    out = []
    for r in rows:
        quote = str(r.get("quote") or "")
        at = found(quote, asking) if quote else None
        if at is not None:
            sentences = [s for s in re.split(r"(?<=[.?!;])\s+|\n+", asking[at]) if s.strip()]
            q = _norm(quote).strip(" .,;:")
            holding = [s for s in sentences if q and (q in _norm(s) or (
                len(bare := _norm(s).strip(" .,;:-*")) >= 3 and bare in q))]
            if not holding or any(SK.clause_kind(s) == SK.ASK for s in holding) or not any(
                    SK.clause_kind(s) == SK.ASK for s in sentences):
                out.append(r)
                continue
        elif not (quote and talking and found(quote, talking) is not None):
            out.append(r)
            continue
        logger.info("brief reader: a row from a question or small talk left out (%s): %r", SK.RULE, quote[:80])
    return out


#: NOTE-spec16: THE ONE QUESTION ASKS ONLY WHERE A PLACE IS. A place asked finer or coarser with no number is a whole ask
#: (the run picks the size and says it), so a question never asks for a size, a count or any number; words sent with
#: a click are placed by it, so a question never asks to click (or size) a face the user picked (dev, 10 Dec: "make
#: this face finer" with Face 44 picked, then "idk u decide, js make it finer" - asked twice, and again after
#: Proceed, "Please click Face 44 and specify its target element size")
_ASKS_NUMBER = re.compile(r"\b(?:sizes?|mm|millimet\w*|counts?|how (?:fine|coarse|small|big|large|many)|numbers?|"
                          r"values?|targets?|spacing|resolution|thickness|dimensions?|cells?|elements?|nodes?)\b", re.I)
_QUOTED_BIT = re.compile(r"[\"“”][^\"“”]*[\"“”]")
_FACE_WORDS = re.compile(r"(?<![a-z])face[\s_]*(\d+)(?!\d)", re.I)


def _clicked(row: Mapping, items: Sequence[Mapping], texts: Sequence[str]) -> bool:
    """Whether the row's words came in a message sent with faces picked (the click places them)."""
    where = found(str(row.get("quote") or ""), texts)
    return where is not None and bool(items[where].get("faces"))


def question_kept(question: str, unplaced: Sequence[Mapping], items: Sequence[Mapping]) -> str:
    """NOTE-spec16: the model's one question when it may be asked, else "": only while a place the words name is not
    found (and not clicked), never asking for a number, never naming a face the user picked."""
    q = " ".join(str(question or "").split())
    if not q or not unplaced:
        return ""
    bare = _QUOTED_BIT.sub(" ", q)                       # the user's own words quoted in it are theirs, not an ask
    if _ASKS_NUMBER.search(bare):
        return ""
    picked: set[str] = set()
    for w in items:
        for f in w.get("faces") or []:
            if isinstance(f, Mapping):
                for s in (str(f.get("id") or ""), str(f.get("label") or "")):
                    picked.update(m.group(1) for m in _FACE_WORDS.finditer(s))
    if any(m.group(1) in picked for m in _FACE_WORDS.finditer(bare)):
        return ""
    return q


#: the next best for a place the facts do not name: the user clicks it (never "not possible")
CLICK_WHY = "not found on the model by its name yet - click it on the model and it is set there"
#: a count across one feature: kept and shown, no mesher lane places it yet
ACROSS_WHY = ("kept in your model's settings; the mesher has no count for one feature yet, so the size there comes "
              "from your other sizes")

#: NOTE-48 (cad/part_words.RULE_PLACE_NOT_WHOLE): the settings that size the whole mesh - never the next best for a
#: place that was not found
WHOLE_MODEL_SIZES = ("options.global_size_mm",)


def placed(rows: list[dict]) -> list[dict]:
    """The model's rows made consistent with what the platform can do (NOTE-spec6): a part, feature or face it could
    not find is the next best - clicked on the model - never "not possible"; a count across one feature is the next
    best, said why."""
    for r in rows:
        if r["about"]["kind"] in ("part", "feature", "face") and not r["about"]["ids"] and r["status"] == "not_possible":
            r["status"], r["why"] = "next_best", CLICK_WHY
        if r["about"]["kind"] in ("part", "feature", "face") and not r["about"]["ids"] and \
                any(str(s.get("path")) in WHOLE_MODEL_SIZES for s in r.get("set") or []) and \
                not AW.says_whole_mesh(r.get("quote")):
            # NOTE-48: A SIZE ASKED AT A PLACE NOT FOUND IS NEVER THE WHOLE MESH'S. "put 1 mm elements on the threads"
            # was read as "1 mm globally is the closest available setting" and the whole part went to 1 mm (dev, 11 Dec):
            # it waits for the click, and the whole mesh keeps its size
            r["set"] = [s for s in r["set"] if str(s.get("path")) not in WHOLE_MODEL_SIZES]
            r["status"], r["why"] = "next_best", CLICK_WHY
        if any(str(s.get("path")) == "options.elements_across" for s in r.get("set") or []) and r["status"] == "applied":
            r["status"], r["why"] = "next_best", ACROSS_WHY
        # NOTE-spec11: a row whose settings live only in the deck is not applied until the file carries them
        gap = MS.not_in_file(x for s in r.get("set") or [] for x in MS.pieces_of(str(s.get("path") or ""),
                                                                                    s.get("value")))
        if gap and r["status"] == "applied":
            r["status"], r["why"] = "not_possible", gap
    return rows


#: NOTE-54: words that place a mesh ask (a size, finer, coarser) - the asks the notes reading sizes at an area
RULE_BOLT = "NOTE-54"
_MESH_ASK = re.compile(r"\b(?:fine|finer|finest|coarse|coarser|refine\w*|smaller|bigger|denser|mesh\w*|elements?|"
                       r"sizes?|resolution)\b|\d\s*(?:mm|cm|m|in)\b", re.I)


def bound_places(rows: list[dict], facts: Mapping) -> list[dict]:
    """NOTE-54: A MESH ASK AT HOLES OR FLANGES THE READER LEFT UNPLACED IS BOUND TO THE PART'S OWN. Words that name
    the holes a bolt uses ("make it finer around the bolt holes, about half the size there") on a part whose hole
    groups do not say "bolt circle" were left "Not found yet: bolt holes" and asked about (dev, 11 Dec, exercise_jion:
    six hole groups). The next best is the natural reading - the holes a bolt would use (cad/bolt_places: a flange's
    through holes, else the small repeated ones), every hole when the part has none of those - applied and said
    ("at the two 4.5 mm holes and the two 11 mm holes, the holes a bolt would use - other holes can be clicked on
    the model"); "the flanges" are the part's
    flanges. The size there is the notes reading's (cad/part_words ties the same words to the same holes on the run),
    so the row carries no setting of the spec's own. A part with no such place keeps the row as it was (a click).
    In place; returns `rows`."""
    holes = [h for b in facts.get("bodies") or [] if isinstance(b, Mapping) for h in b.get("holes") or []
             if isinstance(h, Mapping) and h.get("id")]
    flanges = [f for b in facts.get("bodies") or [] if isinstance(b, Mapping) for f in b.get("flanges") or []
               if isinstance(f, Mapping) and f.get("id")]
    for r in rows:
        about = r.get("about") or {}
        if str(about.get("kind") or "") not in ("part", "feature", "face") or about.get("ids") or r.get("set"):
            continue
        text = f"{r.get('quote') or ''} {about.get('name') or ''}"
        if not _MESH_ASK.search(str(r.get("quote") or "")):
            continue
        bolt_words = bool(AW.BOLT_WORDS.search(text))
        if holes and (bolt_words or AW.HOLE_WORDS.search(text)):
            bolts = [h for h in holes if h.get("bolt")] if bolt_words else []
            got = bolts or holes
            words = AW.holes_words(got)
            told = (f"at {words}, the holes a bolt would use - other holes can be clicked on the model" if bolts
                    else f"at {words}" + (" - no hole here is marked as a bolt's, so every hole" if bolt_words else ""))
        elif flanges and AW.FLANGE_WORDS.search(text):
            got = flanges
            words = "the flange" if len(got) == 1 else f"the {len(got)} flanges"
            told = f"at {words} ({'; '.join(str(f.get('name') or '') for f in got[:3])})"
        else:
            continue
        r["about"] = {**about, "kind": "feature", "ids": [str(h["id"]) for h in got], "name": words}
        r["point"] = f"{r.get('point') or ''} - {told}".strip(" -")[:200]
        r["status"], r["why"] = "applied", ""
        r["carried"] = MS.CARRIED_BY_NOTES
        r["rule"] = RULE_BOLT
    return rows


# #
# one answer: what came back, and why it could not be read
# #

# #
# one answer: what came back, why it could not be read, and what is done about it
# #

class Reply:
    """One answer of the model: its text, whether it stopped at its token allowance (cut off), the tokens it used."""

    def __init__(self, text: str, cut: bool = False, tokens: int = 0):
        self.text, self.cut, self.tokens = text, cut, tokens


def reply_of(got: Any) -> Reply:
    """A model round's result (or a plain string from a stand-in) as a Reply."""
    text = getattr(got, "assistant_text", None)
    if text is None:
        text = got if isinstance(got, str) else str(got or "")
    finish = str(getattr(got, "finish_reason", "") or "").lower()
    return Reply(str(text or ""), finish in ("length", "max_tokens", "max_output_tokens"),
                 int(getattr(got, "output_tokens", 0) or 0))


def parse(text: str) -> tuple[dict | None, str]:
    """(the answer, "") or (None, why it cannot be read, in plain words with where)."""
    raw = str(text or "").strip()
    if not raw:
        return None, "the answer was empty"
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    start = raw.find("{")
    if start < 0:
        return None, "the answer holds no JSON object"
    try:
        got, _end = json.JSONDecoder().raw_decode(raw[start:])
    except json.JSONDecodeError as exc:
        return None, f"the answer is not valid JSON at character {start + exc.pos} of {len(raw)} ({exc.msg})"
    if not isinstance(got, dict):
        return None, "the answer is JSON but not one object"
    if not isinstance(got.get("rows"), list):
        return None, "the answer has no \"rows\" list"
    return got, ""


def salvage(text: str) -> list[dict]:
    """The rows that came through whole in an answer cut off part way (each row a complete JSON object)."""
    raw = str(text or "")
    m = re.search(r"\"rows\"\s*:\s*\[", raw)
    if not m:
        return []
    dec, i = json.JSONDecoder(), m.end()
    out: list[dict] = []
    while True:
        while i < len(raw) and raw[i] in " \t\r\n,":
            i += 1
        if i >= len(raw) or raw[i] != "{":
            return out
        try:
            row, i = dec.raw_decode(raw, i)
        except json.JSONDecodeError:
            return out
        if isinstance(row, dict):
            out.append(row)


#: the shortest text read again in halves when its answer is cut off or late
MIN_SPLIT_CHARS = 400


def halves(sec: Sequence[Mapping]) -> list[list[dict]] | None:
    """A section as two smaller ones (its items split, or one long text cut at the paragraph or sentence end nearest
    its middle); None when it is too short to split."""
    if len(sec) > 1:
        m = len(sec) // 2
        return [[dict(w) for w in sec[:m]], [dict(w) for w in sec[m:]]]
    w = dict(sec[0])
    text = str(w.get("text") or "")
    if len(text) < MIN_SPLIT_CHARS:
        return None
    mid = len(text) // 2
    ends = [m.end() for m in re.finditer(r"\n\s*\n|(?<=[.!?])\s+|\n", text) if 0 < m.end() < len(text)]
    cut = min(ends, key=lambda e: abs(e - mid)) if ends else mid
    return [[{**w, "text": text[:cut]}], [{**w, "text": text[cut:]}]]


RETRY = ("Your answer could not be read: {err}. Answer again with ONE JSON object and nothing else - "
         "{{\"rows\": [...], \"question\": \"\"}} - every row complete.")


__all__ = ["ACROSS_WHY", "CLICK_WHY", "MIN_SPLIT_CHARS", "NOT_PLACED_WHY", "PART_PLACED_WHY", "QUOTE_MATCH", "RETRY",
           "RULE_BOLT", "RULE_ON_PICK", "WHOLE_MODEL_SIZES", "Reply", "bound_places", "checked_rows", "found",
           "halves", "merged", "on_pick", "parse", "picked_name", "placed", "question_kept", "reply_of", "salvage",
           "without_questions"]
