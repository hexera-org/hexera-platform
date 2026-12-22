# Responsibility: THE PARTS CHECKLIST AS THE CARD SHOWS IT, as plain data: from the stored reading, the check and the
#   user's notes as they were read - the rows (each tied to its parts, or to the faces picked with the words), the
#   count and the cost kept with the reading, every ask the notes' reader holds and how the run will meet it, and the
#   last reading's rows kept on the card while the notes are read again.
# Boundaries: pure; nothing here reads the store, the clock or a model. What the CFD reader's lines say
#   (part_matches.notes_lines, engines/notes_acted) is handed in.
# Collaborates with: application/part_matches.py (reads the check and the reading, starts a reading, and imports these
#   back), application/part_matches_notes.py and part_matches_rows.py (the rows and lines), engines/mesh_requirements.py
#   (picked faces, what a mesh never takes), rust/part-matches-view-rs (the port).
"""The parts checklist's view (moved out of application/part_matches.py, text unchanged)."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from meshpipeline.application.part_matches_notes import (
    ASK_DROPPED,
    ASK_NO_SETTING,
    ASK_NOT_HERE,
    ASK_SET,
    NO_SETTING_WHY,
    ROUTE_CFD,
    ask_lines,
    covered,
    listed_once,
    with_cost,
    with_counts,
    with_note_ids,
    with_notes,
)
from meshpipeline.application.part_matches_rows import whole_or_rest

_QUOTED_SPAN = re.compile(r"[\"“]([^\"”]+)[\"”]")


def mesh_kind(check: Mapping | None) -> str:
    """"shell" when the part check settled a shell mesh, else "" (the reading's own kind). Never raises."""
    try:
        from meshpipeline.application.shell_check import wants_shell
        return "shell" if wants_shell((check or {}).get("facts")) else ""
    except Exception:  # noqa: BLE001 - not known: the reading's own kind
        return ""


def reader_asks(sec: Mapping | None, *, route: str, here: str = "") -> list[dict]:
    """CHAT-new1: EVERY ASK THE NOTES' READER HOLDS, as the run will meet it - {"what": the ask in the run box's words
    ("5 boundary layers", "global element size 5 mm"), "quote": the user's words it was read from, "how": ASK_SET
    (applied as a setting), ASK_NOT_HERE (this kind of mesh never takes it), ASK_NO_SETTING (no setting of ours
    matches it) or ASK_DROPPED (read, and refused by the checks), "why" (for the last three), "field"}. Only the user's
    own asks: never a row of the team's settings, never one we proposed. `here`: the kind of mesh at this step
    ("shell"), else the reading's own. Pure."""
    from meshpipeline.engines import mesh_requirements as MR
    if not isinstance(sec, Mapping) or sec.get("status") != "used":
        return []
    req = sec.get("requirements") or {}
    flow = route == ROUTE_CFD
    kind = here or str(sec.get(MR.HERE_KEY) or "")
    out: list[dict] = []
    for r in req.get("rows") or ():
        if not isinstance(r, Mapping) or not str(r.get("asked") or "").strip():
            continue
        if r.get("from", "notes") != "notes" or r.get("proposed") is True:
            continue
        field = str(r.get("field") or "")
        why = MR.not_on_route(field, "flow" if flow else "fea", "" if flow else kind, r, req)
        # (NOTE-spec27: the whole-mesh size as a number too - the plan card's size row reads it before any costing)
        whole = (req.get("sizes") or {}).get("global_mm") if field == "global" else None
        out.append({"what": str(r["asked"]), "quote": str(r.get("quote") or ""), "field": field,
                    "how": ASK_NOT_HERE if why else ASK_SET, **({"why": why} if why else {}),
                    **({"mm": float(whole)} if isinstance(whole, (int, float)) and not isinstance(whole, bool)
                       and whole > 0 else {})})
    for d in sec.get("dropped") or ():
        text = str(d or "").strip()
        if text:
            m = _QUOTED_SPAN.search(text)
            out.append({"what": text, "quote": m.group(1) if m else "", "how": ASK_DROPPED,
                        "why": re.sub(r":\s*not applied\.?$", "", text)})
    for q in sec.get("not_applied") or ():
        if str(q or "").strip():
            out.append({"what": str(q), "quote": str(q), "how": ASK_NO_SETTING, "why": NO_SETTING_WHY})
    for e in req.get("not_mesh") or ():
        if isinstance(e, Mapping) and str(e.get("quote") or "").strip():
            out.append({"what": str(e["quote"]), "quote": str(e["quote"]), "how": ASK_NOT_HERE,
                        "why": str(e.get("instead") or MR.NOT_MESH_DEFAULT)})
    return out


def with_faces(got: dict | None, user_notes) -> dict | None:
    """NOTE-17 on the checklist before approval: a row read from words sent with faces picked on the model shows
    those faces as its place ("2 mm · the face you picked (Face 12 · round Ø15 mm)"), as the run applies it
    (engines/mesh_requirements.bind_picks, cad/part_words.with_picks), not the parts or areas the reader tied the
    words to: the one rule both call is mesh_requirements.picked_for. A phrase the reader could not place is placed by
    the pick. Left as read: words that say the whole mesh. A face row is not re-tied to parts. Pure."""
    from meshpipeline.contracts.user_notes import own_notes
    from meshpipeline.engines import mesh_requirements as MR
    if not got:
        return got
    notes = [n for n in own_notes(user_notes) if n.get("faces")]
    if not notes:
        return got

    def faces_of(r: Mapping) -> list | None:
        return MR.picked_for(str(r.get("quote") or ""), notes)

    def face_row(r: Mapping, faces: list) -> dict:
        row = {k: v for k, v in r.items() if k not in ("lit", "text", "picked", "rest")}
        return {**row, "parts": [], "picked": True, "parts_text": MR.picked_where(faces),
                "faces": [{"id": str(f.get("id") or ""), "label": str(f.get("label") or f.get("id") or "")}
                          for f in faces]}

    rows, unsure = [], []
    for r in got.get("rows") or []:
        f = faces_of(r)
        rows.append(face_row(r, f) if f else r)
    for u in got.get("unsure") or []:
        f = faces_of(u) if u.get("size") else None
        if f:
            rows.append(face_row(u, f))
        else:
            unsure.append(u)
    return {**got, "rows": whole_or_rest(rows), "unsure": unsure}


def shown_reading(current: bool, stored: Mapping | None) -> Mapping | None:
    """The reading whose rows the card shows: the reading of the notes as they stand once it is done (`current`: its
    key is theirs), else the last reading done (its rows stay on the card while the words are read again), else
    None."""
    if current and stored is not None and stored.get("status") == "done":
        return stored
    last = stored if stored is not None and stored.get("status") == "done" else (stored or {}).get("previous")
    return last if isinstance(last, dict) and last.get("status") == "done" else None


def shown(own: Any, seen: Mapping, notes_only: bool, stored: Mapping | None, current: bool, waits: str,
          faced: dict | None, asks: list, lines: list) -> dict:
    """application/part_matches._view past its reads: the card for the reading `stored` of the notes as they stand
    (`current`: its key is theirs; `waits`: part_matches.waits_for_sizing), the parts `seen` (`notes_only`: the flow
    route's stand-in, NOTES_ONLY, no parts to tie the words to) and the user's own notes `own`. What the readings say
    is handed in, as _view reads it: `faced`, the rows of `shown_reading` with the faces picked with the words
    (with_faces(rows_of(...))); `asks`, every ask the notes' reader holds (reader_asks; [] when the reading is not
    done); `lines`, the CFD reader's lines (part_matches.notes_lines; [] when it is not done)."""
    if current and stored is not None and stored.get("status") == "done":
        got = with_notes(faced, own) or {"status": "done", "rows": [], "unsure": []}
        got = with_counts(got, own, flow=seen.get("route") == ROUTE_CFD) or got
        got = with_cost(got, stored.get("cost"))
        if stored.get("cost_pending") or waits:
            # NOTE-26: the cost is still being worked out - the console keeps asking, and its line follows the reply
            # (CHAT-N8: or it waits for the part's sizing, and is read again when that lands)
            got = {**got, "cost_pending": True}
        if str((stored.get("section") or {}).get("status") or "") == "failed":
            # the model step did not answer: said so plainly (the run reads the notes again)
            got = {**got, "failed": True}
        # CHAT-new1: every ask the notes' reader holds (the run's own reader, kept with this reading), each tied to the
        # note it was read from - so the reply to a message says EVERY ask in it, at once, with how it will be met
        asks = with_note_ids(asks, own)
        if asks:
            got = {**got, "asks": asks}
            if seen.get("route") != ROUTE_CFD and not lines:
                # a solid or shell: the asks no parts row already shows are listed too (the tray counts them all)
                lines = ask_lines([a for a in asks if not covered(a, got.get("rows"))])
        if seen.get("route") == ROUTE_CFD:
            # NOTE-24: a count the checklist shows as its own row is not listed again as the reader's line
            lines = listed_once(lines, got.get("rows"))
            # a flow mesh: the run's own CFD reader reads every note again, so what is not in this checklist is
            # still kept for the run (the reply says it is kept, never that it was unreadable -
            # agents/intake/plan_talk.reply_for); `notes_only`: no parts to tie words to at all
            got = {**got, "flow": True, **({"notes_only": True} if notes_only else {})}
        return {**got, "lines": lines} if lines else got
    # NOT READ FOR THESE WORDS (yet): the last reading's rows stay on the card until the new one lands
    status = "reading" if current and stored is not None and stored.get("status") == "reading" else "ready"
    out: dict[str, Any] = {"status": status}
    old = with_notes(faced, own) if faced is not None else None
    if old:
        old = with_counts(old, own, flow=seen.get("route") == ROUTE_CFD) or old
        out = {**old, "status": status, "stale": True}
    return out


#: (with_faces, reader_asks and mesh_kind ask engines/mesh_requirements and application/shell_check: application/
#: part_matches re-exports them; the port takes their answers as `faced` and `asks`)
__all__ = ["shown", "shown_reading"]
