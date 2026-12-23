# Responsibility: ONE LIVE CARD PER PART (Areen, 18 Dec): the card that says what will be built - Single mesh, Mesh
#   family, Study, Version, a change to a delivered mesh - its id and its revision, and the one way it is approved: its
#   own Proceed button.
# Owns: the part's card record (one small object beside the engineer's reply slot), the kind words every card's title
#   starts with, the claim a press makes on one revision of it, and the push of an older card it replaced.
# Boundaries: what goes on the card is Opus's choice (or the plan step's, on the older routes); code keeps the record and
#   its revisions. It reads no approval out of words: nothing the user types starts anything. It starts nothing itself
#   (application/card_press.py does, under contracts/start_gate). Never raises out of a read: an unreadable record is
#   no card. A study or family replaced before it started is stopped through the study engine (package 04).
# Collaborates with: application/card_press.py (the press), application/study_lead.py and application/version_service.py
#   (their cards), application/engineer_chat.py (the plan's reply), application/engineer_followup.py (a change sent during
#   a run), engineer/ws_registry.py (emit_card), agents/intake/message.py and api/v1/chat.py.
"""ONE LIVE CARD, STARTED ONLY BY ITS BUTTON.

The card is kept as {"id", "revision", "kind", "ref", "title", "rows", "finger", "state", ...}. Every message that changes
the plan changes the same card: the id stays, the revision goes up by one, whatever its new kind. A message that changes
nothing leaves it as it is. Once a card was approved, the next plan is a new card.

A press carries the id and the revision the user saw. claim() takes exactly that revision, once; an older one is refused
and the current card shown.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import pickle
import time
import uuid
from collections import OrderedDict
from typing import Any

logger = logging.getLogger(__name__)

#: every card's title starts with its kind's words
KIND_WORDS = {"plan": "Single mesh", "family": "Mesh family", "study": "Study", "version": "Version",
              "change": "Change", "repair": "After the repair"}
#: the object the card is kept in, beside the engineer's reply slot
FRONT = "front_card.json"
#: the words a turn nobody typed carries (study_lead.WAKE_TEXT / ENDED_TEXT): never the user's own
NOT_TYPED = "not typed by the user"
#: ...and the words the app's other turns nobody typed open with (engineer_chat.PART_READ_TEXT / PART_NOT_READ_TEXT,
#: engineer/ws_tools/route_set.FOLLOW_TEXT): never the user's own either
NOBODY_TYPED = "[Nobody typed this"
#: where a card stands: waits for its Proceed; a press is starting it; approved; taken back (the part check opened again)
WAITING, STARTING, APPROVED, WITHDRAWN = "waiting", "starting", "approved", "withdrawn"
#: how long a press may take to start its work before the card can be pressed again (its request died on the way)
STARTING_S = 120.0
#: a card's one button
BUTTON = "Proceed"
#: what Opus is told of a go said in words, on every tool and in its prompt
PRESS_ONLY = "only the Proceed button on the card starts it: say so in one short line"
#: THE CARD'S REPAIR CHOICE (Areen, 18 Dec): mesh the CAD as it is, or repair it first. Direct is always the default.
DIRECT, REPAIR = "direct", "repair"
REPAIR_CHOICES = (DIRECT, REPAIR)
#: what each choice is in the run (pipeline/repair_goal: "off" is Mesh only, "meshing" is Repair + mesh)
REPAIR_GOAL = {DIRECT: "off", REPAIR: "meshing"}
#: the kinds whose repair is shown as text only, and why
REPAIR_LOCKED = {
    "version": "A version saves a mesh that is already built.",
    "change": "A change re-meshes the delivered mesh's part as it was meshed.",
    # (a study's or family's builds read the uploaded file on the study workers: no repair runs there yet)
    "study": "Study builds mesh the file as uploaded.",
    "family": "The family's meshes are built from the file as uploaded.",
    # (a run that waited for its repair's review: application/repair_review_run)
    "repair": "The repair is done. The run goes on with your answers to it.",
}


#: a plan card's data when the plan is a change to the delivered mesh (engineer_chat._plan_card): its press names the run
#: it changes (change_of), as a change card's does
OF_DELIVERED = "of_delivered"


def title(kind: str, rest: str = "") -> str:
    """A card's title: its kind first ("Study · Bracket base size"), then what it is about."""
    head = KIND_WORDS.get(kind, kind.title())
    rest = str(rest or "").strip()
    return f"{head} · {rest}" if rest else head


def finger(*what: Any) -> str:
    """A short mark of what a card says, so the same plan told twice is the same revision."""
    return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()[:20]


# ------------------------------------------------------------------------------------------------------ the record
def _key(session_id: str, name: str = FRONT) -> str:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), name)


def _bytes(session_id: str, name: str) -> bytes:
    """The record as it is stored; b"" when there is none."""
    try:
        from meshpipeline.contracts.object_storage import get_object_store
        return bytes(get_object_store().get_bytes(object_key=_key(session_id, name)))
    except Exception:  # noqa: BLE001 - no record
        return b""


def _read(session_id: str, name: str, stored: bytes | None = None) -> dict[str, Any] | None:
    try:
        got = json.loads(_bytes(session_id, name) if stored is None else stored)
    except ValueError:                      # (no record, or not one)
        return None
    return got if isinstance(got, dict) else None


#: THE LAST CARDS READ, each as it came out for the very bytes that were stored: a card with a line for every pair of 1,000 parts
#: takes half a second to be read as today's, and one turn of Opus's asks for it eleven times
_AS_READ: OrderedDict[tuple[str, bytes], bytes] = OrderedDict()
_CARDS_HELD = 8


def front(session_id: str) -> dict[str, Any] | None:
    """The part's card record as today's card, whatever version kept it (application/card_older); None when there is none
    or it cannot be read."""
    from meshpipeline.application import card_older
    stored = _bytes(session_id, FRONT)
    mark = (str(session_id), hashlib.sha256(stored).digest())
    if (held := _AS_READ.get(mark)) is not None:
        return pickle.loads(held)           # noqa: S301 - what this very process kept a moment ago; a copy, for each may change its own
    got = _read(session_id, FRONT, stored)
    if not got or not isinstance(got.get("kind"), str):
        return None
    if not got.get("id"):
        # (a card put up before cards had an id, 18 Dec: it is this part's first one)
        got = {"id": "c_" + finger(session_id, got.get("kind"), got.get("ref"), got.get("at"))[:12], "revision": 1,
               "rows": [], **got}
    try:
        card = card_older.card(got)
    except Exception:  # noqa: BLE001 - no card: the next plan puts one up
        logger.warning("card rule: the kept card was not read - session=%s", session_id, exc_info=True)
        return None
    if card is not None:
        _AS_READ[mark] = pickle.dumps(card)
        while len(_AS_READ) > _CARDS_HELD:
            with contextlib.suppress(KeyError):      # (another thread was first)
                _AS_READ.popitem(last=False)
    return card


def _write(session_id: str, row: dict[str, Any], name: str = FRONT) -> bool:
    try:
        import tempfile
        from pathlib import Path

        from meshpipeline.contracts.object_storage import get_object_store
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / name
            p.write_text(json.dumps(row, default=str), encoding="utf-8")
            get_object_store().upload_file(local_path=p, object_key=_key(session_id, name),
                                           content_type="application/json")
        return True
    except Exception:  # noqa: BLE001 - said in the log
        logger.warning("card rule: %s was not kept - session=%s", name, session_id, exc_info=True)
        return False


def _same(row: dict[str, Any] | None, kind: str, ref: Any) -> bool:
    return bool(row) and row.get("kind") == kind and str(row.get("ref") or "") == str(ref or "")


def waiting(session_id: str, kind: str | None = None, ref: Any = None) -> bool:
    """Whether a card waits for its Proceed (this one, when `kind` is given)."""
    row = front(session_id)
    return row is not None and row.get("state") in (WAITING, STARTING) and (kind is None or _same(row, kind, ref))


# --------------------------------------------------------------------------------------------------- a card goes up
def repair_of(row: dict[str, Any] | None) -> dict[str, Any]:
    """The card's repair choice as kept: {"choice": "direct" | "repair", "why", "by"}. Direct when none was made."""
    got = dict((row or {}).get("repair") or {})
    return {"choice": got.get("choice") if got.get("choice") in REPAIR_CHOICES else DIRECT,
            "why": str(got.get("why") or ""), "by": str(got.get("by") or "")}


def put_up(session_id: str, kind: str, ref: Any, card_title: str, *, rows: Any = (), what: str = "",
           data: dict[str, Any] | None = None, turn: str = "",
           repair: dict[str, Any] | None = None, form: dict[str, Any] | None = None,
           part: dict[str, Any] | None = None, began: float | None = None) -> list[dict[str, Any]]:
    """WHAT WILL BE BUILT IS NOW THIS. The card that waits is changed in place: same id, the next revision; with none
    waiting (none yet, or the last was approved) a new card goes up. The same content again changes nothing. `what`: the
    mark of its content (finger), when its rows do not say all of it; `data`: what its press needs to start exactly
    this; `turn`: the reply that put it up; `repair`: the repair choice it carries (else the card's own as it was, and
    direct on a new card); `form`: the plan as a form (application/card_form), None for a card with none; `part`: the part
    that plan is for, as this revision holds it (application/card_part.part_of); `began`: when the turn began whose plan this
    is - a card pressed since then has taken it, and nothing goes up. Returns the older studies, families or versions it replaced."""
    sid = str(session_id)
    rows = [[str(x) for x in r] for r in rows or () if isinstance(r, list | tuple) and len(r) == 2]
    mark = finger(kind, ref, card_title, rows, what)
    prev = front(sid)
    if began is not None and prev is not None and prev.get("state") in (STARTING, APPROVED) \
            and float(prev.get("pressed_at") or 0.0) > began:
        return []
    live = prev is not None and prev.get("state") in (WAITING, WITHDRAWN)
    same_repair = repair is None or prev is None or repair_of(prev)["choice"] == repair_of({"repair": repair})["choice"]
    if prev is not None and prev.get("state") == WAITING and prev.get("finger") == mark and same_repair \
            and not prev.get("unread"):
        if turn and prev.get("turn") != turn or data is not None and prev.get("data") != data:
            _write(sid, {**prev, "turn": turn or prev.get("turn"), **({"data": data} if data is not None else {})})
        return []
    if prev is not None and prev.get("state") == WAITING and same_repair and not prev.get("unread") \
            and str(prev.get("finger")).startswith(SAVED) and _reads_the_same(prev, kind, ref, card_title, form, part):
        # (the user's Save, taken into the plan by Opus's next turn: nothing on their card changed by it)
        _write(sid, {**prev, "rows": rows, "finger": mark, "at": time.time(), "form": dict(form or {}),
                     "last_plan": what if kind == "plan" else prev.get("last_plan") or "",
                     **({"turn": turn} if turn else {}), "data": dict(data or {})})
        push_changed(sid)
        return []
    replaced = [prev] if prev is not None and prev.get("state") == WAITING and not _same(prev, kind, ref) \
        and prev.get("kind") != "plan" else []
    for st in _waiting_studies(sid):
        k = "family" if st.get("kind") == "family" else "study"
        if _same({"kind": k, "ref": st.get("id")}, kind, ref):
            continue
        _retire(st)
        if not any(_same(r, k, st.get("id")) for r in replaced):
            replaced.append({"kind": k, "ref": st.get("id"), "title": title(k, st.get("name") or "")})
    now = time.time()
    row = {"id": prev["id"] if live else f"c_{uuid.uuid4().hex[:12]}",
           "revision": int(prev.get("revision") or 1) + 1 if live else 1,
           "kind": kind, "ref": ref, "title": card_title, "rows": rows, "finger": mark, "state": WAITING, "at": now,
           "turn": turn, "data": dict(data or {}), "form": dict(form) if form else None,
           "part": dict(part) if part else None,
           "repair": repair_of({"repair": repair}) if repair is not None else repair_of(prev if live else None),
           # (the last plan of Opus's that was on the card: the same plan still kept in its record is not a new one)
           "last_plan": what if kind == "plan" else (prev or {}).get("last_plan") or ""}
    _write(sid, row)
    for r in replaced:
        _push_replaced(sid, r)
    push_changed(sid)
    logger.info("card rule: card %s revision %s is %s, in place of %s - session=%s", row["id"], row["revision"], kind,
                [f"{r.get('kind')}:{r.get('ref')}" for r in replaced] or "nothing", sid)
    return replaced


def _reads_the_same(row: dict[str, Any], kind: str, ref: Any, card_title: str, form: dict[str, Any] | None,
                    part: dict[str, Any] | None) -> bool:
    """Whether a card made of these sets what the card in front already sets, row for row (Opus's line about it aside)."""
    from meshpipeline.application.card_form import page_form

    def rows(f: dict[str, Any]) -> dict[str, Any]:
        got = page_form(f)
        return {**got, "goal": {k: v for k, v in (got.get("goal") or {}).items() if k != "text"}}
    return bool(form) and bool(row.get("form")) and _same(row, kind, ref) and row.get("title") == card_title \
        and rows(row["form"]) == rows(form or {}) and (row.get("part") or {}) == (part or {})


def hold_part(session_id: str, card_id: str, revision: int, part: dict[str, Any]) -> bool:
    """THE PART MOVED ON UNDER THE CARD (Opus set another flow, a role was set, the check measured more): the waiting card
    holds it at its next revision, so a press is always of what is drawn, and Opus's line about the part as it was goes
    (its rows say the plan). A card that shows nothing else than before (more was measured, or it held no part yet: one from
    before the part was kept on it) takes it as it stands, so a press on its way is still of what is on screen. False when
    the card is not the one read."""
    row = front(str(session_id))
    if row is None or row.get("state") != WAITING or row.get("id") != card_id \
            or int(row.get("revision") or 0) != int(revision):
        return False
    from meshpipeline.application import card_form as CF
    from meshpipeline.application import card_part as CARD
    if CARD.part_moved(CARD.part_said(row.get("part")), CARD.part_said(part)):
        row = CF.without_line(row)
    moved = bool((row.get("part") or {}).get("analysis")) \
        and CARD.drawn(row.get("part"), row.get("form")) != CARD.drawn(part, row.get("form"))
    if not _write(str(session_id), {**row, "part": part, "revision": int(revision) + int(moved)}):
        return False
    push_changed(str(session_id))
    return True


def hold_form(session_id: str, card_id: str, revision: int, form: dict[str, Any]) -> bool:
    """The waiting card holds this form at its next revision. False when the card is not the one read."""
    row = front(str(session_id))
    if row is None or row.get("state") != WAITING or row.get("id") != card_id \
            or int(row.get("revision") or 0) != int(revision) \
            or not _write(str(session_id), {**row, "form": form, "revision": int(revision) + 1}):
        return False
    push_changed(str(session_id))
    return True


def _waiting_studies(session_id: str) -> list[dict[str, Any]]:
    try:
        from meshpipeline.application import study_lead as LEAD
        rows = [LEAD.PICK.as_dict(s) for s in LEAD.engine().list_studies(session_id) or []]
    except Exception:  # noqa: BLE001 - said in the log; nothing is stopped
        logger.warning("card rule: the part's studies were not read - session=%s", session_id, exc_info=True)
        return []
    return [s for s in rows if s.get("status") == "waiting_proceed"]


def _retire(study: dict[str, Any]) -> None:
    """A study or family replaced before it started: stopped, with no wake."""
    from meshpipeline.application import study_lead as LEAD
    try:
        LEAD.retire(str(study.get("id")))
    except Exception:  # noqa: BLE001 - it can still never start: only the card in front is pressed
        logger.warning("card rule: study %s was not stopped", study.get("id"), exc_info=True)


def _push_replaced(session_id: str, card: dict[str, Any]) -> None:
    try:
        from meshpipeline.engineer import ws_registry as WR
        WR.emit_card(session_id, {"kind": card.get("kind"), "ref": card.get("ref"),
                                  "title": str(card.get("title") or title(str(card.get("kind")))),
                                  "rows": [], "more": 0, "buttons": [], "state": "replaced"})
    except Exception:  # noqa: BLE001 - the record already says which card is in front
        logger.warning("card rule: the Replaced push failed - session=%s", session_id, exc_info=True)


def push_changed(session_id: str) -> None:
    """The page watching this part is told its card changed: it reads the card again (GET /chat/card)."""
    try:
        from meshpipeline.contracts import chat_push
        row = front(session_id) or {}
        chat_push.publish_event(str(session_id), chat_push.LIVE_CARD, {"live_card": {
            "id": row.get("id"), "revision": row.get("revision"), "state": row.get("state")}})
    except Exception:  # noqa: BLE001 - the page reads the card with every answer and on load
        logger.info("card rule: the card's push failed - session=%s", session_id, exc_info=True)


def withdraw(session_id: str) -> None:
    """THE PART CHECK OPENED AGAIN, or the plan was taken back: what the card said is for the part as it was. Nothing can
    be pressed until a new plan is on it; a waiting study is stopped."""
    sid = str(session_id)
    row = front(sid)
    for st in _waiting_studies(sid):
        _retire(st)
        _push_replaced(sid, {"kind": "family" if st.get("kind") == "family" else "study", "ref": st.get("id"),
                             "title": title("family" if st.get("kind") == "family" else "study", st.get("name") or "")})
    if row is not None and row.get("state") in (WAITING, STARTING):
        _write(sid, {**row, "state": WITHDRAWN})
        push_changed(sid)


# ------------------------------------------------------------------------------------------------------ the press
#: what claim() found
#: the finger of a card the user saved (card_form.save), until a plan goes up over it
SAVED = "saved:"
OK, AGAIN, OLD, BUSY, NONE = "ok", "again", "old", "busy", "none"
#: what set_repair() found besides those: the card's repair is shown as text only
LOCKED = "locked"


def set_repair(session_id: str, card_id: str | None, revision: int | None, choice: str, *, why: str = "",
               by: str = "page") -> tuple[str, dict[str, Any] | None]:
    """THE CARD'S REPAIR CHOICE CHANGED (its own control on the page, or the user's words through Opus): the card waiting
    now takes it as its next revision, at once - no Opus turn. `card_id`/`revision` None: the card in front, whatever
    its revision (Opus's set_repair). The same choice again changes nothing. OK, OLD, NONE, BUSY, AGAIN (it was
    started) or LOCKED, with the card as it stands."""
    if choice not in REPAIR_CHOICES:
        raise ValueError(f"the repair choice is {' or '.join(REPAIR_CHOICES)}, not {choice!r}")
    row = front(session_id)
    if row is None or row.get("state") == WITHDRAWN:
        return NONE, None
    if card_id is not None and (str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0)):
        return OLD, row
    if row.get("state") == STARTING:
        return BUSY, row
    if row.get("state") != WAITING:
        return AGAIN, row
    if row.get("kind") in REPAIR_LOCKED:
        return LOCKED, row
    if repair_of(row)["choice"] == choice:
        return OK, row
    row = {**row, "revision": int(row.get("revision") or 1) + 1, "at": time.time(),
           "repair": {"choice": choice, "why": str(why or ""), "by": str(by or "")}}
    if not _write(session_id, row):
        return BUSY, front(session_id)
    push_changed(session_id)
    logger.info("card rule: card %s revision %s repair is %s (%s) - session=%s", row["id"], row["revision"], choice, by,
                session_id)
    return OK, row


#: what a card holds of the run it started, and not of the plan
OF_THE_RUN = ("started", "approved_at", "pressed_at", "repair_next", "record")


def repair_when_over(session_id: str, why: str) -> bool:
    """OPUS SENDS THE CAD TO REPAIR (fix_wall): kept on the started card, and carried out when its run ends (repair_again,
    by the job_end hook), so the card never changes under a run that is still going."""
    row = front(session_id)
    if row is None or row.get("state") != APPROVED or row.get("kind") in REPAIR_LOCKED:
        return False
    return bool(_write(session_id, {**row, "repair_next": str(why or "")}))


def repair_again(session_id: str, why: str, *, job_id: str = "") -> dict[str, Any] | None:
    """A DIRECT RUN WHOSE CAD COULD NOT BE MESHED: its card comes back waiting, the same card as its next revision, with
    "repair" chosen and why. Nothing starts: its Proceed does. None when the card in front is no longer that run's."""
    row = front(session_id)
    if row is None or row.get("state") != APPROVED or row.get("kind") in REPAIR_LOCKED \
            or repair_of(row)["choice"] != DIRECT \
            or (job_id and str((row.get("started") or {}).get("job_id") or "") != str(job_id)):
        return None
    row = {**{k: v for k, v in row.items() if k not in OF_THE_RUN}, "state": WAITING,
           "revision": int(row.get("revision") or 1) + 1, "at": time.time(),
           "repair": {"choice": REPAIR, "why": str(why or ""), "by": "run"}}
    if not _write(session_id, row):
        return None
    push_changed(session_id)
    logger.info("card rule: card %s is back as revision %s with repair chosen (%s) - session=%s", row["id"],
                row["revision"], why, session_id)
    return row


def is_starting(row: dict[str, Any]) -> bool:
    """Whether a press is starting this card's work now."""
    return row.get("state") == STARTING and time.time() - float(row.get("pressed_at") or 0.0) < STARTING_S


def same_waiting(row: dict[str, Any] | None, seen: dict[str, Any]) -> bool:
    """Whether the card in front (`row`) is still the one that was read (`seen`), waiting."""
    return row is not None and row.get("state") == WAITING and row.get("id") == seen.get("id") \
        and row.get("revision") == seen.get("revision")


def put_back(session_id: str, seen: dict[str, Any]) -> None:
    """THE REVIEW ON THIS CARD IS OVER some other way (its run was cancelled): the card it took the place of is in front
    again, its started run's as it was, or the plan that waited, at the card's next revision. With none, no card is."""
    row = front(session_id)
    if row is None or not same_waiting(row, seen):
        return
    was = (row.get("data") or {}).get("was")
    if not isinstance(was, dict):
        withdraw(session_id)
        return
    _write(session_id, was if was.get("state") == APPROVED
           else {**was, "id": row["id"], "revision": int(row.get("revision") or 1) + 1})
    push_changed(session_id)


def _planned(row: dict[str, Any]) -> dict[str, Any]:
    """The card that says what a started card's run builds: itself, or the one a repair's review took the place of."""
    was = (row.get("data") or {}).get("was") if row.get("kind") == "repair" else None
    return was if isinstance(was, dict) else row


def can_change(row: dict[str, Any] | None) -> bool:
    """Whether a started card can come back for the next run (again): a plan with its form. A study, a family, a version
    or a change is started from words again."""
    return bool(row) and row.get("state") == APPROVED and _planned(row).get("kind") == "plan" \
        and bool(_planned(row).get("form"))


def again(session_id: str, card_id: str, revision: int, part: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """THE NEXT RUN IS THIS CARD, CHANGED: its run is over (the caller holds the session's row and looked), and what it
    was started with waits as a new card, to be changed on the card and on the part before its own Proceed. `part`: the
    part as it is set now, with what the run put right on it. Nothing starts. OK (also when it is back already), OLD,
    NONE or LOCKED, with the card as it stands."""
    row = front(session_id)
    if row is None or row.get("state") == WITHDRAWN:
        return NONE, None
    if row.get("state") != APPROVED:
        return (OK if str(row.get("again_of") or "") == str(card_id) else OLD), row
    if str(row.get("id")) != str(card_id) or int(row.get("revision") or 0) != int(revision or 0):
        return OLD, row
    if not can_change(row):
        return LOCKED, row
    # (`at` stays the plan's own: a message since then that Opus never read is still not on it. The next run is a mesh of
    # its own, never the change to a delivered mesh the last one may have been)
    plan = _planned(row)
    row = {**{k: v for k, v in plan.items() if k not in OF_THE_RUN}, "id": f"c_{uuid.uuid4().hex[:12]}", "revision": 1,
           "state": WAITING, "again_of": str(card_id), "part": dict(part), "at": row.get("at"),
           "data": {k: v for k, v in (plan.get("data") or {}).items() if k != OF_DELIVERED}}
    if not _write(session_id, row):
        return BUSY, front(session_id)
    push_changed(session_id)
    logger.info("card rule: card %s is back as %s for the next run - session=%s", card_id, row["id"], session_id)
    return OK, row


def claim(session_id: str, card_id: str, revision: int) -> tuple[str, dict[str, Any] | None]:
    """ONE PRESS TAKES ONE REVISION, ONCE (the caller holds the session's row lock): OK - it is the card in front and
    is marked starting; AGAIN - this very revision was approved already (a second click, a lost answer); BUSY - a press is
    starting it now; OLD - the card has changed since; NONE - no card waits. With the card as it stands."""
    row = front(session_id)
    if row is None or row.get("state") == WITHDRAWN:
        return NONE, None
    mine = str(row.get("id")) == str(card_id) and int(row.get("revision") or 0) == int(revision or 0)
    if row.get("state") == APPROVED:
        return (AGAIN if mine else OLD), row
    if not mine:
        return OLD, row
    if row.get("state") == STARTING and time.time() - float(row.get("pressed_at") or 0.0) < STARTING_S:
        return BUSY, row
    row = {**row, "state": STARTING, "pressed_at": time.time()}
    return (OK, row) if _write(session_id, row) else (BUSY, row)


def started(session_id: str, card_id: str, what: dict[str, Any],
            record: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The pressed card's work has started: it is approved, with what it started ({"job_id"} or {"study_id"} ...) and
    what it said then (`record`: card_form.record_of)."""
    row = front(session_id)
    if row is None or str(row.get("id")) != str(card_id):
        return row
    row = {**row, "state": APPROVED, "approved_at": time.time(), "started": dict(what or {}),
           **({"record": record} if record else {})}
    _write(session_id, row)
    push_changed(session_id)
    return row


def not_started(session_id: str, card_id: str) -> None:
    """The press started nothing (refused, or it failed): the card waits again, as it was."""
    row = front(session_id)
    if row is not None and str(row.get("id")) == str(card_id) and row.get("state") == STARTING:
        _write(session_id, {**{k: v for k, v in row.items() if k != "pressed_at"}, "state": WAITING})


def shown(row: dict[str, Any] | None, *, missing: str = "", missing_row: str = "", note: str = "",
          changeable: bool = False, suggest: tuple[bool, str] = (False, "")) -> dict[str, Any] | None:
    """The card as the page draws it (contracts/workspace.LiveCard). None when there is none to show. `suggest`: whether
    the part check's findings suggest repairing first, and why. `note`: what the user should know before the press, which
    holds nothing back. `changeable`: its run is over, so it can come back for the next one (again). Its form (when it has one) carries the revision its
    `saved` values are at: the card's."""
    if row is None or row.get("state") == WITHDRAWN:
        return None
    from meshpipeline.application.card_form import page_form
    approved = row.get("state") == APPROVED
    record = (row.get("record") or {}) if approved else {}
    kept = repair_of(row)
    locked = REPAIR_LOCKED.get(str(row.get("kind")), "")
    suggested = bool(suggest[0]) and not locked
    repair = {"choice": DIRECT if locked else kept["choice"], "suggested": suggested,
              "why": locked or kept["why"] or (str(suggest[1]) if suggested else ""), "locked": bool(locked) or approved}
    return {"id": str(row.get("id")), "revision": int(row.get("revision") or 1), "kind": row.get("kind"),
            "ref": row.get("ref"), "title": str(row.get("title") or title(str(row.get("kind")))),
            "rows": list(record.get("rows") or row.get("rows") or []), "short": str(record.get("short") or ""),
            "state": APPROVED if approved else WAITING,
            "can_approve": not approved and not missing, "missing": "" if approved else missing,
            **({"missing_row": missing_row} if missing_row and not approved else {}), "button": BUTTON,
            "note": "" if approved or missing else note, "can_change": approved and changeable,
            "started": {"job_id": (row.get("started") or {}).get("job_id"),
                        "study_id": (row.get("started") or {}).get("study_id")} if approved else None,
            "repair": repair,
            **({"form": {**page_form(row["form"]), "revision": int(row.get("revision") or 1)}} if row.get("form") else {})}


def older_plan(row: dict[str, Any]) -> bool:
    """Whether a card of Opus's part holds a plan that is not Opus's as it is written now: one that could not be read, or
    one the older intake made for a part that has since become Opus's (a plan of Opus's always has its form)."""
    return bool(row.get("unread")) or (row.get("kind") == "plan" and not row.get("form"))


def said_to_opus(session_id: str) -> str:
    """THE CARD AS OPUS IS TOLD OF IT in every turn: what is on it as the user sees it (card_form.told_rows), whether it
    waits, and that only its button starts it. "" with no card."""
    from meshpipeline.application.card_form import told_rows
    row = front(session_id)
    if row is None or row.get("state") == WITHDRAWN:
        return ""
    name = f"“{row.get('title')}” (revision {row.get('revision')})"
    if row.get("state") == APPROVED:
        return f"THE CARD: {name} was approved with its Proceed button and has started. The next plan is a new card."
    rows = "; ".join(f"{a}: {b}" + (" (the user set this on the card)" if mine else "")
                     for a, b, mine in told_rows(row, session_id))
    if older_plan(row):
        return (f"THE CARD IN FRONT, not started: {name}{'. ' + rows if rows else ''}. It is from an older version and can't "
                "start as it is: make the plan again, as the user asked for it.")
    kept = repair_of(row)
    repair = "" if row.get("kind") in REPAIR_LOCKED else (
        " Repair: " + ("the CAD is repaired first" if kept["choice"] == REPAIR else "direct, the CAD is meshed as it is")
        + (f" ({kept['why']})" if kept["why"] else "") + "; the user changes it on the card, or in words through "
        "set_repair.")
    form = (" The user can change its settings, limits and files on the card and Save them: what they saved is set in "
            "your commands (source from card) and told to you as THE USER SAVED THE CARD - keep it unless they take it "
            "back.") if row.get("form") and row.get("kind") == "plan" else ""
    return (f"THE CARD IN FRONT, not started: {name}{'. ' + rows if rows else ''}.{repair}{form} It starts only when the user "
            "presses Proceed on it. If this message says go in words, change nothing and answer in one short line that "
            "Proceed on the card starts it - or, where you are told PROCEED IS CLOSED, what it waits for. If it changes what should be built, change the card, and keep in the new "
            "plan everything on it that the user has not taken back.")


def repair_fact(session_id: str) -> str:
    """THE GAPS FACT (Areen's run on shared dev, 20 Dec, job e20d1a11: a part with 238 gaps meshed directly cost an
    hour): when the part check found gaps, open edges or overlapping bodies and the card's repair choice is "Mesh
    directly" (the default a new card starts with too), Opus is told it as a fact, with what to say once. It blocks
    nothing; the user decides on the card. "" otherwise. Never raises."""
    try:
        from meshpipeline.application.card_press import repair_hint
        found, said = repair_hint(str(session_id))
        if not found:
            return ""
        row = front(str(session_id))
        if row is not None and row.get("state") in (WAITING, STARTING):
            if row.get("kind") in REPAIR_LOCKED or repair_of(row)["choice"] != DIRECT:
                return ""
            picked = "the card's repair choice is Mesh directly"
        else:
            picked = "a new card starts on Mesh directly"
    except Exception:  # noqa: BLE001 - nothing is said of it
        logger.info("card rule: the repair fact was not read - session=%s", session_id, exc_info=True)
        return ""
    return (f"GAPS IN THE CAD: {said} Now {picked} (the CAD meshed as it is). The mesher prepares tiny "
            "edges, faces lying on each other and bodies that overlap by itself: for those alone say nothing of repair. "
            "Gaps and open edges it cannot close: a build may be slow or fail because of them, and Repair CAD first is "
            "the safer choice; if you have not said so in this chat yet, say it once, plainly, in one line of your "
            "reply. It blocks nothing: the user decides on the card.")


# --------------------------------------------------------------------------------------- the user's own words
def _norm(text: Any) -> str:
    """The words as typed, for the quote check only: lower case, curly quotes made straight, runs of spaces made one.
    No word list and no pattern: Opus reads the meaning (the engineer rules' audit of 16 Dec)."""
    t = str(text or "").lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(t.split()).strip(".!?,;:\"' ")


# --------------------------------------------------------------------------------------- the part check opened again
#: the object Opus's "open the part check again" waits in until the API does it, after the turn's record is saved
PART_AGAIN = "part_again.json"
ASKED, DONE, FAILED = "asked", "done", "failed"


def _nobodys_turn(session: Any) -> bool:
    """Whether the turn running for this session is one nobody typed (application/chat_extras.unasked: the part read,
    a study round, a route set). Unknown is no."""
    try:
        from meshpipeline.application import chat_extras as CX
        sid = str(getattr(session, "session_id", "") or "")
        turn = CX.current(sid) if sid else None
        return turn is not None and CX.unasked(sid, turn.key) is not None
    except Exception:  # noqa: BLE001 - the words still decide
        logger.info("card rule: whose turn this is was not read", exc_info=True)
        return False


def quoted(session: Any, said: Any) -> str:
    """"" WHEN `said` IS IN A MESSAGE THE USER TYPED in this conversation, whichever turn it is now ("z is up" in the first
    message holds in the third, and in a turn nobody typed), else the refusal in words for Opus. Which of their words still
    hold is Opus's to judge. What the app wrote for a turn (the part read, a study round, a card's press) is never theirs."""
    from meshpipeline.application import study_lead as LEAD
    typed = [str(w) for w in (getattr(session, "s", None) or {}).get("said") or []]
    text = str(LEAD.turn_words(session)[0])
    if not _nobodys_turn(session):
        typed.append(text)
    s = _norm(said)
    if not s or not any(s in _norm(w) for w in typed if NOT_TYPED not in w and NOBODY_TYPED not in w):
        return "`said` must be the user's own words, from a message they typed in this chat"
    return ""


def ask_part_again(session_id: str, key: str, *, said: str, why: str) -> bool:
    """OPUS READ THAT A PART CHECK THAT DID NOT FINISH MUST RUN AGAIN (its reopen_part_check, once quoted() passed): kept for the turn
    `key`; the API opens it through the message authority when it collects that turn's reply."""
    return _write(session_id, {"key": str(key), "said": str(said), "why": str(why),
                               "state": ASKED, "at": time.time()}, PART_AGAIN)


def part_again(session_id: str, key: str | None = None) -> dict[str, Any] | None:
    """The part's last "open the part check again" (of turn `key` when given), None when there is none."""
    row = _read(session_id, PART_AGAIN)
    if not row or not row.get("key") or (key is not None and str(row.get("key")) != str(key)):
        return None
    return row


def part_again_settled(session_id: str, row: dict[str, Any], state: str, reply: str = "") -> None:
    _write(session_id, {**row, "state": state, "reply": reply, "settled_at": time.time()}, PART_AGAIN)


__all__ = ["AGAIN", "APPROVED", "BUSY", "BUTTON", "DIRECT", "FRONT", "KIND_WORDS", "LOCKED", "NOBODY_TYPED", "NONE",
           "NOT_TYPED", "OK",
           "OLD", "PRESS_ONLY", "REPAIR", "REPAIR_CHOICES", "REPAIR_GOAL", "REPAIR_LOCKED", "STARTING", "WAITING",
           "WITHDRAWN", "again", "ask_part_again", "can_change", "claim", "finger", "front", "hold_form", "hold_part", "is_starting",
           "not_started",
           "part_again", "part_again_settled",
           "push_changed", "put_back", "put_up", "quoted", "same_waiting", "repair_again", "repair_fact", "repair_of", "said_to_opus", "set_repair",
           "shown", "started", "title", "waiting", "withdraw"]
