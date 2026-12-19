# NOT LOADED YET (the leading "_": ws_registry.load_all skips it): nothing applies its request until
#   engineer_chat.early_route / early_through read purpose_map.opus_route and api/v1/chat._after_reply applies a
#   kept request (HANDOVER.md, open item route-wire). Rename to route_set.py in the same commit as that wiring.
# Responsibility: OPUS SETS THE ROUTE BEFORE THE PLAN STEP (older-routes clean-out, 19 Dec): the word patterns of
#   application/purpose_map are a first guess of what the mesh is for; Opus reads the user's words itself and its
#   set_route wins - FEA solid, CFD around, CFD through, or not its to mesh (an older route answers).
# Owns: the set_route tool, the turn_context hook that tells Opus what the patterns guessed, and the request record the
#   tool leaves for the API (route_set.json beside the engineer's chat state): kept, then applied once the turn's reply
#   is collected.
# Boundaries: the worker never touches the database: the tool only keeps the request. The API applies it to the user's
#   message (purpose_map.with_route_set), where every reader of the route - the part check's stage, the intake,
#   engineer_chat.early_route - reads it. After the part check is confirmed, a change of analysis is reopen_part_check's
#   (engineer/ws_tools/study_lead), never this tool's.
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

logger = logging.getLogger(__name__)

#: the request Opus's set_route leaves for the API, beside the engineer's chat state
ROUTE_SET = "route_set.json"
ASKED, DONE, FAILED = "asked", "done", "failed"
#: the turn nobody typed that follows a route Opus set and meshes: the plan comes on the new route at once
FOLLOW_KIND = "route set"
FOLLOW_TEXT = ("[Nobody typed this. The route you set from the user's words is now in force: {what}. If they asked for a "
               "mesh, make the plan now and show it. Otherwise answer anything still open in one short line, or ask "
               "what is missing. Repeat nothing they were told.]")
#: what each analysis is, in plain words (the follow-up turn and the hook)
WHAT = {"fea": "an FEA solid (structural)", "external_cfd": "CFD, the flow around the part",
        "internal_cfd": "CFD, the flow through the part", "cfd": "CFD, through or around not said yet"}
#: what the patterns guessed, by the early route the API kept for the turn (engineer_chat.mark_early)
_GUESS = {"fea": "an FEA solid (structural)", "cfd": "CFD (a flow around or through the part)",
          "": "nothing: they found no purpose in the words"}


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
def keep(session_id: str, key: str, *, analysis: str, opus: bool, said: str, why: str) -> bool:
    """Opus's set_route for turn `key`, kept until the API applies it. False when it could not be kept."""
    return _write(session_id, {"key": str(key), "analysis": str(analysis), "opus": bool(opus), "said": str(said),
                               "why": str(why), "state": ASKED, "at": time.time()})


def pending(session_id: str, key: str | None = None) -> dict[str, Any] | None:
    """The route Opus set and the API has not applied yet (of turn `key` when given); None when there is none."""
    row = _read(session_id)
    if not row or row.get("state") != ASKED or not row.get("key"):
        return None
    return row if key is None or str(row.get("key")) == str(key) else None


def settled(session_id: str, row: dict[str, Any], state: str) -> None:
    """The request applied (DONE) or dropped (FAILED: the user wrote again first, or the part check was confirmed)."""
    _write(session_id, {**row, "state": state, "settled_at": time.time()})


def applied(messages: list, row: dict[str, Any]) -> list:
    """The conversation with the route Opus set kept on the user's latest message (purpose_map.with_route_set)."""
    from meshpipeline.application import purpose_map as pm
    return pm.with_route_set(messages, str(row.get("analysis") or ""), opus=bool(row.get("opus", True)))


def follow_text(row: dict[str, Any]) -> str:
    """The follow-up turn's words for a route Opus set and meshes; "" when it does not mesh it (no follow-up)."""
    if not row.get("opus", True):
        return ""
    return FOLLOW_TEXT.format(what=WHAT.get(str(row.get("analysis") or ""), "the route you set"))


def _early(session_id: str) -> str | None:
    """The route the API kept for this turn (engineer_chat.mark_early): "fea", "cfd", "" (not said), "plan" (the plan
    step or after), or None when none was kept."""
    from meshpipeline.application import engineer_chat as EC
    row = _read(session_id, EC.EARLY)
    return str(row.get("route") or "") if row is not None else None


# ---------------------------------------------------------------------------------------------------- the tool
def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    # (the shape engineer/tools.py's _tool makes)
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


@REG.tool(_tool(
    "set_route",
    "Say what the mesh is for, from the user's words, before the part check is confirmed. Code's word patterns only "
    "guess it (the turn's facts say what they guessed); your reading wins over theirs from now on. Call it when the "
    "user's words say what the mesh is for and it is not what the patterns guessed, or the patterns found nothing: "
    "words they misread ('stress in the pipe wall from the water flowing through it' is FEA), cooling or heat words on "
    "a flow ('CFD around the heat sink' is CFD around it), another language. analysis: fea (the part's own solid "
    "mesh, structural), external_cfd (flow around it), internal_cfd (flow through it), cfd (a flow, through or around "
    "not said). opus_meshes: false when their words ask for a mesh you do not make - a shell or mid-surface model, "
    "shell + solid, a 2D plane-stress model, a drawing - then the older route answers from the next message; say so "
    "in one plain line. Never for a question that only mentions an analysis. After the part check is confirmed, a "
    "change of analysis is reopen_part_check, not this. Make no plan this turn: the plan comes next, on the route set.",
    {"said": {"type": "string", "description": "the user's own words from this message that say what the mesh is for"},
     "why": {"type": "string", "description": "what you read, in a few plain words"},
     "analysis": {"type": "string", "enum": ["fea", "external_cfd", "internal_cfd", "cfd"]},
     "opus_meshes": {"type": "boolean", "default": True}},
    ["said", "why", "analysis"]))
def set_route(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.application.purpose_map import SET_ANALYSES
    sid = str(session.session_id)
    said, why = str(args.get("said") or "").strip(), str(args.get("why") or "").strip()
    analysis = str(args.get("analysis") or "").strip()
    opus = args.get("opus_meshes", True) is not False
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
    if turn is None or not keep(sid, turn.key, analysis=analysis, opus=opus, said=said, why=why):
        return {"refused": "it could not be kept just now, so nothing changed: ask the user to send the message again"}
    if not opus:
        return {"kept": True, "says": "the older route answers from the user's next message: say in one plain line "
                                      "what they asked for and that it is set up on the part check; make no plan"}
    return {"kept": True, "says": f"set: {WHAT[analysis]}. Say in one short line what you read; make no plan this "
                                  "turn - it comes next, on this route"}


# ---------------------------------------------------------------------------------------------------- the hook
@REG.hook("turn_context")
def route_guessed(session) -> str | None:
    """Before the plan step: what the word patterns guessed the mesh is for, and that Opus's reading wins."""
    sid = str(getattr(session, "session_id", "") or "")
    early = _early(sid) if sid else None
    if early is None or early not in _GUESS:
        return None
    return (f"WHAT THE MESH IS FOR, BEFORE THE PART CHECK IS CONFIRMED: code's word patterns guessed "
            f"{_GUESS[early]}. A guess only: read the user's words yourself, in any language and any phrasing. When "
            "they say what the mesh is for and it is not that guess, call set_route with their words.")


__all__ = ["ASKED", "DONE", "FAILED", "FOLLOW_KIND", "ROUTE_SET", "applied", "follow_text", "keep", "pending",
           "route_guessed", "set_route", "settled"]
