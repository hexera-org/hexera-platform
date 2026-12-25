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

import hashlib
import json
import logging
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

#: every card's title starts with its kind's words
KIND_WORDS = {"plan": "Single mesh", "family": "Mesh family", "study": "Study", "version": "Version",
              "change": "Change"}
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


def _read(session_id: str, name: str) -> dict[str, Any] | None:
    try:
        from meshpipeline.contracts.object_storage import get_object_store
        got = json.loads(get_object_store().get_bytes(object_key=_key(session_id, name)))
    except Exception:  # noqa: BLE001 - no record
        return None
    return got if isinstance(got, dict) else None


def front(session_id: str) -> dict[str, Any] | None:
    """The part's card record as today's card, whatever version kept it (application/card_older); None when there is none
    or it cannot be read."""
    from meshpipeline.application import card_older
    got = _read(session_id, FRONT)
    if not got or not isinstance(got.get("kind"), str):
        return None
    if not got.get("id"):
        # (a card put up before cards had an id, 18 Dec: it is this part's first one)
        got = {"id": "c_" + finger(session_id, got.get("kind"), got.get("ref"), got.get("at"))[:12], "revision": 1,
               "rows": [], **got}
    try:
        return card_older.card(got)
    except Exception:  # noqa: BLE001 - no card: the next plan puts one up
        logger.warning("card rule: the kept card was not read - session=%s", session_id, exc_info=True)
        return None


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
    if not row:
        return False
    return row.get("kind") == kind and str(row.get("ref") or "") == str(ref or "")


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
           part: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """WHAT WILL BE BUILT IS NOW THIS. The card that waits is changed in place: same id, the next revision; with none
    waiting (none yet, or the last was approved) a new card goes up. The same content again changes nothing. `what`: the
    mark of its content (finger), when its rows do not say all of it; `data`: what its press needs to start exactly
    this; `turn`: the reply that put it up; `repair`: the repair choice it carries (else the card's own as it was, and
    direct on a new card); `form`: the plan as a form (application/card_form), None for a card with none; `part`: the part
    that plan is for, as this revision holds it (application/card_part.part_of). Returns the older studies, families or versions it replaced."""
    sid = str(session_id)
    rows = [[str(x) for x in r] for r in rows or () if isinstance(r, list | tuple) and len(r) == 2]
    mark = finger(kind, ref, card_title, rows, what)
    prev = front(sid)
    live = prev is not None and prev.get("state") in (WAITING, WITHDRAWN)
    same_repair = repair is None or prev is None or repair_of(prev)["choice"] == repair_of({"repair": repair})["choice"]
    if prev is not None and prev.get("state") == WAITING and prev.get("finger") == mark and same_repair \
            and not prev.get("unread"):
        if turn and prev.get("turn") != turn or data is not None and prev.get("data") != data:
            _write(sid, {**prev, "turn": turn or prev.get("turn"), **({"data": data} if data is not None else {})})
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
    kept = prev if live else None                   # (live: prev is not None)
    row = {"id": kept["id"] if kept is not None else f"c_{uuid.uuid4().hex[:12]}",
           "revision": int(kept.get("revision") or 1) + 1 if kept is not None else 1,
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


def hold_part(session_id: str, card_id: str, revision: int, part: dict[str, Any]) -> bool:
    """THE PART MOVED ON UNDER THE CARD (Opus set another flow, a role was set, the check measured more): the waiting card
    holds it at its next revision, so a press is always of what is drawn. A card that held none yet (one from before the
    part was kept on it) takes it as it stands: nothing it showed changed. False when the card is not the one read."""
    row = front(str(session_id))
    if row is None or row.get("state") != WAITING or row.get("id") != card_id \
            or int(row.get("revision") or 0) != int(revision):
        return False
    if not _write(str(session_id), {**row, "part": part,
                                     "revision": int(revision) + (1 if (row.get("part") or {}).get("analysis") else 0)}):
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
OK, AGAIN, OLD, BUSY, NONE = "ok", "again", "old", "busy", "none"
#: what set_repair() found besides those: the card's repair is shown as text only
LOCKED = "locked"


def set_repair(session_id: str, card_id: str | None, revision: int | None, choice: str, *, why: str = "",
               by: str = "page") -> tuple[str, dict[str, Any] | None]:
    """THE CARD'S REPAIR CHOICE CHANGED (its own control on the page, or the user's words through Opus): the card waiting
    now takes it as its next revision, at once - no Opus turn. `card_id`/`revision` None: the card in front, whatever
    its revision (Opus's set_repair). The same choice again changes nothing. OK, OLD, NONE, BUSY or LOCKED, with the
    card as it stands."""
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
        return OLD, row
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
    row = {**{k: v for k, v in row.items() if k not in ("started", "approved_at", "pressed_at", "repair_next")}, "state": WAITING,
           "revision": int(row.get("revision") or 1) + 1, "at": time.time(),
           "repair": {"choice": REPAIR, "why": str(why or ""), "by": "run"}}
    if not _write(session_id, row):
        return None
    push_changed(session_id)
    logger.info("card rule: card %s is back as revision %s with repair chosen (%s) - session=%s", row["id"],
                row["revision"], why, session_id)
    return row


def can_change(row: dict[str, Any] | None) -> bool:
    """Whether a started card can come back for the next run (again): a plan with its form. A study, a family, a version
    or a change is started from words again."""
    if not row:
        return False
    return row.get("state") == APPROVED and row.get("kind") == "plan" and bool(row.get("form"))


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
    gone = ("started", "approved_at", "pressed_at", "repair_next")
    row = {**{k: v for k, v in row.items() if k not in gone}, "id": f"c_{uuid.uuid4().hex[:12]}", "revision": 1,
           "state": WAITING, "again_of": str(card_id), "part": dict(part),
           "data": {k: v for k, v in (row.get("data") or {}).items() if k != OF_DELIVERED}}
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


def started(session_id: str, card_id: str, what: dict[str, Any]) -> dict[str, Any] | None:
    """The pressed card's work has started: it is approved, with what it started ({"job_id"} or {"study_id"} ...)."""
    row = front(session_id)
    if row is None or str(row.get("id")) != str(card_id):
        return row
    row = {**row, "state": APPROVED, "approved_at": time.time(), "started": dict(what or {})}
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
    kept = repair_of(row)
    locked = REPAIR_LOCKED.get(str(row.get("kind")), "")
    suggested = bool(suggest[0]) and not locked
    repair = {"choice": DIRECT if locked else kept["choice"], "suggested": suggested,
              "why": locked or kept["why"] or (str(suggest[1]) if suggested else ""), "locked": bool(locked) or approved}
    return {"id": str(row.get("id")), "revision": int(row.get("revision") or 1), "kind": row.get("kind"),
            "ref": row.get("ref"), "title": str(row.get("title") or title(str(row.get("kind")))),
            "rows": list(row.get("rows") or []), "state": APPROVED if approved else WAITING,
            "can_approve": not approved and not missing, "missing": "" if approved else missing,
            **({"missing_row": missing_row} if missing_row and not approved else {}), "button": BUTTON,
            "note": "" if approved or missing else note, "can_change": approved and changeable,
            "started": {"job_id": (row.get("started") or {}).get("job_id"),
                        "study_id": (row.get("started") or {}).get("study_id")} if approved else None,
            "repair": repair,
            **({"form": {**page_form(row["form"]), "revision": int(row.get("revision") or 1)}} if row.get("form") else {})}


def said_to_opus(session_id: str) -> str:
    """THE CARD AS OPUS IS TOLD OF IT in every turn: what is on it, whether it waits, and that only its button starts
    it. "" with no card."""
    row = front(session_id)
    if row is None or row.get("state") == WITHDRAWN:
        return ""
    name = f"“{row.get('title')}” (revision {row.get('revision')})"
    if row.get("state") == APPROVED:
        return f"THE CARD: {name} was approved with its Proceed button and has started. The next plan is a new card."
    rows = "; ".join(f"{a}: {b}" for a, b in row.get("rows") or [])
    if row.get("unread"):
        return (f"THE CARD IN FRONT, not started: {name}{'. ' + rows if rows else ''}. It is from an older version and can't "
                "start as it is: make the plan again, as the user asked for it.")
    kept = repair_of(row)
    repair = "" if row.get("kind") in REPAIR_LOCKED else (
        " Repair: " + ("the CAD is repaired first" if kept["choice"] == REPAIR else "direct, the CAD is meshed as it is")
        + (f" ({kept['why']})" if kept["why"] else "") + "; the user changes it on the card, or in words through "
        "set_repair.")
    form = (" The user can change its settings, limits and files on the card and Save them: what they saved is set in "
            "your commands (source from card) and told to you as THE USER SAVED THE CARD - keep it unless they take it "
            "back." + _form_said(row["form"])) if row.get("form") and row.get("kind") == "plan" else ""
    return (f"THE CARD IN FRONT, not started: {name}{'. ' + rows if rows else ''}.{repair}{form} It starts only when the user "
            "presses Proceed on it. If this message says go in words, change nothing and answer in one short line that "
            "Proceed on the card starts it. If it changes what should be built, change the card, and keep in the new "
            "plan everything on it that the user has not taken back.")


def _form_said(form: dict[str, Any]) -> str:
    """The card's form as saved, in one line for Opus: its settings, limits and the files ticked."""
    def val(v: Any, unit: str) -> str:
        return f"{v} {unit}".strip() if not isinstance(v, bool) else ("on" if v else "off")
    rows = [f"{r.get('label')}{' on ' + str(r['place']) if r.get('place') and r.get('place') != 'Whole part' else ''}: "
            f"{val(r.get('value'), str(r.get('unit') or ''))}" for r in form.get("settings") or []]
    rows += [f"{lim.get('label')} {lim.get('op')} {val(lim.get('value'), str(lim.get('unit') or ''))}"
             for lim in form.get("limits") or []]
    rows += [f"{d.get('label')}: {d.get('says')}" for d in form.get("details") or []]
    files = [str(o.get("label")) for o in form.get("outputs") or [] if o.get("ticked")]
    if files:
        rows.append("files: " + ", ".join(files))
    return (" On the card as saved: " + "; ".join(rows) + ".") if rows else ""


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
    """"" WHEN `said` IS IN THE USER'S OWN MESSAGE OF THIS TURN, else the refusal in words for Opus. A turn nobody typed
    (its words are the app's: the part read, a study round, a route set) never has the user's words."""
    from meshpipeline.application import study_lead as LEAD
    text, _ctx = LEAD.turn_words(session)
    if NOT_TYPED in str(text) or NOBODY_TYPED in str(text) or not _norm(text) or _nobodys_turn(session):
        return "this turn was not typed by the user"
    s = _norm(said)
    if not s or s not in _norm(text):
        return "`said` must be the user's own words from this message"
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
           "WITHDRAWN", "again", "ask_part_again", "can_change", "claim", "finger", "front", "hold_form", "hold_part", "not_started",
           "part_again", "part_again_settled",
           "push_changed", "put_up", "quoted", "repair_again", "repair_fact", "repair_of", "said_to_opus", "set_repair",
           "shown", "started", "title", "waiting", "withdraw"]
