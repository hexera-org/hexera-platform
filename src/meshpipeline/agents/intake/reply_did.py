# Responsibility: THE DID-LIST of a chat turn (CHAT-llm1..llm12): what the system did with one message, item by item, from
#       the plan step's facts, the turn's own outcome and the "Your model" card's rows, agreed with the plan.
# Boundaries: pure over plain data; it sets nothing and writes no reply.
# Collaborates with: agents/intake/reply_writer.py (which re-exports it and hands it to the model),
#                    agents/intake/reply_guard.py (the truth check that reads it).
"""THE DID-LIST: each thing one message asked, with what became of it - set, kept for the run, not placed, waiting for a
click, not possible, or nothing. The reply writer says only this, and its truth check holds the reply to it."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

# what the system did with one item of the message (the did-list's statuses)
SET = "set"                     # really set now: the plan / card carries it
KEPT = "kept_for_the_run"       # kept; the run reads it and the result says whether it was applied
NOT_PLACED = "not_placed"       # nothing set: the place could not be found - a click on the model places it
WAITING = "waiting_for_a_click"  # nothing set: several places fit - one click says which
NOT_POSSIBLE = "not_possible"   # nothing set: no mesh setting makes it (with why)
NOTHING = "nothing_to_set"      # the words set nothing (context, a question, small talk)
SET_DIFFERENTLY = "set_differently"  # set, but the nearest there is to what was asked (with why)
STATUSES = (SET, SET_DIFFERENTLY, KEPT, NOT_PLACED, WAITING, NOT_POSSIBLE, NOTHING)
#: the statuses that set something now
SETS = (SET, SET_DIFFERENTLY)


def item(what: str, status: str, *, where: str = "", why: str = "", how: str = "") -> dict:
    """One thing the system did (or could not do) with the message."""
    out = {"what": " ".join(str(what or "").split()), "status": status if status in STATUSES else NOTHING}
    if where:
        out["where"] = " ".join(str(where).split())
    if why:
        out["why"] = " ".join(str(why).split())
    if how:
        out["how_the_place_was_found"] = how
    return out


_PLACE_HOW = {"they clicked it on the model": "they clicked it",
              "the whole model": "the whole part"}
#: engines/promises.turn_outcome's statuses, as the did-list says them
_TURN_STATUS = {"set": SET, "set_differently": SET_DIFFERENTLY, "not_placed": NOT_PLACED, "waiting": WAITING}


def did_from_turn(entries: Iterable[Mapping]) -> list[dict]:
    """CHAT-llm4: the did-list from the card's own account of one message (engines/promises.turn_outcome: one entry
    per ask read from its words - set, set differently, not placed, waiting). Pure."""
    out = []
    for e in entries or ():
        if not isinstance(e, Mapping):
            continue
        status = _TURN_STATUS.get(str(e.get("status") or ""), NOT_PLACED)
        why = str(e.get("why") or "")
        if status == NOT_PLACED and why.casefold().startswith("not possible"):
            # CHAT-llm12 / NOTE-49: the card's "not possible: about N elements; the finest this part allows is X mm" row
            # is not a place still to click: it cannot be done as asked (the whole size is unchanged)
            status = NOT_POSSIBLE
        if status == WAITING and not why:
            why = "one click on the model says where"
        out.append(item(str(e.get("asked") or e.get("quote") or ""), status, where=str(e.get("where") or ""),
                        why=why))
    return out


def plain_of(did: Iterable[Mapping]) -> str:
    """The did-list said plainly, one short sentence per item - the fallback when the model cannot write. Pure."""
    said = []
    for i in did or ():
        what, where, why = (str(i.get(k) or "").rstrip(".") for k in ("what", "where", "why"))
        status = i.get("status")
        if not what:
            continue
        if status == SET:
            said.append(f"{what}: set{' on ' + where if where else ''}.")
        elif status == SET_DIFFERENTLY:
            said.append(f"{what}: the nearest there is{' on ' + where if where else ''}{' - ' + why if why else ''}.")
        elif status == KEPT:
            said.append(f"{what}: kept for the run; the result will say if it was applied.")
        elif status in (NOT_PLACED, WAITING):
            said.append(f"{what}: not set yet{' - ' + why if why else ''}. A click on the place on the model "
                        "sets it.")
        elif status == NOT_POSSIBLE:
            said.append(f"{what}: can't be done{' - ' + why if why else ''}.")
    return " ".join(said)


def did_from_plan_facts(f: Mapping) -> list[dict]:
    """The did-list from the plan step's checklist facts (agents/intake/plan_reply.facts): what was applied and where,
    every other ask with how it is met, what could not be placed, what waits for a click, what sets nothing. Pure."""
    out: list[dict] = []
    for a in f.get("applied") or ():
        place = str(a.get("place") or "")
        how = "a guess from their words: say it as a guess, and that a click on the model moves it" \
            if place.startswith("YOUR guess") else _PLACE_HOW.get(place, place)
        out.append(item(str(a.get("what") or ""), SET, where=str(a.get("where") or ""), how=how))
    for a in f.get("asks_in_this_message") or ():
        if a.get("will_be") == "applied as a setting":
            out.append(item(str(a.get("what") or ""), SET))
        else:
            out.append(item(str(a.get("what") or ""), NOT_POSSIBLE, why=str(a.get("why_not") or "")))
    for line in f.get("flow_lines") or ():
        out.append(item(str(line), KEPT, why="the flow mesher reads it when the run starts; the result says if it "
                                              "was applied"))
    waiting = {str(w.get("words") or "") for w in f.get("which_one") or ()}
    none = {str(n.get("words") or "") for n in f.get("none_found") or ()}
    for w in f.get("which_one") or ():
        out.append(item(str(w.get("words") or ""), WAITING,
                        why=f"the part has {w.get('how_many_there_are')} {w.get('noun') or 'places'} like that; one "
                            "click on the model says which"))
    for n in f.get("none_found") or ():
        has = str(n.get("what_the_part_has") or "")
        out.append(item(str(n.get("words") or ""), NOT_PLACED,
                        why=f"the part has no {n.get('kind_asked_for') or 'such places'}"
                            + (f" (it has {has})" if has else "")
                            + "; a click on the face they mean places it"))
    for words in f.get("could_not_place") or ():
        if words in waiting or words in none:
            continue
        out.append(item(str(words), NOT_PLACED, why="could not tell where that is; a click on the model places it"))
    if f.get("kept_for_the_run") and not any(i["status"] in SETS for i in out):
        out.append(item(str((f.get("message") or {}).get("words") or ""), KEPT,
                        why="nothing reads it before the run on this route; the result says whether this mesher "
                            "could apply it"))
    nothing = f.get("sets_nothing")
    if isinstance(nothing, Mapping):
        out.append(item(str((f.get("message") or {}).get("words") or ""), NOTHING,
                        why=str(nothing.get("what_happens") or "")))
    if f.get("not_by_meshing"):
        out.append(item(str((f.get("message") or {}).get("words") or ""), NOT_POSSIBLE,
                        why=str(f.get("not_by_meshing"))))
    return out


def _squash(text: Any) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def downgrade_by_card(did: list[dict], card_rows: Iterable[Mapping], said: str) -> list[dict]:
    """CHAT-llm4: a SET item is never said as set while the "Your model" card holds the same words as not found yet
    ("Not found yet: ...", an unplaced row) or not possible: it becomes NOT_PLACED (NOT_POSSIBLE) with the card's
    why. A row is these words' when its quote stands in them (or they in it). Pure."""
    words = _squash(said)
    if not words:
        return list(did)
    bad: list[Mapping] = []
    for r in card_rows or ():
        if not isinstance(r, Mapping):
            continue
        quote = _squash(r.get("quote") or "")
        if not quote or not (quote in words or words in quote):
            continue
        kind = str((r.get("target") or {}).get("kind") or "")
        if kind == "unplaced" or str(r.get("status") or "") == "not_possible":
            bad.append(r)
    if not bad:
        return list(did)
    r = bad[0]
    unplaced = str((r.get("target") or {}).get("kind") or "") == "unplaced"
    why = str(r.get("why") or "") or ("not found on the part yet; a click on the model places it" if unplaced
                                      else "no mesh setting makes it")
    out = []
    for i in did:
        if i.get("status") in SETS:
            i = {**i, "status": NOT_PLACED if unplaced else NOT_POSSIBLE, "why": why}
        out.append(i)
    return out


_ASKS_ADVICE = re.compile(r"^\W*(?:what|whats|what's|how|hows|how's|why|which|is|are|does|do|should|would)\b", re.I)


def their_asks(view: Mapping | None) -> dict | None:
    """CHAT-llm4: the card's list as the user's own asks: a row whose words were a question for advice ("what would
    you recommend around the bolt holes?", "is 5 mm sensible?") is not something they asked for, and is never said as
    one ("your 5 mm and finer mesh on 6 areas"). A request in question form ("can you do 1 mm on the bore?") stays.
    The view with those rows left out (None stays None). Pure."""
    if not isinstance(view, Mapping):
        return None
    rows = [r for r in view.get("rows") or () if not (isinstance(r, Mapping) and _ASKS_ADVICE.match(
        str(r.get("quote") or r.get("words") or "")))]
    return {**view, "rows": rows}


#: the card still reading this message when the reply is written: nothing of it is said as set
CARD_READING = ("still being read into the user's model - the 'Your model' card shows what it becomes in a moment; "
                "nothing of it is set yet")
CARD_STALE = "stale"


def rows_of_card(card: Mapping | None) -> list[dict]:
    rows = (card or {}).get("rows") or ((card or {}).get("view") or {}).get("rows") or []
    return [dict(r) for r in rows if isinstance(r, Mapping)]


def card_rows_for(rows: Iterable[Mapping], said: str) -> list[dict]:
    """The card's rows read from these words (a row's quote stands in them, or they in it). Pure."""
    words = _squash(said)
    if not words:
        return []
    out = []
    for r in rows or ():
        quote = _squash(r.get("quote") or "")
        if quote and (quote in words or words in quote):
            out.append(dict(r))
    return out


_UNPLACED_WHY = "not found on the model by its name yet - a click on it on the model sets it there"


def did_from_card(rows: Iterable[Mapping], said: str) -> list[dict]:
    """CHAT-llm12: ONE STORY - what this message set, as the "Your model" card holds it: each row read from these words
    with what it is about and what became of it (applied: set; next best: set differently, with why; not possible:
    not possible, with why; a place not found on the model: not placed). [] when the card holds no row from these
    words. Pure."""
    out = []
    for r in card_rows_for(rows, said):
        target: Mapping = r["target"] if isinstance(r.get("target"), Mapping) else {}
        kind, name = str(target.get("kind") or ""), str(target.get("name") or "")
        what = str(r.get("what") or r.get("quote") or said)
        status, why = str(r.get("status") or ""), str(r.get("why") or "")
        if kind == "unplaced":
            place = name.split(":", 1)[1].strip() if ":" in name else name
            out.append(item(what, NOT_PLACED, where=place, why=why or _UNPLACED_WHY))
        elif status == "not_possible":
            out.append(item(what, NOT_POSSIBLE, where=name, why=why or "no mesh setting makes it"))
        elif status == "next_best":
            out.append(item(what, SET_DIFFERENTLY, where=name, why=why))
        elif status == "applied":
            out.append(item(what, SET, where=name, how="as the 'Your model' card shows it"))
        else:
            out.append(item(what, KEPT, where=name, why="noted on the 'Your model' card; it sets no mesh size"))
    return out


def still_reading(did: Iterable[Mapping]) -> list[dict]:
    """CHAT-llm12: the card has not read this message yet: nothing of it is said as set. Pure."""
    return [{**i, "status": WAITING, "why": CARD_READING} if i.get("status") in SETS else dict(i) for i in did or ()]


def did_by_card(did: list[dict], card: Mapping | None, said: str) -> list[dict]:
    """CHAT-llm12: the did-list as the card stands - the card's rows from these words when it holds any (they are what
    was set), every set item waiting when it is still reading them, else `did` with any item the card holds as not
    found / not possible never said as set. `did` unchanged off the card's route. Pure."""
    card = dict(card or {})
    status = str(card.get("status") or "none")
    if status == "none":
        return list(did)
    if status == CARD_STALE:
        return still_reading(did)
    rows = rows_of_card(card)
    mine = did_from_card(rows, said)
    if mine:
        return mine
    return downgrade_by_card(did, rows, said)


_MM = re.compile(r"(\d+(?:\.\d+)?|\.\d+)\s*(?:mm|millimet(?:er|re)s?)\b", re.I)
#: how far a size the plan holds may be from the size asked and still be that size (a whole-part size is planned at
#: the middle of its band, plan_cost.plan_facts)
SIZE_TOLERANCE = 0.3


def _sizes_in(v: Any) -> list[float]:
    if isinstance(v, bool):
        return []
    if isinstance(v, (int, float)):
        return [float(v)]
    if isinstance(v, Mapping):
        return [x for w in v.values() for x in _sizes_in(w)]
    if isinstance(v, (list, tuple)):
        return [x for w in v for x in _sizes_in(w)]
    return []


def agree_with_plan(did: Sequence[Mapping], planned: Mapping | None) -> list[dict]:
    """CHAT-llm12: THE DID-LIST AGREES WITH THE PLAN before the model speaks. Only against a plan worked out WITH the
    user's requirements so far (plan_now's "planned"): an item said set whose words the plan matched to no setting
    (its not_matched_by_any_setting quotes) is not possible as asked; one said set at a size in mm the plan holds at
    no size near (sizes, finest, edges; SIZE_TOLERANCE) is set differently, with the plan's sizes as the why. Any
    other plan (still being worked out, or none) changes nothing. Pure."""
    out = [dict(i) for i in did or ()]
    p = planned if isinstance(planned, Mapping) else {}
    if not p.get("planned"):
        return out
    unmatched = [" ".join(str(q).split()).casefold() for q in p.get("not_matched_by_any_setting") or ()]
    held = [x for k in ("size_mm", "finest_mm", "edges_mm", "sizes_mm") for x in _sizes_in(p.get(k)) if x > 0]
    for i in out:
        if i.get("status") not in SETS:
            continue
        what = " ".join(str(i.get("what") or "").split()).casefold()
        if what and any(q and (q in what or what in q) for q in unmatched):
            i["status"] = NOT_POSSIBLE
            i["why"] = "the plan matched these words to no setting, so they are not in it"
            continue
        asked = [float(m) for m in _MM.findall(what)]
        if i.get("status") == SET and len(asked) == 1 and held and asked[0] > 0 and not any(
                abs(h - asked[0]) <= SIZE_TOLERANCE * asked[0] for h in held):
            i["status"] = SET_DIFFERENTLY
            i["why"] = (f"the plan as worked out holds {', '.join(f'{h:g}' for h in sorted(set(held)))} mm, "
                        f"not {asked[0]:g} mm")
    return out


__all__ = ["SET", "KEPT", "NOT_PLACED", "WAITING", "NOT_POSSIBLE", "NOTHING", "SET_DIFFERENTLY", "STATUSES", "SETS",
           "item", "did_from_turn", "plain_of", "did_from_plan_facts", "downgrade_by_card", "their_asks",
           "CARD_READING", "CARD_STALE", "rows_of_card", "card_rows_for", "did_from_card", "still_reading",
           "did_by_card", "SIZE_TOLERANCE", "agree_with_plan"]
