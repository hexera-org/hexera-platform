# Responsibility: The AI mesh engineer owns an FEA solid conversation (addendum 1, sections 2 and 4): every message at
#   the plan step and after a run is answered by the engineer itself, from the job record, in a talk turn on the
#   geometry worker - the plan as targets, questions from the record, a change's before -> target numbers. The
#   plan stays offered after each answer; only the card's Proceed builds it - words never start a mesh.
# Owns: which sessions the engineer answers (applies), each message's own reply slot (reply/<key>.json) and the
#   conversation's latest pointer (owed.json) under the session, the worker's line of turns (turns.json), the one
#   continuation once the part is read, and the talk turn itself (run_talk, the worker's step).
# Boundaries: no word reading here - the words go to the engineer verbatim; the record is engineer/record.py's. The
#   API only queues the turn and hands the reply back (api/v1/chat.py); the worker never touches the database.
# Collaborates with: engineer/session.py (talk), engineer/record.py, engines/fea_engineer.py (the run's side),
#   agents/intake/approval.py (the plan offered again), runtime/composition.py (the queue).
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import shutil
import tempfile
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

OWED = "owed.json"
#: A TURN HAS NO CLOCK (Areen, 22 Dec: only silence or Stop ends anything). It waits for Opus as long as that takes; one in
#: which nothing at all moves (no step, no text, no wait it said) for as long as a mesher may stay silent
#: (engineer/routes/base.STALL_S) is stopped and asked again from the start.
QUIET_S = 20 * 60.0
#: how often a turn being answered leaves its sign of life (DOING), and how old the last one is when its process is gone. A
#: lost machine's turn is queued again long before that (adapters/pipeline_execution/lost_talk).
BEAT_S = 30.0
OVERDUE_S = 600.0
#: THE PART HAS BEEN READ (18 Dec; 20 Dec, Areen: Opus goes on by itself with ONE message): the kind and the words of
#: the turn nobody typed that gives Opus the part, when a message was answered while it was still being read
#: (_continue). Opus has the whole record, so it answers whatever was sent meanwhile in the same message.
PART_READ_KIND = "part read"
PART_READ_TEXT = ("[Nobody typed this, and the user does not see it. The part has now been read, as far as it is given "
                  "here: what is named as not measured yet follows by itself. Write ONE message: "
                  "the plan, with its card put up (or the plan you gave brought up to date on the card), that also "
                  "answers anything the user said meanwhile that is still open. Repeat nothing they were already "
                  "told, and never mention this note or any message they did not write.]")
PART_NOT_READ_TEXT = ("[Nobody typed this, and the user does not see it. The part could not be read; they were told it "
                      "was being read. Tell them in one plain sentence, say what you can still do from the geometry "
                      "check's facts or what file would work, and answer anything they sent since that is still "
                      "open. Never mention this note or any message they did not write.]")
#: THE PLAN IS MADE ON THE PART'S BASICS (Areen, 23 Dec: the card opens as soon as they are there), and what took longer to
#: measure has come since: Opus holds the card that waits against it, and says something only when it no longer holds.
#: Proceed never waits for this turn.
FACTS_KIND = "part facts"
FACTS_TEXT = ("[Nobody typed this, and the user does not see it. The card is up, and what was not measured yet when you made "
              "its plan has been measured since: it is given with the part now. Look at THE PLAN AGAINST THE PART as it is "
              "now. When the card still holds, call reply with an empty message: they see nothing and the card stands. When "
              "a measured fact makes something on it impossible or false, say so in one or two short sentences - what, where "
              "and why. A number of your own you set to one that works, say what you chose, and give the plan. What the user "
              "set or saved stays as they set it: tell them what will happen and the value you would take instead. Never "
              "mention this note.]")
#: NO MESSAGE OF THE USER'S IS LOST (Areen, 22 Dec). Said when a turn broke off with no answer: its words stay with its slot,
#: the next turn takes them in (unanswered), and Proceed waits until then (card_press.OPUS_MISSED). Plain notices of the
#: code's, never in Opus's first person (wave 4 decision 2)
NO_ANSWER = "Opus did not get to answer this. Your message is kept and goes to Opus with your next one."
#: the same before any plan was given: there is nothing to press Proceed on
NO_PLAN_YET = ("Opus did not get to answer this, so there is no plan yet. Your message is kept and goes to Opus with your next "
               "one.")
#: ...on a message sent during a run, which the run has: its Opus reads it there
RUN_HAS_IT = "Opus did not get to answer this now. The run has your message and Opus reads it there."
#: ...and when not even the message could be kept
NOT_SENT = "This did not reach Opus. Please send it again."
#: a message that never got its own turn, answered in the next one's
ANSWERED_WITH = "Answered with your next message."
#: WHILE OPUS CAN'T BE REACHED: the one line under the message, and the one when it answers again
OPUS_AWAY = "Opus can't be reached right now. Your message waits and is answered when Opus is back."
OPUS_AWAY_UNASKED = "Opus can't be reached right now. It goes on by itself when it is back."
OPUS_BACK = "Opus answers again."
#: while what Opus set can't be stored: nothing of it is shown before it is
SAVING = "What Opus set can't be saved right now. It is tried until it is."
#: told to Opus with a message that comes after ones that had no answer
EARLIER_SAID = "What they wrote before this had no answer yet: {quotes}. Answer all of it in this reply."
#: the engineer's first turn at the plan step, when the conversation has no talk yet: told to Opus as a fact of a turn
#: nobody typed (the `pressed` slot), never as the user's words (wave 12 decision 1)
FIRST_ASK = "[The user just set up this job. Their words so far are above. Reply with your plan, as targets.]"


def unworded(images: list | None, picks: list | None) -> str:
    """What a turn with no typed words is, told to Opus as a fact of the turn (never kept as the user's words): the
    pictures or picked faces they sent with no words, else the first turn at the plan step (FIRST_ASK)."""
    sent = ([f"{len(images)} picture{'s' if len(images) != 1 else ''}"] if images else []) + \
        (["faces they picked"] if any(p.get("picked_as") != "" for p in picks or []) else []) + \
        (["places they clicked"] if any(p.get("picked_as") == "" for p in picks or []) else [])
    if sent:
        return f"[The user sent {' and '.join(sent)} with no words. Look at what they sent and answer it.]"
    return FIRST_ASK


# --------------------------------------------------------------------------------------------------- which session
def owns(session) -> bool:
    """OPUS OWNS THIS PART (19 Dec): THE ONE CHECK every call site that chooses between Opus and an older route reads.
    True from the upload on: at the plan step or after it (applies), before it (early_route), and on a part whose check
    was opened again after a run - FEA (a solid, a thin sheet, a mix, a 2D model: engineer/mesh_as, one setting of the
    plan) and a flow round or through a part, from CAD or a triangle file. False only before an upload, and for a file
    Opus has no path for (_generic_upload). No word table reads the user's words, and nothing the part check settled
    counts against it. The runs' twin is pipeline/opus_run.owns (the same answer from the payload).
    (Two checks, each call site reading one, let the older routes' card sync take Opus's card back before the plan
    step, 19 Dec.) Never raises: UNKNOWN IS OPUS'S PART once there is an upload (wave 5 decision 2, re-audit 4
    end_to_end R2 - as geometry_check.read_opus_stage, upload.upload_greeting and final_result already decide it), so no
    word rule reads the user's words on a part whose owner could not be read; before any upload the older intake
    still answers (_unknown_owner)."""
    try:
        if applies(session) or early_route(session) is not None:
            return True
        ref = getattr(session, "geometry_source", None)
        return ref is not None and _generic_upload(ref) and (solid_path(session) or cfd_path(session))
    except Exception:  # noqa: BLE001
        mine = _unknown_owner(session)
        logger.warning("engineer chat: whether Opus owns the part was not read - taken as %s - session=%s",
                       "Opus's" if mine else "no part yet", getattr(session, "id", ""), exc_info=True)
        return mine


def _unknown_owner(session) -> bool:
    """WHO OWNS A PART WHOSE OWNERSHIP COULD NOT BE READ (wave 5 decision 2): Opus, once the session has an upload -
    unless the file itself is one Opus has no path for (a whole thermal model). No upload yet: the older intake (False).
    Never raises."""
    try:
        ref = getattr(session, "geometry_source", None)
        if ref is None:
            return session is not None and bool(getattr(session, "geometry_source_id", None))
        return _generic_upload(ref)
    except Exception:  # noqa: BLE001 - an upload whose row cannot be read: Opus's
        return True


def applies(session) -> bool:
    """THE PLAN-STEP HALF OF owns: whether Opus answers a message as the plan step's (or a run's) - read only where
    the step matters (who answers a turn), never to choose between Opus and an older route. An FEA
    session at the plan step or after a run, faces named with a role or not (engines/fea_engineer). And every CFD
    session at the same steps - round a body or through a part, CAD or a triangle file (engines/cfd_engineer)."""
    if not (solid_path(session) or cfd_path(session)):
        return False
    approval = (getattr(session, "intake_gate", None) or {}).get("approval") or {}
    # no plan yet: the intake's questions still run. The same once the part check was opened again after the plan (the
    # analysis or the openings changed): the old plan's route is over, and the part check speaks until the new plan
    return bool(approval.get("payload")) and not approval.get("part_reopened")


def route_read(session) -> tuple[str, Any]:
    """WHAT THE PART IS MESHED FOR, as purpose_map.opus_route says it: the plan's one record (application/plan_record) once
    Opus or a Save of the card set it; else what a session from before that record carries on its messages."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application import purpose_map as pm
    to = PLAN.analysis(PLAN.read(getattr(session, "id", None)))
    return pm.set_route_of(to) if to else pm.opus_route(list(getattr(session, "messages", None) or []))


def _route_state(session) -> dict:
    """The purpose and dimensionality the part is on: the record's once it is set (Opus meshes solids and 3D flows), else
    the session's own columns, as its last plan wrote them."""
    from meshpipeline.application import plan_record as PLAN
    purpose = PLAN.RUN_PURPOSE.get(PLAN.analysis(PLAN.read(getattr(session, "id", None))))
    if purpose:
        return {"purpose": purpose, "dimensionality": "3D"}
    return {"purpose": getattr(session, "purpose", None) or "", "dimensionality": getattr(session, "dimensionality", None) or ""}


def solid_path(session) -> bool:
    """An FEA part, from the part check on (solid, thin sheet, mix or 2D: what it is meshed as is Opus's plan's to say),
    with the faces the user named with a role or without (engines/fea_engineer.named_said). What the panel and the stage
    say on this path is Opus's to say - no rule estimate or rule verdict beside it (live run 1, 15 Dec)."""
    if session is None or not getattr(session, "id", None):
        return False
    from meshpipeline.engines import fea_driver as FD
    state = {**_route_state(session),
             "intake_patches": list(getattr(session, "intake_patches", None) or [])}
    return FD.applies(state)


def cfd_path(session) -> bool:
    """The AI mesh engineer's CFD: flow round a body or through a part, from CAD or from a triangle file (STL, OBJ,
    GLB, 3DM) - the sessions engines/cfd_engineer meshes. An ECXML thermal model keeps its own pipeline."""
    if session is None or not getattr(session, "id", None):
        return False
    from meshpipeline.engines import cfd_engineer as CE
    return CE.applies(_route_state(session)) \
        and CE.engineer_upload(getattr(session, "geometry_source", None))


def on_record(session) -> bool:
    """What the part is meshed for is on the plan's one record (application/plan_record)."""
    from meshpipeline.application import plan_record as PLAN
    return bool(PLAN.analysis(PLAN.read(getattr(session, "id", None))))


def flow_through(session) -> bool:
    """The flow goes through the part: as it is set (route_read), else as the session's last plan was. Never raises."""
    if session is None:
        return False
    try:
        from meshpipeline.application import purpose_map as pm
        _kind, reading = route_read(session)
        if reading.route:
            return reading.route == pm.ROUTE_FLOW and reading.topology == "internal"
        from meshpipeline.engines import cfd_engineer as CE
        return CE.internal_flow({"purpose": getattr(session, "purpose", None) or ""})
    except Exception:  # noqa: BLE001 - unknown: round a body, as before
        return False


def flow_of(session) -> dict:
    """What the talk's route needs of a flow through the part: its kind and its openings - the ones set for it
    (application/card_part.patches_of), else a session's from before the plan's record; {} for anything else."""
    if session is None or not flow_through(session):
        return {}
    from meshpipeline.application import plan_record as PLAN
    if PLAN.flow(PLAN.read(getattr(session, "id", None))) == "internal":
        return flow_set(str(session.id)) or {}
    return {"flow_topology": "internal", "intake_patches": [
        dict(p) for p in getattr(session, "intake_patches", None) or [] if isinstance(p, dict)]}


def flow_set(session_id: str) -> dict | None:
    """flow_of, from the plan's record alone: None round a body, on FEA, or with nothing set."""
    from meshpipeline.application import card_part as CARD
    from meshpipeline.application import plan_record as PLAN
    if PLAN.flow(PLAN.read(session_id)) != "internal":
        return None
    return {"flow_topology": "internal", "intake_patches": CARD.patches_of(CARD.stage_of(session_id))}


def purpose_of(session) -> str:
    """The engineer's job on this session: "cfd" on a CFD session (or, before the plan step, when Opus set a flow),
    else "fea"."""
    try:
        early = early_route(session)
    except Exception:  # noqa: BLE001 - unknown: the session's own route, as before
        early = None
    if early is not None:
        return "cfd" if early == EARLY_CFD else "fea"
    return "cfd" if cfd_path(session) else "fea"


# --------------------------------------------------------------------------------- Opus from the upload on (18 Dec)
#: what the mesh is for on a session before its plan step, as Opus set it (set_route): an FEA solid, a flow round or
#: through the part, or nothing set yet (Opus reads the words, sets the route, or asks what the mesh is for)
EARLY_FEA, EARLY_CFD, EARLY_UNSAID = "fea", "cfd", ""
#: beside the record: the route the last turn was asked on, read by the turn itself (engineer/ws_tools/early_turn)
EARLY = "early.json"
#: what Opus is told while the user has not said what the mesh is for
UNSAID_LINE = ("\nWHAT THE MESH IS FOR IS NOT SET YET: no code reads it from the user's words - you do. If their "
               "words say it (structural FEA, a thin sheet or a 2D section among it, or a flow through the part or around "
               "it, 2D too), call set_route with their words now. "
               "If they do not, answer what they said; say in a line or two what the part is, from what is known; "
               "and ask what the mesh is for: structural FEA, or a flow (through the part or around it). Make no plan and put nothing on the card until the route is set.")


def _generic_upload(ref: Any) -> bool:
    """The upload is read by the generic part check (CAD or a triangle file): not a whole thermal model, nor a drawing."""
    from pathlib import PurePath

    from meshpipeline.contracts.intake_formats import INTAKE_FORMATS
    suffix = (str(getattr(ref, "suffix_hint", "") or "")
              or PurePath(str(getattr(ref, "original_filename", "") or "")).suffix).lower()
    if not suffix:
        return True
    fmt = next((f for f in INTAKE_FORMATS if suffix in tuple(s.lower() for s in f.suffixes)), None)
    return fmt is None or not str(getattr(fmt, "check_mode", "") or "")


def early_route(session) -> str | None:
    """OPUS FROM THE UPLOAD ON (Areen, 18 Dec): a session before its plan step whose every message Opus answers at once
    - EARLY_FEA (FEA), EARLY_CFD (flow round a body or through a part, from CAD or a triangle file - 19 Dec)
    or EARLY_UNSAID (nothing set yet). None when it is not Opus's this way: the plan step reached (applies), a run
    going, no upload yet, or a file Opus has no path for.
    The route is what Opus set with its set_route (route_read); no word table reads the user's words here (decision 3,
    20 Dec)."""
    if session is None or not getattr(session, "id", None) or getattr(session, "job_id", None):
        return None
    ref = getattr(session, "geometry_source", None)
    if ref is None or not _generic_upload(ref) or applies(session):
        return None
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.engines import cfd_engineer as CE
    # (THE LATEST ROUTE OPUS SET WINS: a session whose analysis changed after its check carries the old one in its
    # purpose until the new plan is pressed)
    kind, reading = route_read(session)
    if not reading.route and str(getattr(session, "purpose", "") or ""):
        return EARLY_CFD if cfd_path(session) else EARLY_FEA if solid_path(session) else None
    if kind == pm.OPUS_FEA:
        return EARLY_FEA
    if reading.route == pm.ROUTE_FLOW and not CE.engineer_upload(ref):
        return None
    return EARLY_CFD if kind == pm.OPUS_CFD else EARLY_UNSAID


def turn_route(session) -> str | None:
    """The route a turn asked now is on: early_route before the plan step, None at it and after (and when it cannot be
    read). Never raises."""
    try:
        return early_route(session)
    except Exception:  # noqa: BLE001 - unknown: the turn plans as before
        logger.warning("engineer chat: the early route was not read - session=%s", getattr(session, "id", ""),
                       exc_info=True)
        return None


#: what the app has to tell Opus on its next turn: a fact measured after its last one (tell_next)
TOLD_NEXT = "told-next.json"


def tell_next(session_id: str, words: str) -> None:
    """A FACT OPUS COULD NOT READ IN ITS LAST TURN, because it came after it (a file the delivered download went out
    without): kept, and told once, in its next turn's facts (told_next). Never the user's words. Never raises."""
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    if not session_id or not words:
        return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / TOLD_NEXT
            p.write_text(json.dumps({"words": words}), encoding="utf-8")
            get_object_store().upload_file(local_path=p, object_key=engineer_chat_key(str(session_id), TOLD_NEXT),
                                           content_type="application/json")
    except Exception:  # noqa: BLE001 - it is in the run's own lines and the log as well
        logger.warning("engineer chat: a fact for the next turn was not kept - session=%s", session_id, exc_info=True)


def told_next(session_id: str) -> str:
    """What tell_next kept, taken: it is told once. '' with nothing kept. Never raises."""
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    words = str((_read_json(session_id, TOLD_NEXT) or {}).get("words") or "")
    if words:
        try:
            get_object_store().delete_object(object_key=engineer_chat_key(str(session_id), TOLD_NEXT))
        except Exception:  # noqa: BLE001 - told again next turn
            logger.warning("engineer chat: the fact told was not taken away - session=%s", session_id, exc_info=True)
    return words


def mark_early(session_id: str, route: str | None) -> None:
    """The route this turn is asked on, kept for the turn (None: the plan step or after it). Never raises. Every turn
    marks it as it is asked (ask): a turn never reads the route an earlier turn was asked on."""
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / EARLY
            p.write_text(json.dumps({"route": "plan" if route is None else str(route), "at": time.time()}),
                         encoding="utf-8")
            get_object_store().upload_file(local_path=p, object_key=engineer_chat_key(str(session_id), EARLY),
                                           content_type="application/json")
    except Exception:  # noqa: BLE001 - the turn then plans as before
        logger.warning("engineer chat: the early route was not kept - session=%s", session_id, exc_info=True)


def _route_now(session_id: str, purpose: str, flow: dict | None) -> tuple[str, dict | None]:
    """THE ROUTE IN FORCE AS A TURN STARTS (dev-areen, 20 Dec, session 0ce4b579: a message queued behind the one whose
    turn set the route was asked "what is it for?" again): a message is queued before an earlier turn has set the route,
    so the turn reads the plan's record as it stands now, and the early marker follows it. (the turn's purpose, its
    flow); as given when nothing is set on the record. Never raises."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.ws_tools import route_set as RS
    try:
        to = PLAN.analysis(PLAN.read(session_id))
        if to not in PLAN.RUN_PURPOSE:
            return purpose, flow
        now, topology = PLAN.ANALYSES[to]
        if RS._early(session_id) not in (None, "plan", now):
            mark_early(session_id, now)
        return now, flow_set(session_id) if topology == "internal" else None
    except Exception:  # noqa: BLE001 - the turn goes on the route it was asked on
        logger.warning("engineer chat: the route in force was not read again - session=%s", session_id, exc_info=True)
        return purpose, flow


def purpose_unsaid(session_id: str) -> bool:
    """Whether this part's last turn was asked before the user said what the mesh is for: no plan, no card."""
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=engineer_chat_key(str(session_id), EARLY)))
    except Exception:  # noqa: BLE001 - none kept: as before
        return False
    return isinstance(got, dict) and got.get("route") == EARLY_UNSAID


# ------------------------------------------------------------------------------------------------------- the owed
#: ONE TURN PER MESSAGE, IN ORDER (20 Dec, Areen: "copy any LLM"): every message on Opus's part is queued at once and
#: answered in its own turn, one after the other (the worker keeps the order: talk_order.in_order). Each turn writes its
#: own reply slot (SLOT, under its key) - an answer is never dropped for a newer message. The conversation's LATEST
#: pointer (OWED: the newest message's key and when it was sent) is what card_state and the card read; the plan
#: any turn gave is kept beside it (PLAN), so an older turn's plan or card still reaches the latest view.
SLOT = "reply/{key}.json"
PLAN = "plan.json"
#: the turns the worker began, in order (one writer: a conversation's turns run one after the other) - which one is
#: running now, and whether the last answered one began while the part was still being read
TURNS = "turns.json"
#: how many turns the line remembers
MAX_TURNS = 60
#: a slot's statuses: asked, the worker not on it yet -> the worker on it -> its end
QUEUED, RUNNING, DONE, STOPPED = "queued", "thinking", "done", "stopped"
GOING = (QUEUED, RUNNING)
ENDED = (DONE, "failed", STOPPED)


def _key(session_id: str) -> str:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), OWED)


def _read_json(session_id: str, name: str) -> dict | None:
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=engineer_chat_key(str(session_id), name)))
    except Exception:  # noqa: BLE001 - nothing kept
        return None
    return got if isinstance(got, dict) else None


def _write_json(session_id: str, name: str, row: dict) -> None:
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "row.json"
        p.write_text(json.dumps(row, default=str), encoding="utf-8")
        get_object_store().upload_file(local_path=p, object_key=engineer_chat_key(str(session_id), name),
                                       content_type="application/json")


def slot(session_id: str, key: str) -> dict | None:
    """Message `key`'s own reply slot ({key, status, since, reply, plan, ...}); None when it has none. A conversation
    from before the per-key slots kept its last message's slot in the pointer: read there for that key."""
    if not key:
        return None
    got = _read_json(session_id, SLOT.format(key=key))
    if got is None:
        old = _read_json(session_id, OWED) or {}
        got = old if old.get("key") == key and old.get("status") else None
    return got


def _write_slot(session_id: str, key: str, row: dict) -> None:
    _write_json(session_id, SLOT.format(key=key), {**row, "key": key})


def _plan_row(session_id: str) -> dict:
    return _read_json(session_id, PLAN) or {}


def _keep_plan(session_id: str, key: str, row: dict) -> None:
    """A turn's plan or card, kept for the conversation's latest view whichever turn is latest now."""
    if not _has_card(row):
        return
    _write_json(session_id, PLAN, {"key": key, "plan": str(row.get("plan") or ""), "card": True,
                                   "proceed": bool(row.get("proceed")), "at": time.time()})


def _settle(session_id: str, key: str, row: dict) -> None:
    """A turn's end: its own slot written, its plan kept for the latest view (never dropped for a newer message)."""
    _write_slot(session_id, key, {**row, "ended": time.time()})
    _keep_plan(session_id, key, row)


def owed(session_id: str) -> dict | None:
    """THE CONVERSATION'S LATEST VIEW: the newest message's pointer with its slot read in, and the plan the
    conversation holds (from whichever turn gave it) when that slot has none. None before any message to Opus."""
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=_key(session_id)))
    except Exception:  # noqa: BLE001 - nothing owed
        return None
    return _latest(session_id, got) if isinstance(got, dict) else None


def _latest(session_id: str, pointer: dict) -> dict:
    key = str(pointer.get("key") or "")
    own = _read_json(session_id, SLOT.format(key=key)) if key else None
    out = {**pointer, **(own or {})}
    plan = _plan_row(session_id)
    if plan:
        # (a plan another turn gave after this one's own - or this one has given none yet - is the chat's plan now)
        newer = plan.get("key") != key and float(plan.get("at") or 0.0) > float(out.get("ended") or 0.0)
        if plan.get("plan") and (not str(out.get("plan") or "") or newer):
            out["plan"] = str(plan["plan"])
            if newer:
                out["proceed"] = bool(plan.get("proceed"))
        if plan.get("card"):
            out["card"] = True
    return out


#: what the engineer is doing now, beside the reply slot (never in it: a status line can never overwrite a newer
#: message's slot)
DOING = "doing.json"


def _doing_key(session_id: str) -> str:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), DOING)


def _doing(session_id: str, key: str) -> dict:
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=_doing_key(session_id)))
    except Exception:  # noqa: BLE001 - nothing said yet
        return {}
    return got if isinstance(got, dict) and got.get("key") == key else {}


def doing_now(session_id: str, key: str) -> str:
    """The status line of message `key`'s turn ('' when none, or it is another message's)."""
    return str(_doing(session_id, key).get("doing") or "")


def _write_doing(session_id: str, key: str, words: str) -> None:
    from meshpipeline.contracts.object_storage import get_object_store
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / DOING
        p.write_text(json.dumps({"key": key, "doing": words, "at": time.time()}), encoding="utf-8")
        get_object_store().upload_file(local_path=p, object_key=_doing_key(session_id),
                                       content_type="application/json")


def _write_owed(session_id: str, row: dict) -> None:
    """The latest pointer (the API's, as a message is asked)."""
    from meshpipeline.contracts.object_storage import get_object_store
    store = get_object_store()
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / OWED
        p.write_text(json.dumps(row), encoding="utf-8")
        store.upload_file(local_path=p, object_key=_key(session_id), content_type="application/json")


#: WHETHER THE USER HAS SEEN A PLAN OF OPUS'S (dev, 18 Dec, session 518ad6c4: "Proceed" typed while Opus was still on
#: its first answer started a plain mesh nobody had been shown). card_state's values:
UP = "up"                  # a plan was given: Proceed has something to build
THINKING = "thinking"      # Opus is working (or the message is queued for it) and no plan has been given yet
FAILED = "failed"          # its turn failed (or is stuck past its limit) and no plan has been given yet
ANSWERED = "answered"      # it answered without a plan (a question of its own, or another kind of card)
NOT_ASKED = "not_asked"    # it was never asked in this conversation
UNKNOWN = "unknown"        # the record cannot be read: the caller keeps the old behaviour


def _has_card(row: dict) -> bool:
    return bool(row.get("card") or row.get("plan") or (row.get("status") == "done" and row.get("proceed")))


def _lost_since(session_id: str, key: str, began: float) -> bool:
    """Whether turn `key`, begun at `began`, has left no sign of life for OVERDUE_S: its process is gone."""
    late = time.time() - OVERDUE_S
    return began < late and float(_doing(session_id, key).get("at") or 0.0) < late


def overdue(session_id: str, row: dict) -> bool:
    """A turn that was begun and whose process is gone. A message still queued never is: it waits for its turn."""
    return str(row.get("status") or "") == RUNNING and _lost_since(str(session_id), str(row.get("key") or ""),
                                                                   float(row.get("began") or row.get("since") or 0.0))


def going(session_id: str, row: dict | None) -> bool:
    """A slot (or the latest view) still queued or being answered."""
    return bool(row) and str(row.get("status") or "") in GOING and not overdue(session_id, row)


def busy(session_id: str) -> bool:
    """Whether a message of the user's is queued for Opus or being answered now. Turns run in order, so the newest
    message's slot says it: while any is going, the newest is too. Never raises."""
    try:
        return going(session_id, owed(str(session_id)))
    except Exception:  # noqa: BLE001 - unknown: nothing going
        return False


#: THE CHECK OF THE CARD AGAINST THE PART that is going now, beside the record: {"key": its turn, "at"} ({}: none)
PLAN_CHECK = "plan_check.json"
#: a turn nobody typed: what the user saved on the card or changed on the part, looked at against the part once more
CHECK_KIND = "plan check"
CHECK_TEXT = ("[Nobody typed this. The user changed this themselves: {said}. It is set, and it stays as they set it. Look at "
              "THE PLAN AGAINST THE PART as it is now. When it all fits, call reply with an empty message: they see nothing "
              "and the card stands. When something does not fit, tell them in one or two short sentences what will happen, "
              "where and why, and the value you would take instead; change nothing they set. A number of your own that no "
              "longer goes with theirs you may set again: then say so, and give the plan.]")


#: the turns that say nothing when there is nothing to say: the page hears of them only with a reply
QUIET_KINDS = (CHECK_KIND, FACTS_KIND)


def check_again(session: Any, owner_id: str, said: str) -> bool:
    """THE USER CHANGED THE PLAN THEMSELVES (a Save, an opening on the part): Opus looks at it against the part once more,
    and says something only when it does not fit. Proceed waits for it (card_press.OPUS_CHECKING). Never raises: with no
    turn to be had the card stands as saved."""
    sid = str(session.id)
    try:
        going_on = str((_read_json(sid, PLAN_CHECK) or {}).get("key") or "")
        if going_on and checking(sid) and going_on not in {str(t["key"]) for t in _turns(sid)["turns"]}:
            return True                    # (one is queued and has not begun: it reads everything saved until then)
        key = ask(session, owner_id=str(owner_id), text=CHECK_TEXT.format(said=str(said).rstrip(". ")), kind=CHECK_KIND)
        if key:
            hold_for_check(sid, key)
            from meshpipeline.application import card_rule as CR
            CR.push_changed(sid)
        return bool(key)
    except Exception:  # noqa: BLE001 - what was saved is saved; the plan is checked with the next message
        logger.warning("engineer chat: the saved card was not checked again - session=%s", sid, exc_info=True)
        return False


def hold_for_check(session_id: str, key: str) -> None:
    """Proceed waits while turn `key` looks at the card against the part."""
    _write_json(str(session_id), PLAN_CHECK, {"key": str(key), "at": time.time()})


def checking(session_id: str) -> bool:
    """Whether Opus is looking at the card in front against the part now: its turn has not ended. Never raises."""
    from meshpipeline.application import chat_extras as CX
    try:
        sid = str(session_id)
        row = _read_json(sid, PLAN_CHECK) or {}
        key = str(row.get("key") or "")
        if not key or time.time() - float(row.get("at") or 0.0) > OVERDUE_S:
            return False
        turn = CX.unasked(sid, key)
        return not turn.get("status") if turn is not None else going(sid, slot(sid, key))
    except Exception:  # noqa: BLE001 - unknown: nothing going
        return False


def _checked(session_id: str, key: str) -> None:
    """Turn `key` ended: Proceed waits for it no longer (a newer check still holds it)."""
    try:
        if str((_read_json(session_id, PLAN_CHECK) or {}).get("key") or "") == str(key):
            _write_json(session_id, PLAN_CHECK, {})
            from meshpipeline.application import card_rule as CR
            CR.push_changed(session_id)
    except Exception:  # noqa: BLE001 - it opens by itself (OVERDUE_S)
        logger.warning("engineer chat: the check's end was not kept - session=%s", session_id, exc_info=True)


def unanswered(session_id: str, before: str = "") -> list[dict]:
    """THE USER'S MESSAGES THAT HAD NO ANSWER, oldest first (their slots, with the words, faces and pictures sent): the turn
    broke off or its process is gone. Not one waiting or being answered, one a run has, one the user stopped, nor one a later
    turn answered. `before`: the message whose turn starts now - one sent before it that is still queued was
    never handed out (turns run in order), so it counts too."""
    sid = str(session_id)
    asked = [str(k) for k in (_read_json(sid, OWED) or {}).get("asked") or [] if k]
    ahead = set(asked[:asked.index(before)]) if before in asked else set()
    out = []
    for key in asked:
        row = slot(sid, key) if key != before else None
        if not row or row.get("note") or row.get("with"):
            continue
        if "words" not in row and key != asked[-1]:
            continue        # (a message from before its words were kept with it: known only while it is the newest)
        status = str(row.get("status") or "")
        if status == "failed" or overdue(sid, row) or (status == QUEUED and key in ahead):
            out.append(row)
    return out


def missed(session_id: str) -> bool:
    """Whether a message of the user's had no answer yet: what they said in it is on no plan. Never raises."""
    try:
        return bool(unanswered(session_id))
    except Exception:  # noqa: BLE001 - unknown: nothing missed
        logger.warning("engineer chat: the unanswered messages were not read - session=%s", session_id, exc_info=True)
        return False


def stopped_on(session_id: str) -> float:
    """When the newest message was sent, if the user stopped Opus while it was answering it: what it asked may be on no
    plan. 0 otherwise, or when nobody typed it. Never raises."""
    from meshpipeline.application import chat_extras as CX
    try:
        row = owed(str(session_id)) or {}
        if str(row.get("status") or "") != STOPPED or CX.unasked(str(session_id), str(row.get("key") or "")) is not None:
            return 0.0
        return float(row.get("since") or 0.0)
    except Exception:  # noqa: BLE001 - unknown: nothing to say
        return 0.0


def superseded(session_id: str, key: str) -> bool:
    """Whether a newer message of the user's than `key` has already been answered: what turn `key` asked the app to do
    (open the part check again, set the route) was not in that answer, so it is dropped. A newer message still queued
    or being answered does not drop it - it is answered after it, in order. Never raises."""
    try:
        now = owed(str(session_id)) or {}
        return bool(now.get("key")) and str(now["key"]) != str(key) and str(now.get("status") or "") in ENDED
    except Exception:  # noqa: BLE001 - unknown: applied
        return False


def card_state(session_id: str) -> str:
    """Where Opus's first plan stands in this conversation (the values above). Never raises."""
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store
    try:
        pointer = json.loads(get_object_store().get_bytes(object_key=_key(session_id)))
        row = _latest(session_id, pointer) if isinstance(pointer, dict) else None
    except ObjectNotFound:
        return NOT_ASKED
    except Exception:  # noqa: BLE001 - unreadable
        return UNKNOWN
    if not isinstance(row, dict):
        return UNKNOWN
    if _has_card(row):
        return UP
    status = str(row.get("status") or "")
    if status in GOING:
        return FAILED if overdue(session_id, row) else THINKING
    return FAILED if status == "failed" else ANSWERED


def no_card_yet(session_id: str) -> bool:
    """True when no plan of Opus's has ever been up here: no Proceed is shown and none is taken."""
    return card_state(session_id) not in (UP, UNKNOWN)


# ------------------------------------------------------------------------------------- the worker's line of turns
def _turns(session_id: str) -> dict:
    got = _read_json(session_id, TURNS) or {}
    return {"turns": [t for t in got.get("turns") or [] if isinstance(t, dict) and t.get("key")],
            "running": got.get("running") or None}


def _turn_began(session_id: str, key: str, kind: str = "") -> None:
    line = _turns(session_id)
    line["turns"] = [t for t in line["turns"] if t["key"] != key][-(MAX_TURNS - 1):] + [
        {"key": key, "began": time.time(), **({"kind": kind} if kind else {})}]
    line["running"] = {"key": key, "at": time.time()}
    _write_json(session_id, TURNS, line)


def _turn_ended(session_id: str, key: str, *, status: str, unread: bool, waiting: bool = False) -> None:
    """`unread`: it began before the part's basics were read; `waiting`: with them, while the rest was still measured."""
    line = _turns(session_id)
    for t in line["turns"]:
        if t["key"] == key:
            t.update(ended=time.time(), status=status, **({"unread": True} if unread else {}),
                     **({"waiting": True} if waiting else {}))
    if (line.get("running") or {}).get("key") == key:
        line["running"] = None
    _write_json(session_id, TURNS, line)


def running_key(session_id: str) -> str:
    """The key of the turn the worker is on now ('' when none, or its process is gone)."""
    run = _turns(session_id).get("running") or {}
    key = str(run.get("key") or "")
    return "" if not key or _lost_since(str(session_id), key, float(run.get("at") or 0.0)) else key


def turn_keys(session_id: str) -> list[str]:
    """The user's turns, oldest first: those the worker began, and those asked lately (the latest pointer's list) - the
    history keeps each ended one's reply and hands back the one being answered."""
    began = [str(t["key"]) for t in _turns(session_id)["turns"] if not t.get("kind")]
    pointer = _read_json(session_id, OWED) or {}
    asked = [str(k) for k in pointer.get("asked") or [] if k]
    return list(dict.fromkeys([*began, *asked]))


def _last_answered(session_id: str) -> dict | None:
    ended = [t for t in _turns(session_id)["turns"] if t.get("ended")]
    return ended[-1] if ended else None


def _image_rows(images) -> list[dict]:
    return [{k: r.get(k) for k in ("id", "kind", "mime", "name")} for r in images or ()
            if isinstance(r, dict) and r.get("kind") == "image"]


# --------------------------------------------------------------------------------------------------- the API side
#: a talk turn's slot mark: nobody typed its text (a card's press) - the turn tells it to Opus as a fact (run_talk)
NOBODY_TYPED = "nobody_typed"
#: a talk turn's slot field: what the app did for the message (ask's `told`) - told to Opus as a fact of the turn,
#: never joined to the user's words (wave 12 decision 1)
TOLD = "told"


def ask(session, *, owner_id: str, text: str, faces: list | tuple = (), images: list | tuple = (),
        running: bool = False, job_id: str = "", context: dict | None = None, kind: str | None = None,
        first: bool = False, told: str = "", pressed: bool = False) -> str:
    """Queue one talk turn for this message AT ONCE, always (one turn per message, answered in order); the key the
    console polls. '' when it could not be queued. `faces`: the faces picked with it (the face map's id, label and
    signature); `images`: the pictures pasted or attached with it (the session's attachment rows - the worker reads
    their bytes); `running`: a run is going - the engineer answers from the record as it stands and the record is not
    written (the run owns it). `context`: what the workspace's chip said the message is about (contract 8.3); the turn
    reads it through the turn_context hook. `kind`: a turn nobody typed (package 05's "study round", the part read).
    Its words are never shown as the user's, it never touches the reply slot of the user's own messages, and its reply
    is kept in the conversation by itself (keep_unasked), with its steps and cards, whether or not a page is watching.
    `first`: the plan's first turn - nothing of an earlier plan is carried. `told`: what the app did for this message
    (the part check opened again, the stage's flow set), kept in the turn's slot and said to Opus after the user's words
    as a fact of the turn - never joined to their words (s["said"]) nor kept as their answer. `pressed`: the turn a card's press started, with no words typed (api/v1/simulation._to_opus): its slot says
    so, and the turn tells Opus its text as a fact, never as the user's words (lead decision 1, wave 8). Every turn marks
    the route it is asked on (mark_early), so the turn reads this one's - and reads it again as it starts (_route_now: a
    route an earlier turn set since)."""
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.contracts.geometry_check import enqueue_engineer_talk
    from meshpipeline.contracts.geometry_source import GeometrySourceRef

    row = getattr(session, "geometry_source", None)
    source = GeometrySourceRef.from_row(row).to_payload() if row is not None else None
    sid, key = str(session.id), uuid.uuid4().hex
    before = owed(sid) or {}
    ctx = CX.clean_context(context)
    mark_early(sid, turn_route(session))
    if kind:
        return _ask_unasked(session, owner_id=owner_id, text=text, kind=str(kind), key=key, ctx=ctx)
    if before.get("key") and before.get("status") in ENDED and not pressed:
        # THE ANSWER KEEPS ITS QUESTION (8.8): when the last turn ended on a question, these words answer it - only
        # words the user typed: a press's or the app's text is never kept as their answer (lead decision 1, wave 13)
        try:
            CX.keep_answer(sid, str(before["key"]), str(text or ""))
        except Exception:  # noqa: BLE001 - the message still goes
            logger.info("engineer chat: the answer was not kept - session=%s", session.id, exc_info=True)
    try:
        now = time.time()
        mine = {"since": now, **({"context": ctx} if ctx else {}), **({NOBODY_TYPED: True} if pressed else {}),
                **({TOLD: str(told)} if str(told or "").strip() else {}),
                **({"job_id": str(job_id)} if running and job_id else {})}
        # (what was sent stays with its slot until Opus has answered it - unanswered; `behind`: sent while Opus was still on an
        # answer the user had not seen, a fact the turn may give - study_lead)
        _write_slot(sid, key, {**mine, "status": QUEUED, "words": str(text or ""), "faces": [dict(f) for f in faces or ()],
                               "images": _image_rows(images), **({"behind": True} if going(sid, before) else {})})
        if first:
            _write_json(sid, PLAN, {})            # (the plan's first turn: nothing of an earlier plan is carried)
        # (with the keys asked lately, in order: a reload collects each turn's reply, a queued one's too)
        asked = [str(k) for k in (before.get("asked") or []) if k][-(MAX_TURNS - 1):] + [key]
        _write_owed(sid, {"key": key, **mine, "asked": asked})
        purpose, flow = purpose_of(session), flow_of(session)
        named = _named_of(session)
        ok = enqueue_engineer_talk(session_id=sid, owner_id=str(owner_id), key=key, text=str(text or ""),
                                   faces=[dict(f) for f in faces or ()], source=source,
                                   **({"purpose": purpose} if purpose != "fea" else {}),
                                   **({"named": named} if named else {}),
                                   **({"flow": flow} if flow else {}),
                                   images=_image_rows(images),
                                   **({"running": True, "job_id": str(job_id or "")} if running else {}))
    except Exception:  # noqa: BLE001 - not queued: the caller answers plainly
        logger.warning("engineer chat: the talk turn was not queued - session=%s", session.id, exc_info=True)
        ok = False
    if not ok:
        _not_queued(sid, key)
        return ""
    return key


def _named_of(session) -> list[dict]:
    """The faces the user named with a role on an FEA session (the intake's patches), for Opus to place: [] on any
    other session, or with none."""
    if purpose_of(session) == "cfd" or on_record(session):
        return []           # (Opus's plan keeps none: what a flow run was given is no named face of an FEA mesh)
    from meshpipeline.engines.fea_engineer import named_roles
    return named_roles({"intake_patches": list(getattr(session, "intake_patches", None) or [])})


def _not_queued(session_id: str, key: str) -> None:
    """No worker has this turn: its slot says failed now, never "queued" until the limit."""
    try:
        got = _read_json(session_id, SLOT.format(key=key))
        if got is not None and got.get("status") in GOING:
            _write_slot(session_id, key, {**got, "status": "failed", "reply": NO_ANSWER})
    except Exception:  # noqa: BLE001 - the caller has answered plainly
        logger.warning("engineer chat: the turn not queued was not marked - session=%s", session_id, exc_info=True)


#: THE LINE A LOST TURN'S PAGE READS while the turn is asked again (adapters/pipeline_execution/lost_talk)
LOST_TURN_LINE = "The machine answering this was taken back; starting the answer again."


def tell_lost(session_id: str, key: str) -> None:
    """A turn whose machine was taken back is queued again: its page reads one plain line, and its slot is waiting
    again. Never raises."""
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.contracts import chat_push
    try:
        unasked = CX.unasked(session_id, key) is not None
        chat_push.publish(session_id, key, chat_push.THINKING, LOST_TURN_LINE, unasked=unasked)
        if unasked:
            return
        got = _read_json(session_id, SLOT.format(key=key))
        if got is not None and got.get("status") in GOING:
            _write_slot(session_id, key, {**got, "status": QUEUED})
        _write_doing(session_id, key, LOST_TURN_LINE)
    except Exception:  # noqa: BLE001 - the turn is queued; the page catches up when it starts
        logger.warning("engineer chat: the lost turn's line was not kept - session=%s", session_id, exc_info=True)


def _ask_unasked(session, *, owner_id: str, text: str, kind: str, key: str, ctx: dict | None) -> str:
    """A turn nobody typed, queued beside the user's own (its kind kept under its key, never in the reply slot)."""
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.contracts.geometry_check import enqueue_engineer_talk
    from meshpipeline.contracts.geometry_source import GeometrySourceRef
    row = getattr(session, "geometry_source", None)
    source = GeometrySourceRef.from_row(row).to_payload() if row is not None else None
    try:
        CX.mark_unasked(str(session.id), key, kind, context=ctx)
        purpose, flow = purpose_of(session), flow_of(session)
        named = _named_of(session)
        ok = enqueue_engineer_talk(session_id=str(session.id), owner_id=str(owner_id), key=key, text=str(text or ""),
                                   faces=[], source=source, images=[],
                                   **({"purpose": purpose} if purpose != "fea" else {}),
                                   **({"named": named} if named else {}),
                                   **({"flow": flow} if flow else {}))
    except Exception:  # noqa: BLE001 - not queued: the caller is told
        logger.warning("engineer chat: an unasked turn was not queued - session=%s", session.id, exc_info=True)
        return ""
    return key if ok else ""


#: the turn the part's reading woke, beside the record: {"key": the engineer_reply key or None, "at"} (card_press.part_reading
#: gives the page the key with the reading's end, GET /chat/card part_reading.reply_key)
WAKE = "wake.json"


def keep_wake(session_id: str, key: str) -> None:
    """The wake turn's key (None when none was started), kept for the page, and the page told (live_card). Never
    raises."""
    try:
        from meshpipeline.application import card_rule as CR
        _write_json(session_id, WAKE, {"key": key or None, "at": time.time()})
        CR.push_changed(str(session_id))
    except Exception:  # noqa: BLE001 - the page shows the reply after a reload
        logger.warning("engineer chat: the wake turn's key was not kept - session=%s", session_id, exc_info=True)


# --------------------------------------------------------------------------------------- the part read (20 Dec)
#: the claim that the continuation after turn `key` (answered while the part was being read) was started - once
CONTINUED = "continued-{key}.json"


def _quiet(session_id: str, key: str) -> bool:
    """Whether turn `key` is one that says nothing when there is nothing to say (QUIET_KINDS)."""
    from meshpipeline.application import chat_extras as CX
    return (CX.unasked(str(session_id), str(key)) or {}).get("kind") in QUIET_KINDS


def _reading_now(session_id: str) -> str:
    """Where the part's one reading stands: "done", "failed", "basics" (they are read, the rest is still measured),
    "running", or "" when none was begun."""
    from meshpipeline.application import card_press as CP
    try:
        m = CP._reading_marker(str(session_id)) or {}
    except Exception:  # noqa: BLE001 - not known: not ended
        return "running"
    state = CP._READING_STATE.get(str(m.get("state") or ""), "")
    return "basics" if state == "running" and m.get("basics") else state


def _basics_read(session_id: str) -> bool:
    """Whether a reading that failed had the part's basics by then: the part is known, and only the rest is not."""
    from meshpipeline.application import card_press as CP
    try:
        return bool((CP._reading_marker(str(session_id)) or {}).get("basics"))
    except Exception:  # noqa: BLE001 - not known: it is said as not read
        return False


def _card_waits(session_id: str) -> bool:
    """Whether a card with a plan of Opus's waits for its Proceed now (one that was pressed is never changed)."""
    from meshpipeline.application import card_rule as CR
    row = CR.front(str(session_id)) or {}
    return row.get("state") == CR.WAITING and row.get("kind") in ("plan", "study", "family")


def _claim_continuation(session_id: str, key: str) -> bool:
    """True for the one caller that claims the continuation after turn `key` (an atomic create where the store has
    one; else a look then a write)."""
    from meshpipeline.artifact_keys import engineer_chat_key
    from meshpipeline.contracts.object_storage import get_object_store
    store, name = get_object_store(), CONTINUED.format(key=key)
    object_key = engineer_chat_key(str(session_id), name)
    create = getattr(store, "create_object_if_absent", None)
    if callable(create):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "claim.json"
            p.write_text(json.dumps({"at": time.time()}), encoding="utf-8")
            return bool(create(local_path=p, object_key=object_key, content_type="application/json"))
    if _read_json(session_id, name) is not None:
        return False
    _write_json(session_id, name, {"at": time.time()})
    return True


def _load_row(session_id: str):
    """(the chat session's row, whether a run of it is going) - read on a loop of its own."""
    from meshpipeline.application.engineer_part import _in_own_loop

    async def load():
        from meshpipeline.application.engineer_followup import _job, _own_db
        from meshpipeline.persistence.job_state import TERMINAL_STATES
        from meshpipeline.persistence.repositories.session_repository import SessionRepository
        async with _own_db() as db:
            row = await SessionRepository().get_internal(db, uuid.UUID(str(session_id)))
            job = await _job(db, str(row.job_id)) if row is not None and getattr(row, "job_id", None) else None
            return row, job is not None and job.status not in TERMINAL_STATES
    return _in_own_loop(load)


def _continue(session_id: str, state: str) -> str:
    """WHAT OPUS DOES BY ITSELF as the part's reading moves on (`state`: "basics", "done", "failed"), with nothing of the
    user's queued or running - once after each answered turn. That turn began before the basics were read: the plan and
    the card, answering whatever was sent meanwhile (PART_READ_TEXT), as soon as the basics are there. It began with them
    and the rest has been measured since: the card that waits is held against it (FACTS_TEXT), and nothing with no card.
    The key of the turn started, '' when none."""
    last = _last_answered(session_id)
    if not last or state not in ("basics", "done", "failed") or busy(session_id) or running_key(session_id):
        return ""
    if last.get("unread"):
        kind = PART_READ_KIND
        text = PART_NOT_READ_TEXT if state == "failed" and not _basics_read(session_id) else PART_READ_TEXT
    elif last.get("waiting") and state != "basics" and _card_waits(session_id):
        kind, text = FACTS_KIND, FACTS_TEXT
    else:
        return ""
    row, run_going = _load_row(session_id)
    if row is None or run_going or not owns(row) or not _claim_continuation(session_id, str(last["key"])):
        return ""
    logger.info("engineer chat: the part's reading: %s - Opus goes on from turn %s (%s) - session=%s", state, last["key"],
                kind, session_id)
    return str(ask(row, owner_id=str(row.owner_id), kind=kind, text=text) or "")


def _woken_by_this_reading(session_id: str) -> str:
    """The turn this very reading woke before (its basics), '' when it woke none."""
    from meshpipeline.application import card_press as CP
    wake, m = _read_json(session_id, WAKE) or {}, CP._reading_marker(str(session_id)) or {}
    return str(wake.get("key") or "") if float(wake.get("at") or 0.0) >= float(m.get("since") or 0.0) else ""


def wake_reading(session_id: str, state: str) -> bool:
    """THE PART'S BASICS ARE READ ("basics"), OR ITS READING HAS ENDED ("done", "failed"; application/engineer_part): no
    turn while a message of the user's is queued or being answered - that turn reads the part when it gets there, and one
    that began before goes on by itself at its end (run_talk -> _continue). Nothing going: at most ONE turn after the last
    answered one (_continue says which); else none - the card is updated silently (the live_card push). Never while a run is
    going (the run owns the record), nor once the part is no longer Opus's. The page is given the turn that has something
    to say for certain, never a quiet one. False when no turn was started."""
    key = said = ""
    try:
        key = said = _continue(session_id, state)
        if key and _quiet(session_id, key):
            said = ""
        if not said and state != "basics":
            said = _woken_by_this_reading(session_id)       # (the page may not have asked since the basics)
    except Exception:  # noqa: BLE001 - the next message finds the part read
        logger.warning("engineer chat: the part read did not go on - session=%s", session_id, exc_info=True)
    finally:
        if said or state != "basics":
            keep_wake(session_id, said)     # (with no turn too: the page stops waiting for one, the card is read again)
        else:
            from meshpipeline.application import card_rule as CR
            CR.push_changed(str(session_id))
    return bool(key)


async def keep_unasked(session_id, *, session_repo, db_factory, messages=None) -> int:
    """THE REPLIES OF TURNS NOBODY TYPED, kept in the conversation (by the history read and before a new message):
    each finished one not yet kept, in the order they ended. How many were kept now."""
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.application import chat_extras as CX
    done = await asyncio.to_thread(CX.unasked_done, str(session_id))
    if not done:
        return 0
    have = {str(m.get("reply_key")) for m in messages or [] if isinstance(m, dict) and m.get("reply_key")}
    kept = 0
    for row in done:
        if row["key"] in have or not row.get("reply"):
            continue
        if await msg.keep_reply_once(session_id, str(row["reply"]), key=row["key"], by="mesh_engineer",
                                     session_repo=session_repo, db_factory=db_factory,
                                     **({"extra": {"stopped": True}} if row.get("status") == STOPPED else {})):
            kept += 1
    return kept


#: a message sent during a run that could not be kept beside it (the store refused it)
NOT_KEPT = ("This run could not take your message, so it does not build it. It is kept and goes to Opus with your next "
            "one.")
#: how long after its run ended a message's follow-up is waited for when the run's end never said it was dealt with
#: (a worker killed outright): the console then stops asking; the message stays for the next run
FOLLOWUP_GIVE_UP_S = 15 * 60


async def followup(session_id, key: str, *, messages, db_factory) -> dict | str | None:
    """What became of the run a message was sent during (review 4: the console asks on the reply's own poll until it
    is settled, never a separate timer): "waiting" while the run goes, is parked on a question, or its end has not
    dealt with the message yet; the line the end said about it ({"line", "job_id", "change_of"}) once it has, or the
    key of the turn Opus was asked at the end ({"reply_key"}: engineer_followup.after_run); None
    when there is nothing to wait for (not a mid-run message, nothing kept, or the message went into the run's own
    mesh)."""
    got = await asyncio.to_thread(slot, str(session_id), str(key)) or {}
    if not got.get("job_id"):
        return None
    if str(got.get("status") or "") in GOING:
        return "waiting"
    note, job = str(got.get("note") or ""), str(got.get("job_id"))
    if not note:
        return None
    for m in reversed(list(messages or [])):
        if (isinstance(m, dict) and m.get("role") == "assistant" and str(m.get("followup_of") or "") == job
                and note in [str(i) for i in m.get("followup") or []]):
            return {"line": str(m.get("content") or ""), "job_id": m.get("job_id") or None,
                    "change_of": m.get("change_of") or None}
    from meshpipeline.application import engineer_followup as FU
    opus = await asyncio.to_thread(FU.asked, str(session_id), job)
    if opus and note in [str(i) for i in opus.get("notes") or []]:
        # (Opus was asked about it at the run's end, R5: the page waits for that turn's reply - its words and its card)
        return {"line": "", "reply_key": str(opus["key"]), "job_id": None, "change_of": None}
    from meshpipeline.engineer import record as REC
    if await asyncio.to_thread(REC.settled, str(session_id), job):
        return None
    from meshpipeline.persistence.job_state import TERMINAL_STATES
    from meshpipeline.persistence.models import SimulationJob
    async with db_factory() as db:
        row = await db.get(SimulationJob, uuid.UUID(job))
    if row is None:
        return None
    ended = getattr(row.status, "value", row.status) in {s.value for s in TERMINAL_STATES}
    at = getattr(row, "updated_at", None)
    if ended and at is not None and time.time() - at.timestamp() > FOLLOWUP_GIVE_UP_S:
        return None
    return "waiting"


#: the kept message of a turn stopped before it wrote anything
STOPPED_WORD = "Stopped."


async def collect(session_id, key: str, *, session_repo, db_factory) -> dict:
    """The reply owed to message `key`, from its own slot: {"status": "queued"} until the worker takes it,
    {"status": "thinking", "doing"?} while the engineer works; once it ended (done, failed or stopped) the reply is
    kept in the conversation (once) and handed back with the plan. A stopped turn keeps what it had written, marked
    stopped. {"status": "gone"} for a key this conversation never had."""
    from meshpipeline.application import chat_extras as CX
    sid = str(session_id)
    got = await asyncio.to_thread(slot, sid, str(key))
    if got is None:
        un = await asyncio.to_thread(CX.unasked, sid, key)
        if un is None:
            return {"status": "gone"}
        if not un.get("reply"):
            # (a turn nobody typed, still working: its status line as for any other)
            words = await asyncio.to_thread(doing_now, sid, key)
            return {"status": RUNNING, **({"doing": words} if words else {})}
        got = {**un, "key": key, "plan": "", "card": True}
    status = str(got.get("status") or "")
    if status in GOING:
        if overdue(sid, got):
            status, got = "failed", {**got, "reply": RUN_HAS_IT if got.get("note") else NO_ANSWER}
        else:
            # (with what it is doing now, in the tool's own plain words: the page's status line)
            words = await asyncio.to_thread(doing_now, sid, key) if status == RUNNING else ""
            return {"status": status, **({"doing": words} if words else {})}
    stopped = status == STOPPED
    reply = str(got.get("reply") or "") or (STOPPED_WORD if stopped else NO_ANSWER)
    if reply == NO_ANSWER and not _has_card(got) and not _has_card(await asyncio.to_thread(_plan_row, sid)):
        reply = NO_PLAN_YET
    from meshpipeline.agents.intake import message as msg
    await msg.keep_reply_once(session_id, reply, key=key, by="mesh_engineer", session_repo=session_repo,
                              db_factory=db_factory, **({"extra": {"stopped": True}} if stopped else {}))
    extras = await asyncio.to_thread(CX.for_reply, sid, key)
    return {"status": status if status in (DONE, STOPPED) else "failed", "reply": reply,
            "plan": str(got.get("plan") or ""),
            # (the turn's steps, cards and answered question: the page draws them now, as a reload would)
            **extras,
            **({"stopped": True} if stopped else {}),
            # (the words that streamed were not the words kept: the page replaces the bubble and says so)
            **({"corrected": True} if got.get("corrected") else {})}


# ------------------------------------------------------------------------------------------------ the worker side
def _picks(faces: list, text: str) -> list[dict]:
    """The picked faces as the engineer's scene takes them: matched to its own faces by area and centre (the face
    map's signature), the console's id only when no signature came. Where they clicked goes with it; a place on no face
    is its point alone."""
    from meshpipeline.contracts.user_notes import click_point
    from meshpipeline.engines.fea_engineer import _face_id
    out = []
    for f in faces or []:
        if not isinstance(f, dict) or not (str(f.get("id") or "") or click_point(f)):
            continue
        row = {"label": str(f.get("label") or ""), "picked_as": str(f.get("id") or ""), "said_with": text,
               **({"patch": str(f["patch"])} if f.get("patch") else {}), **click_point(f)}
        if isinstance(f.get("sig"), dict):
            row["sig"] = f["sig"]
        elif row["picked_as"]:
            row["face"] = _face_id(f.get("id"))
        out.append(row)
    return out


def _pictures(session_id: str, images: list) -> list[dict]:
    """The bytes of the pictures sent with a message (the object store), [{name, mime, data}]; one that cannot be
    read now is left out - the words still go."""
    from meshpipeline.contracts.object_storage import get_object_store
    from meshpipeline.contracts.user_pictures import MIMES, attachment_key
    out = []
    for r in images or []:
        mime = str((r or {}).get("mime") or "")
        if mime not in MIMES or not str((r or {}).get("id") or ""):
            continue
        try:
            data = get_object_store().get_bytes(object_key=attachment_key(session_id, str(r["id"]), "file"))
        except Exception:  # noqa: BLE001 - said without it
            logger.warning("engineer chat: picture %s could not be read", r.get("id"))
            continue
        out.append({"name": str(r.get("name") or ""), "mime": mime, "data": data})
    return out


class _Said(Exception):
    """The turn's reply is already set (a message during a run the store refused): nothing more is run."""


def _early_note(here: Path, text: str, faces: list, pictures: list[dict], *, told: bool = False) -> dict:
    """A message sent during a run as the run reads it, before any answer: its words, its picks (matched to the
    part's faces the way the talk matches them) and its pasted pictures, written into here/pictures for the slot.
    `told`: a turn NOBODY TYPED (a send-back card's press, a turn the app asks itself): still kept, so the run sees the
    request, but marked (record.TOLD) and its chat row a "told" one - every reader gives it to Opus as a fact of the
    turn, never as the user's words."""
    nid = f"m{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
    picks = _picks(faces, text)
    try:
        from meshpipeline.engineer.scene import Scene
        scene = here / "scene" / "scene.json"
        if picks and scene.exists():
            sc = Scene(scene)
            picks = [sc.describe_pick(p) for p in picks]
    except Exception:  # noqa: BLE001 - the picks go as the console named them
        logger.info("engineer chat: the picks were not matched before the answer", exc_info=True)
    names = []
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
    for i, im in enumerate(pictures or [], 1):
        if im.get("mime") in ext and isinstance(im.get("data"), bytes | bytearray):
            (here / "pictures").mkdir(parents=True, exist_ok=True)
            name = f"user_{nid}_{i}.{ext[im['mime']]}"
            (here / "pictures" / name).write_bytes(bytes(im["data"]))
            names.append(name)
    now = round(time.time(), 3)
    from meshpipeline.engineer.record import TOLD as NOTE_TOLD
    user = {"role": "told" if told else "user", "text": text, "time": now, "mode": "talk",
            **({"picks": picks} if picks else {}), **({"pictures": names} if names else {})}
    return {"id": nid, "time": now, "words": text, "picks": picks, "pictures": names, "answer": "", "chat": [user],
            **({NOTE_TOLD: True} if told else {})}


def _where_it_goes(session_id: str, note_id: str, job_id: str) -> str:
    """Where a message kept during run `job_id` goes, as the user is told: "this" mesh (its first build has not
    started: the run reads it before that build) or the "next" run (the first build had started, or the run is
    over) - settled once with the run (record.decide_midrun). "" when it cannot be told."""
    from meshpipeline.engineer import record as REC
    if not job_id:
        return ""
    try:
        if REC.run_over(session_id, job_id):
            return "next"
        if REC.building(session_id, job_id):
            return REC.decide_midrun(session_id, note_id, "next", job_id)
        return "this"
    except Exception:  # noqa: BLE001 - said without the promise
        logger.info("engineer chat: where a message goes was not read", exc_info=True)
        return ""


#: what the page shows while a turn that broke off is asked again from the start (by itself, once)
RETRY_WORDS = "Opus couldn't answer, trying again…"
#: why engineer/session ends a talk turn that got nothing from Opus: out of reach (only where nobody waits for it), or a
#: request the service does not take. Nothing of that go is kept
MODEL_DOWN = "the engineer could not be reached"
REFUSED = "the service did not take the request"
OUR_REQUEST = "a fault in our own code kept Opus from being asked"
#: how often a turn is looked at for silence, and how long stopped work gets to unwind
LOOK_S = 10.0
UNWIND_S = 15.0


class _Quiet(Exception):
    """Nothing moved in the turn for QUIET_S: it was stopped."""


async def _unless_quiet(work: Awaitable[Any], quiet: Callable[[], float]) -> Any:
    """`work`'s own result, unless nothing has moved in it for QUIET_S (`quiet`: for how long nothing has)."""
    task = asyncio.ensure_future(work)
    while not (await asyncio.wait({task}, timeout=LOOK_S))[0]:
        if quiet() > QUIET_S:
            task.cancel()
            await asyncio.wait({task}, timeout=UNWIND_S)
            raise _Quiet
    return task.result()


def _run_took_over(session_id: str, since: float) -> bool:
    """Whether a run was started from the card after `since`. Never raises."""
    from meshpipeline.application import card_rule as CR
    try:
        row = CR.front(session_id) or {}
        return (row.get("state") == CR.APPROVED and bool((row.get("started") or {}).get("job_id"))
                and float(row.get("pressed_at") or 0.0) > since)
    except Exception:  # noqa: BLE001 - unknown: the turn's record is stored as ever
        logger.warning("whether a run began in this turn was not read - session=%s", session_id, exc_info=True)
        return False


def _answered(session_id: str, key: str, earlier: list[dict]) -> None:
    """The messages turn `key` answered beside its own: Proceed no longer waits for them. Never raises."""
    for row in earlier:
        try:
            mine = str(row["key"])
            _write_slot(session_id, mine, {**(slot(session_id, mine) or row), "with": key, **(
                {"status": DONE, "reply": ANSWERED_WITH, "ended": time.time()} if row.get("status") in GOING else {})})
        except Exception:  # noqa: BLE001 - it is taken in again by the next turn
            logger.warning("engineer chat: an answered message was not marked - session=%s", session_id, exc_info=True)


def _sent_before(earlier: list[dict], text: str) -> tuple[str, str]:
    """(the words of `earlier` that are not in Opus's record yet nor in `text`, as the user typed them; what Opus is told of
    all of them, with what the app did or a press asked for then)."""
    typed: list[str] = []
    facts: list[str] = []
    for row in earlier:
        words = str(row.get("words") or "").strip()
        if words and not row.get("in_record") and words not in text and words not in typed + facts:
            (facts if row.get(NOBODY_TYPED) else typed).append(words)
        if row.get(TOLD) and not row.get("in_record"):
            facts.append(str(row[TOLD]))
    if not earlier:
        return "", ""
    said = "; ".join(f'"{w}"' for r in earlier if not r.get(NOBODY_TYPED) and (w := str(r.get("words") or "").strip()))
    return "\n\n".join(typed), "\n\n".join([EARLIER_SAID.format(quotes=said or "a picture or faces they picked"), *facts])


def run_talk(*, session_id: str, owner_id: str, key: str, text: str, faces: list | None = None,
             source: dict | None = None, images: list | None = None, running: bool = False,
             job_id: str = "", purpose: str = "fea", behind_own_s: float = 0.0, named: list | None = None,
             flow: dict | None = None) -> dict:
    """THE WORKER'S STEP for one message (its turn, in its conversation's order): the page told at once that Opus is on
    it, the record brought back, the part read (once per conversation), one talk turn - with every earlier message of the
    user's that had no answer taken in - the record stored and then the turn's own reply slot written. Opus out of reach is
    waited for (engineer/reach), the page told in one line. A turn that broke off otherwise is asked once more by itself; then
    one plain line, and its words go to the next turn. A stopped turn keeps what it had written. `behind_own_s`: how long it
    waited for this chat's own earlier message (kept with the timings). Never raises."""
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.contracts import chat_push
    sid = str(session_id)
    # A TURN NOBODY TYPED (package 05's study round, the part read): kept in its own slot, never the user's reply slot
    unasked = CX.unasked(sid, key)
    # (the card checked again, after a Save or once the rest of the part is measured: the chat hears of it only when Opus has
    # something to say)
    silent = (unasked or {}).get("kind") in QUIET_KINDS
    # (what it says when Opus can't be reached, in place of waiting for it)
    or_else = str((unasked or {}).get("or_else") or "")
    queued = (slot(sid, key) or {}) if unasked is None else {}
    if queued.get("with") or queued.get("status") in (DONE, STOPPED):
        # (answered already: with the next message, or by the turn whose machine was lost as it ended)
        _turn_ended(sid, key, status=str(queued.get("status") or DONE), unread=False)
        return {"status": str(queued.get("status") or DONE)}
    # THE FIRST SIGN (20 Dec: under 3 s): the page moves its one thinking mark under this message now
    if not silent:
        chat_push.publish(sid, key, chat_push.THINKING, unasked=unasked is not None)
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.engineer import record as REC

    root = Path(rtcfg.JOBS_DIR) / sid
    root.mkdir(parents=True, exist_ok=True)
    # HOW LONG THE MESSAGE WAITED before this worker took it (live run 3, 15 Dec): kept as a timing line with the
    # record's restore, beside the model calls
    started = time.time()
    # (the route an earlier turn set, applied or not yet: this turn is on it - never asked for again)
    purpose, flow = _route_now(sid, purpose, flow)
    waited = started - float(queued["since"]) if queued.get("since") else None
    context = (unasked or {}).get("context") if unasked is not None else queued.get("context")
    # (a turn nobody typed - the app's, or a card's press - is told to Opus as a fact, never kept as the user's words)
    nobody_typed = unasked is not None or bool(queued.get(NOBODY_TYPED))
    told = str(queued.get(TOLD) or "")
    row = {**queued, "key": key, "status": "failed", "reply": NO_ANSWER, "since": queued.get("since") or started,
           "began": started, **({"job_id": str(job_id)} if running and job_id else {})}
    # WHAT THE USER SENT BEFORE THIS AND HAD NO ANSWER TO goes with this turn (during a run, only with a message they typed:
    # it is kept beside the run with it)
    earlier: list[dict] = []
    if not (running and nobody_typed):
        try:
            earlier = unanswered(sid, key)
        except Exception:  # noqa: BLE001 - they stay for the next turn, and Proceed waits for them
            logger.warning("engineer chat: the unanswered messages were not read - session=%s", sid, exc_info=True)
    before, fact = _sent_before(earlier, "" if nobody_typed else text)
    told = "\n\n".join(t for t in (told, fact) if t)
    if running and before:
        text, before = f"{before}\n\n{text}", ""
    try:
        if unasked is None:
            _write_slot(sid, key, {**queued, "status": RUNNING, "began": started})
        _turn_began(sid, key, str((unasked or {}).get("kind") or ""))
    except Exception:  # noqa: BLE001 - the turn goes on; its end writes the slot
        logger.warning("engineer chat: the turn's start was not kept - session=%s", sid, exc_info=True)
    said = {"doing": "", "at": 0.0}
    #: when something last moved in the turn, and whether it waits for Opus (no silence)
    life = {"at": started, "waits": False}

    def quiet() -> float:
        return 0.0 if life["waits"] else time.time() - life["at"]

    def line(words: str, status: str = chat_push.THINKING) -> None:
        # (the page's line: pushed at once, and kept beside the slot for one that polls - at most one write a second)
        said["doing"] = words
        if silent:
            return
        chat_push.publish(sid, key, status, words)
        if time.time() - said["at"] < 1.0 and status == chat_push.THINKING:
            return
        said["at"] = time.time()
        try:
            _write_doing(sid, key, words)
        except Exception:  # noqa: BLE001 - a status line never stops the turn
            logger.info("engineer chat: a status line was not kept - session=%s", session_id, exc_info=True)

    def doing(words: str) -> None:
        # THE STATUS LINE while it works (Areen, 15 Dec): the tool's own plain words, pushed at once and kept beside
        # the reply slot (never in it)
        life["at"] = time.time()
        if words:
            # (and kept as the turn's step line, said done: the history shows it after the turn, spec F2)
            CX.add_step(sid, key, words)
        if words and words != said["doing"]:
            line(words)

    def live(p: dict[str, Any]) -> None:
        life["at"] = time.time()
        chat_push.publish_live(sid, key, p)

    async def waits(_words: str, waiting: bool) -> None:
        # OPUS OUT OF REACH (engineer/reach asks again without end): the message waits, and the page says so once
        life.update(at=time.time(), waits=waiting)
        line((OPUS_AWAY_UNASKED if nobody_typed else OPUS_AWAY) if waiting else OPUS_BACK, chat_push.RETRYING)

    def beat() -> None:
        # THE SIGN OF LIFE of this process, whatever the turn is busy with (_lost_since)
        while not over.wait(BEAT_S):
            if quiet() > 2 * QUIET_S:
                return          # (stuck where not even silence could stop it: read as gone, its message goes on)
            try:
                _write_doing(sid, key, said["doing"])
            except Exception:  # noqa: BLE001 - the next beat writes it
                logger.info("engineer chat: a sign of life was not kept - session=%s", sid, exc_info=True)

    def shown(reply: str, plan: str, proceed: bool, corrected: bool = False) -> None:
        # THE CHECKED REPLY AT ONCE (live run 4, 16 Dec): written and pushed the moment it passed its checks and the record
        # with it is stored - the turn's end writes the same row again
        if not reply:
            return
        row.update(status=DONE, reply=reply, plan=plan if not running else "", proceed=bool(proceed) and not running)
        if corrected:
            row["corrected"] = True
        _answered(sid, key, earlier)
        if unasked is not None:
            return             # (its own slot is written once, at the turn's end)
        _settle(sid, key, row)
        chat_push.publish(sid, key, chat_push.DONE)

    # THIS TURN'S EXTRAS (spec F2): its steps and cards kept beside the reply, the message's context read into the turn
    turn = CX.begin_turn(sid, key, context)
    seen: dict[str, Any] = {}
    noted: dict[str, Any] = {"kept": None, "into": ""}      # (the message as a run has it: kept once, however often it is asked)

    def once(first: bool) -> bool:
        """One go at the turn; True when it broke off with no answer and may be asked once more."""
        here = Path(tempfile.mkdtemp(prefix="engineer-talk-", dir=root))

        def stored() -> bool:
            """WHAT OPUS SET IS STORED BEFORE ANY OF IT IS SHOWN: tried until it is. False only when the user stopped it."""
            if running or not (here / "session.json").exists():
                return True         # (a run owns the record; no record was made)
            if seen.get("run_began") or _run_took_over(sid, started):
                # (Proceed was pressed in this turn: the run has the conversation as it stood then, and a late answer here
                # never goes over the run's own record, nor over the card it was started from)
                seen["run_began"] = True
                logger.warning("engineer chat: a run began in this turn: its record is the run's - session=%s", sid)
                return True
            for n, pause in enumerate(itertools.chain((0.0, 1.0, 5.0), itertools.repeat(15.0))):
                if n == 2:
                    line(SAVING, chat_push.RETRYING)
                until = time.time() + pause
                while time.time() < until:
                    if CX.stop_asked(sid):
                        return False
                    time.sleep(min(1.0, pause))
                life["at"] = time.time()
                if REC.save(here, sid) is not False:
                    row["in_record"] = True
                    return True
            return False

        try:
            unread: Exception | None = None
            try:
                REC.restore(sid, here)
            except REC.RecordUnread as exc:
                # NEVER ANSWERED AS IF NOTHING HAD BEEN SAID, nor an empty record stored over the real one: this go ends and
                # the turn is asked once more. (a message to a run is put in its own slot first)
                if not running:
                    raise
                unread = exc
            # (asked again, the turn goes with the words alone of what came before it: a picture or a face the service or
            # the part can't take never holds up every message after it)
            pictures = _pictures(sid, [i for r in (earlier if first else ()) for i in r.get("images") or ()]
                                 + list(images or []))
            picked = [f for r in (earlier if first else ()) for f in r.get("faces") or ()] + list(faces or [])
            if running and noted["kept"] is None:
                # STORED THE MOMENT IT IS SENT (live run 4, 16 Dec: kept only after the 13-20 s answer, a message sent
                # 6 s after Proceed missed a first build that had not started): the words, picks and pasted pictures
                # go into their slot now, where the run reads them before its first build; the answer is kept beside
                # it after
                # (a turn nobody typed is kept marked: the run sees the request, never as the user's words)
                kept = _early_note(here, text, picked, pictures, told=nobody_typed)
                why: list[str] = []
                if not REC.add_midrun(here, sid, kept, why=why):
                    # NOT KEPT (the store refused it): said now and alone, with no answer that would promise a build
                    row.update(status="failed", reply=NOT_KEPT, not_kept_why="; ".join(why) or "unknown")
                    raise _Said
                noted.update(kept=kept, into=_where_it_goes(sid, str(kept["id"]), str(job_id or "")))
                # (the console waits on this message's run: engineer_chat.followup)
                row["note"] = str(kept["id"])
                _write_slot(sid, key, {**queued, "status": RUNNING, "began": started, "note": row["note"]})
                _answered(sid, key, earlier)
            if unread is not None:
                raise unread
            if first:
                try:
                    from meshpipeline.engineer.ports import TIMINGS, keep_row
                    keep_row({"role": "before_engineer", "key": key,
                              "queue_wait_s": round(waited - behind_own_s, 2) if waited is not None else None,
                              "behind_own_message_s": behind_own_s,
                              "restore_s": round(time.time() - started, 2)}, here / TIMINGS)
                except Exception:  # noqa: BLE001 - a timing line never stops the turn
                    logger.info("engineer chat: the wait was not kept - session=%s", session_id, exc_info=True)
            seen.clear()
            life.update(at=time.time(), waits=False)
            talk = _talk(here, session_id=sid, owner_id=owner_id, text=text, before=before, nobody_typed=nobody_typed, told=told,
                         faces=picked, source=source, images=pictures,
                         running=running, on_tool=doing, into=noted["into"], on_reply=shown,
                         on_live=None if silent else live, again=silent, on_check=lambda: hold_for_check(sid, key), on_wait=waits,
                         stored=stored, purpose=purpose, context=context, named=list(named or []), flow=flow, seen=seen,
                         job_id=str(job_id or ""))
            reply, plan, note, proceed = asyncio.run(_unless_quiet(talk, quiet))
            ended_by = str(seen.get("stopped_by") or "")
            if ended_by in (MODEL_DOWN, REFUSED, OUR_REQUEST) and row["status"] != DONE:
                return True         # (nothing of this go is kept)
            if ended_by == "stop" or seen.get("unstored"):
                row.update(status=STOPPED, reply=reply, stopped=True, plan=plan if not running else "",
                           proceed=bool(proceed) and not running)
            elif ended_by and row["status"] != DONE:
                # (it ended without an answer, in Opus's own words: the message has none yet)
                row.update(status="failed", **({"reply": reply} if reply else {}))
            elif reply or seen.get("nothing_to_say"):
                row.update(status=DONE, reply=reply, plan=plan if not running else "",
                           proceed=bool(proceed) and not running)
            if noted["kept"] is not None:
                # while a run is going the run owns the record: the message was kept beside it before the answer; the
                # answer (and the picked faces' picture) now joins it, and the record takes both in when the run ends
                if note:
                    REC.add_answer(here, sid, str(noted["kept"]["id"]), str(note.get("answer") or ""),
                                   list(note.get("chat") or []), list(note.get("pictures") or []),
                                   about=str(note.get("about") or ""))
                # the run's engineer was already done when this was kept (the job was saving or uploading): its end
                # has looked for messages already, so this message's change is put on the card here (claimed once)
                if job_id and REC.run_over(sid, str(job_id)):
                    from meshpipeline.application.engineer_followup import after_run
                    asyncio.run(after_run(str(job_id)))
            if not running and purpose == "fea":
                # (a part checked before it was FEA gets its walls measured for the panel: CAD work, for the geometry
                # worker)
                from meshpipeline.application import geometry_check as GC
                from meshpipeline.contracts.geometry_check import enqueue_wall_measure
                if GC.walls_missing(sid):
                    enqueue_wall_measure(session_id=sid, owner_id=owner_id)
            return False
        except _Said:
            return False
        except _Quiet:
            logger.warning("engineer chat: nothing moved in the talk turn for %.0f s - session=%s", QUIET_S, session_id)
            return row["status"] != DONE and not turn.stopped
        except Exception:  # noqa: BLE001 - asked once more when nothing was answered yet; then said plainly
            logger.warning("engineer chat: the talk turn failed - session=%s", session_id, exc_info=True)
            return row["status"] != DONE and not turn.stopped
        finally:
            shutil.rmtree(here, ignore_errors=True)

    over = threading.Event()
    beats = threading.Thread(target=beat, name=f"talk-beat-{key[:8]}", daemon=True)
    beats.start()
    try:
        if once(True):
            # ASKED ONCE MORE, BY ITSELF (20 Dec: never silent, never a dead end): the page is told in one plain line
            line(RETRY_WORDS, chat_push.RETRYING)
            logger.info("engineer chat: the turn broke off - it is asked once more - session=%s", sid)
            once(False)
    finally:
        over.set()
        beats.join(timeout=UNWIND_S)          # (a late beat never writes over the next turn's)
        CX.end_turn(sid, key)
    if row["status"] == "failed" and row.get("note") and row["reply"] == NO_ANSWER:
        row["reply"] = RUN_HAS_IT
    if row["status"] in (DONE, STOPPED):
        _answered(sid, key, earlier)
    elif row.get("in_record"):
        for r in earlier:       # (Opus has their words now, and they still have no answer)
            _write_slot(sid, str(r["key"]), {**r, "in_record": True})
    # A TURN THAT BEGAN WHILE THE PART WAS BEING READ: once there is more of it and nothing else of the user's is queued,
    # Opus goes on by itself, once (_continue) - with no answer to one the user stopped, but a card that waits is held
    # against the facts all the same
    unread, waiting = bool(seen.get("unread")) and row["status"] != STOPPED, bool(seen.get("waiting"))
    if unread and unasked is None:
        row["answered_unread"] = True
    if or_else and (row["status"] == "failed" or not row["reply"]) and row["status"] != STOPPED:
        row.update(status=DONE, reply=or_else)
    if silent and seen.get("run_began"):
        row["reply"] = ""              # (Proceed was pressed meanwhile: nothing of it was carried out, and the run has the facts)
    if silent and row["status"] == "failed":
        row["reply"] = ""              # (nobody asked: the card stands as saved, and the log says why)
        logger.warning("engineer chat: the card was not checked against the part again - session=%s", sid)
    try:
        if unasked is not None:
            # its reply in its own slot, then the push: a page watching fetches it; one that is not finds it in the
            # history
            CX.unasked_said(sid, key, {k: row[k] for k in ("status", "reply") if k in row})
            if not running:
                _keep_plan(sid, key, row)
        else:
            _settle(sid, key, row)
    except Exception:  # noqa: BLE001 - said in the log; the history then lacks this reply
        logger.warning("engineer chat: a turn's reply was not kept - session=%s", session_id, exc_info=True)
    try:
        _turn_ended(sid, key, status=row["status"], unread=unread, waiting=waiting)
    except Exception:  # noqa: BLE001 - the line is read again by the next turn
        logger.warning("engineer chat: the turn's end was not kept - session=%s", session_id, exc_info=True)
    _checked(sid, key)
    # the checked reply is ready: the page fetches it now
    if not silent or row["reply"]:
        chat_push.publish(sid, key, row["status"])
    if unread or waiting:
        try:
            _continue(sid, _reading_now(sid))
        except Exception:  # noqa: BLE001 - the reading's next step goes on instead (wake_reading)
            logger.warning("engineer chat: the part read did not go on - session=%s", session_id, exc_info=True)
    return {"status": row["status"]}


def plan_record(session_id: str) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    """The plan as Opus's record holds it (engineer/session's s) and the part's facts, read outside a turn; None with no
    record."""
    from meshpipeline.engineer import record as REC
    with tempfile.TemporaryDirectory(prefix="engineer-plan-") as tmp:
        try:
            if not REC.restore(str(session_id), Path(tmp)):
                return None
            s = json.loads((Path(tmp) / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("engineer chat: the plan's record was not read - session=%s", session_id, exc_info=True)
            return None
        return (s, _scene_facts(SimpleNamespace(dir=tmp))) if isinstance(s, dict) else None


def _scene_facts(session: Any) -> dict[str, Any] | None:
    """The part's facts as the session plans on them (scene/scene.json), None when it has none yet."""
    try:
        got = json.loads((Path(session.dir) / "scene" / "scene.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return got if isinstance(got, dict) else None


def _plan_card(session_id: str, session, began: float) -> None:
    """OPUS'S PLAN IS THE CARD (Areen, 18 Dec: one live card, started only by its Proceed): what the record would build
    now - the plan told, the commands set, the mesher - changes the card in front in place; the same again leaves it as
    it is. A study, family or version card put up during this very turn is the newer one and stays, and so does one in
    front of a plan nothing has been said about since. A plan taken back takes its card back. Never raises."""
    from meshpipeline.application import card_rule as CR
    from meshpipeline.contracts.engine_text import without_tool_names
    from meshpipeline.engineer.session import _effective
    sid = str(session_id)
    try:
        s = session.s
        row = CR.front(sid)
        if _run_took_over(sid, began) or (row is not None and CR.is_starting(row)):
            return      # (Proceed was pressed while this turn was ending: the run has the plan, and no second card goes up)
        if not s.get("plan_to_build"):
            if row is not None and row.get("kind") == "plan" and row.get("state") == CR.WAITING:
                CR.withdraw(sid)
            return
        plan = str(s.get("card_plan") or "").strip()
        purpose = str(getattr(session, "purpose", "") or s.get("purpose") or "fea")
        flow = str(s.get("flow") or "")
        what = CR.finger(plan, sorted(_effective(s.get("controls") or [])), s.get("engine"), s.get("delivered"), purpose,
                         flow)
        # (a card taken back - CR.front still returns it, WITHDRAWN - is in front of nothing: the plan goes up)
        if row is not None and row.get("kind") != "plan" and row.get("state") != CR.WITHDRAWN:
            if float(row.get("at") or 0.0) >= began:
                return
            if not session.t.get("plan_given") and row.get("last_plan") == what:
                return
        from meshpipeline.application import card_form as CF
        if row is not None and row.get("kind") == "plan" and row.get("state") == CR.WAITING and CF.untaken(sid, s):
            return      # (the user saved the card after this turn began: the card stays as saved; the next turn takes it)
        # (Opus's own line, while it says what its commands do; what is set is the form's rows alone)
        line = without_tool_names(CF.plan_line(s))
        rows = [[CF.PLAN_LINE, line]] if line else []
        # (with a mesh delivered, Opus's next plan is a change to it: the card says so)
        title = CR.title("change", "the delivered mesh") if s.get("delivered") else CR.title("plan")
        # (its press names the run it changes, so the page holds that mesh as "being changed": card_press._start_plan)
        # THE CARD AS A FORM (brief item 5): the same plan, row by row, from the record (application/card_form)
        from meshpipeline.application import card_part as CARD
        CR.put_up(sid, "plan", None, title, rows=rows, what=what,
                  **({"data": {CR.OF_DELIVERED: True}} if s.get("delivered") else {}),
                  form=CF.plan_form(s, purpose=purpose, facts=_scene_facts(session), flow=flow), part=CARD.part_of(sid),
                  began=began)       # (looked at once more: the rows of a big part take a moment, and Proceed may come in it)
    except Exception:  # noqa: BLE001 - the reply stands; the card in front is unchanged
        logger.warning("engineer chat: the plan's card was not brought up to date - session=%s", sid, exc_info=True)


def _facts_on_card(session_id: str, session) -> None:
    """THE CARD TAKES IN WHAT HAS BEEN MEASURED SINCE its plan was made on the part's basics (card_form.with_facts): the plan
    that waits, nothing else of it touched. One that was started stays as it was pressed. Never raises."""
    from meshpipeline.application import card_form as CF
    from meshpipeline.application import card_rule as CR
    sid, s = str(session_id), session.s
    try:
        row = CR.front(sid) or {}
        if row.get("state") != CR.WAITING or row.get("kind") != "plan" or not row.get("form") or CR.older_plan(row) \
                or CF.untaken(sid, s):
            return
        form = CF.with_facts(row["form"], s, purpose=str(getattr(session, "purpose", "") or s.get("purpose") or "fea"),
                             facts=_scene_facts(session), flow=str(s.get("flow") or ""))
        if form is not None:
            CR.hold_form(sid, str(row["id"]), int(row.get("revision") or 0), form)
    except Exception:  # noqa: BLE001 - the plan stands as it is on the card; the build reads the part itself
        logger.warning("engineer chat: the card did not take the part's facts in - session=%s", sid, exc_info=True)


async def _talk(here: Path, *, session_id: str, owner_id: str, text: str, faces: list, nobody_typed: bool = False,
                source: dict | None, images: list | None = None,
                running: bool = False, on_tool=None, into: str = "",
                on_reply=None, purpose: str = "fea", on_live=None,
                context: dict | None = None, named: list | None = None,
                flow: dict | None = None, seen: dict | None = None,
                told: str = "", job_id: str = "", before: str = "", on_wait: Callable[[str, bool], Awaitable[None]] | None = None,
                stored: Callable[[], bool] = lambda: True, again: bool = False, on_check: Any = None) -> tuple[str, str, dict | None, bool]:
    """One talk turn on the record in `here`: (the reply, the plan, the mid-run note, whether a plan waits to be
    built). `seen` (run_talk's) gets how the turn went: "unread" (it began before the part's basics were read), "waiting"
    (it began with them, while the rest was still measured) and
    "stopped_by" (engineer/session's rail: "stop" for the chat's Stop, MODEL_DOWN when the model could not be
    reached). A stopped turn's reply is what it had written, without the session's own "Stopped." word.
    `nobody_typed`: a turn the app or a card's press started (run_talk): its text is told to Opus as a fact of the turn,
    never kept as the user's words (the record's said list, which the quote check reads) or as their chat message -
    while a run goes too. `told` (ask's: what the app did for the message) and the named faces' line are code's text:
    told to Opus in the same fact slot, after any words typed, never joined to them (wave 12 decision 1). `before`: what the
    user typed in earlier messages that had no answer, their words like this one's. `on_wait`: told when Opus can't be reached
    and when it answers again - the turn waits as long as that takes. `stored`: stores the record; nothing the turn set or
    said is shown before it has (False: the user stopped it meanwhile, and seen["unstored"] says so).
    `again`: the card looked at once more against the part after the user changed it (CHECK_KIND): Opus is asked only when
    that changed a fact of the plan, and may answer nothing (seen["nothing_to_say"]). `on_check`: called when a plan goes on
    the card while Opus still looks at it against the part."""
    from meshpipeline.application.build_ledger import read_builds
    from meshpipeline.application.engineer_part import chat_part
    from meshpipeline.engineer.ports import TIMINGS, keep_row, router_checker, router_engineer
    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines import fea_engineer as FE

    # THE PART, AS FAR AS IT HAS BEEN READ (18 Dec): its reading began at the upload; until it lands, or when it failed,
    # the turn answers now from the facts there are, and says so - it never waits (application/engineer_part)
    began = time.time()
    part = await asyncio.to_thread(chat_part, here, session_id, owner_id, source, purpose, on_tool,
                                   **({"flow": flow} if flow else {}))
    keep_row({"role": "part", "seconds": round(time.time() - began, 2), **part.reading}, here / TIMINGS)
    seen = seen if seen is not None else {}
    going_on, basics = str(part.reading.get("state") or "done") == "running", bool(part.reading.get("basics"))
    seen["unread"], seen["waiting"] = going_on and not basics, going_on and basics
    route, name, check, step = part.route, part.name, part.check, part.upload
    session = EngineerSession(here, purpose=purpose, routes={name: route},
                              engineer=router_engineer(session_id, owner_id),
                              checker=router_checker(session_id, owner_id), final_check=check,
                              # (the workspace's tools and hooks know whose chat this is: engineer/ws_registry)
                              session_id=session_id)
    session.part_reading = part.reading
    if not running:
        session.on_flow("" if purpose != "cfd" else "internal" if flow else "external")
    session.on_tool = on_tool
    # (a message during a run: the run it is about, read as it stands - engineer/ws_tools/take_ready)
    session.run_job = job_id if running else ""

    async def on_route(analysis: str) -> dict:
        # THE MESSAGE MEANT ANOTHER ANALYSIS (engineer/ws_tools/route_set): this turn goes on as that job, on its route
        from meshpipeline.application import plan_record as PLAN
        to, topology = PLAN.ANALYSES[analysis]
        through = await asyncio.to_thread(flow_set, session_id) if topology == "internal" else None
        now = await asyncio.to_thread(chat_part, here, session_id, owner_id, source, to, on_tool,
                                      **({"flow": through} if through else {}))
        mark_early(session_id, to)
        return session.adopt(purpose=to, flow=topology, routes={now.name: now.route}, final_check=now.check,
                             reading=now.reading)
    session.on_route = on_route
    session.on_live, session.on_wait = on_live, on_wait
    # THE PART'S BUILDS (workspace A1): look_builds / look_build read the ledger's copy beside the record
    session.builds_of = lambda: read_builds(session_id)
    # ...and its looks read any build of the part by its number, a family's or a study's too (19 Dec)
    from meshpipeline.application.study_workers import ledger_entry
    session.ledger_build = lambda n: ledger_entry(session_id, n, here / "part_builds")
    # (nothing said yet of what the mesh is for: no plan, so no card - 18 Dec; until Opus's set_route sets it in this
    # very turn: its plan goes on the card in this reply)
    def unsaid() -> bool:
        return purpose_unsaid(session_id)
    if on_reply is not None:
        # (the record, then the plan's card, then the reply: a card never shows what no record holds, and a page that
        # fetches the reply finds the card it speaks of)
        def said(text: str) -> None:
            session.save()
            if not stored():
                seen["unstored"] = True
                return
            if not running and not seen.get("run_began") and not unsaid():
                _plan_card(session_id, session, began)
            from meshpipeline.contracts.user_notes import without_lead
            on_reply(without_lead(text), str(session.s.get("card_plan") or ""), bool(session.s.get("plan_to_build")),
                     bool(session.t.get("corrected")))
        session.on_reply = said

        def card_first() -> None:
            # THE CARD AS SOON AS THERE IS A PLAN: it goes up now, and its Proceed waits while Opus compares it with the part
            if not running and not unsaid() and not _run_took_over(session_id, began):
                if on_check is not None:
                    on_check()
                _plan_card(session_id, session, began)
        session.on_plan = card_first
    read_before = str(session.s.get("part_reading") or "done")      # (where the last turn left it)
    if not session.s.get("scene_from") and step:
        session.s["scene_from"] = {"file": "upload", "sha256": FE._sha256(step)}
    from meshpipeline.contracts.user_notes import without_lead
    words = without_lead(text).strip()      # (the app's own marks are never the user's words to Opus)
    picks = _picks(faces, text)
    # (the message's context: what the workspace's chip said it is about, kept in the turn as session.t["context"])
    ctx: dict = {"context": context} if context else {}
    facts = str(told or "").strip()
    if not words or nobody_typed:
        # A TURN NOBODY TYPED (wave 12 decision 1): the app's text, or what the turn is when no words came (FIRST_ASK,
        # pictures or picks alone), is told to Opus as a fact of the turn - never kept as the user's words (s["said"],
        # which the quote and numbers checks read), whether or not a run is going
        ctx["pressed"], words = words or unworded(images, picks), ""
    words = "\n\n".join(w for w in (before.strip(), words) if w)
    if named and session.s.get("named_told") != list(named):
        # THE FACES THE USER NAMED WITH A ROLE (19 Dec): told once, and again when they change; Opus places them
        facts += FE.named_said(list(named))
        session.s["named_told"] = list(named)
    if not running and (after := await asyncio.to_thread(told_next, session_id)):
        facts += "\n" + after
    if not running and (basics or str(part.reading.get("state") or "done") == "done"):
        # THE USER'S SAVES ON THE CARD (Areen, 21 Dec: Save, then Proceed) go into the record before Opus reads it:
        # their commands are set (source from card), and this turn's context says what was saved (card_form.take; the
        # turn_context hook engineer/ws_tools/card_saved). (Not before the part's basics are read: its places are checked
        # on the part as read - the build takes them.)
        from meshpipeline.application import card_form as CF
        await asyncio.to_thread(CF.take, session, session_id)
        if read_before != "done" and not going_on:
            await asyncio.to_thread(_facts_on_card, session_id, session)
    if facts.strip():
        # (the app's own text for this turn rides in the fact slot: after the user's words, never joined to them)
        ctx["pressed"] = (ctx["pressed"] + "\n\n" + facts.strip()) if "pressed" in ctx else facts.strip()
    if again:
        from meshpipeline.engineer.ws_tools import plan_check as PC
        if not await PC.changed(session):
            session.save()             # (the Save's commands are in the record; what they come to on the part is the same)
            if not stored():
                seen["unstored"] = True
            seen["nothing_to_say"] = True
            return "", str(session.s.get("card_plan") or ""), None, bool(session.s.get("plan_to_build"))
        session.may_say_nothing = True
        commands = [dict(c) for c in session.s.get("controls") or []]
    out = await session.talk(words, picks=picks, images=images, running=running, into=into, **ctx)
    session.save()
    seen["stopped_by"] = str(session.t.get("stopped_by") or "")
    if seen["stopped_by"] in (MODEL_DOWN, REFUSED, OUR_REQUEST):
        return "", "", None, False          # (nothing of it is kept: run_talk asks again, or keeps the message for the next)
    if not seen.get("unstored") and not stored():
        seen["unstored"] = True
    if again and session.t.get("nothing_to_say"):
        seen["nothing_to_say"] = True
        if commands == [dict(c) for c in session.s.get("controls") or []]:
            return "", str(session.s.get("card_plan") or ""), None, bool(session.s.get("plan_to_build"))
    if not running and not unsaid() and not seen.get("unstored") and not seen.get("run_began"):
        _plan_card(session_id, session, began)       # (a turn that ended on a question has changed the plan too)
    if str(session.s.get("part_reading") or "done") != read_before:
        # (the reading moved on since the last turn: the page reads the card and the reading again - GET /chat/card)
        from meshpipeline.application import card_rule as CR
        CR.push_changed(session_id)
    if session.part_reading.get("state") != "done" and not session.part_reading.get("basics"):
        # (a stand-in is never kept as the conversation's part; the basics are the part itself, and a run finds the faces
        # of the plan by them)
        shutil.rmtree(here / "scene", ignore_errors=True)
    said_now = [m for m in out.messages if m.strip()]
    if seen["stopped_by"] == "stop":
        # STOP KEEPS WHAT WAS WRITTEN (20 Dec): the replies said before the stop, else the text that had streamed
        said_now = [m for m in said_now if m.strip() != STOPPED_WORD]
        live = getattr(session, "_live", None)
        if not said_now and live is not None and str(getattr(live, "reply_text", "") or "").strip():
            said_now = [str(live.reply_text)]
    reply = without_lead("\n\n".join(said_now))
    return (reply, str(session.s.get("card_plan") or ""), (session.midrun_note() if running else None),
            bool(session.s.get("plan_to_build")))


__all__ = ["EARLY_CFD", "EARLY_FEA", "EARLY_UNSAID", "FACTS_KIND", "FIRST_ASK", "NO_ANSWER", "OPUS_AWAY", "OWED", "PART_READ_KIND",
           "OVERDUE_S", "RETRY_WORDS", "STOPPED", "UNSAID_LINE", "WAKE", "applies", "ask", "busy", "collect",
           "early_route", "flow_set", "flow_through", "keep_unasked", "mark_early", "owed", "owns", "plan_record", "purpose_unsaid",
           "route_read", "run_talk", "running_key", "slot", "solid_path", "superseded", "turn_keys", "turn_route", "unanswered",
           "wake_reading"]
