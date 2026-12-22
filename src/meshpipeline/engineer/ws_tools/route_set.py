# Responsibility: OPUS SAYS WHAT THE PART IS MESHED FOR, FROM ANY MESSAGE (Areen, 22 Dec: "if Opus interprets your message and
#   you say internal flow or external flow, it will make the card either for internal flow or external flow"): no word
#   pattern reads it on Opus's part; Opus reads the user's words itself, before a plan, at it, and after a run that
#   failed or ended, and its set_route sets it - FEA solid, CFD around, CFD through - or says the part is not its to mesh
#   (an older route answers: a shell, shell + solid, a 2D plane-stress model, a 2D flow, a drawing). A 2D case is always
#   a hand-off (wave 4 decision 4): the request keeps dimensionality 2D, the API records it on the part, and the kept 2D
#   route sets it up from the next message.
# Owns: the set_route tool, the turn_context hook that tells Opus what is set, and the note the tool leaves for the API
#   (route_set.json beside the engineer's chat state).
# IN THE SAME TURN: the plan's record (application/plan_record) is written at once, the turn goes on as that job
#   (engineer/session.adopt: its mesher, its commands, a plan from nothing), and the card at the turn's end is that kind of
#   card. No part check opens again, nothing is confirmed, no second message is needed.
# Boundaries: the worker never touches the database, so two things are left to the API once the turn's reply is collected
#   (api/v1/chat._route_set): a hand-off is recorded on the conversation, where the older routes read it, and a part
#   check that waited for the route is queued. Never during a run.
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
#: the dimensionality a 2D hand-off records on the part (the value the intake, the gates and the engines read)
TWO_D = "2D"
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
def keep(session_id: str, key: str, *, analysis: str, opus: bool, said: str, why: str, two_d: bool = False,
         was: str = "") -> bool:
    """Opus's set_route for turn `key`, noted for the API. False when it could not be kept. `two_d`: a 2D case (never
    Opus's to mesh: kept with opus False and dimensionality 2D). `was`: what the part was meshed for until now."""
    return _write(session_id, {"key": str(key), "analysis": str(analysis), "opus": bool(opus) and not two_d,
                               "said": str(said), "why": str(why), "dimensionality": TWO_D if two_d else "",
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
    """The follow-up turn's words for a route Opus set and meshes; "" when it does not mesh it (no follow-up)."""
    if not row.get("opus", True):
        return ""
    return FOLLOW_TEXT.format(what=WHAT.get(str(row.get("analysis") or ""), "the route you set"))


def follow_due(row: dict[str, Any], slot: dict[str, Any] | None, *, asked: bool) -> bool:
    """WHETHER THE ONE TURN NOBODY TYPED FOLLOWS the turn that set route `row`: only when that turn left no card and
    asked nothing (`slot`: its reply slot, `asked`: it ended on a question of Opus's) - never "the plan comes next" and
    nothing. Never for a route Opus does not mesh, nor for a flow with through or around not said, nor when the turn
    began while the part was being read (the chat flow's one continuation brings the plan when the reading ends)."""
    from meshpipeline.application import engineer_chat as EC
    if not follow_text(row) or str(row.get("analysis") or "") == "cfd" or (slot or {}).get("answered_unread"):
        return False
    return not EC._has_card(slot or {}) and not asked


def _solid_stage(session_id: str) -> bool:
    """The part check's stage left the part a solid (engineer_chat._stage_says_solid): unknown is a solid."""
    try:
        from meshpipeline.application import shell_check
        return shell_check.stage_choice(str(session_id)) not in ("shell", "mixed")
    except Exception:  # noqa: BLE001 - unknown is the solid, as the run reads it
        return True


def _early(session_id: str) -> str | None:
    """The route the API kept for this turn (engineer_chat.mark_early): "fea", "cfd", "" (not said), "plan" (the plan
    step or after), or None when none was kept."""
    from meshpipeline.application import engineer_chat as EC
    row = _read(session_id, EC.EARLY)
    return str(row.get("route") or "") if row is not None else None


# ---------------------------------------------------------------------------------------------------- the tool
@REG.tool(_tool(
    "set_route",
    "Say what the part is meshed for, from the user's words. No code reads it from their words. Call it whenever a "
    "message means it, in any phrasing or language, and again whenever a message means another one: before a plan, with "
    "a plan on the card, or after a run that failed or finished ('stress in the pipe wall from the water flowing through "
    "it' is FEA; 'CFD around the heat sink' is a flow around it; 'actually it's external' is a flow around it). It is in "
    "force at once and the card becomes that kind of card in this same reply: another analysis starts a new plan, so go "
    "on here with the mesher, the commands and the plan for it. Never say the plan comes next, never send the user to a "
    "part check, never ask them to confirm. analysis: fea (the part's own solid mesh, structural), external_cfd (flow "
    "around it: a far field), internal_cfd (flow through it: inlets and outlets), cfd (a flow, through or around not "
    "said). opus_meshes: false when their words ask for a mesh you do not make - a shell or mid-surface model, "
    "shell + solid, a 2D plane-stress or plane-strain model, a 2D flow (a 2D CFD section), a drawing - then the older "
    "route answers from the next message; say so in one plain line. two_d: true when their words ask for a 2D case "
    "(a 2D flow or a 2D plane-stress model): it is recorded on the part as 2D and is always handed to the older 2D "
    "route (you make no 2D mesh). Never for a question that only mentions an analysis.",
    {"said": {"type": "string", "description": "the user's own words from this message that say what the mesh is for"},
     "why": {"type": "string", "description": "what you read, in a few plain words"},
     "analysis": {"type": "string", "enum": ["fea", "external_cfd", "internal_cfd", "cfd"]},
     "opus_meshes": {"type": "boolean", "default": True},
     "two_d": {"type": "boolean", "default": False}},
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
    two_d = args.get("two_d", False) is True
    # (a 2D case is never Opus's to mesh: it is the kept 2D route's whatever opus_meshes says - wave 4 decision 4)
    opus = args.get("opus_meshes", True) is not False and not two_d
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
    if not opus:
        if turn is None or not keep(sid, turn.key, analysis=analysis, opus=False, said=said, why=why, two_d=two_d) \
                or not await asyncio.to_thread(PLAN.clear, sid):
            return not_kept
        return {"kept": True, **({"dimensionality": TWO_D} if two_d else {}),
                "says": "the older route answers from the user's next message: say in one plain line what they asked "
                        "for and that it is set up on the part check by that route, not meshed by you; make no plan"}
    if await asyncio.to_thread(PLAN.set_analysis, sid, analysis, said=said, why=why) is None:
        return not_kept
    if was != analysis and was:
        # (nothing on the card was for this: a plan, a study or a family of the other analysis can start no more)
        await asyncio.to_thread(CR.withdraw, sid)
    if turn is not None:
        await asyncio.to_thread(lambda: keep(sid, turn.key, analysis=analysis, opus=True, said=said, why=why,
                                               was=was))
    if analysis == PLAN.CFD:
        return {"kept": True, "says": f"set: {WHAT[analysis]}. Ask in one short line whether the flow goes through "
                                      "the part or around it; make no plan until they say"}
    if analysis == PLAN.FEA and not await asyncio.to_thread(_solid_stage, sid):
        return {"kept": True, "says": "set: FEA, on a part settled as a shell: the older route meshes it. Say so in one "
                                      "plain line; make no plan"}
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
            "reply. When they ask for a mesh you do not make - a shell or mid-surface model, shell + solid, a 2D "
            "plane-stress or plane-strain model, a 2D flow, a drawing - call set_route with opus_meshes false (and "
            "two_d true for a 2D case), even when the route is FEA or CFD.")
    if early in (EC.EARLY_FEA, EC.EARLY_CFD) and EC.no_card_yet(sid):
        # (a route already set - by an earlier message's turn too: it is never asked for again, and the plan is owed)
        said += (" They have said what the mesh is for: never ask it again. No plan is up yet: unless the part is "
                 "still being read or something must be asked first, make the plan in this reply, with its card.")
    return said


__all__ = ["ASKED", "DONE", "FAILED", "FOLLOW_KIND", "ROUTE_SET", "TWO_D", "follow_due", "follow_text", "keep", "pending",
           "route_in_force", "set_route", "settled"]
