# Responsibility: WHAT ONE CHAT MESSAGE SET (NOTE-35 for the chat), from the card's own rows: `turn_outcome`, and the
#   promise a note sent with faces picked makes (`from_pick`, the run's rule the chat's short way shares). Text moved
#   unchanged out of engines/promises.py, which imports these names back.
# Boundaries: pure over plain data (the note, the model spec).
# Collaborates with: engines/promises.py (the promises kept), agents/intake/reply_writer.turn_did (the reply's did-list),
#   agents/intake/plan_talk.plain_face_rows (from_pick), rust/turn-outcome-rs (the port).
"""What one chat message set, from the card's rows (moved out of engines/promises.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from meshpipeline.contracts import body_names as BN
from meshpipeline.engines import mesh_requirements as MR


def _squash(text: Any) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def _same_words(a: Any, b: Any) -> bool:
    x, y = _squash(a), _squash(b)
    return bool(x) and bool(y) and (x in y or y in x)


def _g(v: Any) -> str:
    """A number as the requirements write it (`v` a number or its text: float() reads it)."""
    return MR._g(float(v))


def _promise(kind: str, where: Mapping, value: Any, quote: str, told_as: str, source: str, **extra) -> dict:
    return {"kind": kind, "where": dict(where), "value": value, "quote": " ".join(str(quote or "").split())[:300],
            "told_as": told_as, "sources": [source], **extra}


# #
# (a) THE LIST
# #

def from_pick(note: Mapping | None) -> dict | None:
    """NOTE-35: the promise a note sent with faces picked makes when its words hold one plain size and do not say the
    whole mesh - THE rule the chat's short way (agents/intake/plan_talk.plain_face_rows) and the run (bind_picks,
    NOTE-32) share, so the chat never says "set on the faces you picked" where the run sizes the whole mesh. None
    otherwise."""
    if not isinstance(note, Mapping):
        return None
    from meshpipeline.contracts.user_notes import mark_of
    faces = [f for f in note.get("faces") or () if isinstance(f, Mapping) and f.get("id")]
    text = str(note.get("text") or "")
    if not faces or not text.strip() or mark_of(note) or MR.says_whole_mesh(text):
        return None
    mm = MR.plain_size_mm(text)
    if mm is None:
        return None
    where = {"faces": [str(f["id"]) for f in faces], "words": MR.picked_where(faces)}
    return _promise("size", where, mm, text, f"{_g(mm)} mm on {where['words']}", "pick")


#: what became of one ask of a chat turn (turn_outcome)
SET, SET_DIFFERENTLY, NOT_PLACED, WAITING = "set", "set_differently", "not_placed", "waiting"


def turn_outcome(note: Mapping | None, spec: Mapping | None = None) -> list[dict]:
    """NOTE-35 FOR THE CHAT: what ONE message (a user note, with its picked faces) actually set, from the card's own
    rows - the one source a chat reply is written from, so it never says "I've set" beside a card row that set nothing.
    One entry per ask read from the message's words: {"asked": what (the card's point), "where": in words, "status":
    SET | SET_DIFFERENTLY (the next best, said why) | NOT_PLACED (nothing set: why) | WAITING (the user's click or the
    reading is still to come), "why", "quote", "words": one plain sentence}. Before the card has read the message, the
    run's own rule for a size typed with a pick (from_pick) is the one entry, SET. Pure; [] when nothing was asked."""
    if not isinstance(note, Mapping):
        return []
    text = str(note.get("text") or "")
    rows = [r for r in (spec or {}).get("brief") or [] if isinstance(r, Mapping)
            and r.get("quote") and _same_words(r["quote"], text) and len(_squash(r["quote"])) <= len(_squash(text))]
    out = []
    for r in rows:
        about = r.get("about") or {}
        kind, ids = str(about.get("kind") or "model"), list(about.get("ids") or [])
        if kind == "part" and ids and BN.is_id_said(about.get("name")):
            # NOTE-52: a part said as the Parts list names it, never its id ("recorded for part 6" on Block)
            about = {**about, "name": BN.listed([str(i) for i in ids], BN.of_spec(spec))}
        where = (str(about.get("name") or "") if kind in ("face", "feature", "part") and about.get("name") else
                 "the whole model" if kind == "model" else (f"{len(ids)} place{'s' if len(ids) != 1 else ''}"
                                                              if ids else "a place not found yet"))
        status = str(r.get("status") or "noted")
        sets = list(r.get("set") or [])
        got = (SET if status == "applied" and sets else
               SET_DIFFERENTLY if status == "next_best" and sets else
               WAITING if kind in ("face", "feature", "part") and not ids else
               NOT_PLACED)
        why = str(r.get("why") or "")
        point = str(r.get("point") or "").rstrip(".")
        words = {SET: f"{point}: set on {where}.", SET_DIFFERENTLY: f"{point}: the nearest there is on {where} - {why}.",
                 WAITING: f"{point}: not set yet - {why or 'pick the place on the model'}.",
                 NOT_PLACED: f"{point}: not set - {why or 'nothing in the model takes it yet'}."}[got]
        out.append({"asked": point, "where": where, "status": got, "why": why, "quote": str(r["quote"]),
                    "words": words})
    if not out:
        p = from_pick(note)
        if p is not None:
            out.append({"asked": f"{_g(p['value'])} mm elements", "where": p["where"]["words"], "status": SET,
                        "why": "", "quote": p["quote"], "words": f"{_g(p['value'])} mm elements: set on "
                                                                  f"{p['where']['words']}."})
    return out


__all__ = ["NOT_PLACED", "SET", "SET_DIFFERENTLY", "WAITING", "from_pick", "turn_outcome"]
