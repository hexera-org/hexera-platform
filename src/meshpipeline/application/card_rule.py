# Responsibility: ONE LIVE CARD PER PART (Areen, 18 Dec): the card that says what will be built - Single mesh, Mesh
#   family, Study, Version, a change to a delivered mesh - its id and its revision, and the one way it is approved: its
#   own Proceed button.
# Owns: the part's card record (one small object beside the engineer's reply slot), the kind words every card's title
#   starts with, the claim a press makes on one revision of it, and the push of an older card it replaced.
# Boundaries: what goes on the card is Opus's choice (or the plan step's, on the older routes); code keeps the record and
#   its revisions. It reads no approval out of words: nothing the user types starts anything. It starts nothing itself
#   (application/card_press.py does, under contracts/start_gate). Never raises out of a read: an unreadable record is
#   no card. A study or family replaced before it started is stopped through the study engine (package 04).
#   The rules over one card record, its words and the card as the page draws it are application/card_rules.py's (pure,
#   imported back here); this module reads and keeps the record, pushes, and stops the studies it replaces.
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

import json
import logging
import time
import uuid
from typing import Any

from meshpipeline.application.card_rules import (  # noqa: F401 - imported back for callers
    AGAIN,
    APPROVED,
    ASKED,
    BUSY,
    BUTTON,
    DIRECT,
    DONE,
    FAILED,
    FRONT,
    KIND_WORDS,
    LOCKED,
    NOBODY_TYPED,
    NONE,
    NOT_TYPED,
    OF_DELIVERED,
    OK,
    OLD,
    PART_AGAIN,
    PRESS_ONLY,
    REPAIR,
    REPAIR_CHOICES,
    REPAIR_GOAL,
    REPAIR_LOCKED,
    STARTING,
    STARTING_S,
    WAITING,
    WITHDRAWN,
    _form_said,
    _norm,
    _same,
    again_asked,
    again_row,
    again_step,
    as_front,
    can_change,
    changed_push,
    claim_step,
    finger,
    gaps_fact,
    hold_form_row,
    hold_part_row,
    over_row,
    put_refresh,
    put_replaced,
    put_row,
    put_rows,
    put_same,
    repair_of,
    repair_set,
    replaced_push,
    said_of,
    said_refusal,
    shown,
    started_row,
    title,
    typed_out,
    unstarted,
    waits,
    withdrawn,
)

logger = logging.getLogger(__name__)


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
    got = as_front(session_id, _read(session_id, FRONT))
    if got is None:
        return None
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


def waiting(session_id: str, kind: str | None = None, ref: Any = None) -> bool:
    """Whether a card waits for its Proceed (this one, when `kind` is given)."""
    return waits(front(session_id), kind, ref)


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
    rows = put_rows(rows)
    mark = finger(kind, ref, card_title, rows, what)
    prev = front(sid)
    if put_same(prev, mark, repair):
        again = put_refresh(prev, turn, data)
        if again is not None:
            _write(sid, again)
        return []
    replaced = put_replaced(prev, kind, ref)
    for st in _waiting_studies(sid):
        k = "family" if st.get("kind") == "family" else "study"
        if _same({"kind": k, "ref": st.get("id")}, kind, ref):
            continue
        _retire(st)
        if not any(_same(r, k, st.get("id")) for r in replaced):
            replaced.append({"kind": k, "ref": st.get("id"), "title": title(k, st.get("name") or "")})
    row = put_row(prev, kind, ref, card_title, rows, mark, turn=turn, data=data, form=form, repair=repair, what=what,
                  now=time.time(), new_id=f"c_{uuid.uuid4().hex[:12]}", part=part)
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
    row = hold_part_row(front(str(session_id)), card_id, revision, part)
    if row is None or not _write(str(session_id), row):
        return False
    push_changed(str(session_id))
    return True


def hold_form(session_id: str, card_id: str, revision: int, form: dict[str, Any]) -> bool:
    """The waiting card holds this form at its next revision. False when the card is not the one read."""
    row = hold_form_row(front(str(session_id)), card_id, revision, form)
    if row is None or not _write(str(session_id), row):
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
        WR.emit_card(session_id, replaced_push(card))
    except Exception:  # noqa: BLE001 - the record already says which card is in front
        logger.warning("card rule: the Replaced push failed - session=%s", session_id, exc_info=True)


def push_changed(session_id: str) -> None:
    """The page watching this part is told its card changed: it reads the card again (GET /chat/card)."""
    try:
        from meshpipeline.contracts import chat_push
        row = front(session_id) or {}
        chat_push.publish_event(str(session_id), chat_push.LIVE_CARD, changed_push(row))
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
    taken = withdrawn(row)
    if taken is not None:
        _write(sid, taken)
        push_changed(sid)


def set_repair(session_id: str, card_id: str | None, revision: int | None, choice: str, *, why: str = "",
               by: str = "page") -> tuple[str, dict[str, Any] | None]:
    """THE CARD'S REPAIR CHOICE CHANGED (its own control on the page, or the user's words through Opus): the card waiting
    now takes it as its next revision, at once - no Opus turn. `card_id`/`revision` None: the card in front, whatever
    its revision (Opus's set_repair). The same choice again changes nothing. OK, OLD, NONE, BUSY or LOCKED, with the
    card as it stands."""
    if choice not in REPAIR_CHOICES:
        raise ValueError(f"the repair choice is {' or '.join(REPAIR_CHOICES)}, not {choice!r}")
    got, row, keep = repair_set(front(session_id), card_id, revision, choice, why=why, by=by, now=time.time())
    if not keep:
        return got, row
    if not _write(session_id, row):
        return BUSY, front(session_id)
    push_changed(session_id)
    logger.info("card rule: card %s revision %s repair is %s (%s) - session=%s", row["id"], row["revision"], choice, by,
                session_id)
    return OK, row


def repair_when_over(session_id: str, why: str) -> bool:
    """OPUS SENDS THE CAD TO REPAIR (fix_wall): kept on the started card, and carried out when its run ends (repair_again,
    by the job_end hook), so the card never changes under a run that is still going."""
    row = over_row(front(session_id), why)
    return row is not None and bool(_write(session_id, row))


def repair_again(session_id: str, why: str, *, job_id: str = "") -> dict[str, Any] | None:
    """A DIRECT RUN WHOSE CAD COULD NOT BE MESHED: its card comes back waiting, the same card as its next revision, with
    "repair" chosen and why. Nothing starts: its Proceed does. None when the card in front is no longer that run's."""
    row = again_row(front(session_id), why, job_id=job_id, now=time.time())
    if row is None or not _write(session_id, row):
        return None
    push_changed(session_id)
    logger.info("card rule: card %s is back as revision %s with repair chosen (%s) - session=%s", row["id"],
                row["revision"], why, session_id)
    return row


def again(session_id: str, card_id: str, revision: int, part: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """THE NEXT RUN IS THIS CARD, CHANGED: its run is over (the caller holds the session's row and looked), and what it
    was started with waits as a new card, to be changed on the card and on the part before its own Proceed. `part`: the
    part as it is set now, with what the run put right on it. Nothing starts. OK (also when it is back already), OLD,
    NONE or LOCKED, with the card as it stands."""
    got, row, keep = again_step(front(session_id), card_id, revision, part, f"c_{uuid.uuid4().hex[:12]}")
    if not keep:
        return got, row
    if not _write(session_id, row):
        return BUSY, front(session_id)
    push_changed(session_id)
    logger.info("card rule: card %s is back as %s for the next run - session=%s", card_id, row["id"], session_id)
    return OK, row


def claim(session_id: str, card_id: str, revision: int) -> tuple[str, dict[str, Any] | None]:
    """ONE PRESS TAKES ONE REVISION, ONCE (the caller holds the session's row lock): OK - it is the card in front and
    is marked starting; AGAIN - this very revision was approved already (a second click, a lost answer); BUSY - a press is
    starting it now; OLD - the card has changed since; NONE - no card waits. With the card as it stands."""
    got, row, keep = claim_step(front(session_id), card_id, revision, time.time())
    if not keep:
        return got, row
    return (OK, row) if _write(session_id, row) else (BUSY, row)


def started(session_id: str, card_id: str, what: dict[str, Any]) -> dict[str, Any] | None:
    """The pressed card's work has started: it is approved, with what it started ({"job_id"} or {"study_id"} ...)."""
    row, keep = started_row(front(session_id), card_id, what, time.time())
    if not keep:
        return row
    _write(session_id, row)
    push_changed(session_id)
    return row


def not_started(session_id: str, card_id: str) -> None:
    """The press started nothing (refused, or it failed): the card waits again, as it was."""
    row = unstarted(front(session_id), card_id)
    if row is not None:
        _write(session_id, row)


def said_to_opus(session_id: str) -> str:
    """THE CARD AS OPUS IS TOLD OF IT in every turn: what is on it, whether it waits, and that only its button starts
    it. "" with no card."""
    return said_of(front(session_id))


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
        return gaps_fact(found, said, front(str(session_id)))
    except Exception:  # noqa: BLE001 - nothing is said of it
        logger.info("card rule: the repair fact was not read - session=%s", session_id, exc_info=True)
        return ""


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
    if typed_out(text) or _nobodys_turn(session):
        return "this turn was not typed by the user"
    return said_refusal(text, said)


def ask_part_again(session_id: str, key: str, *, said: str, why: str) -> bool:
    """OPUS READ THAT A PART CHECK THAT DID NOT FINISH MUST RUN AGAIN (its reopen_part_check, once quoted() passed): kept for the turn
    `key`; the API opens it through the message authority when it collects that turn's reply."""
    return _write(session_id, {"key": str(key), "said": str(said), "why": str(why),
                               "state": ASKED, "at": time.time()}, PART_AGAIN)


def part_again(session_id: str, key: str | None = None) -> dict[str, Any] | None:
    """The part's last "open the part check again" (of turn `key` when given), None when there is none."""
    return again_asked(_read(session_id, PART_AGAIN), key)


def part_again_settled(session_id: str, row: dict[str, Any], state: str, reply: str = "") -> None:
    _write(session_id, {**row, "state": state, "reply": reply, "settled_at": time.time()}, PART_AGAIN)


__all__ = ["AGAIN", "APPROVED", "BUSY", "BUTTON", "DIRECT", "FRONT", "KIND_WORDS", "LOCKED", "NOBODY_TYPED", "NONE",
           "NOT_TYPED", "OK",
           "OLD", "PRESS_ONLY", "REPAIR", "REPAIR_CHOICES", "REPAIR_GOAL", "REPAIR_LOCKED", "STARTING", "WAITING",
           "WITHDRAWN", "again", "ask_part_again", "can_change", "claim", "finger", "front", "hold_form", "hold_part", "not_started",
           "part_again", "part_again_settled",
           "push_changed", "put_up", "quoted", "repair_again", "repair_fact", "repair_of", "said_to_opus", "set_repair",
           "shown", "started", "title", "waiting", "withdraw"]
