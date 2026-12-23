# Responsibility: THE CARD'S PROCEED (Areen, 18 Dec: "The chat will never go on to mesh unless u click the
#   approve/proceed button"): the live card as the page draws it, what it still lacks before it can be approved, and
#   the one press that starts exactly what it says - a single mesh, a family, a study, a version, a change to a delivered
#   mesh, or the run that waited for its repair to be reviewed.
# Owns: keeping the plan card in step with the plan on every route, the reasons a card cannot be approved yet, the press
#   (one revision, once, under the session's row lock) and what is said of it in the chat.
# Boundaries: it starts nothing by itself: each kind goes through its own service (agents/intake/approval for a plan,
#   study_lead for a study, version_service for a family or a version, the change path for a change, repair_review_run for
#   a reviewed repair), inside
#   contracts/start_gate's grant, which nothing else opens for a card. No HTTP here (api/v1/chat_card.py), and no reading
#   of words.
# Collaborates with: application/card_rule.py (the record), contracts/start_gate.py, agents/intake/message.py (the
#   plan armed for the press; the conversation), api/v1/chat_card.py and api/v1/chat.py.
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_rule as CR
from meshpipeline.contracts import start_gate as GATE
from meshpipeline.pipeline import opus_run as OR

logger = logging.getLogger(__name__)

#: WHAT KEEPS A CARD'S PROCEED CLOSED, in the page's words (the first of them is said beside the button)
RUN_GOING = "This part's mesh is still being made. Proceed opens when it ends."
STUDY_GOING = "The study “{name}” is still building. Proceed opens when it ends."
OPUS_ANSWERING = "Opus is still reading your last message. The card may change."
OPUS_CHECKING = "Opus is checking this plan against your part. Proceed opens in a moment."
#: a turn broke off with no answer: the card is older than what the user said, so it starts nothing
OPUS_MISSED = "Opus has not answered one of your messages, so the card may not have it. It goes to Opus with your next one."
#: the plan on it is from an older version that can't be read now (application/card_older)
OLDER_PLAN = "This plan is from an older version. Ask Opus in the chat to plan it again."
#: the same as Opus is told them, each with what it does about it (application/card_part.Held.opus)
OPUS_RUN_GOING = ("this part's mesh is still being made: a plan you give now waits on the card, and Proceed opens by itself "
                  "when that run ends")
OPUS_STUDY_GOING = ("the study “{name}” is still building: a plan you give now waits on the card, and Proceed opens by "
                    "itself when it ends")
OPUS_OLDER_PLAN = "the plan on the card is from an older version and can't start: make it again and give it as `plan`"
OPUS_READING = "the part is still being read: Proceed opens by itself as soon as its size and faces are known"
OPUS_UNIT = ("the file states no unit and the geometry check is not sure of it: say your best guess, with how long the part "
             "is in it, and ask the user which unit it is; set_unit takes their answer")
#: the user stopped Opus on it: the card may be older than what they last said. Said beside Proceed, which still starts it
OPUS_STOPPED = "You stopped Opus on your last message, so this card may not have it."
#: why a Save was not taken, in plain words
SAVE_WHILE_OPUS = "Opus is still answering. Save when it has, so its plan does not go over your changes."
SAVE_ROWS = "Some values can't work. They are said on their rows."
#: the kept routes: the chat sets it (the part has no unit box)
UNIT_FIRST = "The file's unit is not settled yet (mm, cm, m or inches). Tell Hexera in the chat which it is."
#: on Opus's part there is no unit box to use: Opus sets the unit from the chat (its set_unit)
UNIT_TO_OPUS = "The file's unit is not settled yet (mm, cm, m or inches): tell Opus in the chat which it is."
#: why a press was refused, in plain words; the card as it is now goes with each
OLD_CARD = "The card has changed since. This is the plan now: check it, then press Proceed."
#: this very card was started already: nothing on it changed, and it is not changed after its press
STARTED_CHANGE = "Its mesh was started from this card, so nothing was saved. Press Change on it to plan the next one."
STARTED_ASK = "It was started already, so nothing was saved. Tell Opus in the chat what the next one should be."
#: another press was starting it, and nothing came of it
TRY_AGAIN = "It did not start just now. Nothing is running. Press Proceed to try again."
NO_CARD = "There is no plan to start yet."
STILL_STARTING = "It is starting. Give it a moment."
NOT_STARTED = "It did not start: {why}. Nothing is running. Press Proceed to try again."
#: Proceed is off while the part is still being read
READING_FIRST = "The part is still being read. Proceed opens as soon as its size and faces are known."
#: why the repair choice was not changed, in plain words
REPAIR_FIXED = "This card's repair can't be changed: {why}"
#: THE PART CHECK'S FINDINGS THAT SUGGEST REPAIRING FIRST (the clean check's error codes, cad/edge_health), in words
_REPAIR_HINTS = (({"open_shell", "open_boundary"}, "open edges"), ({"loose_tolerance"}, "gaps"),
                 ({"bodies_overlap", "self_intersection"}, "overlapping bodies"))
#: how long a second press waits for the first one's start
BUSY_WAIT_S = 30.0
#: how long a press waits for a requirement typed at the plan step to be read before it starts (the run reads them too)
NOTES_WAIT_S = 12.0


class Refused(Exception):
    """The press started nothing, with the plain reason the user reads."""


@dataclass(frozen=True)
class Pressed:
    """What a press came to: `ok` with what it started, else the reason and the card as it is now."""
    ok: bool
    card: dict[str, Any] | None
    reply: str = ""
    job_id: str | None = None
    study_id: str | None = None
    change_of: str | None = None
    found: bool = True


@dataclass(frozen=True)
class _Ask:
    session_id: uuid.UUID
    owner_id: str
    organization_id: str
    plan: str
    session_repo: Any
    db_factory: Callable[[], Any]
    send_change: Callable[..., Awaitable[Any]] | None


# ------------------------------------------------------------------------------------------------ the card as it is
def _opus(session: Any) -> bool:
    """Opus owns this part (engineer_chat.owns): its card is Opus's, and the older routes' sync never touches it."""
    from meshpipeline.application import engineer_chat as EC
    return EC.owns(session)


def _plan_rows(session: Any) -> list[list[str]]:
    """The older routes' plan in a few rows (the shell route): the brief's own fields."""
    from meshpipeline.agents.intake import approval as ap
    from meshpipeline.contracts.engine_text import without_tool_names
    brief = ap.approved_card(session) or {}
    rows = [["Mesh", brief.get("mesh_as") or brief.get("label")], ["For", brief.get("purpose")],
            ["Mesher", brief.get("engine")], ["Detail", brief.get("mesh_fidelity")]]
    return [[k, without_tool_names(str(v)).replace("_", " ")] for k, v in rows if v]


def sync_plan(session: Any) -> None:
    """THE OLDER ROUTES' PLAN CARD FOLLOWS THEIR PLAN: the submission waiting for its approval is the card; a plan
    withdrawn takes its card back. (The engineer's own plan is put up as Opus writes it: engineer_chat.) Never raises."""
    from meshpipeline.agents.intake import approval as ap
    sid = str(session.id)
    try:
        a = (getattr(session, "intake_gate", None) or {}).get("approval") or {}
        row = CR.front(sid)
        if row is not None and row.get("state") == CR.STARTING \
                and time.time() - float(row.get("pressed_at") or 0.0) < CR.STARTING_S:
            return
        if not a.get("payload") or a.get("status") != ap.AWAITING or a.get(ap.PART_REOPENED):
            if row is not None and row.get("kind") == "plan" and row.get("state") in (CR.WAITING, CR.STARTING):
                CR.withdraw(sid)
            return
        notes = [str(n.get("text") or "") for n in getattr(session, "user_notes", None) or [] if isinstance(n, dict)]
        what = CR.finger(a.get("payload"), notes)
        if row is not None and row.get("last_plan") == what and (row.get("kind") != "plan"
                                                                  or row.get("state") == CR.APPROVED):
            return              # (that plan was replaced by the card in front, or its Proceed started it already)
        CR.put_up(sid, "plan", None, CR.title("plan"), rows=_plan_rows(session), what=what)
    except Exception:  # noqa: BLE001 - the card stays as it was
        logger.warning("card press: the plan's card was not brought up to date - session=%s", sid, exc_info=True)


async def _run_going(session: Any, db_factory: Callable[[], Any]) -> bool:
    if not getattr(session, "job_id", None):
        return False
    from meshpipeline.persistence.job_state import is_active
    from meshpipeline.persistence.repositories.job_repository import JobRepository
    async with db_factory() as db:
        job = await JobRepository().get_internal(db, session.job_id)
    raw = getattr(job, "status", None) if job is not None else None
    return bool(raw) and is_active(str(getattr(raw, "value", raw)))


def _opus_answering(session_id: str) -> bool:
    from meshpipeline.application import engineer_chat as EC
    return EC.busy(session_id)


def _unread(session_id: str, row: dict[str, Any]) -> str:
    """A message of the user's that Opus has not read yet, or never got to, in the page's words: no run starts from a card
    older than what the user said. "" when the card has it all."""
    from meshpipeline.application import engineer_chat as EC
    if EC.checking(session_id):
        return OPUS_CHECKING
    if _opus_answering(session_id):
        return OPUS_ANSWERING       # (what he typed last may change what is on the card, whatever its kind)
    return OPUS_MISSED if EC.missed(session_id) else ""


def _note(session_id: str, row: dict[str, Any] | None) -> str:
    """What the user should know before this card's Proceed starts it: they stopped Opus on a message sent since it was
    made (or saved). It holds nothing back - stopping may be just what they meant. "" with nothing to say."""
    from meshpipeline.application import engineer_chat as EC
    if row is None or row.get("state") != CR.WAITING:
        return ""
    return OPUS_STOPPED if EC.stopped_on(session_id) > float(row.get("at") or 0.0) else ""


async def held(session: Any, row: dict[str, Any] | None, *, db_factory: Callable[[], Any]) -> AsyncGenerator[CARD.Held, None]:
    """EVERY REASON THE CARD'S PROCEED IS CLOSED, the first one first; none when it is open. The one place that knows them:
    the page says the first beside the button, a press is refused with it, and Opus is told all of them (told_to_opus).
    Unknown facts hold nothing back: the press checks again under its lock."""
    if row is None or row.get("state") == CR.APPROVED:
        return
    sid, kind = str(session.id), row.get("kind")
    try:
        opus = await asyncio.to_thread(_opus, session)
        if opus and (unread := await asyncio.to_thread(_unread, sid, row)):
            yield CARD.Held("unread", unread)
        if row.get("unread") or (opus and CR.older_plan(row)):
            yield CARD.Held("older plan", OLDER_PLAN, OPUS_OLDER_PLAN)
        if kind in ("plan", "study", "family"):
            # (a study builds the part as it is set now, a plan as its card holds it)
            part = row.get("part") if kind == "plan" or not opus else await asyncio.to_thread(CARD.part_of, sid)
            async for got in _part_held(session, row.get("form") if kind == "plan" else None, part, opus):
                yield got
        if kind in ("plan", "change", "repair"):
            async for got in _work_held(session, db_factory):
                yield got
    except Exception:  # noqa: BLE001
        logger.warning("card press: what holds the card's Proceed was not read - session=%s", sid, exc_info=True)


async def _part_held(session: Any, form: dict[str, Any] | None, part: dict[str, Any] | None,
                     opus: bool) -> AsyncGenerator[CARD.Held, None]:
    """What the part itself holds back of any build of it: its reading, what it still lacks, its unit."""
    from meshpipeline.agents.intake import unit_clarification as uc
    # (the part is read from the upload on: what the card builds needs it read - 18 Dec)
    reading = await asyncio.to_thread(part_reading, str(session.id))
    # (its basics are enough: Areen, 23 Dec - what takes long on a big part is measured while the card is up)
    if reading is not None and reading["state"] == "running" and not reading["basics"]:
        yield CARD.Held("reading", READING_FIRST, OPUS_READING)
    for got in CARD.lacks(form, part):
        yield got
    if uc.needs_confirmation(session) and not CARD.assumed_unit(part):
        yield CARD.Held("unit", UNIT_TO_OPUS, OPUS_UNIT, row=CARD.UNIT, on_row=CARD.SET_UNIT) if opus \
            else CARD.Held("unit", UNIT_FIRST)


async def _work_held(session: Any, db_factory: Callable[[], Any]) -> AsyncGenerator[CARD.Held, None]:
    """The work going on this part, which one more run waits for."""
    if await _run_going(session, db_factory):
        yield CARD.Held("run", RUN_GOING, OPUS_RUN_GOING)
    from meshpipeline.application import study_lead as LEAD
    going = await asyncio.to_thread(LEAD.running_study, str(session.id))
    if going:
        yield CARD.Held("study", STUDY_GOING.format(name=going), OPUS_STUDY_GOING.format(name=going))


async def _first_held(session: Any, row: dict[str, Any] | None, db_factory: Callable[[], Any]) -> CARD.Held | None:
    async with aclosing(held(session, row, db_factory=db_factory)) as every:
        async for got in every:
            return got
    return None


async def missing(session: Any, row: dict[str, Any] | None, *, db_factory: Callable[[], Any]) -> str:
    """The first reason Proceed is closed, in the page's words; "" when it is open."""
    got = await _first_held(session, row, db_factory)
    return got.says if got is not None else ""


async def told_to_opus(session_id: str) -> list[CARD.Held]:
    """WHAT KEEPS PROCEED CLOSED, AS OPUS IS TOLD IT in the turn it plans or answers in (engineer/ws_tools/proceed_closed):
    of the card in front when one waits, and always what the part and its work hold back of any plan, so that the reply
    that puts the first card up says it too. Nothing about the turn itself."""
    from meshpipeline.application.engineer_followup import _own_db
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    async with _own_db() as db:
        session = await SessionRepository().get_internal(db, uuid.UUID(str(session_id)))
    if session is None or not await asyncio.to_thread(_opus, session):
        return []
    row = await asyncio.to_thread(CR.front, str(session_id))
    part = await asyncio.to_thread(CARD.part_of, str(session_id))
    if row is not None and row.get("state") == CR.WAITING:
        found = [h async for h in held(session, {**row, "part": part}, db_factory=_own_db)]
    else:
        found = [h async for h in _part_held(session, None, part, True)]
        found += [h async for h in _work_held(session, _own_db)]
    return [h for h in found if h.opus]


def repair_hint(session_id: str) -> tuple[bool, str]:
    """WHETHER THE PART CHECK SUGGESTS REPAIRING FIRST: it found open edges, gaps or overlapping bodies. (False, "") when
    it found none or cannot be read. Never raises."""
    try:
        from meshpipeline.application.fea_check import problem_codes
        from meshpipeline.application.geometry_check import read_check
        stored = read_check(str(session_id)) or {}
        # the check's own problems, as the stage counts them: an assembly's parts passing into each other are its
        # joins, not "overlapping bodies" to repair (fea_check.assembly_codes - one truth with the panel)
        codes = problem_codes((stored.get("facts") or {}) if isinstance(stored, dict) else {})
    except Exception:  # noqa: BLE001 - no suggestion
        logger.info("card press: the part check's findings were not read - session=%s", session_id, exc_info=True)
        return False, ""
    found = [words for keys, words in _REPAIR_HINTS if codes & keys]
    if not found:
        return False, ""
    said = found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1]
    return True, f"The part check found {said}."


#: the reading marker's states (application/engineer_part, preread.json) as the page is told them
_READING_STATE = {"queued": "running", "reading": "running", "waits_check": "running", "lost": "running",
                  "done": "done", "failed": "failed"}


def _reading_marker(session_id: str) -> dict[str, Any] | None:
    """The marker the part's one reading keeps beside it (application/engineer_part: preread.json), as stored."""
    import json

    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    store, key = get_object_store(), engineer_chat_key(str(session_id), "preread.json")
    if not store.exists(object_key=key):
        return None
    got = json.loads(store.get_bytes(object_key=key))
    return got if isinstance(got, dict) else None


#: how long after the reading ended the page waits for the turn it woke before it is told there is none
WAKE_WAIT_S = 30.0


def _store_json(key: str) -> dict[str, Any] | None:
    import json

    from meshpipeline.contracts.object_storage import get_object_store
    store = get_object_store()
    if not store.exists(object_key=key):
        return None
    got = json.loads(store.get_bytes(object_key=key))
    return got if isinstance(got, dict) else None


def _woken(session_id: str, m: dict[str, Any], now: float) -> tuple[bool, str | None]:
    """THE TURN THE READING'S END WOKE (engineer_part._wake -> engineer_chat.wake_reading): (known, its key).
    Not known yet while the part was asked about during this reading and no turn is kept since it ended - for at most
    WAKE_WAIT_S; known with None when nobody asked or none came."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.artifact_keys import engineer_chat_key
    since = float(m.get("since") or 0.0)
    wake = _store_json(engineer_chat_key(session_id, EC.WAKE)) or {}
    if wake and float(wake.get("at") or 0.0) >= since:
        return True, (str(wake["key"]) if wake.get("key") else None)
    asked = _store_json(engineer_chat_key(session_id, "preread-asked.json")) or {}
    if not asked or asked.get("sha") != m.get("sha"):
        return True, None
    ended = since + float(m.get("seconds") or 0.0)
    return now - ended > WAKE_WAIT_S, None


def part_reading(session_id: str, *, now: float | None = None) -> dict[str, Any] | None:
    """WHERE THE PART'S READING STANDS, for the page (GET /chat/card): {"state": "running" | "done" | "failed", "why",
    "seconds", "basics", "waiting", "step", "reply_key"} - seconds since it began while it runs, how long it took once done;
    basics: what the CAD itself says is read, and Proceed waits for nothing more; waiting: what is not measured yet, in plain
    words; step: what is being done now. reply_key: the engineer_reply key of the turn it woke - with its basics as soon as
    that is known, else given in the same answer that first says done or failed (it stays "running" the moment until that turn
    is known) and kept after, None with no such turn. None when no reading was begun (no upload yet, or nobody else can read
    it). Never raises."""
    from meshpipeline.application.engineer_part import read_again_if_lost
    try:
        m = _reading_marker(str(session_id))
        m = read_again_if_lost(str(session_id), m) if m else m       # (its worker may have gone away)
    except Exception:  # noqa: BLE001 - not known now; the page asks again
        logger.info("card press: the part's reading was not looked up - session=%s", session_id, exc_info=True)
        return None
    state = _READING_STATE.get(str((m or {}).get("state") or ""))
    if state is None:
        return None
    since, basics = float(m.get("since") or 0.0), bool(m.get("basics"))
    now = now if now is not None else time.time()
    key = None
    if (state != "running" or basics) and not m.get("stopped"):       # (stopped by the user: no turn is woken)
        try:
            known, key = _woken(str(session_id), m, now)
        except Exception:  # noqa: BLE001 - the reply shows after a reload
            logger.info("card press: the wake turn was not looked up - session=%s", session_id, exc_info=True)
            known, key = True, None
        if not known:
            state = "running"
    if state == "running":
        seconds = round(max(0.0, now - since), 1) if since else None
    else:
        seconds = round(float(m["seconds"]), 1) if isinstance(m.get("seconds"), (int, float)) else None
    return {"state": state, "why": str(m.get("why") or "") if state == "failed" else "", "seconds": seconds, "basics": basics,
            "waiting": [str(w) for w in m.get("waiting") or []] if basics else [],
            "step": str(m.get("step") or "") if state == "running" else "", "reply_key": key}


async def _row(session: Any, db_factory: Callable[[], Any]) -> dict[str, Any] | None:
    """The part's card, brought up to date with what it is about: the part as it is set, or a repair review's answers."""
    row = await _part_row(session)
    if row is None or row.get("kind") != "repair" or row.get("state") != CR.WAITING:
        return row
    from meshpipeline.application import repair_review_run as REVIEW
    return await REVIEW.as_answered(str(session.id), row, db_factory)


async def _part_row(session: Any) -> dict[str, Any] | None:
    from meshpipeline.application import card_form as CF
    if not await asyncio.to_thread(_opus, session):
        await asyncio.to_thread(OR.never_on_opus, "the older routes' plan-card sync (card_press.sync_plan)", session)
        await asyncio.to_thread(sync_plan, session)
        return await asyncio.to_thread(CR.front, str(session.id))
    await asyncio.to_thread(CARD.settle_record, session)
    row = await asyncio.to_thread(CR.front, str(session.id))
    if row is None or row.get("kind") != "plan" or row.get("state") != CR.WAITING:
        return row
    if (row.get("form") or {}).get("commands", ()) is None:
        # A CARD FROM BEFORE IT HELD EVERY COMMAND OF ITS PLAN: the run is given them all, so they are taken onto it, once
        from meshpipeline.application import engineer_chat as EC
        kept = await asyncio.to_thread(EC.plan_record, str(session.id))
        if kept is not None and await asyncio.to_thread(CR.hold_form, str(session.id), str(row["id"]),
                                                        int(row.get("revision") or 0), CF.with_commands(row["form"], *kept)):
            row = await asyncio.to_thread(CR.front, str(session.id))
            if row is None:
                return None
    # THE CARD HOLDS THE PART IT IS FOR: what is set for it moved on since this revision (Opus set another flow or a role,
    # the check measured more), so the card is its next revision, with the part as it is now
    part = await asyncio.to_thread(CARD.part_of, str(session.id))
    if part != row.get("part") and await asyncio.to_thread(CR.hold_part, str(session.id), str(row["id"]),
                                                           int(row.get("revision") or 0), part):
        row = await asyncio.to_thread(CR.front, str(session.id))
    return row


async def current(session: Any, *, db_factory: Callable[[], Any]) -> dict[str, Any] | None:
    """THE PART'S LIVE CARD as the page draws it at any moment (contracts/workspace.LiveCard), None with none."""
    if session is None or not getattr(session, "id", None):
        return None
    row = await _row(session, db_factory)
    hint = await asyncio.to_thread(repair_hint, str(session.id)) if row is not None else (False, "")
    due, there = await _first_held(session, row, db_factory), ""
    lacks = due.says if due is not None else ""
    if row is not None and row.get("kind") == "plan":
        if not await asyncio.to_thread(_opus, session):
            # (Opus's card holds what it took from the words; notes left on the session are an older route's)
            row = {**row, "rows": [*(row.get("rows") or []),
                                   *await asyncio.to_thread(said_rows, session, row.get("rows"))]}
        live = await _live_rows(session, row)
        if live:
            from meshpipeline.application import card_form as CF
            row["form"] = CF.with_live(row["form"], live)
            # WHAT IS MISSING IS SET ON THE CARD ITSELF when it has the row for it
            if due is not None and due.row and any(r["key"] == due.row and r.get("editable") for r in live):
                lacks, there = due.on_row or due.says, due.row
    elif row is not None and row.get("kind") in ("study", "family") and (row.get("form") or {}).get("settings"):
        # (what every mesh of it has: the part and the flow are read as they are set now, as its builds read them)
        from meshpipeline.application import card_builds as BUILDS
        row = {**row, "form": BUILDS.page(row["form"], await _live_rows(session, row))}
    opus = await asyncio.to_thread(_opus, session)
    note = await asyncio.to_thread(_note, str(session.id), row) if opus else ""
    if not note and opus and row is not None and row.get("kind") == "plan" and row.get("state") == CR.WAITING:
        note = CARD.tight(row.get("form"), (row.get("part") or {}).get("stage") or {})
    changeable = opus and CR.can_change(row) and not await _run_going(session, db_factory)
    return CR.shown(row, missing=lacks, missing_row=there, note=note, changeable=changeable, suggest=hint)


async def _live_rows(session: Any, row: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The part's rows and the flow's defaults beside the plan's own (application/card_part), on Opus's card of a plan, or
    of a study or family (which builds the part as it is set now)."""
    if row is None or row.get("kind") not in ("plan", "study", "family") or not row.get("form") \
            or not await asyncio.to_thread(_opus, session):
        return []
    part = row.get("part") if row["kind"] == "plan" else await asyncio.to_thread(CARD.part_of, str(session.id))
    return await asyncio.to_thread(CARD.live_rows, session, row["form"], part)


#: the part's unit, in words
_UNIT_WORDS = {"mm": "millimetres", "cm": "centimetres", "m": "metres", "in": "inches"}


def _norm(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


def said_rows(session: Any, rows: list) -> list[list[str]]:
    """WHAT THE USER GAVE THAT A KEPT ROUTE'S PLAN CARD SHOWS AS WELL (18 Dec: the card is the only place the list shows): each note
    they typed, under the faces it was picked with, and the part's unit - the rows the card does not have already (a
    row of Opus's that quotes a note's words is that note). Never raises."""
    out: list[list[str]] = []
    try:
        from meshpipeline.contracts import user_notes as un
        have = [_norm(v) for _k, v in rows or [] if v]
        for n in un.clean(getattr(session, "user_notes", None) or []):
            text = str(n.get("text") or "").strip()
            if not text or n.get("source") not in (un.SOURCE_CHAT, un.SOURCE_CONSOLE) or un.system_written(text):
                continue
            if any(h and (h in _norm(text) or _norm(text) in h) for h in have):
                continue
            faces = [str(f.get("label") or f.get("name") or "") for f in n.get("faces") or [] if isinstance(f, dict)]
            label = ", ".join(dict.fromkeys(f for f in faces if f)) or "Your note"
            out.append([label[:1].upper() + label[1:], text[:200]])
        from meshpipeline.application.engineer_part import bound_unit
        unit = (bound_unit(str(session.id)) or {}).get("unit") if getattr(session, "geometry_interpretation_id", None) \
            else None
        if unit and not any(str(k).lower() == "unit" for k, _v in rows or []):
            out.append(["Unit", _UNIT_WORDS.get(str(unit), str(unit))])
    except Exception:  # noqa: BLE001 - the card's own rows stand
        logger.info("card press: the user's notes were not read for the card - session=%s", getattr(session, "id", ""),
                    exc_info=True)
    return out


async def choose_repair(session_id: uuid.UUID, owner_id: str, card_id: str, revision: int, choice: str, *,
                        organization_id: str = "", session_repo: Any, db_factory: Callable[[], Any]) -> Pressed:
    """THE CARD'S REPAIR CHOICE, from its own control: taken at once as the card's next revision (no Opus turn), on the
    revision the user saw. An older revision, a card that started, or one whose repair is text only, is refused in
    plain words with the card as it is now."""
    async def held() -> Any:
        async with db_factory() as db:
            return await session_repo.get_for_owner(db, session_id, owner_id, organization_id=organization_id)

    session = await held()
    if session is None:
        return Pressed(False, None, found=False)
    await _row(session, db_factory)
    from meshpipeline.agents.intake import message as msg
    got, row = await msg.under_session_lock(
        session_id, lambda: CR.set_repair(str(session_id), str(card_id), int(revision), str(choice)),
        session_repo=session_repo, db_factory=db_factory)
    card = await current(await held(), db_factory=db_factory)
    if got == CR.OK:
        return Pressed(True, card)
    why = {CR.NONE: NO_CARD, CR.OLD: OLD_CARD, CR.BUSY: STILL_STARTING, CR.AGAIN: _was_started(card)}.get(
        got, REPAIR_FIXED.format(why=CR.REPAIR_LOCKED.get(str((row or {}).get("kind")), "").rstrip(".").lower()))
    return Pressed(False, card, reply=why)


def _was_started(card: dict[str, Any] | None) -> str:
    """What a change to a card that was started is told: how the next mesh is planned (its Change, when it has one)."""
    return STARTED_CHANGE if (card or {}).get("can_change") else STARTED_ASK


@dataclass(frozen=True)
class Saved:
    """What a Save came to: `ok` with the card as it is now (its next revision); else the plain reason, the rows whose
    values can't work ([{"op", "id", "why"}]) and the card as it is now."""
    ok: bool
    card: dict[str, Any] | None
    reply: str = ""
    rows: list[dict[str, Any]] | None = None
    found: bool = True


#: a Save that changed the flow or the unit, when Opus could not be asked for the new plan
NOT_REPLANNED = "It is saved, but Opus could not be asked for the new plan just now. Say anything in the chat to get it."
PART_NOT_KEPT = "The part's settings could not be saved just now. Nothing changed. Save again."


async def _record_unit(session: Any, unit: str, *, session_repo: Any, db_factory: Callable[[], Any]) -> str:
    """The unit on the card as the user's own word, through the intake authority. "" when recorded, else the reason."""
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.application.unit_change import WHERE_CARD
    from meshpipeline.contracts.geometry_units import LengthUnit
    got = await msg.engineer_unit_change(session.id, LengthUnit(unit), session_repo=session_repo, db_factory=db_factory,
                                         where=WHERE_CARD)
    return str(got.get("refused") or "")


async def _save_part(session: Any, ops: list[dict[str, Any]], said: str, *, session_repo: Any,
                     db_factory: Callable[[], Any]) -> str:
    """THE PART'S ROWS OF A SAVE, checked already: the unit through the intake authority (the sizes are read again in
    it), the rest on the plan's one record (application/plan_record). "" when kept, else the plain reason, with nothing
    changed."""
    from meshpipeline.agents.intake import message as msg
    sid, edits = str(session.id), CARD.stage_edits(ops)
    if edits.get("unit"):
        return await _record_unit(session, edits["unit"], session_repo=session_repo, db_factory=db_factory)
    if not await asyncio.to_thread(CARD.set_on_record, sid, edits, said):
        return PART_NOT_KEPT
    if edits.get("flow"):
        await msg.keep_route_set(session.id, {}, session_repo=session_repo, db_factory=db_factory)
    return ""


async def _replan(session: Any, owner_id: str, said: str) -> bool:
    """THE PLAN WAS FOR THE PART AS IT WAS: Opus plans again on the same card, in a turn nobody typed. Proceed waits for
    that plan (missing: Opus is answering, then card_part.lacks)."""
    from meshpipeline.application import engineer_chat as EC
    return bool(await asyncio.to_thread(EC.ask, session, owner_id=str(owner_id), kind=CARD.REPLAN_KIND,
                                        text=CARD.REPLAN_TEXT.format(said=said)))


async def _check_again(session: Any, owner_id: str, change: dict[str, Any] | None) -> None:
    """THE USER'S OWN NUMBER CAN BE THE ONE THAT DOES NOT FIT (22 Dec): Opus looks at the saved card against the part. It
    says something only when something does not fit, and what they saved stays theirs."""
    from meshpipeline.application import engineer_chat as EC
    said = (change or {}).get("said") or []
    if [op for op in (change or {}).get("ops") or [] if op.get("op") != "tick_output"]:
        await asyncio.to_thread(EC.check_again, session, owner_id, "; ".join(said) if isinstance(said, list) else str(said))


async def save_card(session_id: uuid.UUID, owner_id: str, card_id: str, revision: int, ops: Any, *,
                    organization_id: str = "", session_repo: Any, db_factory: Callable[[], Any]) -> Saved:
    """THE CARD'S SAVE (Areen's feedback 2, 21 Dec): the user's edits, checked row by row, written as the same card at
    its next revision (application/card_form.save); the part's own rows go on the plan's one record (_save_part). It adds
    nothing to the chat - no message is stored, and Opus reads what changed as context on its next turn - and it starts
    no mesh. Only a change of the flow or the unit asks Opus: the plan was for another part, so it makes a new one. An
    older revision, a started card, a Save while Opus is answering, or values that can't work are refused in plain words
    with the card as it is now (the values' words on their own rows)."""
    from meshpipeline.application import card_form as CF

    async def held() -> Any:
        async with db_factory() as db:
            return await session_repo.get_for_owner(db, session_id, owner_id, organization_id=organization_id)

    session = await held()
    if session is None:
        return Saved(False, None, found=False)
    row = await _row(session, db_factory)

    async def refused(why: str, rows: list[dict[str, Any]] | None = None) -> Saved:
        return Saved(False, await current(await held(), db_factory=db_factory), reply=why, rows=rows)
    if row is not None and _is(row, card_id, revision):
        if row.get("kind") in ("plan", "change") and await _run_going(session, db_factory):
            return await refused(RUN_GOING)
        if await asyncio.to_thread(_opus, session) and await asyncio.to_thread(_opus_answering, str(session_id)):
            # (the turn going now ends by putting its plan on the card: it would go over the Save)
            return await refused(SAVE_WHILE_OPUS)
    from meshpipeline.agents.intake import message as msg
    live = await _live_rows(session, row)
    # (a new unit reads every length again: nothing is held against the old one)
    size = {} if any(isinstance(op, dict) and op.get("key") == CARD.UNIT for op in ops if isinstance(ops, list)) \
        else await asyncio.to_thread(CARD.part_size, str(session_id), ((row or {}).get("part") or {}).get("stage") or {})
    part, said = [], ""
    if _is(row, card_id, revision) and row is not None and row.get("state") == CR.WAITING \
            and any(CARD.is_part(op) for op in (ops if isinstance(ops, list) else [])):
        try:
            # (every row is checked before any of them is kept)
            _form, words, checked = CF.edit_form(CF.with_live(row["form"], live), ops, kind="plan", part=size)
        except CF.RowErrors as exc:
            return await refused(SAVE_ROWS, exc.rows)
        except CF.EditError as exc:
            return await refused(str(exc))
        part = [op for op in checked if CARD.is_part(op)]
        said = "; ".join(w for op, w in zip(checked, words, strict=True) if CARD.is_part(op))
        if len(part) > 1 and any(op["key"] == CARD.UNIT for op in part):
            return await refused(SAVE_ROWS, [{"op": i, "id": CF.setting_id(op["key"], op.get("where")),
                                              "why": CARD.UNIT_ALONE} for i, op in enumerate(checked)
                                             if CARD.is_part(op) and op["key"] != CARD.UNIT])
        why = await _save_part(session, part, said, session_repo=session_repo, db_factory=db_factory)
        if why:
            return await refused(why)
    holds = await asyncio.to_thread(CARD.part_of, str(session_id)) if part else None
    got, row, _change, why = await msg.under_session_lock(
        session_id, lambda: CF.save(str(session_id), str(card_id), int(revision), ops, live=live, part=size, holds=holds),
        session_repo=session_repo, db_factory=db_factory)
    if got == CR.OK:
        if any(op["key"] == CARD.UNIT for op in part):
            await asyncio.to_thread(CR.withdraw, str(session_id))       # (every length on it was the other unit's)
        if any(op["key"] in (CARD.UNIT, CARD.FLOW) for op in part) \
                and not await _replan(await held(), owner_id, said):
            return await refused(NOT_REPLANNED)
        if not any(op["key"] in (CARD.UNIT, CARD.FLOW) for op in part) and (row or {}).get("kind") in ("plan", "change") \
                and await asyncio.to_thread(_opus, session):
            await _check_again(await held(), owner_id, _change)
        return Saved(True, await current(await held(), db_factory=db_factory))
    if isinstance(why, list):
        return await refused(SAVE_ROWS, why)
    if got == CR.AGAIN:
        card = await current(await held(), db_factory=db_factory)
        return Saved(False, card, reply=_was_started(card))
    return await refused(why or {CR.NONE: NO_CARD, CR.OLD: OLD_CARD, CR.BUSY: STILL_STARTING}[got])


# ------------------------------------------------------------------------------------------------------ the press
def _is(row: dict[str, Any] | None, card_id: str, revision: int) -> bool:
    return row is not None and str(row.get("id")) == str(card_id) and int(row.get("revision") or 0) == int(revision)


async def change_again(session_id: uuid.UUID, owner_id: str, card_id: str, revision: int, *, organization_id: str = "",
                       session_repo: Any, db_factory: Callable[[], Any]) -> Pressed:
    """A STARTED CARD'S "CHANGE", once its run is over: the same plan waits again as a new card, with the part as it is
    set now, so its rows and the openings on the part are changed for the next run as they were for the first
    (application/card_rule.again). Nothing starts and nothing joins the chat."""
    async def held() -> Any:
        async with db_factory() as db:
            return await session_repo.get_for_owner(db, session_id, owner_id, organization_id=organization_id)

    session = await held()
    if session is None:
        return Pressed(False, None, found=False)
    sid = str(session_id)
    if not await asyncio.to_thread(_opus, session):
        return Pressed(False, await current(session, db_factory=db_factory), reply=NO_CARD)
    from meshpipeline.agents.intake import message as msg
    part = await asyncio.to_thread(CARD.part_of, sid)

    def back() -> tuple[str, Any] | None:
        got, row = CR.again(sid, str(card_id), int(revision), part)
        return (got, row) if got == CR.OK else None
    over, got = await msg.after_the_run(session_id, owner_id, back, session_repo=session_repo, db_factory=db_factory)
    card = await current(await held(), db_factory=db_factory)
    return Pressed(got is not None, card, reply="" if got is not None else OLD_CARD if over else RUN_GOING)


async def press(session_id: uuid.UUID, owner_id: str, card_id: str, revision: int, *, organization_id: str = "",
                plan: str = "", noted: bool = False, session_repo: Any, db_factory: Callable[[], Any],
                send_change: Callable[..., Awaitable[Any]] | None = None) -> Pressed:
    """THE USER PRESSED PROCEED on this card, at this revision. What the card says is started, once. An older revision
    starts nothing: the reason and the card as it is now come back. The same press again answers what it started.
    `noted`: the card on screen carried its note (_note); a press that never saw it starts nothing, and says it."""
    ask = _Ask(session_id, str(owner_id), str(organization_id or ""), plan, session_repo, db_factory, send_change)

    async def held() -> Any:
        async with db_factory() as db:
            return await session_repo.get_for_owner(db, session_id, owner_id, organization_id=organization_id)

    async def refused(why: str) -> Pressed:
        return Pressed(False, await current(await held(), db_factory=db_factory), reply=why)

    session = await held()
    if session is None:
        return Pressed(False, None, found=False)
    row = await _row(session, db_factory)
    if _is(row, card_id, revision):
        lacks = await missing(session, row, db_factory=db_factory)
        if lacks:
            return await refused(lacks)
        note = "" if noted or not await asyncio.to_thread(_opus, session) else await asyncio.to_thread(
            _note, str(session_id), row)
        if note:
            return await refused(note)
    from meshpipeline.agents.intake import message as msg
    got, row = await msg.under_session_lock(session_id, lambda: CR.claim(str(session_id), str(card_id), int(revision)),
                                            session_repo=session_repo, db_factory=db_factory)
    t0 = time.monotonic()
    while got == CR.BUSY and time.monotonic() - t0 < BUSY_WAIT_S:
        await asyncio.sleep(0.5)
        row = await asyncio.to_thread(CR.front, str(session_id))
        if row is None or row.get("state") != CR.STARTING:
            if _is(row, card_id, revision) and (row or {}).get("state") == CR.WAITING:
                return await refused(TRY_AGAIN)
            got = CR.AGAIN if _is(row, card_id, revision) and (row or {}).get("state") == CR.APPROVED else CR.OLD
    if got == CR.AGAIN:
        return _answer(row or {}, (row or {}).get("started") or {})
    if got != CR.OK or row is None:
        return await refused({CR.NONE: NO_CARD, CR.OLD: OLD_CARD}.get(got, STILL_STARTING))
    try:
        # (a message sent while this press waited for its turn is not on the card either)
        unread = await asyncio.to_thread(_unread, str(session_id), row) if await asyncio.to_thread(_opus, session) else ""
        if unread:
            raise Refused(unread)
        from meshpipeline.application import card_form as CF
        # (what it said, with the part's own rows as they were on screen: the conversation keeps it)
        record = CF.record_of(row, CF.with_live(row.get("form") or {}, await _live_rows(session, row))) \
            if row.get("kind") == "plan" and row.get("form") else None
        await _take_assumed_unit(ask, session, row)
        with GATE.pressed(GATE.CARD, session_id=str(session_id), card_id=str(card_id), revision=int(revision),
                          kind=str(row.get("kind")), ref=str(row.get("ref") or "")):
            what = await _STARTS[str(row.get("kind"))](ask, session, row)
    except Refused as exc:
        await asyncio.to_thread(CR.not_started, str(session_id), str(card_id))
        logger.info("card press: not started (%s) - session=%s", exc, session_id)
        return await refused(str(exc))
    except Exception as exc:  # noqa: BLE001 - said plainly: nothing runs, the card waits again
        await asyncio.to_thread(CR.not_started, str(session_id), str(card_id))
        logger.exception("card press: card %s revision %s did not start - session=%s", card_id, revision, session_id)
        # (a service's own plain refusal carries its words: the credits, the limits, a mesh no longer kept)
        why = str(getattr(exc, "detail", "") or "") or "something went wrong on our side"
        return await refused(NOT_STARTED.format(why=why.rstrip(".")))
    row = await asyncio.to_thread(CR.started, str(session_id), str(card_id), what, record) or row
    logger.info("card press: card %s revision %s (%s) started %s - session=%s", card_id, revision, row.get("kind"),
                {k: v for k, v in what.items() if k != "reply"}, session_id)
    return _answer(row, what)


def _answer(row: dict[str, Any], what: dict[str, Any]) -> Pressed:
    return Pressed(True, CR.shown(row), reply=str(what.get("reply") or ""), job_id=what.get("job_id"),
                   study_id=what.get("study_id"), change_of=what.get("change_of"))


async def _say(ask: _Ask, line: str, *, job_id: str = "", also: dict[str, Any] | None = None) -> None:
    """What the press started, kept in the conversation as the reply alone (with the run's id when one started). The
    press itself is no words of the user's: it is recorded on the card (card_rule.started), never written as a user
    turn (lead decision 1, wave 8: no fake "Proceed" user message). What has started stands whatever happens here."""
    from meshpipeline.agents.intake import message as msg
    try:
        await msg.keep_change_request(ask.session_id, ask.owner_id, said="", reply=line, job_id=job_id, also=also,
                                      session_repo=ask.session_repo, db_factory=ask.db_factory)
    except Exception:  # noqa: BLE001
        logger.warning("card press: the press was not kept in the chat - session=%s", ask.session_id, exc_info=True)


# ------------------------------------------------------------------------------------------- what each kind starts
async def _read_notes_first(session: Any, owner_id: str) -> None:
    """A requirement typed at the plan step is read for the plan before its run starts, a few seconds at most (the run
    reads every word itself as well). Never raises."""
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.application import part_matches as PM
    try:
        if msg.typed_at_plan(session) \
                and await asyncio.to_thread(lambda: PM.before_run(session, owner_id=owner_id)) == "read":
            t0 = time.monotonic()
            while time.monotonic() - t0 < NOTES_WAIT_S:
                view = await asyncio.to_thread(lambda: PM.view(session, owner_id=owner_id))
                if not isinstance(view, dict) or view.get("status") != "reading":
                    break
                await asyncio.sleep(0.25)
    except Exception:  # noqa: BLE001 - the run reads the notes itself
        logger.warning("card press: the notes were not read first - session=%s", session.id, exc_info=True)
    # NOTE-spec2: the user's words kept for the run, which reads them into the model at its start
    got = await asyncio.to_thread(SPEC.mark_for_run, session, owner_id=owner_id)
    logger.info("card press: words for the run %s - session=%s", got or "none to read", session.id)


async def _take_assumed_unit(ask: _Ask, session: Any, row: dict[str, Any]) -> None:
    """THE UNIT THE CARD HAD AS ASSUMED IS THE USER'S ONCE THEY PRESS IT, with the part's length in it in front of them:
    recorded before anything starts, so what is built and every later card read the file in it."""
    from meshpipeline.agents.intake import unit_clarification as uc
    if row.get("kind") not in ("plan", "study", "family") or not uc.needs_confirmation(session) \
            or not await asyncio.to_thread(_opus, session):
        return
    part = row.get("part") if row["kind"] == "plan" else await asyncio.to_thread(CARD.part_of, str(ask.session_id))
    unit = CARD.assumed_unit(part)
    if not unit:
        raise Refused(UNIT_TO_OPUS)
    why = await _record_unit(session, unit, session_repo=ask.session_repo, db_factory=ask.db_factory)
    if why:
        raise Refused(NOT_STARTED.format(why=why.rstrip(".")))


async def _start_plan(ask: _Ask, session: Any, row: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.agents.intake import approval as ap
    from meshpipeline.agents.intake import message as msg
    run = None
    if await asyncio.to_thread(_opus, session):
        # OPUS'S PLAN RUNS FROM THIS REVISION OF THE CARD ALONE: its flow, its openings, its far field - never from what an
        # earlier plan, run or part check left (22 Dec: an old run's openings failed a flow around the part twice)
        try:
            run = await asyncio.to_thread(CARD.run_of, row.get("form"), row.get("part") or {})
        except ValueError as exc:
            raise Refused(NOT_STARTED.format(why=str(exc))) from exc
    why, held = await msg.arm_for_press(ask.session_id, ask.owner_id, organization_id=ask.organization_id,
                                        session_repo=ask.session_repo, db_factory=ask.db_factory, plan=run)
    if why or held is None:
        raise Refused(why or NO_CARD)
    if not await asyncio.to_thread(_opus, held):
        # (an engineer session's words are Opus's: it read every one of them in the conversation)
        from meshpipeline.pipeline import opus_run as OR
        await asyncio.to_thread(OR.never_on_opus, "the notes read at the press (card_press._read_notes_first)", held)
        await _read_notes_first(held, ask.owner_id)
    # PROCEED SENDS WHAT THE CARD SHOWS (18 Dec): its repair choice is the run's; the form's older choice never wins
    chosen = CR.REPAIR_GOAL[CR.repair_of(row)["choice"]]
    try:
        got = await ap.confirm_pending_approval(held, ask.session_repo, ask.owner_id, ask.session_id, logger=logger,
                                                organization_id=ask.organization_id, card_repair=chosen)
    except ap.ApprovalTransactionError as exc:
        got = exc.outcome
        if got.status is ap.ConfirmStatus.dispatch_failed and got.job_id:
            logger.exception("card press: the run did not start - session=%s job=%s", ask.session_id, got.job_id)
            raise Refused(await msg.offer_again_after_failed_start(
                ask.session_id, ask.owner_id, session_repo=ask.session_repo, db_factory=ask.db_factory)) from exc
    if not got.ok or not got.job_id:
        raise Refused(got.message)
    # A CHANGE TO THE DELIVERED MESH (19 Dec: change_of came back null): the run it changes is the one the session held
    # before this press - the page holds that mesh as "being changed"
    of = str(getattr(session, "job_id", None) or "")
    changes = bool((row.get("data") or {}).get(CR.OF_DELIVERED)) and of and of != str(got.job_id)
    return {"reply": got.message, "job_id": str(got.job_id), **({"change_of": of} if changes else {})}


async def _start_study(ask: _Ask, session: Any, row: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import study_lead as LEAD
    try:
        got = await asyncio.to_thread(LEAD.start_first_round, str(ask.session_id), str(row.get("ref") or ""))
    except LEAD.Refused as exc:
        raise Refused(NOT_STARTED.format(why=str(exc).rstrip("."))) from exc
    n = len(got.get("builds") or [])
    # (a plain notice, no first person: Opus is woken after the round and writes then - application/study_lead)
    line = (f"The study has started: {n} build{'' if n == 1 else 's'} at once. Opus reports on "
            f"{'it' if n == 1 else 'them'} in the chat when this round is done.")
    await _say(ask, line)
    return {"reply": line, "study_id": str(row.get("ref"))}


async def _start_family(ask: _Ask, session: Any, row: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import version_service as VS
    try:
        got = await VS.start_family(str(ask.session_id), str(row.get("ref") or ""))
    except VS.VersionError as exc:
        raise Refused(NOT_STARTED.format(why=str(exc).rstrip("."))) from exc
    n = len(got["started"])
    line = (f"The mesh family has started: {n} meshes at once. They are shown side by side when they are done."
            if not got.get("added") else
            f"Building {n} more mesh{'es' if n > 1 else ''} in the family. {'They are' if n > 1 else 'It is'} "
            "shown with the others when done.")
    await _say(ask, line)
    return {"reply": line, "study_id": str(row.get("ref"))}


async def _start_version(ask: _Ask, session: Any, row: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import version_service as VS
    try:
        v = await VS.make(str(ask.session_id), str(row.get("ref") or ""))
    except VS.VersionError as exc:
        raise Refused(f"It was not saved: {str(exc).rstrip('.')}. Press Proceed to try again.") from exc
    line = f"Saved {v['name']} v{v['number']}. It is in the Versions window."
    await _say(ask, line)
    return {"reply": line}


async def _start_change(ask: _Ask, session: Any, row: dict[str, Any]) -> dict[str, Any]:
    """A change to a delivered mesh: marks and words sent on it (the change path's own: on Opus's part a turn of Opus's,
    api/v1/simulation._to_opus), or what was sent while its run was going (engineer_followup) - on a part Opus owns now
    those go to Opus too (_change_to_opus), and only on a kept route does the press start the change run."""
    data = dict(row.get("data") or {})
    of_job = str(data.get("of_job") or "")
    if data.get("body") is not None:
        if ask.send_change is None:
            raise Refused(NO_CARD)
        out = await ask.send_change(uuid.UUID(of_job), data["body"], owner_id=ask.owner_id, plan=ask.plan,
                                    organization_id=ask.organization_id)
        return {"reply": out.reply, "job_id": str(out.job_id) if out.job_id else None, "change_of": of_job}
    from meshpipeline.application import engineer_followup as FU
    notes = list(data.get("notes") or [])
    if await asyncio.to_thread(_opus, session):
        return await _change_to_opus(ask, session, of_job, notes)
    await asyncio.to_thread(OR.never_on_opus, "the kept change run at the press (card_press._start_change)", session)
    try:
        async with ask.db_factory() as db:
            job = await FU._job(db, of_job)
            if job is None or str(job.owner_id) != ask.owner_id:
                raise ValueError("the mesh it changes is no longer kept")
            new = await FU.start_change(db, job, notes)
    except ValueError as exc:
        raise Refused(NOT_STARTED.format(why=str(exc).rstrip("."))) from exc
    line = FU.CHANGING + FU.quoted(notes) + "."
    await _say(ask, line, job_id=new, also={"change_of": of_job})
    return {"reply": line, "job_id": new, "change_of": of_job}


#: AN OLDER CHANGE CARD PRESSED ON A PART THAT IS OPUS'S NOW (re-audit #2 application R8): the turn nobody typed that
#: hands its messages to Opus - nothing is started by the press; Opus's own card does it
CHANGE_PRESSED_KIND = "change card pressed"
CHANGE_PRESSED_TEXT = ("[Nobody typed this. The user pressed Proceed on a change card put up before this part was yours. "
                       "It held these messages they sent: {said}. Read them now. Where they ask for a change, plan it on "
                       "the mesh last delivered, set it and state the plan: your plan is the part's card, and only its "
                       "Proceed builds it - never say it has started. One or two short sentences.]")
#: what the user reads at that press (a plain notice: Opus's own reply follows in the chat)
CHANGE_TO_OPUS = "Sent to Opus: {said}. Its plan for the change goes on the card; nothing has started yet."
#: ... when Opus could not be asked, even twice: nothing started, and the card waits again
CHANGE_NOT_ASKED = ("Opus isn't answering right now, so the change you sent was not read and nothing has started. "
                    "Press Proceed again to send it.")


async def _change_to_opus(ask: _Ask, session: Any, of_job: str, notes: list[dict[str, Any]]) -> dict[str, Any]:
    """The older change card's messages, on a part Opus owns now: a turn of Opus's, asked twice when it could not be
    queued (never a change run started by code with a fixed line). No run starts, so the answer names none."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.application import engineer_followup as FU
    said = FU.quoted(notes) or "(no words)"
    text = CHANGE_PRESSED_TEXT.format(said=said)
    key = ""
    for _ in range(2):
        key = await asyncio.to_thread(lambda: EC.ask(session, owner_id=ask.owner_id, kind=CHANGE_PRESSED_KIND,
                                                     text=text))
        if key:
            break
    if not key:
        logger.warning("card press: Opus could not be asked about the change card's messages - session=%s",
                       ask.session_id)
        raise Refused(CHANGE_NOT_ASKED)
    line = CHANGE_TO_OPUS.format(said=said)
    await _say(ask, line)
    logger.info("card press: the change card's messages went to Opus (turn %s, of job %s) - session=%s", key, of_job,
                ask.session_id)
    return {"reply": line}


async def _start_repair(ask: _Ask, session: Any, row: dict[str, Any]) -> dict[str, Any]:
    """THE RUN THAT WAITED FOR ITS REPAIR'S REVIEW goes on, with the answers on this card. It is the same run: it is in the
    conversation already, so nothing is said."""
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.application import repair_review_run as REVIEW
    try:
        job_id = await REVIEW.resume_reviewed(row, ask.owner_id, organization_id=ask.organization_id, changed=OLD_CARD,
                                              db_factory=ask.db_factory)
    except REVIEW.Refused as exc:
        raise Refused(str(exc)) from exc
    try:
        # (the conversation's run is this one again: a message sent while it waited had let it go)
        await msg.point_at_run(ask.session_id, job_id, session_repo=ask.session_repo, db_factory=ask.db_factory)
    except Exception:  # noqa: BLE001 - the run goes on whatever happens here
        logger.warning("card press: the conversation was not pointed at its run - session=%s", ask.session_id, exc_info=True)
    return {"job_id": job_id}


_STARTS: dict[str, Callable[[_Ask, Any, dict[str, Any]], Awaitable[dict[str, Any]]]] = {
    "plan": _start_plan, "study": _start_study, "family": _start_family, "version": _start_version,
    "change": _start_change, "repair": _start_repair}

__all__ = ["NO_CARD", "OLD_CARD", "SAVE_ROWS", "SAVE_WHILE_OPUS", "Saved", "held", "save_card", "told_to_opus", "READING_FIRST", "Pressed", "REPAIR_FIXED", "Refused", "choose_repair", "current", "missing", "press",
           "part_reading", "repair_hint", "said_rows", "sync_plan"]
