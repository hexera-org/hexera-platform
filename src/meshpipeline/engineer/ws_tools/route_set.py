# Responsibility: OPUS SETS THE ROUTE BEFORE THE PLAN STEP (older-routes clean-out, 19 Dec; decision 3, 20 Dec): no
#   word pattern reads what the mesh is for on Opus's part; Opus reads the user's words itself and its set_route sets
#   it - FEA solid, CFD around, CFD through, or not its to mesh (an older route answers: a shell, shell + solid, a 2D
#   plane-stress model, a 2D flow, a drawing). A 2D case is always a hand-off (wave 4 decision 4): the request keeps
#   dimensionality 2D, the API records it on the part, and the kept 2D route sets it up from the next message.
# Owns: the set_route tool, the turn_context hook that tells Opus the route in force, the request record the tool
#   leaves for the API (route_set.json beside the engineer's chat state): kept, then applied once the turn's reply is
#   collected - and what a turn starting before it is applied reads of it (carry), and whether the API's one turn
#   nobody typed follows it (follow_due).
# IN THE SAME REPLY (dev-areen, 20 Dec, session 0ce4b579: "I'll put that plan up next" and no card came): an FEA
#   solid Opus meshes is in force at once, in the turn that set it - the turn's card gate reads it (IN_TURN on the
#   turn) and the early marker is written - so Opus plans and the card goes up in that reply (or, with the part still
#   being read, the chat flow's one continuation brings it). A flow needs a turn on the CFD session (the turn's purpose,
#   its part read and its mesher list are fixed as it starts), so it is the API's one turn nobody typed, at once.
# Boundaries: the worker never touches the database: the tool only keeps the request. The API applies it to the user's
#   message (purpose_map.with_route_set) once the turn's reply is collected (api/v1/chat._route_set, through
#   agents/intake/message.keep_route_set under the session's lock), where every reader of the route - the part
#   check's stage, the intake, engineer_chat.early_route / early_through - reads it. After the part check is
#   confirmed, a change of analysis is reopen_part_check's (engineer/ws_tools/study_lead), never this tool's.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/purpose_map.py, application/card_rule.py
#   (quoted), application/chat_extras.py (the turn), application/engineer_chat.py (the early route kept for the turn).
from __future__ import annotations

import json
import logging
import tempfile
import time
from pathlib import Path
from typing import Any

from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.tools import _tool

logger = logging.getLogger(__name__)

#: the request Opus's set_route leaves for the API, beside the engineer's chat state
ROUTE_SET = "route_set.json"
ASKED, DONE, FAILED = "asked", "done", "failed"
#: the dimensionality a 2D hand-off records on the part (the value the intake, the gates and the engines read)
TWO_D = "2D"
#: the turn nobody typed that follows a route Opus set and meshes: the plan comes on the new route at once
FOLLOW_KIND = "route set"
FOLLOW_TEXT = ("[Nobody typed this. The route you set from the user's words is now in force: {what}. If they asked for a "
               "mesh, make the plan now and show it. Otherwise answer anything still open in one short line, or ask "
               "what is missing. Repeat nothing they were told.]")
#: what each analysis is, in plain words (the follow-up turn and the hook)
WHAT = {"fea": "an FEA solid (structural)", "external_cfd": "CFD, the flow around the part",
        "internal_cfd": "CFD, the flow through the part", "cfd": "CFD, through or around not said yet"}
#: on the turn (EngineerSession.t): the analysis Opus set in this very turn and meshes now - the card goes up this turn
IN_TURN = "route_set_in_turn"
#: the early route (engineer_chat.EARLY_*) of each analysis Opus may set; "cfd" (through or around not said) is none yet
_EARLY_OF = {"fea": "fea", "external_cfd": "cfd", "internal_cfd": "cfd", "cfd": ""}
#: the route in force, by the early route the API kept for the turn (engineer_chat.mark_early): set by Opus's set_route
#: or the part check's settled purpose - never read from the words by code (decision 3, 20 Dec)
_GUESS = {"fea": "an FEA solid (structural)", "cfd": "CFD (a flow around or through the part)",
          "": "nothing yet"}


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
        logger.warning("route set: the request was not kept - session=%s", session_id, exc_info=True)
        return False
    return True


# ------------------------------------------------------------------------------------------------ the API's side
def keep(session_id: str, key: str, *, analysis: str, opus: bool, said: str, why: str, two_d: bool = False,
         in_turn: bool = False) -> bool:
    """Opus's set_route for turn `key`, kept until the API applies it. False when it could not be kept. `two_d`: a 2D
    case (never Opus's to mesh: kept with opus False and dimensionality 2D). `in_turn`: in force in that turn already,
    its plan made there."""
    return _write(session_id, {"key": str(key), "analysis": str(analysis), "opus": bool(opus) and not two_d,
                               "said": str(said), "why": str(why), "dimensionality": TWO_D if two_d else "",
                               "state": ASKED, "at": time.time(), **({"in_turn": True} if in_turn else {})})


def pending(session_id: str, key: str | None = None) -> dict[str, Any] | None:
    """The route Opus set and the API has not applied yet (of turn `key` when given); None when there is none."""
    row = _read(session_id)
    if not row or row.get("state") != ASKED or not row.get("key"):
        return None
    return row if key is None or str(row.get("key")) == str(key) else None


def settled(session_id: str, row: dict[str, Any], state: str) -> None:
    """The request applied (DONE) or dropped (FAILED: the user wrote again first, or the part check was confirmed)."""
    _write(session_id, {**row, "state": state, "settled_at": time.time()})


def follow_text(row: dict[str, Any]) -> str:
    """The follow-up turn's words for a route Opus set and meshes; "" when it does not mesh it (no follow-up)."""
    if not row.get("opus", True):
        return ""
    return FOLLOW_TEXT.format(what=WHAT.get(str(row.get("analysis") or ""), "the route you set"))


def follow_due(row: dict[str, Any], slot: dict[str, Any] | None, *, asked: bool) -> bool:
    """WHETHER THE ONE TURN NOBODY TYPED FOLLOWS the turn that set route `row` (the API starts it once that turn's
    reply is collected; `slot`: that turn's reply slot, `asked`: it ended on a question of Opus's). Never for a route
    Opus does not mesh, nor for a flow with through or around not said (Opus asks that in the turn), nor when the turn
    began while the part was being read (the chat flow's one continuation brings the plan when the reading ends). A
    route in force in its own turn follows only when that turn left no card and asked nothing: never "the plan comes
    next" and nothing."""
    from meshpipeline.application import engineer_chat as EC
    if not follow_text(row) or str(row.get("analysis") or "") == "cfd" or (slot or {}).get("answered_unread"):
        return False
    if row.get("in_turn"):
        return not EC._has_card(slot or {}) and not asked
    return True


def _solid_stage(session_id: str) -> bool:
    """The part check's stage left the part a solid (engineer_chat._stage_says_solid): unknown is a solid."""
    try:
        from meshpipeline.application import shell_check
        return shell_check.stage_choice(str(session_id)) not in ("shell", "mixed")
    except Exception:  # noqa: BLE001 - unknown is the solid, as the run reads it
        return True


def early_of(session_id: str, row: dict[str, Any] | None) -> str:
    """The early route (engineer_chat.EARLY_*) the request `row` puts in force: "fea", "cfd", or "" when it puts none
    (not Opus's to mesh, a flow with through or around not said, an FEA solid on a stage settled as a shell)."""
    if not row or not row.get("opus", True):
        return ""
    route = _EARLY_OF.get(str(row.get("analysis") or ""), "")
    return "" if route == "fea" and not _solid_stage(session_id) else route


def carry(session_id: str, row: dict[str, Any] | None, purpose: str,
          flow: dict | None) -> tuple[str, dict | None, str]:
    """THE ROUTE AN EARLIER TURN SET, FOR A TURN STARTING NOW (application/engineer_chat._route_now): (the turn's
    purpose, its flow, the early route) on request `row`; as given, with "", when it puts no route in force."""
    route = early_of(session_id, row)
    if not route:
        return purpose, flow, ""
    if route == "fea":
        return "fea", None, route
    if str((row or {}).get("analysis")) != "internal_cfd":
        return "cfd", None, route
    inside = flow if (flow or {}).get("flow_topology") == "internal" else None
    return "cfd", inside or {"flow_topology": "internal", "intake_patches": []}, route


def _early(session_id: str) -> str | None:
    """The route the API kept for this turn (engineer_chat.mark_early): "fea", "cfd", "" (not said), "plan" (the plan
    step or after), or None when none was kept."""
    from meshpipeline.application import engineer_chat as EC
    row = _read(session_id, EC.EARLY)
    return str(row.get("route") or "") if row is not None else None


# ---------------------------------------------------------------------------------------------------- the tool
@REG.tool(_tool(
    "set_route",
    "Say what the mesh is for, from the user's words, before the part check is confirmed. No code reads it from their "
    "words: until you set it, the route is not set (the turn's facts say what is in force). Call it as soon as the "
    "user's words say what the mesh is for, in any phrasing or language ('stress in the pipe wall from the water "
    "flowing through it' is FEA; 'CFD around the heat sink' is CFD around it), and again when they change it. "
    "analysis: fea (the part's own solid "
    "mesh, structural), external_cfd (flow around it), internal_cfd (flow through it), cfd (a flow, through or around "
    "not said). opus_meshes: false when their words ask for a mesh you do not make - a shell or mid-surface model, "
    "shell + solid, a 2D plane-stress or plane-strain model, a 2D flow (a 2D CFD section), a drawing - then the older "
    "route answers from the next message; say so in one plain line. two_d: true when their words ask for a 2D case "
    "(a 2D flow or a 2D plane-stress model): it is recorded on the part as 2D and is always handed to the older 2D "
    "route (you make no 2D mesh). Never for a question that only mentions an analysis. After the part check is "
    "confirmed, a change of analysis is reopen_part_check, not this. An FEA solid you mesh is in force at once: go on "
    "in the same reply with the plan and its card - never say the plan comes next.",
    {"said": {"type": "string", "description": "the user's own words from this message that say what the mesh is for"},
     "why": {"type": "string", "description": "what you read, in a few plain words"},
     "analysis": {"type": "string", "enum": ["fea", "external_cfd", "internal_cfd", "cfd"]},
     "opus_meshes": {"type": "boolean", "default": True},
     "two_d": {"type": "boolean", "default": False}},
    ["said", "why", "analysis"],
    {"said": "stress in the pipe wall from the water flowing through it", "why": "a structural load on the wall",
     "analysis": "fea"}))
def set_route(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.application.purpose_map import SET_ANALYSES
    sid = str(session.session_id)
    said, why = str(args.get("said") or "").strip(), str(args.get("why") or "").strip()
    analysis = str(args.get("analysis") or "").strip()
    two_d = args.get("two_d", False) is True
    # (a 2D case is never Opus's to mesh: it is the kept 2D route's whatever opus_meshes says - wave 4 decision 4)
    opus = args.get("opus_meshes", True) is not False and not two_d
    if analysis not in SET_ANALYSES:
        return {"refused": f"'{analysis}' is not a route: one of {', '.join(SET_ANALYSES)}"}
    refused = CR.quoted(session, said)
    if refused:
        return {"refused": refused}
    if bool((getattr(session, "t", None) or {}).get("running")):
        return {"refused": "a run of this part is going: what the mesh is for is set before a run, not during one"}
    if _early(sid) == "plan":
        return {"refused": "the part check is confirmed already: to change what the mesh is for, use "
                           "reopen_part_check"}
    turn = CX.current(sid)
    if turn is not None and CX.unasked(sid, turn.key) is not None:
        # (a turn nobody typed - the part read, a study round: its words are ours, never the user's purpose)
        return {"refused": "this turn was not typed by the user: ask them what the mesh is for"}
    # IN FORCE IN THIS TURN (20 Dec): an FEA solid on a turn asked as FEA - the turn's purpose, part and meshers are
    # already the FEA solid's. A flow needs the CFD session's turn: the API's one turn nobody typed (follow_due).
    in_turn = opus and analysis == "fea" and str(getattr(session, "purpose", "fea") or "fea") == "fea" \
        and _solid_stage(sid)
    if turn is None or not keep(sid, turn.key, analysis=analysis, opus=opus, said=said, why=why, two_d=two_d,
                                in_turn=in_turn):
        return {"refused": "it could not be kept just now, so nothing changed: ask the user to send the message again"}
    if not opus:
        return {"kept": True, **({"dimensionality": TWO_D} if two_d else {}),
                "says": "the older route answers from the user's next message: say in one plain line what they asked "
                        "for and that it is set up on the part check by that route, not meshed by you; make no plan"}
    if in_turn:
        from meshpipeline.application import engineer_chat as EC
        t = getattr(session, "t", None)
        if isinstance(t, dict):
            t[IN_TURN] = analysis                   # (this turn's card gate: engineer_chat._talk)
        EC.mark_early(sid, EC.EARLY_FEA)            # (what the rest of this turn and the next one read)
        return {"kept": True, "says": f"set: {WHAT[analysis]}, in force now. Go on in this same reply: look at the "
                                      "part, set the commands you would build with and give the plan - it goes on "
                                      "the card with its Proceed. If the part is still being read, say what you "
                                      "understood, that you are still reading it and roughly how long, and that the "
                                      "plan comes as soon as it is read: it then comes by itself. Never say the plan "
                                      "comes next in any other case."}
    if analysis == "cfd":
        return {"kept": True, "says": f"set: {WHAT[analysis]}. Ask in one short line whether the flow goes through "
                                      "the part or around it; make no plan until they say"}
    return {"kept": True, "says": f"set: {WHAT[analysis]}. Say in one short line what you read: the plan on this "
                                  "route follows by itself at once, in a message of its own, so make none here"}


# ---------------------------------------------------------------------------------------------------- the hook
@REG.hook("turn_context")
def route_guessed(session) -> str | None:
    """Before the plan step: the route in force (what Opus set, or nothing yet), and that Opus's reading sets it."""
    sid = str(getattr(session, "session_id", "") or "")
    early = _early(sid) if sid else None
    if early is None or early not in _GUESS:
        return None
    said = (f"WHAT THE MESH IS FOR, BEFORE THE PART CHECK IS CONFIRMED: the route in force is {_GUESS[early]}. No "
            "code reads it from the user's words: read them yourself, in any language and any phrasing. When they "
            "say what the mesh is for and it is not that route, call set_route with their words. When they ask "
            "for a mesh you do not make - a shell or mid-surface model, shell + solid, a 2D plane-stress or "
            "plane-strain model, a 2D flow, a drawing - call set_route with opus_meshes false (and two_d true for a 2D "
            "case), even when the route is FEA or CFD.")
    if early:
        # (a route already set - by an earlier message's turn too: it is never asked for again, and the plan is owed)
        from meshpipeline.application import engineer_chat as EC
        if EC.no_card_yet(sid):
            said += (" They have said what the mesh is for: never ask it again. No plan is up yet: unless the part is "
                     "still being read or something must be asked first, make the plan in this reply, with its card.")
    return said


__all__ = ["ASKED", "DONE", "FAILED", "FOLLOW_KIND", "IN_TURN", "ROUTE_SET", "TWO_D", "carry", "early_of",
           "follow_due", "follow_text", "keep", "pending", "route_guessed", "set_route", "settled"]
