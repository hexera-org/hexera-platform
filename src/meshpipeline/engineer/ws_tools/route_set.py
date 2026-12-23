# Responsibility: OPUS SAYS WHAT THE PART IS MESHED FOR, FROM ANY MESSAGE (Areen, 22 Dec: "if Opus interprets your message and
#   you say internal flow or external flow, it will make the card either for internal flow or external flow"): no word
#   pattern reads it on Opus's part; Opus reads the user's words itself, before a plan, at it, and after a run that
#   failed or ended, and its set_route sets it - FEA solid, CFD around, CFD through. What the part is meshed
#   as (a solid, a thin sheet, a mix, 2D) is a setting of that plan (set_mesh_as), never a route.
# Owns: the set_route tool, the turn_context hook that tells Opus what is set, and the note the tool leaves for the API
#   (route_set.json beside the engineer's chat state).
# IN THE SAME TURN: the plan's record (application/plan_record) is written at once, the turn goes on as that job
#   (engineer/session.adopt: its mesher, its commands, a plan from nothing), and the card at the turn's end is that kind of
#   card. No part check opens again, nothing is confirmed, no second message is needed.
# Boundaries: the worker never touches the database, so two things are left to the API once the turn's reply is collected
#   (api/v1/chat._route_set): an older record of a 2D session goes, and a part check that waited for the route is queued. Never during a run.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/plan_record.py, application/card_rule.py
#   (quoted), application/chat_extras.py (the turn), application/engineer_chat.py (binds the turn to the route).
from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import time
from pathlib import Path
from typing import Any

from meshpipeline.application.plan_record import WHAT
from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.tools import _tool

logger = logging.getLogger(__name__)

#: the note Opus's set_route leaves for the API, beside the engineer's chat state
ROUTE_SET = "route_set.json"
ASKED, DONE, FAILED = "asked", "done", "failed"
#: the turn nobody typed when a turn set the route and ended with no plan on the card and no question asked
FOLLOW_KIND = "route set"
FOLLOW_TEXT = ("[Nobody typed this. The part is meshed for this now, from the user's words: {what}. No plan is on the card "
               "yet. If they asked for a mesh, make the plan now and show it. Otherwise answer anything still open in one "
               "short line, or ask what is missing. Repeat nothing they were told.]")


def _key(session_id: str, name: str = ROUTE_SET) -> str:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), name)


def _read(session_id: str, name: str = ROUTE_SET) -> dict[str, Any] | None:
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=_key(session_id, name)))
    except Exception:  # noqa: BLE001 - none kept
        return None
    return got if isinstance(got, dict) else None


def _write(session_id: str, row: dict[str, Any]) -> bool:
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ROUTE_SET
            p.write_text(json.dumps(row), encoding="utf-8")
            get_object_store().upload_file(local_path=p, object_key=_key(session_id), content_type="application/json")
    except Exception:  # noqa: BLE001 - the tool says it was not kept
        logger.warning("route set: the note was not kept - session=%s", session_id, exc_info=True)
        return False
    return True


# ------------------------------------------------------------------------------------------------ the API's side
def keep(session_id: str, key: str, *, analysis: str, said: str, why: str, was: str = "") -> bool:
    """Opus's set_route for turn `key`, noted for the API. False when it could not be kept. `was`: what the part was meshed for until now."""
    return _write(session_id, {"key": str(key), "analysis": str(analysis), "said": str(said), "why": str(why),
                               "state": ASKED, "at": time.time(), "was": str(was)})


def pending(session_id: str, key: str | None = None) -> dict[str, Any] | None:
    """The note the API has not taken yet (of turn `key` when given); None when there is none."""
    row = _read(session_id)
    if not row or row.get("state") != ASKED or not row.get("key"):
        return None
    return row if key is None or str(row.get("key")) == str(key) else None


def settled(session_id: str, row: dict[str, Any], state: str) -> None:
    """The note taken (DONE) or dropped (FAILED: the session is gone)."""
    _write(session_id, {**row, "state": state, "settled_at": time.time()})


def follow_text(row: dict[str, Any]) -> str:
    """The follow-up turn's words for a route Opus set and meshes."""
    return FOLLOW_TEXT.format(what=WHAT.get(str(row.get("analysis") or ""), "the route you set"))


def follow_due(row: dict[str, Any], slot: dict[str, Any] | None, *, asked: bool) -> bool:
    """WHETHER THE ONE TURN NOBODY TYPED FOLLOWS the turn that set route `row`: only when that turn left no card and
    asked nothing (`slot`: its reply slot, `asked`: it ended on a question of Opus's) - never "the plan comes next" and
    nothing. Never for a flow with through or around not said, nor when the turn
    began while the part was being read (the chat flow's one continuation brings the plan when the reading ends)."""
    from meshpipeline.application import engineer_chat as EC
    if str(row.get("analysis") or "") == "cfd" or (slot or {}).get("answered_unread"):
        return False
    return not EC._has_card(slot or {}) and not asked


def _early(session_id: str) -> str | None:
    """The route the API kept for this turn (engineer_chat.mark_early): "fea", "cfd", "" (not said), "plan" (the plan
    step or after), or None when none was kept."""
    from meshpipeline.application import engineer_chat as EC
    row = _read(session_id, EC.EARLY)
    return str(row.get("route") or "") if row is not None else None


@REG.tool(_tool(
    "set_route",
    "Say what the part is meshed for, from the user's words. No code reads it from their words. Call it whenever a "
    "message means it, in any phrasing or language, and again whenever a message means another one: before a plan, with "
    "a plan on the card, or after a run that failed or finished ('stress in the pipe wall from the water flowing through "
    "it' is FEA; 'CFD around the heat sink' is a flow around it; 'actually it's external' is a flow around it). It is in "
    "force at once and the card becomes that kind of card in this same reply: another analysis starts a new plan, so go "
    "on here with the mesher, the commands and the plan for it. Never say the plan comes next, never send the user to a "
    "part check, never ask them to confirm. analysis: fea (the part's own mesh, structural), external_cfd (flow "
    "around it: a far field), internal_cfd (flow through it: inlets and outlets), cfd (a flow, through or around not "
    "said). A shell, a mid-surface or plate model, sheet and solid together, a 2D plane-stress or plane-strain model are "
    "all fea, and a 2D flow is external_cfd or internal_cfd: what the part is meshed as is a setting on that card "
    "(set_mesh_as), never another kind of job. Never for a question that only mentions an analysis.",
    {"said": {"type": "string", "description": "the user's own words from this message that say what the mesh is for"},
     "why": {"type": "string", "description": "what you read, in a few plain words"},
     "analysis": {"type": "string", "enum": ["fea", "external_cfd", "internal_cfd", "cfd"]},
     },
    ["said", "why", "analysis"],
    {"said": "stress in the pipe wall from the water flowing through it", "why": "a structural load on the wall",
     "analysis": "fea"}))
async def set_route(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.application import plan_record as PLAN
    sid = str(session.session_id)
    said, why = str(args.get("said") or "").strip(), str(args.get("why") or "").strip()
    analysis = str(args.get("analysis") or "").strip()
    if analysis not in PLAN.ANALYSES:
        return {"refused": f"'{analysis}' is not a route: one of {', '.join(PLAN.ANALYSES)}"}
    refused = CR.quoted(session, said)
    if refused:
        return {"refused": refused}
    t = getattr(session, "t", None) or {}
    if bool(t.get("running")) or t.get("mode") == "build":
        return {"refused": "a run of this part is going: what it is meshed for is changed before a run or after it. Tell "
                           "the user: press Stop on the run or wait for it to end, then say it again"}
    from meshpipeline.application import study_lead as LEAD
    going = await asyncio.to_thread(LEAD.running_study, sid)
    if going:
        return {"refused": f"'{going}' is still building on the part as it is: end it first (end_study) when their words "
                           "ask for that, or tell them to change it when it has finished"}
    turn = CX.current(sid)
    was = PLAN.analysis(await asyncio.to_thread(PLAN.read, sid))
    not_kept = {"refused": "it could not be kept just now, so nothing changed: ask the user to send the message again"}
    if await asyncio.to_thread(PLAN.set_analysis, sid, analysis, said=said, why=why) is None:
        return not_kept
    if was != analysis and was:
        # (nothing on the card was for this: a plan, a study or a family of the other analysis can start no more)
        await asyncio.to_thread(CR.withdraw, sid)
    if turn is not None:
        await asyncio.to_thread(lambda: keep(sid, turn.key, analysis=analysis, said=said, why=why,
                                               was=was))
    if analysis == PLAN.CFD:
        return {"kept": True, "says": f"set: {WHAT[analysis]}. Ask in one short line whether the flow goes through "
                                      "the part or around it; make no plan until they say"}
    job = await session.on_route(analysis) if getattr(session, "on_route", None) is not None else {}
    return {"kept": True, **job, "says": (
        f"set: {WHAT[analysis]}, in force now. Go on in this same reply: look at the part, choose the mesher, set the "
        "commands you would build with and give the whole plan - it goes on the card with its Proceed. "
        + ("Set every opening's role first (set_stage_openings; as_suggested true when the suggestions fit what they "
           "said): the card's Proceed waits for an inlet and an outlet. " if analysis == PLAN.INTERNAL else "")
        + "If the part is still being read, say what you understood, that you are still reading it and roughly how long, "
          "and that the plan comes as soon as it is read: it then comes by itself. Never say the plan comes next in any "
          "other case.")}


# ---------------------------------------------------------------------------------------------------- the hook
@REG.hook("turn_context")
def route_in_force(session) -> str | None:
    """What the part is meshed for, every turn: Opus reads each message against it."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.application import plan_record as PLAN
    sid = str(getattr(session, "session_id", "") or "")
    early = _early(sid) if sid else None
    if early is None:
        return None
    to = PLAN.analysis(PLAN.read(sid))
    if not to and early == "plan":
        # (a part planned before its record was kept: what its plan is for)
        to = PLAN.FEA if str(getattr(session, "purpose", "") or "fea") == "fea" else PLAN.CFD
    said = (f"WHAT THE PART IS MESHED FOR: {WHAT.get(to, 'nothing set yet')}. The card is that kind of card. No code "
            "reads it from the user's words: read them yourself, in any language and any phrasing, in every message. "
            "When a message means another one, call set_route with their words first, then plan for it in this same "
            "reply. A sheet, a mix or a 2D model is a setting on this card (set_mesh_as), not another analysis.")
    if early in (EC.EARLY_FEA, EC.EARLY_CFD) and EC.no_card_yet(sid):
        # (a route already set - by an earlier message's turn too: it is never asked for again, and the plan is owed)
        said += (" They have said what the mesh is for: never ask it again. No plan is up yet: unless the part is "
                 "still being read or something must be asked first, make the plan in this reply, with its card.")
    return said


__all__ = ["ASKED", "DONE", "FAILED", "FOLLOW_KIND", "ROUTE_SET", "follow_due", "follow_text", "keep", "pending",
           "route_in_force", "set_route", "settled"]
