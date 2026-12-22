# Responsibility: THE USER'S NOTES ON THE PARTS CHECKLIST, as plain data: the notes' words and the key a reading is
#   kept under, the kept parts of a check, the reading's own sections, each row and ask stamped with the note it was
#   read from, the count the notes state, the cost kept with a reading, and the tray's lines for the reader's asks.
# Boundaries: pure over the notes, the stored reading and the check (plain data); nothing here reads the store, the
#   clock or a model.
# Collaborates with: application/part_matches.py (which re-exports it and draws the card), contracts/user_notes.py,
#   cad/part_words.py (the reader's word-for-word test), agents/intake/plan_talk.py (counts in words).
"""The parts checklist's notes, keys and lines (moved out of application/part_matches.py, text unchanged)."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

#: where the parts live in the check's FEA measurement record (facts[cad.fea_measure.FACT_KEY])
PARTS_KEY = "part_words"

ROUTE_FEA, ROUTE_CFD = "fea", "cfd"


def parts_seen(check: Mapping | None) -> dict | None:
    """The kept parts of a stored check, or None."""
    from meshpipeline.cad.fea_measure import FACT_KEY
    facts = (check or {}).get("facts") or {}
    for got in ((facts.get(FACT_KEY) or {}).get(PARTS_KEY), facts.get(PARTS_KEY)):
        if isinstance(got, dict) and got.get("table"):
            return got
    return None


# #
# 2. the card
# #

def notes_of(user_notes, request_txt) -> str:
    from meshpipeline.cad import part_words as PW
    # the user's own words only: request_txt (the intake's summary) is never read (cad/part_words.notes_text)
    return PW.notes_text({"user_notes": list(user_notes or [])})


def key_of(notes: str, table: list[dict]) -> str:
    return hashlib.sha256(json.dumps({"n": notes, "t": table}, sort_keys=True).encode()).hexdigest()[:20]


def with_standard(standard: Mapping | None) -> dict:
    """finalize's `standard` argument, given only when there is one (a session with no team standard reads as before)."""
    return {"standard": dict(standard)} if isinstance(standard, Mapping) else {}


#: NOTES-CFD-1: what stands in for the parts on a flow model the notes can name no part of (one part, or none kept)
NOTES_ONLY: dict = {"route": ROUTE_CFD, "table": []}

#: CHAT-new1: how one ask of the notes' reader will be met, as the reply and the tray say it
ASK_SET, ASK_NOT_HERE, ASK_NO_SETTING, ASK_DROPPED = "set", "not_here", "no_setting", "dropped"
#: why words no setting of ours matches are not applied, and what the mesh does instead (the next best)
NO_SETTING_WHY = "no mesh setting matches it, so the mesh is built without it"


def reader_section(stored: Mapping | None, route: str) -> Mapping | None:
    """The notes' reading the run itself applies, kept with the card's reading: on a flow mesh the CFD reader's
    (run_reading's "notes"), on a solid or shell the FEA reader's with the team's standard (its "fea_inputs")."""
    if not isinstance(stored, Mapping):
        return None
    if route == ROUTE_CFD:
        sec = stored.get("notes")
    else:
        sec = (stored.get("fea_inputs") or {}).get("asked") if isinstance(stored.get("fea_inputs"), Mapping) else None
    return sec if isinstance(sec, Mapping) else None


def with_note_ids(asks: list[dict], user_notes) -> list[dict]:
    """Each ask stamped with the id of the newest of the user's own notes its quote stands in (the reader's own
    word-for-word test), as `with_notes` stamps the card's rows. Pure."""
    if not asks:
        return asks
    from meshpipeline.cad import part_words as PW
    from meshpipeline.contracts.user_notes import own_notes, said
    notes = [(str(n.get("id") or ""), said(n)) for n in own_notes(user_notes)]

    def stamp(a: dict) -> dict:
        hit = next((i for i, text in reversed(notes) if PW.quoted_in(a.get("quote") or "", text)), "")
        return {**a, "note": hit} if hit else dict(a)
    return [stamp(a) for a in asks]


def _overlap(a: str, b: str) -> bool:
    from meshpipeline.cad import part_words as PW
    return bool(a.strip() and b.strip()) and (PW.quoted_in(a, b) or PW.quoted_in(b, a))


def covered(ask: Mapping, rows) -> bool:
    """CHAT-new1: an ask the card's own rows already say - a count row beside the reader's count, or a parts row read
    from the same words - so it is said once."""
    field = str(ask.get("field") or "")
    for r in rows or ():
        if not isinstance(r, Mapping):
            continue
        if r.get("count"):
            if field.startswith("cells:"):
                return True
            continue
        if field.startswith(("global", "local")) or not field:
            if _overlap(str(ask.get("quote") or ""), str(r.get("quote") or "")):
                return True
    return False


def ask_lines(asks) -> list[str]:
    """The tray's line for each ask: "From your notes: 5 boundary layers." when it is applied, else what is not and
    why - the run box's own words."""
    out = []
    for a in asks or ():
        if a.get("how") == ASK_SET:
            out.append(f"From your notes: {a['what']}.")
        elif a.get("how") == ASK_DROPPED:
            out.append(f"Not applied: {a['why']}.")
        else:
            out.append(f"Not applied: “{a['what']}” - {a.get('why') or NO_SETTING_WHY}.")
    return out


def section_of(stored: Mapping) -> dict:
    """The stored reading's own section (what the reader made of the notes)."""
    return dict(stored.get("section") or {})


def with_notes(got: dict | None, user_notes) -> dict | None:
    """NOTE-19: each row and each phrase not placed carries `note`, the id of the user's note it was read from (the
    newest note its quote stands in, by the reader's own word-for-word test, cad/part_words.quoted_in - the test that
    let the row onto the card), so a reply finds the rows of its own message by id, not by matching words again.
    Pure; a row no note holds is left without one."""
    from meshpipeline.cad import part_words as PW
    from meshpipeline.contracts.user_notes import own_notes, said
    if not got or not (got.get("rows") or got.get("unsure")):
        return got
    # a click that answers earlier words (NOTE-22) holds them: the row they make on its faces is that message's
    notes = [(str(n.get("id") or ""), said(n)) for n in own_notes(user_notes)]

    def stamp(r: Mapping) -> dict:
        quote = str(r.get("quote") or "")
        hit = next((i for i, text in reversed(notes) if PW.quoted_in(quote, text)), "")
        return {**r, "note": hit} if hit else dict(r)
    return {**got, "rows": [stamp(r) for r in got.get("rows") or []],
            "unsure": [stamp(u) for u in got.get("unsure") or []]}


def with_counts(got: dict | None, user_notes, *, flow: bool) -> dict | None:
    """NOTE-24: the count the user's notes state for the whole mesh ("keep it under 1.5 million elements") as a row of
    the checklist - the newest note that states one (the run's readers keep the latest), stamped with its id - where
    the run's own reader applies it: every flow mesh (CFDREQ-3), and the solid and shell meshes while their AI step
    reads the notes (AI-fea-4, PLAN-fea-27, SHMESH-23). NOTE-xx: the solid and shell runs read this same count in code
    (engines/fea_driver.typed_count), so it is shown whether or not their AI step is on. Pure."""
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.contracts.user_notes import own_notes
    if got is None:
        return got
    rows: list[dict] = []
    for n in reversed(own_notes(user_notes)):
        rows = PT.count_rows(n, flow=flow, note_id=str(n.get("id") or ""))
        if rows:
            break
    return {**got, "rows": [*(got.get("rows") or []), *rows]} if rows else got


def with_cost(got: dict, cost: Mapping | None) -> dict:
    """NOTE-26: the cost of the checklist's sizes and count kept with the reading (application/plan_cost) on the view,
    and the count row (NOTE-24) showing the element estimate the run would plan with them. Pure."""
    if not got or not isinstance(cost, Mapping):
        return got
    after = int((cost.get("after") or {}).get("elements") or 0)
    plan = (cost.get("after") or {}).get("plan")
    if not after and not (isinstance(plan, Mapping) and plan.get("not_applied")):
        # (a reading with nothing to cost keeps only its marker, plan_cost.NOTHING; one with no count but words no
        # setting matches - a shell with no shell plan kept - keeps them, said before Proceed, NOTE-xx)
        return got
    from meshpipeline.agents.intake import plan_talk as PT
    rows = [({**r, "estimate": f"Planned: {PT.count_words(after)} elements"} if r.get("count") and after else r)
            for r in got.get("rows") or []]
    return {**got, "rows": rows, "cost": dict(cost)}


#: NOTE-24: the CFD reader's line for a whole-mesh count ("From your notes: about 2 million cells.", or the team's
#: settings' "From your settings: at most 8 million cells."), and its bound
_COUNT_LINE = re.compile(r"^From your (?:notes|settings): (about|at most|at least) [\d.,]+(?: million)? "
                         r"(?:cells|elements)\b")
_COUNT_BOUND = {"target": "about", "ceiling": "at most", "floor": "at least"}


def listed_once(lines: list[str], rows) -> list[str]:
    """NOTE-24 on a flow mesh: ONE SETTING IS LISTED ONCE. A count typed at the plan step is a row of the checklist
    (`with_counts`, read in code, as typed) and the CFD reader reads it too ("From your notes: about 2 million
    cells."), so the checklist listed the same setting twice; a team's saved count of the same bound (Workspace >
    Meshing, engines/meshing_standard) beside it is the same setting again. The row stays - it holds the typed value,
    which wins - and the reader's count lines of that bound are left out. Pure."""
    bounds = {_COUNT_BOUND.get(str((r.get("count") or {}).get("what"))) for r in rows or ()
              if isinstance(r, Mapping) and r.get("count")}
    if not bounds:
        return list(lines)
    return [w for w in lines if not ((m := _COUNT_LINE.match(str(w))) and m.group(1) in bounds)]


def note_id(user_notes, note: Mapping) -> str:
    """The id among the user's own notes of one kept note (a chat note by its source and turn, else by its text)."""
    from meshpipeline.contracts.user_notes import own_notes
    for n in reversed(own_notes(user_notes)):
        if note.get("turn") is not None and n.get("source") == note.get("source") and n.get("turn") == note.get("turn"):
            return str(n.get("id") or "")
    for n in reversed(own_notes(user_notes)):
        if str(n.get("text") or "") == str(note.get("text") or "") and n.get("source") == note.get("source"):
            return str(n.get("id") or "")
    return ""


def kept_notes_due(session: Any) -> bool:
    """NOTE-50: whether the session's notes are the plan's to read now - the plan stands (`request_txt`), the user's
    own notes are kept, and no run is dispatched. Words typed before the plan is made are not notes yet (CHAT-N8)."""
    return bool(getattr(session, "request_txt", None)) and getattr(session, "job_id", None) is None \
        and bool(getattr(session, "user_notes", None))


# #
# the session as plain data, for the ports (rust/part-matches-notes-rs)
# #

def kept_notes_due_data(request_txt: Any, job_id: Any, user_notes: Any) -> bool:
    """`kept_notes_due` of a session holding these fields."""
    return kept_notes_due(SimpleNamespace(request_txt=request_txt, job_id=job_id, user_notes=user_notes))


__all__ = ["ASK_DROPPED", "ASK_NOT_HERE", "ASK_NO_SETTING", "ASK_SET", "NOTES_ONLY", "NO_SETTING_WHY", "PARTS_KEY",
           "ROUTE_CFD", "ROUTE_FEA", "ask_lines", "covered", "kept_notes_due_data", "key_of",
           "listed_once", "note_id", "notes_of", "parts_seen", "reader_section", "section_of", "with_cost",
           "with_counts", "with_note_ids", "with_notes", "with_standard"]
