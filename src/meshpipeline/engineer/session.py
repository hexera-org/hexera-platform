# Responsibility: One conversation's engineer and its JOB RECORD: the talk before Proceed, every build turn and every change after it; its tools carried out, the checklist locked before each first build (with the product's quality floor always on it), the best mesh kept, the review pass and the product's final code check run inside the loop before delivery, every number said checked against the record, and the safety caps.
# Owns: session.json - the job record: every message said (both sides), the part's scene, every mesh built with its settings and measured numbers, which mesh was delivered at each turn, the locked checklists, every decision and review verdict.
# Boundaries: the model decides what was meant and what to do; this code measures, carries commands out, refuses only
#             what no mesher can take or what breaks the order (say the plan before building; the checklist is locked;
#             a number not in the record is asked about once), and makes sure the user always gets a mesh. It never reads the
#             user's words for meaning.
# Collaborates with: engineer/tools.py, engineer/controls.py, engineer/acceptance.py, engineer/checker.py, engineer/numbers.py, engineer/routes/*.
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from meshpipeline.contracts import build_stop as BS
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import fix_words as FW
from meshpipeline.contracts import last_words as LAST
from meshpipeline.contracts.execution_guard import assert_not_given_up
from meshpipeline.contracts.mesh_execution import machine_due
from meshpipeline.contracts.model_inference import (
    ModelRoundResult,
    assistant_turn,
    effort_mark,
    is_effort_mark,
    tool_result_turn,
)
from meshpipeline.contracts.quality_limits import SKEWNESS_LIMIT
from meshpipeline.contracts.user_notes import where_clicked
from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import asked_built as ASKED
from meshpipeline.engineer import asked_by as AB
from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import catalog as CAT
from meshpipeline.engineer import checker as CHK
from meshpipeline.engineer import closed_openings as LIDS
from meshpipeline.engineer import controls as CTL
from meshpipeline.engineer import finished_spot as FIN
from meshpipeline.engineer import flow_setup as FS
from meshpipeline.engineer import formula as FM
from meshpipeline.engineer import goes_on as GO
from meshpipeline.engineer import handover as HO
from meshpipeline.engineer import missing_air as AIR
from meshpipeline.engineer import numbers as NUM
from meshpipeline.engineer import picture_set as PS
from meshpipeline.engineer import pictures as PIC
from meshpipeline.engineer import places as PL
from meshpipeline.engineer import prompts as PR
from meshpipeline.engineer import reach as RC
from meshpipeline.engineer import ready_mesh as RM
from meshpipeline.engineer import record as REC
from meshpipeline.engineer import stopped as WHERE
from meshpipeline.engineer import talked as TALKED
from meshpipeline.engineer import tools as TL
from meshpipeline.engineer import whole_thread as WT
from meshpipeline.engineer import ws_registry as WS
from meshpipeline.engineer.controls import QUALITY_LIMITS, Checker
from meshpipeline.engineer.drawing import drawn
from meshpipeline.engineer.mesh_facts import MeshFacts, NotKept
from meshpipeline.engineer.ports import timed_checker
from meshpipeline.engineer.record import TOLD as NOTE_TOLD
from meshpipeline.engineer.record import typed as note_typed
from meshpipeline.engineer.routes import stands as ST
from meshpipeline.engineer.routes.base import STALL_S, BuildResult, write_json
from meshpipeline.engineer.routes.built_sizes import SAME
from meshpipeline.engineer.routes.stands import LOST, not_run
from meshpipeline.engineer.scene import Scene, named_camera, view_basis
from meshpipeline.engines import size_claims as BND
from meshpipeline.engines.build_machine import MachineLost
from meshpipeline.engines.count_aim import CLASH

logger = logging.getLogger(__name__)

#: pictures kept in the live thread (older ones are replaced by a line saying LOOK again; the record keeps them all)
LIVE_PICTURES = 2
#: THE PROMPT CACHE NEEDS AN APPEND-ONLY CONVERSATION (Areen, 15 Dec: replies took 1-3 min): the pictures already sent
#: stay as they were sent - until a turn holds this many, when all but the newest LIVE_PICTURES are put away at once
#: (one cache rebuild, then append-only again)
#: ...and while the cache is warm they are never put away below this many (live run 4, 16 Dec: at 16 a delivered
#: mesh's looks put the old pictures away, so the first reply after every delivery read only the system prompt back
#: and wrote 21k-124k tokens again): put away instead at the start of a turn the cache has already forgotten
#: (CACHE_COLD_S after the last call), when it costs nothing
PICTURE_REBASE = 48
#: where the pictures of the kept conversation live, one file per picture (the record packs them; session.json names
#: them), so a conversation brought back is byte-for-byte the one the model last saw
SAID_PICTURES = "said_pictures"
PICTURE_REF = "said:"
#: THE EFFORT SPLIT: the tools that plan, build or judge. A turn starts at the talk effort (ENGINEER_TALK_EFFORT); the
#: first of these that runs raises the rest of the turn to the route's own effort. Read-only looks and replies stay
#: at the talk effort. (Every set_* tool counts too; report counts when it delivers a mesh.)
#: where the workspace packages' prompt text begins in the system prompt (engineer/ws_registry.prompt)
WS_PROMPT_MARK = "WORKSPACE TOOLS:"
HEAVY_TOOLS = frozenset({"state_plan", "build", "decide", "correct_checklist", "look_bad_elements", "remove_commands"})
#: THE NUMBERS OPUS WAS GIVEN ARE NUMBERS IT MAY SAY (Areen, 18 Dec, "Shaft family v1": Opus read family builds #4 and
#: #5 with look_build - 83,810 and 313,279 cells - and the check refused both, because they were not this job's
#: builds). Every tool result counts but these: a tool that hands Opus's own words back, and a result that is a refusal,
#: an error or a skip (a refusal names the numbers it refused)
OWN_WORDS = frozenset({"reply", "report", "ask_user", "state_plan"})
NOT_DATA = ("refused", "error", "skipped")
#: the part's builds whose counts are paired for the check (ratios and % change between any two): the newest this many
PAIRED_BUILDS = 60
#: words that tell the user a card waits for them (Areen's stack, 19 Dec: "a fourth, extra-fine mesh is on the card"
#: and no card was put up). Said with no card waiting, they are sent back for Opus to rewrite, CARD_REFUSALS times;
#: then the reply goes as Opus wrote it and the record keeps it (CODE NEVER CUTS OPUS'S WORDS, clean-out 20 Dec)
CARD_CLAIMS = ("is on the card", "are on the card", "'s on the card", "put it on the card", "put on the card",
               "up on the card", "on the card now", "on the card for you", "press proceed", "proceed button",
               "card is up", "card waits")
CARD_REFUSALS = 2
#: a report the review could not be asked about (_report_faults): nothing for Opus to put right
NOT_READ = "not read"
#: the whole mesh's median moving by more than this share from the mesh the user has is said in the report
MEDIAN_MOVED = 0.25
#: how many times the cells of the try it replaces a study worker's fix of its bad spots may have (_worker_fix_gains).
#: It orders only the DEFAULT best: Opus names the build it delivers (decide deliver build=...), told every try's
#: numbers and health (_builds_this_turn)
WORKER_FIX_CELL_ROOM = 1.25
#: a score this much worse on a line still counts as "no worse" when the code picks the default best (scores are a
#: line's miss as a share of its bar: 0.02 is 2 % of a bar, under what one rebuild moves). Opus names the build it
#: delivers; this only orders the default
SCORE_SLACK = 0.02
#: a turn that may not build again (Caps.rebuilds: a study's point, built as it was set)
NO_REBUILDS = "this point is built once, as it was set"
#: why a turn ended that stood at a place that stopped, with nothing new tried there (Caps.rounds)
STOPPED = "nothing new at the stop"
#: ... and that was ended because nothing moved in it any more (contracts/job_silence)
WENT_QUIET = "it went quiet"
#: ... that the service refused each time it was sent (no wait helps: engineer/reach.THE_REQUEST)
NOT_TAKEN = "the service did not take the request"
#: ... because the request itself was wrong: we write it, so the fault is ours (engineer/reach.OURS)
OUR_REQUEST = "a fault in our own code kept Opus from being asked"
#: ... whose ready mesh the user took while Opus was out of reach
TAKEN_AWAY = "the user took the ready mesh while Opus could not be reached"
#: ... that was stopped between two steps (a study's stop, the chat's)
STOP = "stop"
#: said to Opus when our own code failed between two of its calls (_goes_on_after)
OUR_FAULT = ("The program around you had a fault of its own, not in the mesh and not in your work: {fault}. What was built and "
             "set stands; what you asked for in that moment may not have been done. Go on from where you were.")
#: said to Opus when the mesh it delivered could not be written into its files (files_failed)
FILES_FAILED = ("Your report has not gone out: the files of {bid} could not be written from its mesh, tried twice: {error}. The user "
                "has no mesh of this run yet. Its commands may be built again as they are (build), or another mesh of this run "
                "can be delivered. Then decide and report again.")
#: how much of an old, long answer is kept when a request must be made smaller (_lighter)
SHORT_ANSWER = 600
#: THE CLOSEST MESH COMES BEFORE NO MESH (Areen, 22 Dec): what Opus is told where it would end a run with none. What gives way
#: and where is its decision; the places, the tries and what each gave stand beside it
CLOSEST = ("When what the card says can't be made here, the user is owed the closest mesh that can: decide what gives way, only "
           "where it has to, build that with your tools, and tell them exactly what is different from the card and where.")
NO_MESH_REPORT = ("write the report: that there is no mesh, each place that stopped it and why, what you tried there, why no closer "
                  "mesh could be made either, and what they can do now")
#: how the reason a turn ended is told to Opus, where the code's own word for it says nothing
ENDS_WHY = {"rounds": "it went on for long without an end: say what is left undone, never that steps ran out",
            STOPPED: "nothing new was tried at the place where the build stopped: say what stopped, where, and what you tried"}
#: why a mesh went out without Opus's review, by why the turn stopped (TurnOutcome / t["stopped_by"]). A REVIEWED MESH
#: (clean-out, 20 Dec) is one Opus looked at and decided to deliver, with the checker's own verdict (by "checker"):
#: every other delivery - a rail ending, a numbers-only check, a mesh nobody looked at - is said and recorded as not
#: reviewed (_unreviewed)
UNREVIEWED_WHY = {"the engineer could not be reached": "Opus could not be reached to review it",
                  NOT_TAKEN: "the service did not take the request, so Opus could not finish reviewing it",
                  OUR_REQUEST: "a fault in our own code kept Opus from finishing its review",
                  TAKEN_AWAY: "Opus could not be reached to review it",
                  STOP: "the run was stopped before Opus finished reviewing it",
                  "rounds": "the run ended before Opus finished looking at it",
                  STOPPED: "nothing new was tried where the planned mesh stopped, and the run ended before Opus looked "
                           "at this one",
                  "the engineer stopped using its tools": "Opus stopped working before it finished reviewing it",
                  WENT_QUIET: "nothing moved in the run any more and it was ended before Opus finished reviewing it",
                  "a fault": "a fault on our side stopped the run before Opus finished reviewing it"}
#: the kinds of element a sheet or a 2D section is made of
FLAT = frozenset({"triangles", "quadrilaterals", "quads"})
NOT_LOOKED = "its pictures could not be drawn, so Opus could not look at it"
BY_NUMBERS = ("the second review could not give its verdict, so only its numbers were checked against their bars")
PART_BY_NUMBERS = "the second review judged only some of its lines; the rest were checked by their numbers only"
NOT_DECIDED = "Opus did not decide to deliver it before it went out"
#: OPUS WRITES THE ENDING (clean-out, 20 Dec): a turn that ends on a rail (Opus unreachable, going round, no tools)
#: is told by Opus from the facts, on a small thread of its own (the turn's thread may be what failed)
ENDING_SYSTEM = ("You are the mesh engineer. This turn is ending now, for the reason in the facts. Write the ONE short, "
                 "plain chat message the user reads. Use only the facts given: quote only their numbers, never "
                 "invent one (a number you worked out goes in worked_out with its arithmetic). Never write an internal id (b2, "
                 "F12, S3, A1): say a mesh as theirs, a place in words. Say plainly why it ended, when the facts say why, and "
                 "what the user has now. When the facts say reviewed: false, "
                 "never say or suggest the mesh was reviewed, checked or looked at; say it was not reviewed, which "
                 "mesher and size it ended on and why. Never say a card waits or that Proceed starts anything.")

#: THE CHAT'S STATUS LINE per tool (Areen, 15 Dec: "show what it is doing while it works"): plain words from the tool
#: being run, never a number it has not measured. A tool not named here says nothing new.
DOING = {"look_parts": "Looking at the part…", "look_faces_edges": "Looking at the faces and edges…",
         "look_picture": "Looking at the picture…", "look_record": "Reading what was built so far…",
         "look_plan": "Reading the plan…", "look_engines": "Weighing the engines…",
         "look_views": "Looking at the mesh…", "look_y_plus": "Working out the first layer…",
         "look_mesh_sizes": "Measuring the element sizes…", "look_bad_elements": "Looking at the worst elements…",
         "state_plan": "Writing the plan…", "decide": "Checking the mesh against your request…", "correct_checklist": "Checking the mesh against your request…",
         "ask_user": "Writing a question…", "reply": "Checking the answer…", "report": "Checking the report…",
         "draw_picture": "Drawing a picture…"}
#: where a change run started for messages sent during the last run begins (review 4: never a mesh that was not made)
#: A CHANGE CARRIES ONLY WHAT THE USER ASKED (live walk, 19 Dec: asked only for a finer ring round both holes, the
#: change card also carried "all 12 rib edges about 1.2 mm", and the build did): said in every talk turn once a mesh was
#: delivered. Which words ask for what is Opus's to read - a source check cannot tell "twice as coarse" (derived from
#: the delivered size) from an extra of its own.
ONLY_WHAT_WAS_ASKED = ("\nA MESH WAS DELIVERED: a change sets only what the user's words ask for. Anything else you would "
                       "change - a fix you saw on the delivered mesh, an extra refinement - you suggest in your reply, in "
                       "words, and do not set; the card carries only what they asked. Set it once they agree, and quote "
                       "their words agreeing as its source.")

#: A MESSAGE SENT DURING A RUN: how Opus answers it (Areen, 22 Dec: three questions in the review step were each opened with
#: "This is just a question, so nothing changes" - it was told to say which kind of message theirs was, then answer the rest).
#: Where a change goes is said only of a change; `where` is that, as decided for this message.
RUN_GOING = "\nA RUN IS GOING NOW: THE RUN NOW, below, is how it stands."
RUN_ENDED = "\nTHE RUN THEY WROTE DURING HAS ENDED since: THE RUN NOW, below, is how it ended."
RUN_UNREAD = "\nA RUN WAS GOING WHEN THEY WROTE THIS: THE RUN NOW, below, is all that is known of it."
RUN_ANSWER = (" Answer with reply. When they ask something, the reply is the answer: its first words answer it, from THE RUN "
              "NOW and the record, and nothing is said of what kind of message theirs is or of what stays as it is. When they "
              "ask for something to be built or changed, say in one short plain sentence, with no 'if', where it goes: "
              "{where}. You can set nothing from here; never say anything is done or will start by itself.")
RUN_WHERE_THIS = ("inside the plan they approved, the run reads it before its first build; anything the card did not say goes "
                  "on the card when this run ends, for their Proceed, and the running build is not touched")
RUN_WHERE_NEXT = "it goes on the card when this run ends, for their Proceed; the running build is not touched"
RUN_WHERE_ENDED = "it goes on the card, for their Proceed"
#: a run that ended with nothing handed over, after Opus had chosen its mesh and written its report (engineer/handover)
RUN_GAVE_NOTHING = ("\nTHE LAST RUN HANDED NOTHING OVER ({how}). The mesh you chose in it, {chosen}, and what your report said of it "
                    "never reached them: {theirs}. What is set now is what that run built with.")
RUN_NOT_READ = ("\nWHETHER THE LAST RUN HANDED ITS MESH OVER could not be read just now: say nothing of that as known.")

#: the pictures that come with the part's facts (_part_news), as the turn's text names them
FACT_PICTURES = "the part as it lies in its file, one sheet"
#: of a mesh that nobody measured: nothing is known of it, and nothing of it can be drawn
NO_NUMBERS = "no numbers came back with this mesh"
#: A MESSAGE NOBODY TYPED, SENT DURING A RUN (record.TOLD: a send-back card's press, a turn the app asked itself): what
#: Opus is told of it - in the turn's fact slot (prompts.turn_text `pressed`), never as the user's words (lead decision,
#: wave 13). Its text follows.
MIDRUN_TOLD = ("Sent during the last run by the app, not typed by the user (a fact of this turn: take up what it asks; "
               "never quote it as their words): ")
#: ... and one taken into the running build before its first build (session._take_inbox)
INBOX_TOLD = ("[Nobody typed this: the app sent it during this run, before its first build - take what it asks into "
              "this mesh now (nothing is built yet: set it, then build); never quote "
              "it as the user's words.] ")
#: what the user is told when only such a message goes into this mesh (no words of theirs to quote)
INBOX_TOLD_SAID = "What was sent during the run is going into this mesh."

FOLLOWUP_FROM = {
    "delivered": "That run's mesh was handed over as its own version: start from it.",
    "earlier": ("That run delivered no mesh. Start from the last mesh delivered before it, and say so in your first "
                "line: that you start from that earlier mesh, because the last run made none."),
    "scratch": ("That run delivered no mesh, and none was delivered before it. Build this part from the start with "
                "their words, and say so in your first line: that you start from scratch, because no mesh was made "
                "yet."),
}


@dataclass
class Caps:
    """The backstop for a confused model - not the decision. The engineer decides when to stop."""

    # NO ARTIFICIAL LIMITS (Areen, 16 and 22 Dec): no number of rebuilds. Opus reads what the ready mesh meets, what the
    # last rebuilds gained and how long one takes, and decides. Only a study that builds its point as it was set has a
    # count: none (application/study_workers)
    rebuilds: int | None = None
    # no clock on a turn or a build (Areen, 14 Dec): a build is stopped only on a stall (routes/base.run_child)
    stall_s: float = STALL_S
    # Opus's calls in a row with nothing new built (in the chat: nothing asked that was not asked before in the turn).
    # Never a number of tries: every build not made before starts it again (new_way_at), so it only ends a model that
    # goes round (Areen, 22 Dec)
    rounds: int = 60
    # Opus's answers in a row in words alone, each told to use its tools: one more and it has stopped (every tool call
    # starts this again, so a long run with a few such answers in it is no worse off)
    nudges: int = 2


@dataclass
class TurnOutcome:
    messages: list[str] = field(default_factory=list)   # what the user reads, in order: echo, then report/question
    delivered: str | None = None                         # the build id delivered (the best one)
    mesh_path: str = ""
    asked: bool = False
    record: dict[str, Any] = field(default_factory=dict)


def _effective(controls: list[dict[str, Any]]) -> set[str]:
    """What a list of commands builds: a later command of the same kind on the same places wins (controls.latest), and a
    command's id, sources and note do not change the mesh."""
    return {json.dumps({k: v for k, v in c.items() if k not in ("id", "sources", "note", "warnings")}, sort_keys=True,
                       default=str) for c in CTL.latest(controls)}


def _went(old: dict[str, Any], new: dict[str, Any]) -> str:
    """A command set again, in words for Opus: what the one before it had that this one does not is automatic now."""
    lost = {k: v for k, v in old.items() if k not in ("id", "op", "sources", "note", "warnings") and new.get(k) is None}
    return f"{old.get('id')} is gone: {new['id']} is set on the same places" + (
        f", without its {', '.join(f'{k} {v}' for k, v in lost.items())} (the mesher's own now: set it again to keep it)"
        if lost else "")


def _size_or_count(c: dict[str, Any]) -> str:
    return (f"the count of about {int(c['elements']):,}" if c.get("op") == "count_target"
            else f"the base size of {float(c['size_mm']):g} mm")


def _part_of(route: Any) -> str:
    """The part a route builds from, without opening it: a rebuild of the same commands on another part (a repaired
    one) is a new try. "" when the route does not say."""
    reading = getattr(route, "reading", None)
    return str(getattr(route, "_cad", "") or "") + (f" read {sorted(reading.items())}" if reading else "")


def _ids_in(text: str) -> list[str]:
    """The ids in a text the user reads: they know neither a build's nor a face's."""
    return BND.build_ids(text) + BND.place_ids(text)


def _first_line(error: Any) -> str:
    return (str(error or "").strip().splitlines() or ["no words"])[0][:300]


def _failure_kind(error: Any) -> str:
    """A failure's words without its numbers (a coordinate, an entity id, a count), so the same failure at another
    size reads the same."""
    return " ".join("#" if any(c.isdigit() for c in w) else w for w in _first_line(error).lower().split())


#: failures that say nothing about the commands (the build was stopped from outside: a stall on a busy machine, a kill)
#: - the same commands may be built again after one of these
#: a build's fact and its row in what it is short of (_not_met): why it was not measured against the CAD (_shape_vs_cad)
NO_GAP = "gap_to_cad_not_measured"
#: ... and that the mesh they get is not the one they chose (_choice_failed); both are whole sentences
CHOICE_FAILED = "the_mesh_they_chose_failed"
SAID_WHOLE = (NO_GAP, CHOICE_FAILED)
_NOT_JUDGED = ("made no progress", "went quiet", "was silent", "ended by signal 9 ", "ended by signal 15 ")


def _failed_before(builds: dict[str, Any], engine: str, controls: list[dict[str, Any]],
                   part: str) -> tuple[str, dict[str, Any]] | None:
    """The newest earlier build of ANY turn that failed with these same commands on the same engine and part:
    (build id, its record), or None. A build that made a mesh is not matched here (the turn's own rules decide
    whether to build its commands again), nor one stopped from outside (_NOT_JUDGED) or by a fault of ours."""
    now = _effective(controls)
    for bid in reversed(list(builds)):
        b = builds[bid]
        if b.get("ok") or b.get("stopped") or b.get("ours") and not _came_back(builds, bid) or b.get("engine") != engine \
                or any(w in str(b.get("error") or "") for w in _NOT_JUDGED):
            continue
        if str(b.get("part") or part) != part:
            continue
        if _effective(b.get("controls") or []) == now:
            return bid, b
    return None


def _came_back(builds: dict[str, Any], bid: str) -> str:
    """A FAULT OF OURS THAT CAME BACK: the build right before `bid`, when both ended with the same words on the same commands,
    else "". It is then no accident of one run, and these commands count as tried like any others. A lost machine is one."""
    ids = list(builds)
    at = ids.index(bid)
    was, now = builds[ids[at - 1]] if at else {}, builds[bid]
    same = all(b.get("ours") and LOST not in str(b.get("error")) for b in (was, now)) \
        and all(was.get(k) == now.get(k) for k in ("engine", "part")) \
        and _failure_kind(was.get("error")) == _failure_kind(now.get("error")) \
        and _effective(was.get("controls") or []) == _effective(now.get("controls") or [])
    return ids[at - 1] if same else ""


def _same_failure(builds: dict[str, Any], engine: str, rec: dict[str, Any]) -> list[str]:
    """The earlier failed builds (any turn, same engine and part) whose failure reads the same as this one's."""
    kind = _failure_kind(rec.get("error"))
    if not kind:
        return []
    part = str(rec.get("part") or "")
    return [bid for bid, b in builds.items()
            if not b.get("ok") and not b.get("stopped") and not b.get("ours") and b.get("engine") == engine
            and str(b.get("part") or part) == part
            and _failure_kind(b.get("error")) == kind]


def _build_effort() -> str:
    """The effort a build turn (Proceed) runs at, said in the conversation (settings: PLANNER_EFFORT, the route's)."""
    try:
        import meshpipeline.settings.providers as provcfg
        return str(provcfg.PLANNER_EFFORT or "")
    except Exception:      # noqa: BLE001
        return ""


def _talk_effort() -> str:
    """The effort every engineer turn starts at (settings: ENGINEER_TALK_EFFORT)."""
    try:
        import meshpipeline.settings.providers as provcfg
        return str(provcfg.ENGINEER_TALK_EFFORT or "")
    except Exception:      # noqa: BLE001 - no setting readable: the route's own effort throughout
        return ""


def _cache_cold_s() -> float:
    """How long the model's prompt cache keeps this conversation (the planner route's PLANNER_CACHE_TTL: 1h, or 5 min
    by the provider's default), with a minute's margin."""
    from meshpipeline.settings import providers as provcfg
    return (3600.0 if str(getattr(provcfg, "PLANNER_CACHE_TTL", "") or "") == "1h" else 300.0) + 60.0


def _users_own(m: dict[str, Any]) -> bool:
    """A user message this session wrote from the user's turn (PR.turn_text starts it), pictures and all."""
    c = m.get("content")
    return (m.get("role") == "user" and isinstance(c, list) and bool(c) and isinstance(c[0], dict)
            and str(c[0].get("text") or "").startswith(PR.TURN_LEAD))


#: a face, edge or part id (engines/size_claims.PLACE_ID: F7, E12, P2) as the user reads it: never the id itself
_ID_WORDS = {"F": "a face", "E": "an edge", "P": "a part", "body": "a body"}


def _without_ids(text: str, facts: Mapping[str, Any] | None = None) -> str:
    """Free text with each face / edge / part id said as what it is ("slivers at E7" -> "slivers at an edge"). `facts`: the part's;
    of an assembly each is said with the body it is on ("a face of the bracket"), as the user knows it (bodies.said)."""
    bodies = list((facts or {}).get("parts") or [])
    if len(bodies) < 2:
        return BND.PLACE_ID.sub(lambda m: _ID_WORDS[m.group(1)], text)
    on = {str(r["id"]): r.get("parts") or [] for k in ("faces", "edges") for r in (facts or {}).get(k) or []}

    def words(m: Any) -> str:
        ref = m.group(0)
        if BODIES.is_part(ref):
            return BODIES.said(ref, bodies)
        its = " and ".join(BODIES.said(str(p), bodies) for p in on.get(ref) or [])
        return _ID_WORDS[m.group(1)] + (f" of {its}" if its else "")
    return BND.PLACE_ID.sub(words, text)


def _built(b: Mapping[str, Any], engine: str = "") -> tuple[str, str]:
    """(how a build's mesh was made, the mesher as a sentence's subject), in the product's own names for meshers ("as a
    snapped cube mesh" / "it was meshed as a snapped cube mesh", "by the hex core" / "the hex core"): which mesher, said
    plainly in words no tool-name rewrite changes (lead decision 6; contracts/engine_text.without_tool_names leaves
    them as they are). The one mesher whose name is two kinds of mesh is said by the kind this build is."""
    from meshpipeline.contracts.display_names import NAMED_ENGINES
    from meshpipeline.contracts.engine_text import engine_words
    engine = str(b.get("engine") or engine)
    if not engine:
        return "by the mesher", "the mesher"
    kinds = {str(k) for k, n in ((b.get("numbers") or {}).get("kinds") or {}).items() if n}
    if engine == "gmsh" and kinds and (kinds <= FLAT or kinds == {"tetrahedra"}):
        return "as a shell mesh" if kinds <= FLAT else "as a tetrahedral mesh", ""
    if engine == "gmsh" and kinds:
        *some, last = sorted(kinds)
        return "as a mesh of " + (", ".join(some) + " and " if some else "") + last, ""
    if engine in NAMED_ENGINES:
        return f"by the {engine_words(engine)}", f"the {engine_words(engine)}"
    return f"as {engine_words(engine, article='a')}", ""


def no_mesh_words(s: Mapping[str, Any], t: Mapping[str, Any], tries: list[dict[str, Any]] | None = None,
                  facts: Mapping[str, Any] | None = None) -> str:
    """NO MESH WAS BUILT ON THIS RUN, said as facts only, when Opus could not say it itself: which meshers this turn's builds
    tried, each place a try stopped at with its reason (`tries`: EngineerSession._tries), and the way on
    (fea_engineer.NEXT_STEP). `facts`: the part's, whose bodies are named. No cause is guessed."""
    from meshpipeline.contracts.engine_text import engine_words
    from meshpipeline.engines.fea_engineer import NEXT_STEP
    builds = s.get("builds") or {}
    tried: list[str] = []
    for bid in t.get("builds") or []:
        engine = str((builds.get(bid) or {}).get("engine") or "")
        said = engine_words(engine) if engine else ""
        if said and said not in tried:
            tried.append(said)
    where = f" (tried: {'; '.join(tried)})" if tried else ""
    stops: dict[str, list[int]] = {}
    for row in tries or []:
        stop = row.get("stopped") or {}
        place = str(stop.get("place") or "")
        if not (reason := str(stop.get("reason") or "").strip().rstrip(".")):
            continue
        said = _without_ids(f"{stop.get('step') or 'the mesh'} stopped" + (f" {place}" if place and place != PL.NO_PLACE else "")
                            + f": {reason}", facts)
        stops.setdefault(said, []).append(int(row.get("try") or 0))
    what = "".join(f" {'Tries' if len(n) > 1 else 'Try'} {' and '.join(map(str, n))}: {said}." for said, n in stops.items())
    return f"No mesh could be built for this part{where}, so nothing was delivered.{what} {NEXT_STEP}"


def _card_claims(text: str) -> bool:
    low = " ".join(str(text or "").replace("\u2019", "'").casefold().split())
    return any(w in low for w in CARD_CLAIMS)


#: NEVER WORSE (16 Dec): the mesh's own health a rebuild may not lose against the best mesh so far, whatever it gains on
#: the lines - checkMesh's Mesh OK, inverted elements, faces past 70 degrees, skewness over SKEW_LIMIT (OpenFOAM's 4,
#: contracts/quality_limits)
SKEW_LIMIT = SKEWNESS_LIMIT
SKEW_EPS = 0.05


def _health(facts: dict[str, Any]) -> dict[str, float]:
    """A build's health figures (lower is better), from its measured quality."""
    q = facts.get("quality") or {}
    out: dict[str, float] = {}
    if q.get("mesh_ok") is not None:
        out["checkmesh_fails"] = 0.0 if q["mesh_ok"] else 1.0
    if q.get("inverted") is not None:
        out["inverted"] = float(q["inverted"])
    if q.get("past_limit_faces") is not None:
        out["faces_past_70_deg"] = float(q["past_limit_faces"])
    if q.get("max_skewness") is not None:
        out["skewness_over_4"] = round(max(0.0, float(q["max_skewness"]) - SKEW_LIMIT), 4)
    return out


def _under_floor(rec: dict[str, Any]) -> int | None:
    """How many elements of a build are under the product's shape floor (None when not measured)."""
    q = (rec.get("numbers") or {}).get("quality") or {}
    if q.get("under_limit") is not None:
        return int(q["under_limit"])
    own = [m for m in rec.get("final_check") or [] if isinstance(m, dict) and not m.get("check")]    # (the shape rows)
    rows = [m.get("under_floor") for m in own]
    if rows and all(r is not None for r in rows):
        return int(sum(int(r) for r in rows))
    return 0 if rec.get("final_check") is not None and not own else None


def _health_worse(new: dict[str, float], old: dict[str, float]) -> list[str]:
    """The health figures `new` loses against `old`, as plain "what: old -> new"."""
    out = []
    for k, v in new.items():
        if k in old and v > old[k] + (SKEW_EPS if k == "skewness_over_4" else 1e-9):
            out.append(f"{k.replace('_', ' ')}: {old[k]:g} -> {v:g}")
    return out


def _jump_miss(facts: dict[str, Any]) -> float | None:
    """The layer-top jump past the product's warning, as a share of it (0 = within); None when not measured."""
    j = (facts.get("cfd") or {}).get("layer_top_jump") or {}
    if j.get("median") is None or not j.get("warn_above"):
        return None
    return round(max(0.0, float(j["median"]) - float(j["warn_above"])) / float(j["warn_above"]), 4)


#: said beside what Opus is given to tell that the user did not ask for (engineer/asked_by)
NOBODY_ASKED = ("nobody asked for these: tell each as a plain fact, with its number and its place, in what needs a look; never as something "
                "asked for that was not met, and never in a count of those")
#: said with every row of the card the mesh does not show, whoever wrote it ("It matches the card" was once said over a
#: wall most of which had less)
NOT_THE_CARD = ("While a row stands here the mesh does not match the card: never say it does, nor that everything is as on the card. A row "
                "that is off on part of the wall is told with its share and its thinnest, and never as reached elsewhere")
#: said beside the card's numbers that Opus chose and the mesh has otherwise (Areen's pipeline, 22 Dec: nothing off the card is hidden)
OPUS_CHOSE = ("these were in your plan, chosen by you and not by the user, and the mesh has them otherwise: say each as plainly as something "
              "asked for, in the same breath as how the mesh came out (the card had 1.2 mm on the tube, it came out at 0.79 mm because ...), "
              "but never as something the user asked for. " + NOT_THE_CARD)
#: said beside what was done to the user's part (_part_changed)
PART_CHANGED = ("the user's part was changed on the way to this mesh: the report says it in one or two sentences - what, at how many places, "
                "where and how large the widest is - and never calls the mesh their part as drawn")
#: said beside what the typical wall has as on the card and a share of it has not (a stack of layers is squeezed in every tight corner)
NOT_EVERYWHERE = ("the typical wall has these as on the card, and a share of it has less: one short sentence with the share, the least and where. "
                  "Never say that everything, or the whole wall, is as on the card; and it is no thing not met")
#: the product's final check raised on a build (wave 7 cfd R3): recorded as not judged, never as passing
NOT_JUDGED_CHECK = "the product's final check could not run"


#: a check that ended the program twice: nobody can ask for it again
NOT_AGAIN = "not_again"


def _can_be_made_again(m: Mapping[str, Any]) -> bool:
    """The check at the delivery that could not be made (delivery_checks.SOLVE): nothing in the mesh kept it from it."""
    return bool(m.get("not_judged")) and m.get("check") == "solvability" and not m.get(NOT_AGAIN)


def _check_miss(misses: list[dict[str, Any]]) -> float:
    """How far a build is from passing the product's final check: 0 when it passes; else the summed shortfall
    of each miss against its floor (at least 0.01 a miss, 1 when a miss has no number)."""
    total = 0.0
    for m in misses or []:
        if m.get("holds"):
            continue
        try:
            got, floor = float(m.get("measured")), float(m.get("floor"))
            # (a limit it may be at most is missed by what is over it: 88 and 86 degrees against 85 both read as the least miss)
            short = got - floor if m.get("op") == "<=" else floor - got
            gap = float(m["short"]) if m.get("short") is not None else short / abs(floor) if floor else 1.0
        except (TypeError, ValueError):
            gap = 1.0
        total += max(0.01, min(1.0, gap))
    return round(total, 4)


#: why a build goes ahead whose layers and wall size leave a step (engineer/routes/layer_fit)
AS_APPROVED = "as the user approved it on the card"


def _since_proceed(b: dict[str, Any], approved: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What this build was given otherwise than the card the user pressed Proceed on (engineer/asked_built.since_proceed)."""
    if not b or not approved.get("commands"):
        return []
    return [AB.row(**m, no_line=True) for m in ASKED.since_proceed(approved["commands"], b, approved.get("first"))]


def _card_missed(b: dict[str, Any], lines: list[tuple[dict[str, Any], str]], planned: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the card has and the mesh does not show, where no line of the checklist judges it already
    (engineer/asked_built.told measured it on the build)."""
    return [AB.row(**m, no_line=True) for m in ASKED.on_the_card(b, lines, planned)]


def _bodies_now(s: dict[str, Any]) -> str:
    """What the bodies named before their join are now, told once (EngineerSession._ensure_scene)."""
    from meshpipeline.engineer.part_input import READING_SAID, listed
    now = s.pop("bodies_now", None) or {}
    return READING_SAID["bodies_now"].format(now="; ".join(f"{b} is {listed(p)}" for b, p in now.items())) if now else ""


class EngineerSession:
    #: the part's own size as the run staged it, mm (three sides), and whether the mesh is of what is inside it: every finished
    #: mesh is held to it (_size_row). None: nothing to hold it to (a talk)
    part_mm: list[float] | None = None
    part_inside = False
    #: the step that ended two workers in a row, while the turn that takes it up is at it (engineer/goes_on)
    twice = ""

    def __init__(self, run_dir: str | Path, *, purpose: str, routes: dict[str, Any], engineer, checker,
                 caps: Caps | None = None, clock: Callable[[], float] = time.monotonic,
                 final_check: Callable[[dict[str, Any], dict[str, Any]], list[dict[str, Any]]] | None = None,
                 session_id: str = "", role: str = "lead", brief: dict[str, Any] | None = None):
        self.dir = Path(run_dir)
        #: THE WORKSPACE (engineer/ws_registry): the part (chat session) this engineer works on, who it is ("lead" = the
        #: user's chat, "worker" = a study worker) and a worker's brief - all a registered tool or hook may read, with t
        self.session_id = str(session_id or "")
        self.role = role if role in ("lead", "worker") else "lead"
        self.brief = brief
        self.dir.mkdir(parents=True, exist_ok=True)
        self.purpose = purpose
        self.routes = routes
        self.engineer = engineer
        # (the checker's calls each say their tokens and seconds in one log line: engineer/ports.log_call)
        from meshpipeline.engineer.ports import TIMINGS
        self.timings = self.dir / TIMINGS
        self.checker = timed_checker(checker, effort="route", log_to=self.timings) if checker is not None else None
        self.caps = caps or Caps()
        self.clock = clock
        #: the product's own final code check on a built mesh (the same floor as the delivery gate): (the build's
        #: record, its mesh facts) -> the misses, each {what, measured, floor}. None: the floor lines' numbers stand in
        self.final_check = final_check
        #: WHERE THE PART'S READING STANDS for this turn (application/engineer_part.chat_part): {"state": "done" |
        #: "running" | "failed", "why"}; a hook or tool reads it as t["part_reading"]
        self.part_reading: dict[str, Any] = {"state": "done"}
        self.path = self.dir / "session.json"
        if self.path.exists():
            self.s: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.s = {"purpose": purpose, "engine": CAT.default_engine(purpose), "engine_as_asked": False,
                      "messages": [], "said": [], "looks": {}, "controls": [], "next_control": 1, "builds": {},
                      "next_build": 1, "turns": [], "delivered": None, "proposed_engine": None}
        self.s.setdefault("chat", [])
        self.s.setdefault("card_plan", "")
        # A PLAN TO BUILD STANDS (live run 1, 15 Dec): a reply gave a plan and no mesh has been delivered since - the
        # console offers Proceed for it, after a delivered mesh as before the first one
        self.s.setdefault("plan_to_build", False)
        if str(self.s.get("purpose") or purpose) != purpose:
            self._analysis_changed(purpose)
        self.scene: Scene | None = None
        self.t: dict[str, Any] = {}
        self.live: list[dict[str, Any]] = []
        #: called with each line the user reads, as soon as it is written (the live chat); None = read at the end
        self.on_say: Callable[[str], Awaitable[None]] | None = None
        #: the chat's status line (application/engineer_chat): what the tool about to run is doing, in plain words
        self.on_tool: Callable[[str], None] | None = None
        #: THE BUILD AS THE RUN BOX SEES IT (Areen, 20 Dec: the box sat on "Designing the mesh" through a 57 min build):
        #: called with the build's id, it gives an async context the build runs inside - the run says the mesher
        #: started on entry, relays its progress while it runs, and says what it built on exit (engines/fea_engineer).
        #: The context's dict gets the BuildResult as "result" before it closes. None = a run nobody watches.
        self.on_build: Callable[[str], Any] | None = None
        #: the checked reply, the moment reply accepts it (live run 4, 16 Dec: the reply showed only once the record
        #: was stored again) - the chat writes and shows it at once; None = read from the turn's outcome at the end
        self.on_reply: Callable[[str], None] | None = None
        #: puts the plan on the card before its reply, while Opus still compares it with the part (_plan_first)
        self.on_plan: Callable[[], None] | None = None
        #: this turn only looks at a card the user changed: a reply with nothing in it ends it, and nothing is said
        self.may_say_nothing = False
        #: THE CHAT, LIVE (Areen, 17 Dec): what a talk turn's model call is writing, as it streams - the engineer's own
        #: thinking lines and its reply word by word (engineer/live.py); None = nothing streams, the checked reply shows
        self.on_live: Callable[[dict[str, Any]], None] | None = None
        self._live: Any = None
        #: THE PART'S BUILDS (workspace A1): () -> the ledger's rows ({number, status, job_id, study_id, ...}); None
        #: outside a workspace (application/engineer_chat sets both)
        self.builds_of: Callable[[], list[Any]] | None = None
        #: (n) -> build #n of the part as a record entry with its files on this machine (application/study_workers.
        #: ledger_entry), or None: how a look reads a build this record never made - a family's or study's
        self.ledger_build: Callable[[int], dict[str, Any] | None] | None = None
        #: the messages the user sent while this run goes (engineer/record.read_midrun), new ones only; the run sets it
        self.inbox: Callable[[], list[dict[str, Any]]] | None = None
        #: said just before this run's first build (record.mark_building): a message kept from then on goes into the
        #: next run unless this run's last look claims it (claim_this: record.decide_midrun) - the run sets both
        self.on_lock: Callable[[], None] | None = None
        #: WHAT THE PART IS MESHED FOR CHANGED IN THIS TURN (engineer/ws_tools/route_set): given the analysis, the chat
        #: binds this session to its route (adopt) and gives back the new job's header; None outside a chat turn
        self.on_route: Callable[[str], Awaitable[dict[str, Any]]] | None = None
        self.claim_this: Callable[[str], bool] | None = None
        #: THE USER TAKES A MESH THAT IS READY while this run goes on (engineer/ready_mesh.taken, read at most every few
        #: seconds): the running build stops and Opus delivers the ready one; None = a run nobody watches
        self.take: BS.Reader | None = None
        #: a talk DURING a run: the run's job (application/engineer_chat), so the talk can say how it stands and take a
        #: ready mesh of it (engineer/ws_tools/take_ready); "" otherwise
        self.run_job: str = ""
        #: said to the run's watcher when a mesh is ready to use while the run goes on, and why it goes on (the run box:
        #: engines/fea_engineer); None = a run nobody watches
        self.on_ready: Callable[[str], Awaitable[None]] | None = None
        #: OPUS IS OUT OF REACH AND THIS TURN WAITS FOR IT (the line for it, True), and Opus answers again (its line, False):
        #: what shows the turn says so (engines/fea_engineer; a chat turn that sets it waits as a build does)
        self.on_wait: Callable[[str, bool], Awaitable[None]] | None = None
        #: THE WAY TO OPUS (engineer/reach): a build's turn waits for it and goes on where it was
        self.reach = RC.Reach(left=self._leaves_the_wait, line=self._line, said=self._said_waiting, keep=self.save,
                              ready=lambda: bool(RM.ready_ids(self.s, self.t)), job=lambda: str(getattr(self, "job_id", "") or ""))
        #: a step ended two workers and is not made a third time: said to the user with its name; None = nobody watches
        self.on_twice: Callable[[str], Awaitable[None]] | None = None
        #: what settle_handover found, until the turn's text has said it
        self.handover_found: dict[str, Any] = {}
        #: a change run started for messages sent during the last run: where it begins (FOLLOWUP_FROM's keys)
        self.followup_from = "delivered"
        self._said_upto = 0
        #: A BUILD TURN IS KEPT AFTER EVERY CALL (engineer/goes_on): what it gives so far, where its chat began, whether the record's
        #: turns hold it already, and the pictures of this round's calls not yet shown to Opus
        self._out: TurnOutcome | None = None
        self.chat_from, self.in_turns = 0, False
        self._pics: list[tuple[str, str]] = []
        self._made_again, self._calling = False, False
        #: the step that ended two workers in the call made again: it is not run a third time (goes_on.may)
        self.twice = ""
        #: the pictures that came with the facts said last (_part_news)
        self.news_pictures: list[str] = []
        #: the numbers read from the conversation so far (_given): read once per message, as the conversation grows
        self._given_cache: dict[str, Any] | None = None

    def _analysis_changed(self, purpose: str) -> None:
        """THE USER CHANGED WHAT THE MESH IS FOR (FEA to CFD or back: the part check was opened again and confirmed):
        the record goes on as that job's. The engine, the commands and the plan were the old job's and go; the model
        starts a new thread whose header says the new job and holds the whole chat so far (engineer/talked); the builds
        and their numbers stay to be read."""
        was = self._job_name()
        self.s.update(purpose=purpose, flow=None, engine=CAT.default_engine(purpose), engine_as_asked=False, proposed_engine=None,
                      controls=[], messages=[], effort_mark="", delivered=None, card_plan="", plan_to_build=False,
                      changed_from=was, facts_said={})

    def _job_name(self) -> str:
        """What this record's mesh is for, in a few words: FEA, or CFD with the flow it is planned for."""
        flow = {"external": " (flow around the part)", "internal": " (flow through the part)"}.get(
            str(self.s.get("flow") or ""), "")
        return str(self.s.get("purpose") or "").upper() + flow

    def on_flow(self, flow: str) -> None:
        """THE FLOW THIS TURN PLANS FOR ("external", "internal", "" on FEA): a record that was planned for the other one
        starts again as another analysis does - its mesher, commands and plan were that flow's."""
        had = self.s.get("flow")
        if had is not None and had != flow:
            self._analysis_changed(self.purpose)
        self.s["flow"] = flow

    def adopt(self, *, purpose: str, flow: str, routes: dict[str, Any], final_check: Any,
              reading: dict[str, Any]) -> dict[str, Any]:
        """THIS TURN GOES ON AS ANOTHER JOB (the user's message meant another analysis): the record starts that job's plan
        from nothing, the turn's tools work on its route, the conversation goes on. The new job's header, for Opus."""
        if purpose != self.purpose:
            self._analysis_changed(purpose)
        self.purpose = purpose
        self.on_flow(flow)
        self.routes, self.final_check, self.part_reading = routes, final_check, reading
        self.scene = None
        for held in ("_volumes", "_cutters", "_part_builds"):
            self.__dict__.pop(held, None)
        self.t.update(proposed_engine=None, best=None, best_scores=None, plan_given=False, part_reading=dict(reading))
        return {"job": self._job_header(self._ensure_scene())}

    def _job_header(self, sc: Scene) -> str:
        """What the job is, the part, the mesher in force and what was named: how a thread starts."""
        # (the default is said only of the default engine: a typed engine is the user's - end_to_end R3)
        is_default = self.s["engine"] == CAT.default_engine(self.purpose)
        now = self._job_name() or self.purpose.upper()
        header = (f"Job: {now} mesh. The part: {json.dumps(sc.summary())}. "
                  f"Engine now: {self.s['engine']} ("
                  + (f"the default for {self.purpose.upper()}" if is_default else "not the default: set for this job")
                  + "; change it with set_engine when the user's meaning calls for another).")
        if self.s.get("changed_from"):
            header += (f" The user changed what this mesh is for: it was {self.s['changed_from']}, it is "
                       f"{now} now. The old commands and plan are gone; look_record has the old builds.")
        kind = self._job_words()
        if kind:
            header += " " + kind
        named = self._named()
        if named:
            header += (" Named in this run (the user's own names; the delivered case carries them as they are): "
                       + json.dumps(named))
        return header

    # ------------------------------------------------------------------------------------------------ persistence
    def save(self) -> None:
        # kept as sent: the model's own replies with their provider record, the pictures as files beside the record -
        # so the next turn sends the same bytes and the prompt cache reads them
        if self._calling:
            return              # (a call half done is not kept: a worker that goes on makes it from its start)
        self.s["messages"] = [self._stored(m) for m in self.live] if self.live else self.s["messages"]
        if self._out is not None:
            self.s[GO.KEY] = GO.kept(self, self._out, over=False)
            self.s[GO.OPENED] = {**(self.s.get(GO.OPENED) or {}), **GO.opened(self._route())}
        write_json(self.path, self.s)

    def kept_pictures(self) -> dict[str, Any] | None:
        """This round's pictures Opus has not been shown yet, as the record keeps a message's."""
        return self._stored({"role": "user", "content": _picture_parts(self._pics)}) if self._pics else None

    def _stored(self, m: dict[str, Any]) -> dict[str, Any]:
        c = m.get("content")
        if not isinstance(c, list):
            return m
        parts = []
        for p in c:
            url = str((p.get("image_url") or {}).get("url") or "") if isinstance(p, dict) and \
                p.get("type") == "image_url" else ""
            if url.startswith("data:"):
                name = hashlib.sha256(url.encode("ascii", "ignore")).hexdigest()[:24] + ".url"
                path = self.dir / SAID_PICTURES / name
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(url, encoding="ascii", errors="ignore")
                parts.append({**p, "image_url": {**p["image_url"], "url": PICTURE_REF + name}})
            else:
                parts.append(p)
        return {**m, "content": parts}

    def _loaded(self, m: dict[str, Any]) -> dict[str, Any]:
        c = m.get("content")
        if not isinstance(c, list):
            return m
        parts = []
        for p in c:
            url = str((p.get("image_url") or {}).get("url") or "") if isinstance(p, dict) and \
                p.get("type") == "image_url" else ""
            if url.startswith(PICTURE_REF):
                path = self.dir / SAID_PICTURES / url[len(PICTURE_REF):]
                if path.exists():
                    parts.append({**p, "image_url": {**p["image_url"], "url": path.read_text(encoding="ascii")}})
                else:      # (a record cut short of its pictures: said so, as when a picture is put away)
                    parts.append({"type": "text", "text": "[a picture was here; LOOK again to see it]"})
            else:
                parts.append(p)
        return {**m, "content": parts}

    @staticmethod
    def _without_pictures(m: dict[str, Any]) -> dict[str, Any]:
        if isinstance(m.get("content"), list):
            parts = []
            for p in m["content"]:
                if p.get("type") == "image_url":
                    parts.append({"type": "text", "text": "[a picture was here; LOOK again to see it]"})
                else:
                    parts.append(p)
            return {**m, "content": parts}
        return {k: v for k, v in m.items() if k != "provider_replay"}

    def _trim_pictures(self, *, cold: bool = False) -> None:
        # append-only until the pictures pile up (PICTURE_REBASE): then put away at once, down to the newest few; on a
        # cold cache (`cold`) whenever there are more than the newest few, since nothing kept is lost then
        held = sum(1 for m in self.live if not _users_own(m) and isinstance(m.get("content"), list)
                   and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"]))
        if held <= (LIVE_PICTURES if cold else PICTURE_REBASE):
            return
        seen = 0
        for i in range(len(self.live) - 1, -1, -1):
            m = self.live[i]
            if _users_own(m):
                continue      # the user's own message keeps its pictures (their picks, what they pasted)
            if isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"]):
                seen += 1
                if seen > LIVE_PICTURES:
                    self.live[i] = self._without_pictures(m)

    # ------------------------------------------------------------------------------------------------------ setup
    def _route(self, engine: str | None = None):
        route = self.routes.get(engine or self.s["engine"])
        if hasattr(route, "reading"):
            route.reading = dict(self.s.get("reading") or {})
        return route

    def _ensure_scene(self) -> Scene:
        if self.scene is None:
            path = self.dir / "scene" / "scene.json"
            if not path.exists():
                route = self._route() or next(iter(self.routes.values()))
                path = route.scene(self.dir)
            GAP.at_hand(path, self._route())        # (opened when something needs the CAD: a talk turn opens no part)
            self.scene = Scene(path)
            # (set on the file's bodies while their join was still going: on their parts from here on)
            if now := REC.bodies_joined(self.s, BODIES.became(self.scene.facts)):
                self.s["bodies_now"] = now
        return self.scene

    def _elapsed(self) -> float:
        return self.clock() - float(self.t.get("started", self.clock()))

    def elapsed(self) -> float:
        return self._elapsed()

    def _basis(self, camera: Any):
        sc = self._ensure_scene()
        if camera in (None, "", "user"):
            return view_basis(self.t.get("camera"), sc.box)
        return {**view_basis(named_camera(str(camera), sc.box), sc.box), "source": f"the {camera} view"}

    def _look_id(self, tool: str, args: dict[str, Any]) -> str:
        lid = f"L{len(self.s['looks']) + 1}"
        self.s["looks"][lid] = {"tool": tool, "args": args, "turn": len(self.s["turns"])}
        return lid

    def _mesh(self, ref: str | None, *, asked: bool = False) -> tuple[str | None, MeshFacts | None]:
        """A build's measured mesh: 'latest' (this turn's newest, else the delivered one), 'best', 'delivered', an id,
        or a build of the part by its number ('#5'). `asked` (a look the engineer asked for): with no build this turn,
        the part's newest mesh when a family or study delivered it after this chat's own (_newer_part_build)."""
        this_turn = list(self.t.get("builds") or []) if self.t else []
        ref = ref or "latest"
        newer = self._newer_part_build() if asked and not this_turn and ref in ("latest", "best", "delivered") else None
        if ref == "latest":
            bid = this_turn[-1] if this_turn else newer or self.s.get("delivered")
        elif ref == "best":
            bid = (self.t.get("best") if self.t else None) or newer or self.s.get("delivered")
        elif ref == "delivered":
            bid = newer or self.s.get("delivered")
        else:
            bid = ref
        b = self._entry(bid)
        if not b or not b.get("ok") or not b.get("facts_path"):
            return bid, None
        return str(bid), MeshFacts(b["facts_path"], b.get("arrays_path"))

    def _entry(self, bid: Any) -> dict[str, Any] | None:
        """A build's record entry: this record's own, else build #n of the part (_part_build)."""
        if not bid:
            return None
        return self.s["builds"].get(str(bid)) or self._part_build(str(bid))

    def _part_build(self, ref: str) -> dict[str, Any] | None:
        """BUILD #n OF THE PART, when this record has no build of that id (workspace, 19 Dec: a family's and a study's
        builds are made by worker engineers, so the chat's own record never holds them): its record entry with its
        files fetched beside this record, once. None outside a workspace, or when it kept no mesh to read."""
        number = ref.strip().removeprefix("#").strip()
        if not number.isdigit() or self.ledger_build is None:
            return None
        n = int(number)
        cache = self.__dict__.setdefault("_part_builds", {})
        if n not in cache:
            try:
                cache[n] = self.ledger_build(n)
            except Exception:  # noqa: BLE001 - that build is said as not readable, the look goes on
                logger.warning("engineer: build #%s of the part was not read", n, exc_info=True)
                cache[n] = None
        return cache[n]

    def _newer_part_build(self) -> str | None:
        """THE PART'S NEWEST MESH when this chat did not make it: '#n' when the newest delivered build of the part is
        a family or study build (no job), else None - this record's delivered mesh is then the newest."""
        if self.builds_of is None or self.ledger_build is None:
            return None
        try:
            rows = list(self.builds_of() or [])
        except Exception:  # noqa: BLE001 - this record's own delivered mesh stands
            logger.info("engineer: the part's builds were not read", exc_info=True)
            return None

        def get(row: Any, k: str) -> Any:
            return row.get(k) if isinstance(row, dict) else getattr(row, k, None)
        done = [r for r in rows if str(get(r, "status") or "") in ("passed", "notes", "concerns", "not_reviewed") and get(r, "number") is not None]
        if not done:
            return None
        top = max(done, key=lambda r: int(get(r, "number")))
        if get(top, "job_id") or not get(top, "study_id"):
            return None
        return f"#{int(get(top, 'number'))}"

    def _mesh_file(self, bid: Any) -> Path:
        """The mesh of a build, its files brought back first when an earlier run of this conversation delivered it
        (engineer/finished_mesh)."""
        from meshpipeline.engineer import finished_mesh as FM
        if (self.s["builds"].get(str(bid)) or {}).get(FM.KEPT_BY):
            FM.bring(self, str(bid))
        return Path(str((self._entry(bid) or {}).get("mesh_path") or ""))

    def _volume(self, bid: str | None) -> dict[str, Any] | None:
        """A build's elements by their corners (points in mm, cells by kind), read once per build for a section."""
        cache = self.__dict__.setdefault("_volumes", {})
        if bid in cache:
            return cache[bid]
        path = self._mesh_file(bid)
        got = None
        if path.name == "mesh.msh" and path.exists():
            try:
                from meshpipeline.engines.gmsh.viewer_surface import read_msh
                got = read_msh(path.parent) or None
            except Exception:      # noqa: BLE001 - a section picture is a look; it never stops the turn
                logger.warning("engineer: the build's elements could not be read for a section", exc_info=True)
        cache.clear()              # one build's elements held at a time
        cache[bid] = got
        return got

    def _cutter(self, bid: str | None):
        """A flow build's cuts (cfd_cut.Cutter) when its mesh is a polyMesh, else None; one build's held at a time."""
        cache = self.__dict__.setdefault("_cutters", {})
        if bid in cache:
            return cache[bid]
        b = self.s["builds"].get(str(bid)) if bid else None
        path = self._mesh_file(bid)
        got = None
        if path.name == "polyMesh" and (path / "faces").exists():
            from meshpipeline.engineer import cfd_cut
            limit = None
            for c in (b or {}).get("controls") or []:
                if c.get("op") == "quality_limits" and c.get("max_non_ortho") is not None:
                    limit = float(c["max_non_ortho"])
            got = cfd_cut.Cutter(self._ensure_scene(), path, limit)
        cache.clear()
        cache[bid] = got
        return got

    # ------------------------------------------------------------------------------------------------------- turn
    async def turn(self, words: str, *, picks: list[dict[str, Any]] | None = None,
                   camera: dict[str, Any] | None = None, images: list[dict[str, Any]] | None = None,
                   notes: list[dict[str, Any]] | None = None, pressed: str = "") -> TurnOutcome:
        """A build turn (Proceed, or a change sent straight to a run): plan, build, check, fix, review, deliver.
        `notes`: messages the user sent during this run that came too late for its build - this turn is their build,
        started straight away (their words, pictures and the answer they were given are its input). `pressed`: what the
        user DID to start it with no words of their own (the card's Proceed): the model is told it as a fact of the
        turn; it is never kept as their words (s["said"], which the quote check reads) nor as a user message in the
        record's chat, which keeps it as a "told" entry (lead decision 1, wave 8: no fake "Proceed" user message). With
        words typed, `pressed` is what the app tells with them (the run's facts): said after their words, and kept the
        same way - never as theirs (wave 12 decision 1)."""
        return await self._turn(words, picks, camera, mode="build", images=images, notes=notes, pressed=pressed)

    async def talk(self, words: str, *, picks: list[dict[str, Any]] | None = None,
                   camera: dict[str, Any] | None = None, images: list[dict[str, Any]] | None = None,
                   running: bool = False, into: str = "", context: dict[str, Any] | None = None,
                   pressed: str = "") -> TurnOutcome:
        """A chat turn before Proceed (or between runs): the engineer looks, sets the commands it would build with,
        and answers in one reply from the record - never a build. `images`: the pictures the user pasted or
        attached with this message, [{name, mime, data}] (bytes) - the model sees them; the record keeps them.
        `running`: a run is going - the engineer only looks and answers from the record as it stands. `into`: where
        that message, already kept, goes - "this" mesh or the "next" run (record.decide_midrun); "" = not known.
        `context`: what the user has open in the workspace (contracts.workspace.Context, dumped without the unset
        fields); kept as self.t["context"] for the turn ({} when none came). `pressed`: a turn nobody typed (the app's,
        or a card's press), told as a fact and never kept as their words - as turn()'s."""
        return await self._turn(words, picks, camera, mode="talk", images=images, running=running, into=into,
                                context=context, pressed=pressed)

    def _keep_pictures(self, picks: list[dict[str, Any]], images: list[dict[str, Any]] | None,
                       camera: dict[str, Any] | None, tag: str = "") -> tuple[list[str], list[str]]:
        """ADDENDUM 2: the pictures that come with the user's message - the part with their picked faces highlighted,
        and the pictures they pasted or attached - saved in the record (pictures/) and handed to the model as data
        URLs. Returns (the record's file names, the data URLs). A picture that cannot be drawn or kept is skipped."""
        names: list[str] = []
        urls: list[str] = []
        tag = tag or f"t{len(self.s['turns']) + 1}"
        (self.dir / "pictures").mkdir(exist_ok=True)
        faces = [str(p["face"]) for p in picks if str(p.get("face") or "").startswith("F")]
        if faces:
            try:
                basis = self._basis(camera if camera is not None else None)
                png, _info = drawn(PIC.render, self._ensure_scene(), basis, highlight=faces,
                                   label=["parts", *faces])
                name = f"user_{tag}_picked.png"
                (self.dir / "pictures" / name).write_bytes(png)
                names.append(name)
                urls.append(PIC.data_url(png))
            except Exception:  # noqa: BLE001 - the ids still go with the words
                logger.info("engineer: the picked faces' picture was not drawn", exc_info=True)
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
        for i, im in enumerate(images or [], 1):        # (every one: how many a message holds is api/schemas/chat's to say)
            data, mime = im.get("data"), str(im.get("mime") or "")
            if not isinstance(data, bytes | bytearray) or mime not in ext:
                continue
            name = f"user_{tag}_{i}.{ext[mime]}"
            (self.dir / "pictures" / name).write_bytes(bytes(data))
            names.append(name)
            urls.append(f"data:{mime};base64," + base64.b64encode(bytes(data)).decode("ascii"))
        return names, urls

    def _notes_said(self, notes: list[dict[str, Any]]) -> tuple[str, list[str], str]:
        """Messages sent during a run, for the engineer: (the user's words with the answer given, every note's
        pictures, the text of those NOBODY TYPED - record.TOLD - for the turn's fact slot, never as their words)."""
        urls: list[str] = []
        said: list[str] = []
        told: list[str] = []
        for n in notes:
            answer = f" (you answered: \"{n['answer']}\")" if n.get("answer") else ""
            picked = [f"{p.get('face')}" + (f" (“{p['label']}”)" if p.get("label") else "")
                      for p in n.get("picks") or [] if isinstance(p, dict) and p.get("face")]
            at = [w for p in n.get("picks") or [] if isinstance(p, dict) and (w := where_clicked(p))]
            (said if note_typed(n) else told).append(
                f'"{n.get("words") or ""}"' + (f" (with {', '.join(picked)} picked)" if picked else "")
                + (f" (where they clicked, measured by the app: {'; '.join(at)})" if at else "") + answer)
            for name in n.get("pictures") or []:
                p = self.dir / "pictures" / str(name)
                mime = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(p.suffix)
                if mime and p.exists():
                    urls.append(f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii"))
        return "; ".join(said), urls, "; ".join(told)

    def take_in(self, notes: list[dict[str, Any]], how: str) -> None:
        """Messages sent during this run (record.read_midrun: their pictures already in pictures/), into the record
        now: the chat in time order, the user's words (never one nobody typed: record.TOLD), each note marked taken -
        `how`: "this build" or "next build". The record's own merge then skips them (midrun_merged)."""
        done = set(self.s.get("midrun_merged") or [])
        turn = len(self.s["turns"]) + 1
        for n in notes:
            if n.get("id") in done:
                # already in the record (the record took it in as the run began): marked taken here
                for kept in self.s.get("midrun") or []:
                    if kept.get("id") == n.get("id") and not kept.get("taken"):
                        kept.update(taken=turn, applied=how)
                continue
            self.s["chat"].extend(n.get("chat") or [])
            if note_typed(n):
                self.s["said"].append(str(n.get("words") or ""))
            self.s.setdefault("midrun", []).append({**{k: n.get(k) for k in ("id", "time", "words", "picks",
                                                                             "pictures", "answer")},
                                                    **({NOTE_TOLD: True} if not note_typed(n) else {}),
                                                    "taken": turn, "applied": how})
            done.add(n.get("id"))
        self.s["chat"].sort(key=lambda e: float(e.get("time") or 0))
        self.s["midrun_merged"] = sorted(str(i) for i in done if i)
        self.t.setdefault("midrun", []).extend(n.get("id") for n in notes)

    async def tell(self, text: str) -> None:
        """A line the run says to the user now (in the chat and the record) - what happens with their message."""
        self._chat("assistant", text, mode="run")
        if self.on_say is not None:
            try:
                await self.on_say(text)
            except Exception:      # noqa: BLE001
                logger.warning("engineer: a line was not shown live", exc_info=True)

    async def _take_inbox(self) -> int:
        """MESSAGES SENT DURING THIS RUN that fit the plan the user approved (the engineer's own reading of each:
        reply's about_run), before its first build: they go into this mesh, and the user is told so. One that changes
        the plan never touches this build, nor does one that comes later: at the job's end it goes on the card, and only
        its Proceed builds it (application/engineer_followup)."""
        if self.t["mode"] == "talk" or self.t["locked"] or self.t["phase"] != "working":
            return 0
        # (a message the record took in as this run began - sent after Proceed - is this run's too)
        notes = [n for n in self.s.get("midrun") or [] if not n.get("taken") and n.get("about") == "fits_plan"]
        try:
            new = [n for n in (await asyncio.to_thread(self.inbox) if self.inbox is not None else [])
                   if n.get("about") == "fits_plan"]
            if self.claim_this is not None:
                # (each one claimed for this mesh: one the talk already sent to the next run stays for that run)
                new = [n for n in new if await asyncio.to_thread(self.claim_this, str(n.get("id") or ""))]
            notes += new
        except Exception:      # noqa: BLE001 - read again at the next step; nothing is lost (it stays stored)
            logger.warning("engineer: the messages sent during the run were not read", exc_info=True)
        if not notes:
            return 0
        self.take_in(notes, "this build")
        said, urls, told = self._notes_said(notes)
        lines = []
        if said:
            lines.append("THE USER WROTE DURING THIS RUN, before its first build - take it into this mesh now (the plan "
                         "is not locked yet: set what it asks, then build): " + said + ".")
        if told:
            # (a message nobody typed: told as a fact, never as the user's words - record.TOLD)
            lines.append(INBOX_TOLD + told + ".")
        text = "\n".join(lines)
        self.live.append({"role": "user", "content": [{"type": "text", "text": text},
                                                      *[{"type": "image_url", "image_url": {"url": u}} for u in urls]]}
                         if urls else {"role": "user", "content": text})
        quoted = "; ".join(f"“{n.get('words') or ''}”" for n in notes if note_typed(n))
        await self.tell(f"Your message is going into this mesh: {quoted}." if quoted else INBOX_TOLD_SAID)
        return len(notes)

    def _asked_to_stop(self, now: bool = False) -> bool:
        """Whether the build running now is to stop: the user took a mesh of this run, and this run has one to give. `now`:
        the mark is read again, whenever it was read last."""
        return self.take is not None and bool(RM.ready_ids(self.s, self.t)) and self.take(now)

    async def _ready_taken(self, stopped: str = "", chose: str = "") -> dict[str, Any] | None:
        """THE USER TOOK THE MESH THAT IS READY (engineer/ready_mesh.ask, from the chat's Opus, who read their words):
        told once, as the stopped build's own answer (`stopped`: its id) or between two steps. From here no build runs in
        this turn, and Opus decides which ready mesh goes out and writes the report. `chose`: the mesh Opus just decided to
        deliver, where they took one meanwhile."""
        if self.take is None or self.t["mode"] == "talk" or self.t.get("taken") or self.t["phase"] != "working":
            return None
        # (they pressed on one the last check had just failed, before their page knew: told as that, never as another one they took)
        if (gone := await self._pressed_on_a_failed_one(bool(chose))) and (failed := await self._choice_failed(gone, bool(chose))):
            self.live.append({"role": "user", "content": "[" + json.dumps(failed, default=str) + "]"})
            return None
        try:
            if not await asyncio.to_thread(self._asked_to_stop, bool(chose)):
                return None
        except Exception:      # noqa: BLE001 - asked again at the next step
            logger.warning("engineer: whether the user took the ready mesh was not read", exc_info=True)
            return None
        mark = self.take.last if isinstance(self.take.last, dict) else {}
        state = RM.state_of(self.s, self.t)
        ids = [r["build"] for r in state["ready"]]
        named = str(mark.get("build") or "")
        pick = named if named in ids else self.t["best"] if self.t["best"] in ids else ids[-1]
        self._choose(pick)
        self.t["taken"] = {**self._took(pick, mark), **({"stopped": stopped} if stopped else {})}
        newer = [b for b in ids if ids.index(b) > ids.index(pick)]
        told = {"the_user_takes_the_ready_mesh": self.t["taken"]["words"] or "they asked for it in the chat",
                "stopped_build": stopped or "none: no build was running when this was read",
                "ready": state["ready"], "they_were_told": pick,
                **({"made_since": newer} if newer else {}),
                "next": f"no build runs any more in this run. Deliver now: decide deliver, build={pick}"
                        + (" (or one made since, when it is the better mesh for what they asked)" if newer else "")
                        + ". Then report: what it meets, what it does not, and that you stopped improving it because "
                          "they asked for it"}
        if self.t["taken"].get("pressed"):
            told["next"] = (f"no build runs any more in this run. They pressed on {pick}: that mesh goes out, whatever you would "
                            f"choose. Decide deliver, build={pick}. Then report what it meets and what it does not. When you would "
                            "have taken another one, say so in one sentence, with why")
        if chose == pick:
            told["next"] = ("it is the one you chose. Write the report, and say in it that they took this mesh while you were "
                            "still at work on it")
        elif chose:
            told["you_had_chosen"] = chose
        await self._say_ready("stopped" if mark.get("why") == RM.BY_STOP else "taken_away" if self.reach.over else "taken")
        if not stopped:
            self.live.append({"role": "user", "content": "[THE USER TOOK THE READY MESH while you were working: "
                              + json.dumps(told, default=str) + "]"})
        return told

    async def _pressed_on_a_failed_one(self, now: bool) -> str:
        """The build they pressed on, when the last check has failed it; "" for no press, and for one on any other mesh."""
        failed = [b for b in self.t.get("builds") or [] if self._broken(b)]
        if not failed or self.take is None:
            return ""
        try:
            mark = self.take.last if await asyncio.to_thread(self.take, now) else None
        except Exception:      # noqa: BLE001 - asked again at the next step
            logger.warning("engineer: whether the user took the ready mesh was not read", exc_info=True)
            return ""
        named = str(mark.get("build") or "") if isinstance(mark, dict) else ""
        return named if named in failed else ""

    @staticmethod
    def _took(bid: str, mark: dict[str, Any]) -> dict[str, Any]:
        return {"build": bid, "words": str(mark.get("words") or ""), **({"by_stop": True} if mark.get("why") == RM.BY_STOP else {}),
                **({"pressed": True} if mark.get("why") == RM.BY_BUTTON else {})}

    async def _mesh_chosen(self) -> None:
        """From here Opus only writes its report of the mesh that goes out, and no other can be taken any more: the run's trace
        has it (build_trace: `reporting`) and its box says so, once, unless the user took one."""
        if self.t["phase"] != "must_report" or self.t.get("chosen_said") or self.t["mode"] == "talk":
            return
        self.t["chosen_said"] = True
        from meshpipeline.engineer.build_trace import keep
        await asyncio.to_thread(keep, self)
        # ONE TAKEN WHILE OPUS WROTE ITS DECISION OR THE REVIEW WENT OVER THE MESH (23 Dec, a run played with the press at every
        # moment: told "Finishing the mesh you chose", given the one Opus chose). No press is answered from the line above on,
        # so this look is the last one needed; of another mesh than the one chosen, Opus decides again
        chose, self.t["phase"] = str(self.t.get("best") or ""), "working"
        if chose and await self._ready_taken(chose=chose) and self.t["best"] != chose:
            self.t["chosen_said"] = False
            await asyncio.to_thread(keep, self)
            return
        self.t["phase"] = "must_report"
        if not self.t.get("taken"):
            await self._say_ready("chosen")

    def _midrun_taken_up(self) -> tuple[str, list[str], str]:
        """Messages the user sent while the last run was going that no run took up (one that came as it ended): this
        talk turn takes them up - their words in the turn's text, their pictures shown again, and the text of those
        nobody typed (record.TOLD) for the turn's fact slot. Each is taken up once. Returns (the line for the turn's
        text, "" for none; the pictures; the told text, "" for none)."""
        pending = [n for n in self.s.get("midrun") or [] if not n.get("taken")]
        if not pending:
            return "", [], ""
        for n in pending:
            n["taken"] = len(self.s["turns"]) + 1
            n["applied"] = "this conversation"
        said, urls, told = self._notes_said(pending)
        self.t["midrun"] = [n.get("id") for n in pending]
        line = ("\nWHILE THE LAST RUN WAS GOING the user wrote (that run could not change; take these up now, with "
                "this message): " + said + ".") if said else ""
        return line, urls, told

    def midrun_note(self) -> dict[str, Any]:
        """This talk turn, sent while a run was going, as one note for the record (record.add_midrun): the user's
        words, picks and pictures and the engineer's answer, verbatim, to be taken in when the run has ended."""
        entries = self.s["chat"][getattr(self, "_chat_from", 0):]
        user = next((e for e in entries if e.get("role") == "user"), None)
        # (a turn nobody typed has no user row: its "told" row is the message, and the note is marked so - record.TOLD)
        told = None if user is not None else next((e for e in entries if e.get("role") == "told"), None)
        said = user or told or {}
        answer = " ".join(e.get("text") or "" for e in entries if e.get("role") == "assistant").strip()
        # (two workers may keep a message in the same millisecond: the id is unique anyway)
        return {"id": f"m{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}", "time": said.get("time"),
                "words": said.get("text") or "", "picks": said.get("picks") or [], "pictures": said.get("pictures") or [],
                "answer": answer, "chat": entries, "about": str(self.t.get("about_run") or ""),
                **({NOTE_TOLD: True} if told is not None else {})}

    def _user_meshes(self, also: str | None = None) -> dict[str, int]:
        """Each delivered build's number as the USER knows it: its # in the Builds list on their page (22 Dec, real Opus called
        build #4 "mesh 1"); the 1st, 2nd... mesh they were given in this chat where no row of that list was read (a lab run, an
        older record). `also`: a build about to be delivered, which is this run's own row."""
        order = HO.given(self.s)        # (never one a run chose and has not handed over)
        if also and also not in order:
            order.append(str(also))
        own = {str(also): self.t.get("their_number")} if also else {}
        return {bid: int(own.get(bid) or (self.s["builds"].get(bid) or {}).get("number") or i)
                for i, bid in enumerate(order, start=1)}

    def _own_choice(self) -> str | None:
        """The mesh THIS run chose before and did not hand over: a check after the build refused it, or its machine was
        lost. Its settings are still set; the user does not have it."""
        was = HO.pending(self.s)
        return str(was["build"]) if was and was["job"] == self._handing_job() else None

    def _handing_job(self) -> str:
        """The job whose end hands this turn's mesh over, as its row in the part's builds says; "" for a turn no such row
        follows (a study's worker, a run of no conversation, the chat): it hands its mesh over itself."""
        return str(getattr(self, "job_id", "") or "") if getattr(self, "session_id", "") else ""

    async def _their_number(self) -> int | None:
        """This run's own # in the Builds list on the user's page; None for a turn no row there follows, or not read."""
        if not self._handing_job():
            return None
        from meshpipeline.application import run_state as RS
        return (await RS.row_of(str(self.session_id), self._handing_job()) or {}).get("number")

    async def settle_handover(self) -> str:
        """WHETHER THE MESH AN EARLIER RUN CHOSE IS THE USER'S, from that run's job in the build ledger - the row the page
        shows (engineer/handover.settle). Asked at every turn until the job has ended; what it found is kept for the turn's
        text. "" when no run left one open, or when it is this very run's."""
        was = HO.pending(self.s)
        if not was or was["job"] == self._handing_job():
            return ""
        from meshpipeline.application import run_state as RS
        row = await RS.row_of(str(self.session_id or ""), str(was["job"])) or {}
        found = HO.settle(self.s, str(row.get("status") or ""), cells=(row.get("facts") or {}).get("cells"),
                          number=row.get("number"))
        self.handover_found = {"is": found, "row": row, **was}
        return found

    def _handover_said(self) -> str:
        """What this turn is told of it: only that a run gave nothing, or that it could not be read. "" for the run a
        message was sent during: THE RUN NOW says how that one stands."""
        got, self.handover_found = self.handover_found, {}
        if self.t.get("running") and got.get("job") == str(self.run_job or ""):
            return ""
        if got.get("is") == HO.UNKNOWN:
            return RUN_NOT_READ
        if got.get("is") != HO.NOT_HANDED_OVER:
            return ""
        row = got.get("row") or {}
        # (a stopped build's own summary is written to the user: its status says who ended it)
        why = row.get("how_it_ended") or (row.get("summary") if row.get("status") != "stopped" else "")
        theirs = HO.had(self.s)
        return RUN_GAVE_NOTHING.format(how=str(why or row.get("status_words") or row.get("status")).rstrip("."),
                                       chosen=got.get("build"),
                                       theirs=f"the mesh they have is still {theirs}" if theirs else "they have no mesh")

    def _last_delivered(self, bid: str | None = None) -> dict[str, Any] | None:
        """The delivered mesh as the record holds it: its settings and its measured numbers (or build `bid`'s)."""
        bid = bid or HO.had(self.s)
        if not bid:
            return None
        b = self.s["builds"].get(bid, {})
        return {"build": bid, **({"their_build": f"#{b['number']}"} if b.get("number") else {}),
                "elements": b.get("elements"), "engine": b.get("engine"), "settings": b.get("controls") or [], "measured": b.get("numbers") or {},
                "delivered_at_turn": b.get("turn")}

    def _chat(self, role: str, text: str, **extra: Any) -> None:
        """The record's conversation: every message said, both sides, verbatim, with its time."""
        self.s["chat"].append({"role": role, "text": text, "time": round(time.time(), 3),
                               "turn": len(self.s["turns"]), **{k: v for k, v in extra.items() if v}})

    def _say(self, out: TurnOutcome, message: str) -> None:
        self.t["messages"].append(message)
        out.messages.append(message)
        self._chat("assistant", message, mode=self.t.get("mode"))

    async def _turn(self, words: str, picks: list[dict[str, Any]] | None, camera: dict[str, Any] | None, *,
                    mode: str, images: list[dict[str, Any]] | None = None, running: bool = False,
                    notes: list[dict[str, Any]] | None = None, into: str = "",
                    context: dict[str, Any] | None = None, pressed: str = "") -> TurnOutcome:
        sc = self._ensure_scene()
        if words or not pressed:
            # (only the user's typed words: a fact the app tells with them - `pressed` - is never kept as theirs)
            self.s["said"].append(words)
        await self.settle_handover()
        chosen = self._own_choice()
        before = self._last_delivered(chosen)
        number = await self._their_number()
        self.t = {"words": words, **({"pressed": pressed} if pressed else {}),
                  # (whose turn it is: the mesh it chooses is the user's only when that job has handed it over)
                  **({"job": self._handing_job(), "their_number": number} if self._handing_job() else {}),
                  "picks": [sc.describe_pick(p) for p in picks or []], "camera": camera,
                  "started": self.clock(), "echo": "", "lines": [], "locked": "", "builds": [], "rebuilds": 0,
                  "sendbacks": 0, "decisions": [], "checks": [], "best": None, "best_scores": None,
                  "phase": "talk" if mode == "talk" else "working", "mode": mode, "report": "", "question": "",
                  "proposed_engine": self.s.get("proposed_engine"), "messages": [], "nudges": 0, "rounds": 0,
                  "warnings": [], "unmet": [],
                  # THE EFFORT SPLIT: the talk effort until a planning, building or judging tool runs ("" = the
                  # route's own effort from then on)
                  # ...and once a session has been raised it STAYS raised (live run 3, 15 Dec): the model's prompt cache
                  # is kept per effort, so every flip read only the system prompt and tools back (12k of 62k tokens,
                  # 15-27 s a reply); the first reply stays quick, and from the first build on the cache is kept warm
                  "effort": "" if self.s.get("effort_raised") else _talk_effort(), "effort_raised_by": "",
                  "context": dict(context or {}), "part_reading": dict(self.part_reading)}
        if mode == "build":
            self._keep_the_card(pressed if not words and not notes else "")
        running = bool(running and mode == "talk")
        self.chat_from, self.in_turns = len(self.s["chat"]), False
        self._out = None
        self.s.pop(GO.KEY, None)
        if notes:
            # the messages sent during the last run are this turn's input: already in the chat, said as they were
            shown, urls = [], []
            self.take_in(notes, "next build")
        else:
            t_pics = time.monotonic()
            shown, urls = self._keep_pictures(self.t["picks"], images, camera,
                                              tag=f"run{int(time.time() * 1000)}" if running else "")
            self.t["pictures_s"] = round(time.monotonic() - t_pics, 2)
            if words or not pressed:
                self._chat("user", words, picks=self.t["picks"], mode=mode, pictures=shown, during_run=running)
            if pressed:
                self._chat("told", pressed, picks=[] if words else self.t["picks"], mode=mode,
                           pictures=[] if words else shown)
        if not self.s["messages"]:
            header = self._job_header(sc)
            # A THREAD THAT STARTS ON A PART ALREADY TALKED ABOUT (its analysis or flow changed): the whole chat stands at its
            # front, so nothing the user said has to be looked up or asked for again
            if talked := TALKED.text(self.s["chat"][:self.chat_from]):
                header += "\n\n" + talked
            self.live = [{"role": "system", "content": self._system_text(PR.engineer())},
                         {"role": "user", "content": header}]
        else:
            # EVERY WAY A STORED CONVERSATION IS TAKEN UP COMES THROUGH HERE (Proceed, a message, a change, a run another worker
            # goes on with): a call of Opus's that was still out when it was stored is answered with what is true of it
            self.live, cut = WT.whole([self._loaded(m) for m in self.s["messages"]], WT.cut_off(
                "this turn began" if mode == "talk" else "the run began, or began again,"))
            if cut:
                logger.warning("engineer: %d call(s) of Opus's had no answer when the conversation was taken up - job_id=%s", cut,
                               getattr(self, "job_id", ""))
            if self.live and self.live[0].get("role") == "system" and isinstance(self.live[0].get("content"), str):
                # (the workspace packages' prompt text as it is now: the same text every turn, so the cache holds)
                self.live[0] = {**self.live[0], "content": self._system_text(self.live[0]["content"])}
            if time.time() - float(self.s.get("last_model_at") or 0.0) > _cache_cold_s():
                self._trim_pictures(cold=True)
        # MESSAGES NOBODY TYPED, SENT DURING THE LAST RUN (record.TOLD): this turn takes them up as facts, in the turn's
        # fact slot after anything the app tells with it - never as the user's words (lead decision, wave 13)
        taken_up: tuple[str, list[str], str] = ("", [], "")
        if notes:
            told_now = self._notes_said(notes)[2]
        elif mode == "talk" and not running:
            taken_up = self._midrun_taken_up()
            told_now = taken_up[2]
        else:
            told_now = ""
        facts = pressed
        if told_now:
            facts = (pressed.strip() + "\n\n" if pressed.strip() else "") + MIDRUN_TOLD + told_now + "."
        text = PR.turn_text(words, self.t["picks"], camera is not None, before, pressed=facts, chosen=bool(chosen))
        self.t["running"] = running
        more: list[str] = []
        stands = self._handover_said()
        if self.t["running"]:
            # THE MESSAGE IS ALREADY KEPT, and where a change goes is decided (live run 4, 16 Dec: "can't change anything
            # from here yet... if this mesh's first build hasn't started..."). HOW THE RUN STANDS IS READ NOW, from the
            # records the page shows: the message may be answered after its run ended (application/run_state)
            from meshpipeline.engineer.ws_tools.take_ready import run_now
            self.t["run_now"] = await run_now(str(self.run_job or ""), str(self.session_id or ""))
            if self.t["run_now"].get("going") is False:
                text += RUN_ENDED + RUN_ANSWER.format(where=RUN_WHERE_ENDED)
            else:
                text += RUN_GOING if self.t["run_now"].get("going") else RUN_UNREAD
                text += RUN_ANSWER.format(where=RUN_WHERE_THIS if into == "this" else RUN_WHERE_NEXT)
                text += self._running_build_fact()
        elif notes:
            said, more, _told = self._notes_said(notes)
            urls = more + urls
            lead = (("\nTHE USER WROTE THESE DURING THE LAST RUN, after its first build had started. This run is the "
                     "change they asked for, approved on its card: " + said + ". ") if said else
                    ("\nWHAT WAS SENT DURING THE LAST RUN (told above: nobody typed it), after its first build had "
                     "started, is the change this run builds, approved on its card. "))
            text += (lead + FOLLOWUP_FROM.get(self.followup_from, FOLLOWUP_FROM["delivered"])
                     + " Then plan, build, check and report as always.")
        elif mode == "talk":
            # (a build turn runs the plan the user approved; a message from the last run that no run took up is taken
            # up by the conversation before the next build - taken up above, before the turn's text)
            line, more, _told = taken_up
            text += line
            urls = more + urls
            text += ("\nThis is the conversation about the plan (no build now): look, set the commands you would "
                     "build with, and answer with reply.")
            if HO.had(self.s):
                text += ONLY_WHAT_WAS_ASKED
        text += stands      # (what an earlier run gave, or did not: engineer/handover)
        text += self._reading_said(sc)
        # THE PART'S FACTS (every turn, every mode, both roles): its builds, studies, card and check list, as they appear
        text += await self._part_news()
        sheet = list(self.news_pictures)
        urls = [*urls, *sheet]
        if mode == "talk":
            # THE WORKSPACE'S TURN CONTEXT (ws_registry hook turn_context): what each package adds to this turn's input
            for extra in await WS.run_hooks_async("turn_context", self):
                if isinstance(extra, str) and extra.strip():
                    text += "\n" + extra.strip()
        if urls:
            told = ["the pictures they sent during the run"] if more else []
            if any(n.endswith("_picked.png") for n in shown):
                told.append("the part with the faces they picked highlighted in red")
            if any(not n.endswith("_picked.png") for n in shown):
                told.append("the pictures they pasted or attached with this message")
            if sheet:
                told.append(FACT_PICTURES)
            text += "\nBelow: " + "; then ".join(told) + "."
            self.live.append({"role": "user", "content": [{"type": "text", "text": text},
                                                          *[{"type": "image_url", "image_url": {"url": u}}
                                                            for u in urls]]})
        else:
            self.live.append({"role": "user", "content": text})
        # THE TURN'S EFFORT, SAID IN THE CONVERSATION (live run 4, 16 Dec: once raised the effort stayed high, so every
        # later reply took 20-24 s for one call): a talk turn at the talk effort, a build turn at the route's, as a
        # mark right after the user's message - a model that takes per-message effort keeps its prompt cache across the
        # change (protocols/anthropic_request); any other model is sent the per-call effort as before. Only a change
        # is marked, so a conversation of talks adds nothing.
        self._turn_at, self._anew = len(self.live) - 1, False
        want = _talk_effort() if mode == "talk" else _build_effort()
        if want and want != self.s.get("effort_mark", ""):
            self.live.append(effort_mark(want))
            self.s["effort_mark"] = want
        out = TurnOutcome()
        self._said_upto = 0
        self._live = None
        if mode == "talk" and self.on_live is not None:
            from meshpipeline.engineer.live import LiveReply
            self._live = LiveReply(self.on_live, lambda: self._allowed_numbers("reply"))
        self._out = out if mode == "build" else None
        t_turn = time.monotonic()
        try:
            await self._to_its_end(out)
        finally:
            if self._live is not None:
                self._keep_phases(time.monotonic() - t_turn)
        if mode == "talk":
            await WS.run_hooks_async("turn_end", self, out)
        return out

    async def _to_its_end(self, out: TurnOutcome, left: list[Any] | None = None) -> TurnOutcome:
        """The turn run to its end and kept. A worker that is going away, or whose run another one has, keeps nothing more: the
        record stands as it was after the last call, and that worker goes on from there."""
        if self._out is not None:
            self.save()
        try:
            await self._run_on(out, left)
        except BaseException:
            if self._out is not None and _ran_on_elsewhere():
                GO.leaves(self)
            else:
                self._turn_kept(out, over=False)
            raise
        self._turn_kept(out)
        return out

    def _turn_kept(self, out: TurnOutcome, *, over: bool = True) -> None:
        turn = {k: v for k, v in self.t.items() if k not in ("started", "run_now")}
        self.s["turns"][-1:] = [turn] if self.in_turns else [*self.s["turns"][-1:], turn]
        self.in_turns, ran, self._out = True, self._out, None
        if ran is not None:
            GO.begins(self)
            self.s[GO.KEY] = GO.kept(self, out, over=over)
        self.save()
        out.record = self.s["turns"][-1]

    async def go_on(self) -> TurnOutcome:
        """A TURN WHOSE WORKER WAS LOST GOES ON HERE (engineer/goes_on): the conversation and the turn as they stood after its last
        finished call, and only the calls with no answer are made. A step that has ended two workers is not made again."""
        g = GO.of(self) or {}
        self.t = {**(g.get("turn") or self.s["turns"][-1]), "started": self.clock() - float(g.get("elapsed_s") or 0.0)}
        self.chat_from, self.followup_from = int(g.get("chat_from") or 0), str(g.get("followup_from") or "delivered")
        self.in_turns = bool(g.get("in_turns"))
        said = g.get("said") or {}
        out = TurnOutcome(messages=list(said.get("messages") or []), delivered=said.get("delivered"),
                          mesh_path=str(said.get("mesh_path") or ""), asked=bool(said.get("asked")))
        self._said_upto = len(out.messages)
        self._ensure_scene()
        self.live = [self._loaded(m) for m in self.s["messages"]]
        if not g.get("over") and self.live[-1].get("role") == "assistant" and not self.live[-1].get("tool_calls"):
            self.live.pop()          # (words with no call: asked for once more, as they would have been)
        self._turn_at, self._anew = len(self.live) - 1, False
        left = GO.unanswered(self.live)
        call = left[0] if left else None
        step = GO.step_of(self, call)
        self.twice = step if GO.lost_again(self, call, step) else ""
        GO.begins(self)
        if self.twice and self.on_twice is not None:
            await self.on_twice(GO.TWICE_LINE.format(step=step))
        if g.get("over"):
            out.record = self.s["turns"][-1]
            self.save()
            return out
        for p in (self._loaded(g["pictures"]).get("content") or [])[1:] if g.get("pictures") else []:
            self._pics.append(("", str((p.get("image_url") or {}).get("url") or "")))
        self._out = out
        self.save()
        if self.twice == GO.ASKING:
            raise GO.EndedTwice(GO.ASKING)
        return await self._to_its_end(out, left)

    def _reading_said(self, sc: Scene) -> str:
        """THE PART STILL BEING READ, OR READ SINCE (18 Dec): what this turn is told of it - every turn while it is being
        read, once when it could not be, once when it has landed. Its basics come first ("basics": the plan is made on them) and
        what is measured after them is told once more, with no plan asked for. "" for a part read all along."""
        reading, was = self.part_reading, str(self.s.get("part_reading") or "done")
        now, basics = str(reading.get("state") or "done"), bool(reading.get("basics"))
        self.s["part_reading"] = "basics" if basics and now == "running" else now
        from meshpipeline.engineer.part_input import READING_SAID, listed, stands_said
        known, waiting = json.dumps(sc.summary()), [str(w) for w in reading.get("waiting") or []]
        if waiting:
            self.s["part_waited"] = waiting
        if now == "running" and basics:
            whole = (sc.facts.get("loaded") or {}).get("whole")
            which = "basics_size" if whole else "basics_bodies" if BODIES.as_drawn(sc.facts) else "basics"
            return READING_SAID[which].format(known=known, waiting=listed(waiting)) + _bodies_now(self.s)
        if now == "failed" and basics:
            return "" if was == "failed" else READING_SAID["basics_only"].format(known=known, waiting=listed(waiting))
        if now == "running" or (now == "failed" and was != "failed"):
            return READING_SAID[now].format(known=known, why=str(reading.get("why") or "unknown")[:200],
                                            stands=stands_said(reading.get("stands")))
        if now != "done" or was == "done":
            return ""
        waited = self.s.pop("part_waited", None) or []
        return (READING_SAID["measured"].format(known=known, waiting=listed(waited)) if was == "basics" else
                READING_SAID["landed"].format(known=known)) + _bodies_now(self.s)

    async def _run_on(self, out: TurnOutcome, left: list[Any] | None = None) -> None:
        while True:
            try:
                await self._run(out, left)
                break
            except Exception as exc:      # noqa: BLE001 - told to Opus once, and it goes on; the same one again is raised
                if not self._goes_on_after(exc):
                    raise
                left = None          # (told of the fault: every call has its answer)
        await self._flush(out)

    async def files_failed(self, bid: str, error: str) -> TurnOutcome:
        """THE FILES OF THE MESH OPUS CHOSE COULD NOT BE WRITTEN (an empty mesh file, forced 22 Dec: the run ended there, and
        the next build would have written a good one). That mesh can't go out, so the turn goes on: Opus is told, and builds it
        again or takes another."""
        rec = self.s["builds"][bid]
        rec.update({"ok": False, "error": f"its files could not be written: {error}"[:400], "ours": True})
        sound = RM.ready_ids(self.s, self.t)
        for k in ("delivered", "stopped_by", "unreviewed", "ending_by", "unchanged", "left_the_wait"):
            self.t.pop(k, None)
        self.t.update({"phase": "working", "report": "", "rebuild_decided": True, "best": sound[-1] if sound else None,
                       "best_scores": self.s["builds"][sound[-1]].get("scores") if sound else None})
        self.live.append({"role": "user", "content": FILES_FAILED.format(bid=bid, error=error[:300])})
        self._out = out = TurnOutcome()
        self._said_upto = 0
        return await self._to_its_end(out)

    def _goes_on_after(self, exc: Exception) -> bool:
        """A FAULT IN OUR OWN CODE BETWEEN TWO CALLS OF OPUS NEVER ENDS A RUN (Areen, 22 Dec: no mesh goes out without Opus's
        look): it is told what happened, as a fact, and the turn goes on from where it was. False when this very fault came
        before in this turn: then the best mesh goes out as it is, said as not reviewed (fea_engineer.salvage_turn)."""
        here = [f for f in traceback.extract_tb(exc.__traceback__) if "meshpipeline" in f.filename]
        at = f"{Path(here[-1].filename).name} {here[-1].name}" if here else "unknown"
        fault = f"{type(exc).__name__} in {at}"
        seen = self.t.setdefault("faults", [])
        logger.warning("engineer: a fault of ours in the turn (%s) - job_id=%s", fault, getattr(self, "job_id", ""), exc_info=exc)
        if self.t.get("mode") == "talk" or fault in seen:
            return False
        seen.append(fault)
        told = OUR_FAULT.format(fault=f"{fault}: {exc}"[:400])
        self.live, opened = WT.whole(self.live, json.dumps({"error": told}))
        if not opened:
            self.live.append({"role": "user", "content": told})
        return True

    async def _run(self, out: TurnOutcome, left: list[Any] | None = None) -> None:
        made: set[tuple[str, str]] = set()      # (the calls of a chat turn)
        if left and await self._answer(left, out, made, again=True):
            return
        while True:
            if self.t["phase"] == "done":
                break
            self.t["rounds"] += 1
            await self._take_inbox()
            await self._ready_taken()
            await self._mesh_chosen()
            if self.t["rounds"] - self.t.get("new_way_at", 0) > self.caps.rounds and self.t["phase"] != "must_report":
                if self.t["mode"] == "talk":
                    await self._fallback_end(out, "rounds")
                    break
                await self._force_report(out, STOPPED if self._at_a_stop() else "rounds")
                continue
            # ONE TOOL LIST FOR EVERY TURN (live run 4): the tools are the front of the prompt the cache keeps, so a
            # list that changed between a talk, a build and a run's message rebuilt everything; what this moment does
            # not allow is refused by _call, with the reason (a must-report turn is held to report the same way)
            tools = TL.every(self.role)
            if any(r is True for r in await WS.run_hooks_async("between_calls", self)):
                # STOPPED BETWEEN CALLS (the chat's Stop, a study's stop): the turn ends cleanly - with the best valid mesh
                # it made, when it made one
                self.t["stopped_by"] = STOP
                self._only_valid()
                if self.t["mode"] != "talk" and self.t.get("best"):
                    await self._deliver(out, "Stopped. " + self._fallback_words(STOP))
                else:
                    self._say(out, "Stopped.")
                    self.t["phase"] = "done"
                break
            reply = await self._ask_engineer(tools)
            if reply is None:
                if self.reach.over and not self.t.get("left_the_wait"):
                    # (the user stopped it or took the ready mesh meanwhile: the top of the loop acts on it, and Opus is
                    # asked once more)
                    self.t["left_the_wait"] = True
                    continue
                await self._fallback_end(out, TAKEN_AWAY if self.reach.over else OUR_REQUEST if self.reach.ours
                                         else NOT_TAKEN if self.reach.refused else "the engineer could not be reached")
                break
            self.live.append(assistant_turn(reply))
            self.save()                      # (what Opus asked for is kept before it is done)
            if not reply.tool_calls:
                self.t["nudges"] += 1
                if self.t["mode"] == "talk" and reply.assistant_text and reply.finish_reason != "length":
                    # OPUS'S PLAIN TEXT IS ITS ANSWER, at once (22 Dec: 107 of 241 real answers were written this way, told to
                    # use reply and written a second time, 3 s later): it goes out as the reply, held to the reply's own
                    # checks; what they find is told, and it writes the answer again
                    got, _pics, sent = await self._call("reply", {"message": reply.assistant_text}, out)
                    if sent:
                        await self._flush(out)
                        self.save()
                        break
                    self.live.append({"role": "user", "content": "Your answer was not sent: "
                                      + str(got.get("refused") or got.get("error") or "") + ". Answer again with reply."})
                    continue
                if self.t["nudges"] > self.caps.nudges:
                    if self.t["phase"] == "must_report" and reply.assistant_text:
                        await self._deliver_unasked(out, reply.assistant_text)
                    else:
                        await self._fallback_end(out, "the engineer stopped using its tools")
                    break
                self.live.append({"role": "user", "content": (
                    "Use your tools: answer with reply, or ask_user to ask." if self.t["mode"] == "talk" else
                    "Use your tools: carry on, ask_user to ask, or report to deliver.")})
                continue
            self.t["nudges"] = 0
            if await self._answer(reply.tool_calls, out, made):
                break

    async def _answer(self, calls: Any, out: TurnOutcome, made: set[tuple[str, str]], *, again: bool = False) -> bool:
        """The calls of one reply of Opus's, made in its order and each kept with its answer as it ends; whether the turn is over.
        `again`: a lost worker's reply, taken up at the call it was lost in."""
        ended = False
        for n, call in enumerate(calls):
            try:
                args = json.loads(call.arguments or "{}")
            except json.JSONDecodeError:
                args = None
            if not isinstance(args, dict):
                self.live.append(tool_result_turn(call, json.dumps({"refused": "arguments are not JSON"})))
                continue
            if ended:
                self.live.append(tool_result_turn(call, json.dumps({"skipped": "the turn already ended"})))
                continue
            if self.t["mode"] == "talk" and (call.name, call.arguments) not in made:
                # (nothing is built in the chat: there a call not made before is what is new, so the count of calls in
                # a row with nothing new ends only a model that goes round, never a long answer)
                made.add((call.name, call.arguments))
                self.t["new_way_at"] = self.t["rounds"]
            if self._out is not None:
                GO.begins(self)
                self._calling = True
            try:
                result, pics, terminal = await (self._call_again(call, args, out) if again and n == 0 else
                                                self._call(call.name, args, out))
            finally:
                self._calling = False
            await self._flush(out)
            self.live.append(tool_result_turn(call, json.dumps(result, default=str)))
            self._pics += [(result.get("look", ""), p) for p in pics]
            ended = ended or terminal
            if self._out is not None:
                self.save()
        if self._pics:
            self.live.append({"role": "user", "content": _picture_parts(self._pics)})
            self._pics = []
            self._trim_pictures()
        if not ended:
            # (a build of the part that ended, a study round, a card that changed while Opus works: said at once)
            news = await self._part_news(between=True)
            if news and self.news_pictures:
                self.live.append({"role": "user", "content": [
                    {"type": "text", "text": f"{news.strip()}\nBelow: {FACT_PICTURES}."},
                    *[{"type": "image_url", "image_url": {"url": u}} for u in self.news_pictures]]})
            elif news:
                self.live.append({"role": "user", "content": news.strip()})
        self.save()
        return ended

    async def _call_again(self, call: Any, args: dict[str, Any], out: TurnOutcome) -> tuple[dict[str, Any], list[str], bool]:
        """The call a worker was lost in. Its line stands on the page already, so it is not said a second time."""
        kept = call.name == "build" and ST.is_made(self.dir / "builds" / f"b{self.s['next_build']}")
        if self.twice and self.twice == self.doing_words(call.name):
            return {"error": GO.TWICE.format(step=self.twice)}, [], False
        self._made_again = True
        try:
            result, pics, terminal = await self._call(call.name, args, out)
        finally:
            self._made_again, step, self.twice = False, self.twice, ""
        return {**result, "machine_lost": GO.TWICE.format(step=step) if step else GO.MADE if kept else GO.ANEW}, pics, terminal

    async def _flush(self, out: TurnOutcome) -> None:
        """Hand every line written since the last flush to on_say (a line that cannot be shown never ends the turn)."""
        while self._said_upto < len(out.messages):
            line = out.messages[self._said_upto]
            self._said_upto += 1
            if self.on_say is None:
                continue
            try:
                await self.on_say(line)
            except Exception:      # noqa: BLE001
                logger.warning("engineer: a line was not shown live", exc_info=True)

    def _keep_phases(self, total_s: float) -> None:
        """WHERE A TALK TURN'S TIME WENT (Areen, 17 Dec), by phase: each model call's wait for its first output, its
        thinking, its writing and the tools it asked for; the pictures kept from the message; the numbers check."""
        from meshpipeline.engineer.ports import keep_row
        try:
            calls = self._live.phases()
            keep_row({"role": "talk_phases", "total_s": round(total_s, 2), "calls": calls,
                      "open_s": round(sum(c["open_s"] for c in calls), 2),
                      "wait_s": round(sum(c["wait_s"] for c in calls), 2),
                      "think_s": round(sum(c["think_s"] for c in calls), 2),
                      "write_s": round(sum(c["write_s"] for c in calls), 2),
                      "tools_s": round(sum(c.get("tools_s", 0.0) for c in calls), 2),
                      "pictures_s": self.t.get("pictures_s"), "check_s": self.t.get("check_s"),
                      "thought_s": self._live.thought_s, "corrected": bool(self.t.get("corrected"))}, self.timings)
        except Exception:      # noqa: BLE001 - a timing line never costs the turn
            logger.info("engineer: the talk phases were not kept", exc_info=True)

    async def _ask_engineer(self, tools: list[dict[str, Any]]) -> ModelRoundResult | None:
        from meshpipeline.contracts import live_reply
        from meshpipeline.engineer.ports import log_call, takes_effort
        effort = str(self.t.get("effort") or "")
        extra = {"effort": effort} if effort and takes_effort(self.engineer) else {}

        # (nothing goes out with a call of Opus's left open, whatever cut it off)
        self.live, _cut = WT.whole(self.live, WT.cut_off("it was cut off"))

        async def once() -> ModelRoundResult | None:
            t0 = time.monotonic()
            reply = None
            if self._live is not None:
                self._live.asked()
            try:
                with live_reply.watching(self._live):
                    reply = await self.engineer(self.live, tools, **extra)
            except Exception:      # noqa: BLE001 - asked again (engineer/reach), then the run ends with the best mesh
                logger.warning("engineer: the model call failed", exc_info=True)
            finally:
                if self._live is not None:
                    self._live.ended()
                log_call("engineer", effort=effort or "route", rounds=self.t.get("rounds", 0), reply=reply,
                         seconds=time.monotonic() - t0, job_id=str(getattr(self, "job_id", "") or ""),
                         log_to=self.timings)
            if reply is not None and reply.ok:
                # (when the model last read this conversation: past the cache's life a turn may put pictures away)
                self.s["last_model_at"] = time.time()
            return reply

        if self.t.get("mode") == "talk" and self.on_wait is None:
            # (a chat answer nobody can be shown to wait for is asked again at once and else says so)
            for _try in range(2):
                reply = await self.reach.answer(once, RC.QUIET_S)
                if reply is not None and reply.ok:
                    return reply
            return None
        # OPUS OUT OF REACH IS WAITED FOR (Areen, 22 Dec), except for the last words over a mesh or an end already decided:
        # those are not worth hours, and the facts say them
        return await self.reach.ask(once, wait=self.t.get("phase") != "must_report",
                                    lighter=self._lighter)

    def _lighter(self, refused: int) -> bool:
        """A REQUEST THE SERVICE REFUSED IS NEVER SENT AGAIN AS IT WAS (a thread too long for it, 22 Dec; one it could not read,
        the same day): it goes out smaller, by the next step that changes anything, and last with the turns before this one
        as the chat's own words in place of the thread. False: nothing is left to change."""
        for step in range(refused, 4):
            before = list(self.live)
            self._smaller(step)
            if self.live != before:
                return True
        if getattr(self, "_anew", True):
            return False
        self._anew = True
        at = self._turn_at
        if at <= 2:
            return False
        logger.warning("engineer: the service refused the conversation; its earlier turns are told as text - job_id=%s",
                       getattr(self, "job_id", ""))
        told = [self._job_header(self._ensure_scene()), TALKED.text(self.s["chat"][:self.chat_from])]
        mine = self.live[at:]
        if self.s.get("effort_mark") and not any(is_effort_mark(m) for m in mine):
            mine.insert(1, effort_mark(self.s["effort_mark"]))
        self.live = [self.live[0], {"role": "user", "content": "\n\n".join(t for t in told if t)}, *mine]
        return True

    def _smaller(self, refused: int) -> None:
        """First the pictures past the newest few, then the long answers of the older half of the thread, then of all of it but
        the last round. The settings, the builds and the user's own messages stay whole."""
        self._trim_pictures(cold=True)
        if refused < 2:
            return
        upto = len(self.live) // 2 if refused == 2 else max((i for i, m in enumerate(self.live) if m.get("role") == "assistant"),
                                                            default=0)
        for i, m in enumerate(self.live[:upto]):
            if _users_own(m):
                continue
            if isinstance(m.get("content"), list):
                self.live[i] = self._without_pictures(m)
            elif m.get("role") == "tool" and len(str(m.get("content") or "")) > SHORT_ANSWER:
                self.live[i] = {**m, "content": str(m["content"])[:SHORT_ANSWER] + " ... (cut here: ask for it again if you need it)"}

    def _patient(self, port: Any, *, wait: bool = True) -> Any:
        """A model port that waits for Opus as the engineer's own calls do: the review of a mesh is Opus's too. Not to `wait`:
        the first pauses only, for a check a finished mesh is not kept back for."""
        async def call(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelRoundResult:
            async def once() -> ModelRoundResult | None:
                try:
                    return await port(messages, tools)
                except Exception:      # noqa: BLE001 - asked again, then the numbers stand in for the review
                    logger.warning("engineer: the review's model call failed", exc_info=True)
                    return None
            return await self.reach.ask(once, wait=wait) or ModelRoundResult(failure_marker="the review was not reached")
        return call

    async def _line(self, words: str) -> None:
        """The run box's line now (on_tool), said by the code: what the run waits for. Never a reason to stop. A chat turn has no
        run box: what it said of the wait (on_wait) stands under the message until Opus is back."""
        if self.on_tool is None or self.t.get("mode") == "talk":
            return
        try:
            said = self.on_tool(words)
            if asyncio.iscoroutine(said):
                await said
        except Exception:      # noqa: BLE001
            logger.info("engineer: a status line was not said", exc_info=True)

    def _leaves_the_wait(self) -> bool:
        """Whether the wait for Opus is over without it: the user took a mesh that is ready, or stopped this turn."""
        return self._asked_to_stop() or any(r is True for r in WS.run_hooks("between_calls", self))

    async def _said_waiting(self, words: str, waiting: bool) -> None:
        if self.on_wait is not None:
            try:
                await self.on_wait(words, waiting)
            except Exception:      # noqa: BLE001 - a line not said is a line not said
                logger.warning("engineer: the wait for Opus was not said", exc_info=True)

    def _raise_effort(self, name: str) -> None:
        """THE EFFORT SPLIT, decided by the engineer's own tool choice (no word rules): the first planning, building
        or judging tool that runs raises the rest of the session to the route's own effort (never lowered again: an
        effort change empties the model's prompt cache)."""
        if not self.t.get("effort") or self.t.get("running"):
            return      # (a message during a run is answered read-only from the record: it stays at the talk effort)
        heavy = name in HEAVY_TOOLS or name.startswith("set_") or (name == "report" and self.t.get("mode") != "talk")
        if heavy:
            self.t["effort"] = ""
            self.t["effort_raised_by"] = name
            self.s["effort_raised"] = True

    # ------------------------------------------------------------------------------------------------------ tools
    def doing_words(self, name: str) -> str:
        """What the tool about to run is doing, in plain words for the chat's status line: from the tool's name only,
        never a number it has not measured (the build's own number is the build's name)."""
        if name == "build":
            why = self.t.get("rebuild_why") if self.t.get("builds") else ""
            # (the mesh's number as the user will know it: the next one they are given - every try of this turn is
            # that mesh built again)
            n = self.t.get("their_number") or len(self._user_meshes()) + 1
            if why:
                # WHY IT BUILDS AGAIN, in the run box (live run 2, 15 Dec: 26 min of "Still designing the mesh")
                return f"Building mesh {n} again: {why}"
            return f"Building mesh {n}…"
        if name.startswith("set_") or name == "remove_commands":
            return "Setting up the mesh…"
        return DOING.get(name, "")

    async def _call(self, name: str, a: dict[str, Any], out: TurnOutcome) -> tuple[dict[str, Any], list[str], bool]:
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            entry = WS.registered(name)
            if entry is None:
                return {"refused": f"no tool {name}"}, [], False
            return await self._call_registered(entry, a)
        if self.t["phase"] == "must_report" and name not in ("report", "correct_checklist"):
            return {"refused": "write the report now (report)"}, [], False
        if self.t.get("running") and name not in TL.RUNNING_NAMES:
            # (a run is going: what it was offered is all it may do - a setting made now would be thrown away)
            return {"refused": "a run is going: nothing can be set or planned now. Look, then answer with reply; "
                               "a change they ask for is kept and taken up after the run ends"}, [], False
        if self.t["mode"] == "talk" and name in ("state_plan", "build", "decide", "report", "correct_checklist"):
            return {"refused": "before Proceed you talk: answer with reply (the user presses Proceed to build)"}, \
                [], False
        self._raise_effort(name)
        if self.on_tool is not None and not self._made_again:
            # (said only for a tool that runs: a refused build never shows "Building mesh 2...")
            try:
                said = self.on_tool(self.doing_words(name))
                if asyncio.iscoroutine(said):
                    await said         # (the run's own status line: the run box - application side is plain)
            except Exception:      # noqa: BLE001 - a status line never stops the work
                logger.info("engineer: a status line was not said", exc_info=True)
        try:
            got = handler(a, out)
            if asyncio.iscoroutine(got):
                got = await got
        except NotKept as exc:
            return {"refused": str(exc)}, [], False
        except Exception as exc:      # noqa: BLE001 - a tool error goes back to the model, never ends the run
            return {"error": f"{type(exc).__name__}: {exc}"}, [], False
        if isinstance(got, tuple):
            return got
        return got, [], False

    # ------------------------------------------------------------------------------------------------- the workspace
    def _system_text(self, base: str) -> str:
        """The system prompt: the engineer's own, then the workspace packages' fragments for this role (ws_registry),
        after one marker line - a stored prompt's old fragments are replaced by today's."""
        base = str(base or "")
        if WS_PROMPT_MARK in base:
            base = base.split(f"\n\n{WS_PROMPT_MARK}", 1)[0]
        WS.load_all()
        extra = WS.prompt_text(self.role)
        return base + (f"\n\n{WS_PROMPT_MARK}\n{extra}" if extra else "")

    def _lead_waits_for_report(self) -> bool:
        """A study worker about to write its report without having sent its lead report_to_lead (asked once only)."""
        brief = getattr(self, "brief", None)
        if getattr(self, "role", "lead") != "worker" or not (isinstance(brief, dict) and brief.get("study_id")):
            return False
        turn = getattr(self, "t", None) or {}
        if turn.get("reported_to_lead") or turn.get("lead_report_asked"):
            return False
        return WS.registered("report_to_lead") is not None

    def _running_build_fact(self) -> str:
        """THE BUILD'S OWN PROGRESS during a run, measured (engines/mesher_log.progress_fact): its stage, its count, and
        a stall against its own pace as a fact Opus says plainly (and, at the build's end, decides from). A new line,
        from the newest build folder's progress.json; '' when there is none here."""
        from meshpipeline.engines.mesher_log import PROGRESS_FILE, progress_fact
        try:
            kept = sorted((self.dir / "builds").glob(f"*/{PROGRESS_FILE}"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return ""
        said = progress_fact(kept[-1].parent) if kept else ""
        return "\n" + said if said else ""

    async def _call_registered(self, entry: Any, a: dict[str, Any]) -> tuple[dict[str, Any], list[str], bool]:
        """A workspace package's tool (ws_registry): refused when this moment does not allow it, else its handler with
        this session; an error goes back to Opus as one line and never ends the turn."""
        if self.t["phase"] == "must_report" and "report" not in entry.lists:
            return {"refused": "write the report now (report)"}, [], False
        why = WS.allowed(entry, role=self.role, mode=str(self.t.get("mode") or "build"),
                         running=bool(self.t.get("running")))
        if why:
            return {"refused": why}, [], False
        if self.on_tool is not None and not self._made_again:
            try:
                said = self.on_tool(self.doing_words(entry.name))
                if asyncio.iscoroutine(said):
                    await said
            except Exception:      # noqa: BLE001 - a status line never stops the work
                logger.info("engineer: a status line was not said", exc_info=True)
        try:
            got = await WS.call(entry, self, a)
        except Exception as exc:      # noqa: BLE001 - a tool error goes back to the model, never ends the run
            logger.warning("engineer: the workspace tool %s failed", entry.name, exc_info=True)
            return {"error": f"{type(exc).__name__}: {exc}"}, [], False
        if isinstance(got, tuple) and len(got) == 2 and isinstance(got[0], dict):
            # (a workspace tool that shows pictures: its result and the pictures as data URLs, as a look tool's)
            return got[0], [str(u) for u in got[1] or [] if str(u).startswith("data:image/")], False
        return (got if isinstance(got, dict) else {"result": got}), [], False

    async def _after_build(self, bid: str) -> None:
        """The workspace's after_build hook: this build's session.json entry, with its id and the job it ran in."""
        rec = self.s["builds"].get(bid) or {}
        await WS.run_hooks_async("after_build", self, {**rec, "id": bid,
                                                       "job_id": str(getattr(self, "job_id", "") or "")})
        if RM.ready(rec):
            await self._say_ready("checking")

    async def _say_ready(self, doing: str) -> None:
        """The run box's line while a mesh of this run is ready and the run goes on (ready_mesh.LINES)."""
        if self.on_ready is None or not RM.ready_ids(self.s, self.t):
            return
        why = str(self.t.get("rebuild_why") or "").rstrip(". ") if doing == "improving" else ""
        try:
            await self.on_ready(RM.LINES[doing] + (f": {why}" if why else ""))
        except Exception:      # noqa: BLE001 - a line not said is a line not said
            logger.info("engineer: the ready mesh's line was not said", exc_info=True)

    def _job_words(self) -> str:
        """The route's line for what kind of job this is (a CFD route inside a part says so), "" when it has none."""
        try:
            route = self._route()
            return str(route.job_words()) if hasattr(route, "job_words") else ""
        except Exception:  # noqa: BLE001 - a line of the header, never a reason to stop
            return ""

    def _named(self) -> list[dict[str, Any]]:
        """The route's named walls and openings (a CFD route that has them), [] otherwise or when it cannot say."""
        try:
            route = self._route()
            return list(route.named()) if hasattr(route, "named") else []
        except Exception:  # noqa: BLE001 - the names are a fact to show, never a reason to stop
            return []

    # LOOK -------------------------------------------------------------------------------------------------------
    def _t_look_parts(self, a, out):
        basis = self._basis(a.get("camera"))
        got = {"look": self._look_id("look_parts", a), "view": basis["source"],
               "parts": self._ensure_scene().parts(basis)}
        named = self._named()
        if named:
            got["named"] = named
        return got

    def _t_look_faces_edges(self, a, out):
        basis = self._basis(a.get("camera"))
        got = self._ensure_scene().faces_edges(a.get("of"), a.get("near"), basis, a.get("want") or "both",
                                               int(a.get("limit") or 80))
        return {"look": self._look_id("look_faces_edges", a), "view": basis["source"], **got}

    def _t_look_picture(self, a, out):
        basis = self._basis(a.get("camera"))
        mesh = None
        bid = None
        if (a.get("show") or "part") == "mesh":
            bid, mesh = self._mesh(a.get("build"), asked=True)
            if mesh is None:
                return {"refused": "no built mesh to show yet"}
        cut = a.get("section") if isinstance(a.get("section"), dict) else None
        if cut is not None:
            if mesh is None:
                return {"refused": "a section cuts a built mesh: ask with show 'mesh'"}
            cutter = self._cutter(bid)
            if cutter is not None:
                # a flow mesh: the cells cut by the plane, straight on (cfd_cut)
                img, info = drawn(cutter, cut)
                png = PIC.png(img)
                lid = self._look_id("look_picture", a)
                (self.dir / "pictures").mkdir(exist_ok=True)
                (self.dir / "pictures" / f"{lid}.png").write_bytes(png)
                return {"look": lid, "build": bid, **info}, [PIC.data_url(png)], False
            vol = self._volume(bid)
            if (getattr(mesh, "facts", None) or {}).get("sheet"):
                return {"refused": "a thin sheet has no inside to cut: take the picture from outside, or of one part"}
            if not vol or not vol.get("cells"):
                return {"refused": "this build's elements could not be read for a section"}
            png, info = drawn(PIC.section, self._ensure_scene(), vol["points"], vol["cells"],
                              axis=cut.get("axis") or "x", at_mm=cut.get("at_mm"), keep=cut.get("keep") or "below",
                              basis=basis if a.get("camera") else None)
            lid = self._look_id("look_picture", a)
            (self.dir / "pictures").mkdir(exist_ok=True)
            (self.dir / "pictures" / f"{lid}.png").write_bytes(png)
            return {"look": lid, "build": bid, **info}, [PIC.data_url(png)], False
        png, info = drawn(PIC.render, self._ensure_scene(), basis, mesh=mesh, highlight=a.get("highlight"),
                          label=a.get("label") or "parts")
        lid = self._look_id("look_picture", a)
        (self.dir / "pictures").mkdir(exist_ok=True)
        (self.dir / "pictures" / f"{lid}.png").write_bytes(png)
        return {"look": lid, "build": bid, **info}, [PIC.data_url(png)], False

    def _t_look_mesh_sizes(self, a, out):
        bid, mesh = self._mesh(a.get("build"), asked=True)
        if mesh is None:
            return {"refused": "no built mesh to measure yet"}
        res: dict[str, Any] = {"look": self._look_id("look_mesh_sizes", a), "build": bid,
                               "summary": mesh.summary()}
        if a.get("where"):
            # (`where_asked`: by volume, area or length, without the places in it sized finer on purpose)
            res["sizes"] = [{"where": w, **mesh.size_of(w), "where_asked": mesh.size_where_asked([w])} for w in a["where"]]
        if a.get("points"):
            res["at_points"] = mesh.at_points(a["points"])
        return res

    def _t_look_plan(self, a, out):
        builds = []
        for bid in self.t.get("builds") or []:
            b = self.s["builds"][bid]
            builds.append({"build": bid, "ok": b.get("ok"), "elements": b.get("elements"), "seconds": b.get("seconds"),
                           "lines": b.get("measured"), "misses": b.get("scores")})
        return {"look": self._look_id("look_plan", a), "engine": self.s["engine"], "commands": self._commands(),
                "acceptance": self.t.get("lines"), "locked": bool(self.t.get("locked")), "builds": builds,
                "best": self.t.get("best"), "delivered_before": HO.had(self.s),
                **({"chosen_before_and_not_handed_over": self._own_choice()} if self._own_choice() else {}),
                "seconds_this_turn": round(self._elapsed(), 1),
                **({"no_rebuilds": NO_REBUILDS} if self._no_rebuilds() else {})}

    def _t_look_engines(self, a, out):
        rows = []
        for e in CAT.describe(self.purpose):
            row = {**e, "connected": e["engine"] in CAT.connected(self.routes)}
            route = self.routes.get(e["engine"])
            if route is not None and hasattr(route, "defaults"):
                # WHAT IT DOES WITH ANYTHING LEFT UNSET (the audit, 16 Dec): known before deciding, never a hidden rule
                try:
                    row["defaults_when_unset"] = route.defaults(self._ensure_scene())
                except Exception:      # noqa: BLE001 - the row stands without them
                    logger.info("engineer: the defaults of %s could not be read", e["engine"], exc_info=True)
            rows.append(row)
        return {"look": self._look_id("look_engines", a), "now": self.s["engine"], "engines": rows}

    def _placed(self, row: dict[str, Any]) -> dict[str, Any]:
        """A worst element with WHAT it touches (or the face nearest it, inside the part): the CAD face's or edge's kind
        and size, from the part. Its place is said from this - "at the slot end on the base (F15, a 1.5 mm radius
        cylinder)" - never named from a picture or a guess (live run 1, 15 Dec: "a screw hole on the base" for an
        element at a slot end)."""
        refs = [t for t in row.get("touches") or [] if t[:1] in ("F", "E")]
        if not refs and (row.get("inside") or {}).get("nearest_face"):
            refs = [row["inside"]["nearest_face"]]
        try:
            what = self._ensure_scene().what(refs)
        except Exception:      # noqa: BLE001 - the row stands without it
            what = []
        return {**row, "touches_what": what} if what else dict(row)

    def _t_look_bad_elements(self, a, out):
        bid, mesh = self._mesh(a.get("build"), asked=True)
        if mesh is None:
            return {"refused": "no built mesh to look at yet"}
        bad = mesh.facts.get("bad_elements") or {}
        rows = [self._placed(r) for r in list(bad.get("worst") or [])[:max(1, int(a.get("count") or 20))]]
        lid = self._look_id("look_bad_elements", a)
        spots = self._spots(rows)
        pics: list[str] = []
        shown = []
        (self.dir / "pictures").mkdir(exist_ok=True)
        for k, spot in enumerate(spots[:max(0, int(a.get("closeups") if a.get("closeups") is not None else 3))]):
            png, info = drawn(PIC.closeup, self._ensure_scene(), mesh, spot["at_mm"], radius_mm=spot["radius_mm"],
                              label=[t for t in spot["touches"] if t[:1] in ("F", "E")], elements=spot.get("elements"))
            (self.dir / "pictures" / f"{lid}_{k + 1}.png").write_bytes(png)
            pics.append(PIC.data_url(png))
            shown.append({"picture": k + 1, "spot": k + 1, **info})
        return {"look": lid, "build": bid, "floor": bad.get("floor"), "under_floor": bad.get("under_floor"),
                # (the rows are the worst ones only: every bad one is counted by its place and its part)
                **FIN.lie_in(FIN.counted(self.dir, bid, bad.get("worst") or [])),
                "elements": [places.placed(r) for r in rows] if (places := PL.of_run(self)) is not None else rows,
                "spots": spots, "closeups": shown}, pics, False

    def bad_spots(self, bid: str) -> dict[str, Any]:
        """EVERY BAD SPOT ONE BUILD'S MEASURES FOUND, for the record a study worker hands its lead: the spot list the
        engineer's views are drawn from (S1, S2 ...) and every bad element measured, in clusters with what each
        touches; with the floor and how many are under it. {} when the build has no mesh."""
        _b, mesh = self._mesh(bid)
        if mesh is None:
            return {}
        bad = mesh.facts.get("bad_elements") or {}
        return {"spots": self._candidates(bid, mesh),
                "clusters": self._spots([self._placed(r) for r in list(bad.get("worst") or [])]),
                "floor": bad.get("floor"), "under_floor": bad.get("under_floor")}

    @staticmethod
    def _spots(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The bad elements in clusters (elements within about three of their sizes of each other), worst first."""
        return PS.cluster(rows)

    # LOOKING AT A BUILT MESH (Areen, 16 Dec: whole views of a real mesh are mostly grey, so close-ups are what count;
    # nothing is a fixed shot list - code lists the bad spots it measured, the model chooses what to look at) --------
    def _candidates(self, bid: str, mesh: MeshFacts | None = None) -> list[dict[str, Any]]:
        """The bad spots one build's measured facts point at (S1, S2 ...); [] when there is no mesh."""
        if mesh is None:
            _b, mesh = self._mesh(bid)
        if mesh is None:
            return []
        try:
            return PS.spots(self._ensure_scene(), mesh, self.t.get("lines") or [],
                            (self.s["builds"].get(bid) or {}).get("measured") or {},
                            fea="cfd" not in str(self.purpose).lower())
        except Exception:      # noqa: BLE001 - a list less; the build's numbers stand
            logger.info("engineer: no spot list for %s", bid, exc_info=True)
            return []

    def _draw_views(self, bid: str, show: list[Any], tag: str) -> tuple[list[str], dict[str, Any]]:
        """The views asked for on one build, drawn as one numbered sheet: ([data URL], {views, not_found})."""
        _b, mesh = self._mesh(bid)
        if mesh is None:
            return [], {"refused": "no built mesh to look at"}
        sc = self._ensure_scene()
        items, unknown = PS.resolve(sc, mesh, list(show or []), self._candidates(bid, mesh), self.t.get("camera"))
        if not items:
            return [], {"refused": "nothing to show: give spot ids (S1 ...), faces or edges, points, or whole views",
                        **({"not_found": unknown} if unknown else {})}
        sheet, captions, singles = drawn(PS.draw, sc, mesh, items, cut=self._cutter(bid))
        (self.dir / "pictures").mkdir(exist_ok=True)
        (self.dir / "pictures" / f"{tag}.png").write_bytes(sheet)
        for k, one in enumerate(singles, start=1):
            (self.dir / "pictures" / f"{tag}_{k}.png").write_bytes(one)
        return [PIC.data_url(sheet)], {"views": captions, **({"not_found": unknown} if unknown else {})}

    def _t_look_views(self, a, out):
        bid, mesh = self._mesh(a.get("build"), asked=True)
        if mesh is None:
            return self._not_drawn(bid, NO_NUMBERS) if (self._entry(bid) or {}).get("ok") else {"refused": "no built mesh to look at yet"}
        lid = self._look_id("look_views", a)
        try:
            pics, got = self._draw_views(bid, a.get("show") or [], lid)
        except Exception as exc:      # noqa: BLE001 - the views asked for could not be drawn: the whole mesh is shown instead
            logger.warning("engineer: the views asked for were not drawn", exc_info=True)
            pics, got = self._whole_view(bid, lid, _first_line(exc))
        if not pics:
            return got
        self.t.setdefault("looked", []).append(bid)
        return {"look": lid, "build": bid, **got,
                "how_to_read": "one sheet of numbered views in the order you asked; each close-up has its own "
                               "colour scale (deep blue finest, yellow coarsest)"}, pics, False

    def _whole_view(self, bid: str, tag: str, why: str = "") -> tuple[list[str], dict[str, Any]]:
        """The worst spots and the whole of one build, whatever else could not be drawn."""
        for show in ([*[c["id"] for c in self._candidates(bid)[:3]], "iso"], ["iso"]):
            try:
                pics, got = self._draw_views(bid, show, tag)
            except Exception as exc:      # noqa: BLE001 - tried with less; then said
                logger.warning("engineer: %s was not drawn", bid, exc_info=True)
                why = why or _first_line(exc)
                continue
            if pics:
                return pics, {**got, **({"views_asked_not_drawn": why} if why else {})}
        return [], self._not_drawn(bid, why or "no picture came out")

    def _not_drawn(self, bid: str, why: str) -> dict[str, Any]:
        """A mesh of which nothing can be drawn is remembered as such (t["not_drawn"]): Opus cannot look at it, and it goes out
        with that said."""
        self.t.setdefault("not_drawn", {})[bid] = why
        return {"refused": f"no picture of {bid} can be drawn ({why}): judge it by its numbers and bad spots, and say in the report "
                           "that nobody could look at it"}

    def _look_first(self, bid: str | None) -> dict[str, Any] | None:
        """NO MESH GOES TO THE USER BEFORE OPUS HAS LOOKED AT IT (the approved pipeline's step 9, 22 Dec): why this one cannot
        go yet, as often as it is asked. None when Opus looked at it this turn, or none of it can be drawn."""
        b = self.s["builds"].get(str(bid or "")) or {}
        if not b.get("ok") or bid in (self.t.get("looked") or []) or bid in (self.t.get("not_drawn") or {}):
            return None
        return {"refused": f"look at {bid} first (look_views: its bad spots, the places that matter, a whole view). A mesh is "
                           "judged by eye too, and none goes to the user before you have looked at it"}

    def _shape_vs_cad(self, mesh: MeshFacts) -> None:
        """THE MESH'S SHAPE AGAINST THE CAD'S (engineer/cad_gap), measured on every build and put on its facts, so Opus
        has it without asking: the volume by part, the gap in mm and where, how much of each the elements' own size
        explains, and what it does not (`shape_faults`, each with its part, face and place). A mesh that could not be measured
        says so and why (`gap_to_cad_not_measured`), on its facts and in what it is short of (_not_met)."""
        f = mesh.facts
        if (sheet := f.get("sheet")):
            # (a sheet stands half a wall inside the faces, a 2D section has no wall: that is what they are, not a gap)
            flat = str((sheet if isinstance(sheet, dict) else {}).get("on") or "")
            f[NO_GAP] = (f"this mesh lies on {flat or 'the middle of the wall'}, not on the CAD's faces, so its distance to them is "
                         "no gap" + ("; what its elements carry is measured against the CAD's walls instead (shape_faults, volume)"
                                     if f.get("shape_faults") is not None else
                                     ", and nothing here measures it against the surface it should lie on"))
            return
        gap = vol = None
        try:
            # the user's tolerance on the gap (a checklist line) is the bar; else a share of the element there
            lines = (getattr(self, "t", None) or {}).get("lines") or []
            gap, vol = GAP.read_build(self._ensure_scene(), mesh, ACC.gap_tolerance(lines))
        except Exception as exc:  # noqa: BLE001 - told, on the build and at the delivery; its other numbers stand
            logger.warning("engineer: the mesh was not measured against the CAD", exc_info=True)
            f[NO_GAP] = GAP.not_measured(exc)
        if not gap and not f.get(NO_GAP):
            f[NO_GAP] = "the mesh has no boundary on the part, or the part no surface to hold it to"
        v = f.get("volume")
        if isinstance(v, dict) and v.get("mesh_mm3") and not v.get("cad_mm3"):      # (inside a part it is held against the fluid
            # the staging found: engineer/fluid_fit)
            if vol is None:
                # (a triangle input: its scene's own volumes)
                try:
                    cad = sum(float(p.get("volume_mm3") or 0.0) for p in self._ensure_scene().facts.get("parts") or [])
                except Exception:  # noqa: BLE001 - no part facts: the mesh's own volume stands alone
                    cad = 0.0
                if cad > 0:
                    vol = {"cad_mm3": round(cad, 4), "off_pct": round(100.0 * (float(v["mesh_mm3"]) - cad) / cad, 2),
                           "meaning": "the mesh's volume against the CAD part's (+ more, - less)"}
            v.update(vol or {})
        if gap:
            f[LIDS.KEY] = gap.pop(LIDS.KEY, None) or []
            f["gap_to_cad"] = gap
            f["shape_faults"] = GAP.faults(gap, vol)
        if gap or f.get(NO_GAP):
            try:
                GAP.keep(mesh.path, {k: f[k] for k in ("gap_to_cad", "volume", "shape_faults", LIDS.KEY, NO_GAP) if f.get(k) is not None})
            except OSError:
                logger.info("engineer: the shape was not kept in the facts file", exc_info=True)

    def _air_vs_cad(self, mesh: MeshFacts) -> None:
        """The air of the CAD a flow mesh has no cells in (engineer/missing_air), put on the mesh's facts and kept there."""
        try:
            got = AIR.measure(self._ensure_scene(), mesh) if mesh.wall else None
            if got:
                mesh.facts[AIR.KEY] = got
                AIR.keep(mesh.path, got)
        except Exception:  # noqa: BLE001 - said as not measured, never as nothing found
            logger.warning("engineer: the air without cells was not measured", exc_info=True)
            mesh.facts.setdefault(AIR.KEY, {"not_measured": "the measure broke"})

    def _numbers(self, mesh: MeshFacts) -> dict[str, Any]:
        """A built mesh's measured numbers as the record keeps them: count, kinds, order, sizes, quality, the worst
        elements with where they are, growth."""
        f = mesh.facts
        bad = f.get("bad_elements") or {}
        size = self._mesh_size(mesh)
        return {"elements": f.get("elements"), "nodes": f.get("nodes"), "kinds": f.get("kinds"),
                **({"mesh_box_mm": size["mesh_mm"], "part_box_mm": size["part_mm"]} if size else {}),
                "order": f.get("order"), "size_mm": dict(mesh.summary().get("size_everywhere_mm") or {}),
                "parts": {k: {x: v.get(x) for x in ("median", "min", "max", "count")} for k, v in
                          (f.get("parts") or {}).items()},
                "quality": f.get("quality"), "growth": f.get("growth"),
                "volume": GAP.volume_brief(f.get("volume")),
                # how far the boundary sits from the CAD, mm: largest, 95th percentile, where (engineer/cad_gap)
                **({"gap_to_cad": GAP.brief(f["gap_to_cad"])} if f.get("gap_to_cad") else {}),
                **({NO_GAP: f[NO_GAP]} if f.get(NO_GAP) else {}),
                # what is off the CAD's shape beyond what the elements' size explains, each with its part and place
                **({"shape_faults": f["shape_faults"]} if f.get("shape_faults") else {}),
                # the openings of the part closed for a flow mesh: each one's place, size, whose decision, and its wall on its lid
                **({LIDS.KEY: f[LIDS.KEY]} if f.get(LIDS.KEY) else {}),
                # the curved elements that kept straight edges, where one is further off the CAD than counts: how many there
                # are, by how much, the furthest ones (within that they are no gap: nothing is said)
                **({"kept_straight": {**{k: f["kept_straight"][k] for k in ("elements", "off_the_cad_mm")},
                                      "places": f["kept_straight"]["places"][:5]}} if f.get("kept_straight") and self._straight_row(mesh) else {}),
                **({AIR.KEY: air} if (air := AIR.brief(f.get(AIR.KEY))) else {}),
                "under_floor": bad.get("under_floor"), "floor": bad.get("floor"),
                "worst_elements": [self._placed(r) for r in list(bad.get("worst") or [])[:5]],
                **({"worst_skewness": self._placed(bad["worst_skewness"][0])} if bad.get("worst_skewness") else {}),
                **({"layer_groups": f["layer_groups"]} if f.get("layer_groups") else {}),
                # a flow mesh: the layers and the wall's cells as built, beside what was asked (routes/built_sizes)
                **{k: f[k] for k in ("wall_layers", "wall_sizes", "fill", "fluid_box") if f.get(k)},
                # an assembly: every pair of parts that meets, how it is joined, the joints and the open-joint check
                **self._joined(f["joints"] if f.get("joints") else {}),
                **({"sheet": f["sheet"], "limits": f.get("limits") or {}} if f.get("sheet") else {})}

    def _joined(self, joints: dict[str, Any]) -> dict[str, Any]:
        """An assembly's joints for the record, and "joined_parts": how each pair of parts is joined in this finished mesh,
        measured on it (engines/fea_joined), its parts by their names in the CAD. {} for one part."""
        from meshpipeline.engines import fea_joined as FJ
        if not joints:
            return {}
        try:
            names = FJ.names_of(self._ensure_scene().facts.get("parts"))
        except Exception:      # noqa: BLE001 - the parts are told by their numbers
            names = {}
        told = FJ.brief(joints.get(FJ.ROWS), names)
        # (parts whose meshes go through each other in the CAD's own places, or left so by Opus: engineer/parts_through)
        crossed = {"parts_through_each_other": FJ.with_names(joints["through"], names)} if joints.get("through") else {}
        return {"joints": {**{k: v for k, v in joints.items() if k != FJ.ROWS}, **({"part_names": names} if names else {})},
                **({"joined_parts": {**told, **crossed}} if told or crossed else {})}

    def _t_look_record(self, a, out):
        want = set(a.get("builds") or [])
        builds = []
        users = self._user_meshes()
        waits = HO.pending(self.s).get("build")
        for bid, b in self.s["builds"].items():
            row = {"build": bid, "turn": b.get("turn"), "ok": b.get("ok"), "elements": b.get("elements"),
                   "engine": b.get("engine"), "settings": b.get("controls"), "note": b.get("note"),
                   "delivered": bid in users,
                   # what the user calls it: the n-th mesh they were given (a try never delivered they never saw)
                   "user_mesh": users.get(bid),
                   # (chosen by a run that has not handed it over, or that ended without: never theirs)
                   **({"handed_over": "not yet: its run has not ended"} if bid == waits else
                      {"handed_over": "never: " + str(b["not_handed_over"]).replace("_", " ")}
                      if b.get("not_handed_over") else {})}
            n = b.get("numbers") or {}
            row.update({"size_mm": n.get("size_mm"), "worst_shape": (n.get("quality") or {}).get("min"),
                        "under_floor": n.get("under_floor"), "growth_max": (n.get("growth") or {}).get("max")}
                       if bid not in want else {"numbers": n, "measured": b.get("measured"), "review": b.get("review")})
            builds.append(row)
        turns = [{"turn": i, "mode": t.get("mode", "build"), "words": t.get("words"), "plan_said": t.get("echo"),
                  "checklist": t.get("lines"), "builds": t.get("builds"), "best": t.get("best"),
                  "delivered": None if waits and t.get("job") == HO.pending(self.s)["job"] else t.get("delivered"),
                  **({"chose": t.get("chose") or t.get("delivered")} if t.get("job") and (t.get("chose") or t.get("delivered"))
                     else {}), "decisions": t.get("decisions"),
                  "reviews": [{k: c.get(k) for k in ("build", "verdicts", "broken", "summary", "final_check")}
                              for c in t.get("checks") or []], "unmet": t.get("unmet")}
                 for i, t in enumerate(self.s["turns"])]
        return {"look": self._look_id("look_record", a), "chat": self.s["chat"], "builds": builds, "turns": turns,
                "delivered_now": HO.had(self.s), "commands_now": self._commands(),
                "engine_now": self.s["engine"]}

    # ACT --------------------------------------------------------------------------------------------------------
    def _checker(self) -> Checker:
        sc = self._ensure_scene()
        return Checker(sc.exists, sc.diag, self.s["said"], set(self.s["looks"]), CAT.ENGINES,
                       cards=set(self.s.get("card_changes") or {}), seen=bool(self.s.get("part_seen")))

    def _add(self, control: dict[str, Any]) -> dict[str, Any]:
        if theirs := FS.in_their_hand(self, control):
            return {"refused": theirs}
        if BODIES.names_bodies(control):         # (a rate or a way of building needs no part to be read)
            facts = self._ensure_scene().facts
            control = REC.rename(BODIES.by_name(control, facts["parts"]), BODIES.became(facts))
        problems, warnings = self._checker().review(control)
        if problems:
            return {"refused": problems}
        control = {"id": f"C{self.s['next_control']}", **control}
        kept, gone = CTL.one_size([*self.s["controls"], control])
        if any(c is control for c in gone):
            other = next(c for c in reversed(kept) if CTL.base_size(c) or c.get("op") == "count_target")
            return {"refused": [f"{_size_or_count(other)} is in force ({other.get('id')}) and a base size and an element "
                                "count set the same thing: remove it first to use this instead"]}
        self.s["next_control"] += 1
        self.s["controls"] = CTL.latest(kept)
        warnings = [*warnings, *(_went(c, control) for c in kept if not any(c is k for k in self.s["controls"]))]
        if gone:
            warnings = [*warnings, f"{', '.join(_size_or_count(c) for c in gone)} is gone: a base size and an element "
                                   "count set the same thing, and this one is in force now"]
        self.t["warnings"] += warnings
        return {"set": control["id"], "warnings": warnings, "commands_now": len(self.s["controls"])}

    def _t_set_size(self, a, out):
        return self._told_back(self._add({"op": "size", "where": a.get("where"), "size_mm": a.get("size_mm"),
                                          "sources": a.get("sources")}), a.get("where"), a.get("size_mm"))

    def _told_back(self, got: dict[str, Any], where: Any, size: Any) -> dict[str, Any]:
        """HOW A PLACE'S SIZE GOES BACK TO THE BODY'S, SAID AS IT IS SET (the user, 22 Dec: the fine zone round the rollers
        ended abruptly, and Opus had not been told how it would end): the growth rate in force, how far it takes, and what
        changes either. Nothing for a size of the body itself, or one no finer than it."""
        body = next((float(c["size_mm"]) for c in reversed(self.s["controls"]) if CTL.base_size(c)), None)
        if "set" not in got or body is None or not isinstance(size, int | float) or not 0 < size < body or \
                all(str(r) == "all" or BODIES.is_part(str(r)) for r in where or [] if not isinstance(r, dict)) and \
                not any(isinstance(r, dict) for r in where or []):
            return got
        said = getattr(self._route(), "defaults", None)
        own = ((said(self._ensure_scene()) or {}).get("growth") or {}) if callable(said) else {}
        rate = next((float(c["rate"]) for c in reversed(self.s["controls"]) if c.get("op") == "growth"),
                    own.get("rate") if isinstance(own, dict) else None)
        if not isinstance(rate, int | float) or rate <= 1:
            return got
        return {**got, "past_its_edge": f"it grows {rate:g}x per element, back to the body's {body:g} mm "
                                        f"{(body - size) / (rate - 1):.3g} mm away. A gentler end: set_growth (a lower rate, "
                                        "everywhere) or set_graded_size from this place (its own distance)"}

    def _t_set_mesh_as(self, a, out):
        from meshpipeline.engineer import mesh_as as MA
        c: dict[str, Any] = {"op": "mesh_as", "where": [str(w) for w in a.get("where") or []], "as": a.get("as")}
        flow = "cfd" in str(self.purpose).lower()
        if c["as"] not in (MA.FLOW_KINDS if flow else MA.KINDS):
            return {"refused": f"'{c['as']}' is not a setting of this {'CFD' if flow else 'FEA'} card: one of "
                               + ", ".join(MA.FLOW_KINDS if flow else MA.KINDS)}
        if c["as"] == MA.FLOW_2D and (c["where"] != ["all"] or self.s["engine"] != "cfmesh"):
            return {"refused": "a 2D flow is the whole mesh and cfMesh makes it: set_engine cfmesh, then where ['all']"}
        if a.get("thickness_mm") is not None:
            c["thickness_mm"] = a.get("thickness_mm")
            c["sources"] = a.get("sources") or {}
        got = self._add(c)
        if got.get("set"):
            # (one setting per place: what an earlier one said of the same parts goes - the card shows each place once)
            self.s["controls"] = [x for x in self.s["controls"] if x.get("op") != "mesh_as" or x.get("id") == got["set"]
                                  or not (c["where"] == ["all"] or set(x.get("where") or []) <= set(c["where"]))]
            got["commands_now"] = len(self.s["controls"])
        return got

    def _t_set_graded_size(self, a, out):
        c = {"op": "graded_size", "from": a.get("from"), "near_mm": a.get("near_mm"), "far_mm": a.get("far_mm"),
             "over_mm": a.get("over_mm"), "sources": a.get("sources")}
        if a.get("within"):
            c["within"] = a["within"]
            return self._add(c)
        return self._told_back(self._add(c), a.get("from"), a.get("far_mm"))

    async def _t_set_unit(self, a, out):
        # THE USER'S UNIT (17 Dec): recorded where every reader reads it (application/engineer_part.unit_changer), and
        # the part read again in it - the scene and the route are the new reading's from here on
        name = self.s.get("engine")
        route = self._route()
        change = getattr(route, "unit_change", None)
        if change is None:
            return {"refused": "the unit can't be changed here; between runs, call set_unit in the chat"}
        got = dict(await asyncio.to_thread(change, str(a.get("unit") or "")))
        new = got.pop("route", None)
        if got.get("part_reading"):
            # (the part is read again in the new unit in the background: this turn goes on from what is known)
            self.part_reading = dict(got["part_reading"])
            self.t["part_reading"] = dict(self.part_reading)
            self.s["part_reading"] = str(self.part_reading.get("state") or "done")
        if new is not None:
            self.routes[name if name in self.routes else next(iter(self.routes))] = new
            self.scene = None
            got["part"] = self._ensure_scene().summary()
        return got

    def _t_set_expression_size(self, a, out):
        c = {"op": "expression_size", "expression": a.get("expression"), "sources": a.get("sources")}
        if a.get("within"):
            c["within"] = a["within"]
        # MEASURED ON THE PART BEFORE ANY BUILD: a formula with no size somewhere on it is refused here, and what it asks
        # (finest, coarsest, how fast it changes) is told while it costs nothing to change
        asks: dict[str, Any] = {}
        points = getattr(self._ensure_scene(), "surface_points", None)
        if points is not None and not FM.check(c["expression"]):
            try:
                asks = FM.on_part(c["expression"], points(c.get("within")))
            except FM.FormulaError as exc:
                return {"refused": [str(exc)]}
        got = self._add(c)
        return {**got, "on_the_part": asks} if asks and "set" in got else got

    def _t_set_automatic_refinement(self, a, out):
        c = {"op": "auto_refinement", "on": a.get("on"), "where": a.get("where") or ["all"],
             "sources": a.get("sources") or {}}
        for key in ("points_per_circle", "elements_through_thickness", "what"):
            if a.get(key) is not None:
                c[key] = a[key]
        return self._add(c)

    def _t_set_layers(self, a, out):
        c = {"op": "layers", "where": a.get("where"), "count": a.get("count"), "sources": a.get("sources") or {}}
        for key in ("first_mm", "growth", "total_mm", "builder"):
            if a.get(key) is not None:
                c[key] = a[key]
        return self._add(c)

    def _t_set_growth(self, a, out):
        return self._add({"op": "growth", "rate": a.get("rate"), "sources": a.get("sources")})

    def _t_set_elements(self, a, out):
        c = {"op": "elements", "kind": a.get("kind"), **{k: a[k] for k in ("order", "folded") if a.get(k) is not None}}
        return self._add(c)

    def _t_set_flow(self, a, out):
        return FS.put(self, "flow", {"direction": a.get("direction")}, a.get("sources"))

    def _t_set_optimise(self, a, out):
        c = {"op": "optimise", "method": a.get("method")}
        if a.get("passes") is not None:
            c["passes"] = a["passes"]
        return self._add(c)

    def _t_rework_region(self, a, out):
        base = str(a.get("base") or "")
        if base not in self.s["builds"]:
            return {"refused": f"there is no build {base!r} (look_builds lists them)"}
        c: dict[str, Any] = {"op": "rework", "base": base, "tool": a.get("tool"), "where": a.get("where") or {}}
        if a.get("args"):
            c["args"] = dict(a["args"])
        no, said = self._tried_first(c)
        got = no or self._add(c)
        return got if "refused" in got else {**got, **said}

    def _tried_first(self, c: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """A rework run on a copy of its base before a build is spent on it, on every route that can: (the answer when there is
        nothing to build - a script that only looked, or the refusal with its reason and all it printed -, what it did there)."""
        base, look = str(c.get("base") or ""), getattr(self._route(), "try_rework", None)
        if (getattr(self, "t", None) or {}).get("mode") != "talk":
            self._mesh_file(base)
        tried = look(self.dir, c, self.s["controls"], stall_s=self.caps.stall_s) if look is not None and not self._checker().review(c)[0] else None
        if tried is None:
            return {}, {}
        if tried.get("crashed"):
            return {"refused": f"tried on a copy of {base}, the tool itself broke ({tried['why']}), so it says nothing about "
                               f"the cells there, and a build would break the same way: {base} is as it was. Ask another way"
                               + (f"\nit printed:\n{tried['printed']}" if tried.get("printed") else "")}, {}
        if tried.get("looked"):
            return {"ran": tried["note"]}, {}
        if not tried["changed"]:
            return {"refused": f"tried on a copy of {base}, it changes nothing, so it is not worth a build: {tried['note']}"}, {}
        return {}, {"tried_there": tried["note"], **{k: tried[k] for k in ("printed", "wall_off_the_part_mm") if tried.get(k)}}

    async def _t_read_cad_again(self, a, out):
        """The part read another way, and the commands moved to the new numbers (engineer/reread.again)."""
        from meshpipeline.engineer import reread as RR
        return await asyncio.to_thread(RR.again, self, a)

    def _t_fix_spot(self, a, out):
        """OPUS'S FIX WHERE THE LAST BUILD STOPPED, whatever step of whatever mesher it was (contracts/fix_spot): the step's own
        code said which ways work there and turns the one chosen into its command. The next build goes on from there."""
        how = str(a.get("how") or "")
        bid = next(reversed(self.s["builds"]), None)
        got = self._stopped_at(bid) if bid and self._has_a_stop(bid, self.s["builds"][bid].get("ok")) else None
        if got is None or a.get("step") == FIN.STAGE:
            got = self._finished_at(best=a.get("step") == FIN.STAGE) or got
            a = {k: v for k, v in a.items() if k != "step" or v != FIN.STAGE}
        ahead = getattr(self.routes.get(str(self.s.get("engine") or "")), "ahead", None)
        there = got[2].ways(got[1]) if got else {}
        if ahead and how in ahead[1] and not a.get("step") and (how not in there or there[how].cannot):
            got, (step, ways) = None, ahead             # (chosen with no stop to answer: the build starts anew with it)
        elif got is None:
            return {"refused": "no build has stopped or left a mesh yet: this goes on from one that did"}
        else:
            step, there_raw, bad = FX.chosen(a, got[2], got[1])     # (the step that failed, or one before it)
            if bad:
                return {"refused": bad}
            got = (got[0], dict(there_raw), step)
            ways = step.ways(got[1])
        if bad := FX.wrong(a, ways):
            return {"refused": bad}
        base, raw = (got[0], got[1]) if got else ("", {})
        if how == "script":
            from meshpipeline.sandbox import picture_jail
            ok, why = picture_jail.available()
            if not ok:
                return {"refused": f"this machine cannot lock a script down, so none runs here ({why})"}
        if how == "repair":
            from meshpipeline.application import card_rule as CR
            if not (why := str(a.get("why") or "").strip()):
                return {"refused": "why: what is wrong in the CAD and where, told to the user"}
            if not CR.repair_when_over(self.session_id, why):
                return {"refused": "the card of this run cannot go to CAD repair: tell the user what is wrong in the CAD and where"}
            self.t["repair_next"] = why
            # (one choice of repair ended the run at once with no mesh - a hinge, 22 Dec: the run goes on with the part as it is)
            return {"set": "repair", "next": "the card comes back with Repair CAD first chosen when this run ends; until then the "
                    f"run goes on with the part as it is. {CLOSEST} Say with it plainly what is wrong in the CAD and where. "
                    "Only when no mesh of it can be made at all, decide deliver: the run ends and you say why"}
        if lacks := FW.ask_once(self.t, FW.of(a), _ids_in):
            return {"refused": lacks}
        try:
            fix = step.own({k: v for k, v in a.items() if k != "step"}, raw)
        except ValueError as exc:
            return {"refused": str(exc)}
        if bad := FX.lost(a, fix):
            return {"refused": bad}
        # (a fix that did not run is taken off: this one takes its place. A script for the whole part is one at a time, and
        # another way takes its place too)
        was = self.s["controls"]
        fix.update(base=base, note=str(a.get("why") or ""), asked=FX.answer(a))
        if fix["op"] == "rework":
            got_ = self._mend_finished(fix)
            return self._fix_said(a, got_) if got_.get("next") == "build" else got_
        self.s["controls"] = [c for c in was if c.get("id") != (raw.get("drop") or 0)
                              and (c.get("op") != "script" or getattr(step, "AFTER_SCRIPT", False))]
        # NO NUMBER OF TRIES (Areen, 22 Dec): a way not tried yet is never refused, only the very same fix again on the very
        # same state
        if got and (same := self._spot_tried(step, fix)):
            self.s["controls"] = was
            return {"refused": f"{same} did exactly this from this same state and stopped: "
                               f"{(self._spot_of(same) or {}).get('why')}. Another way is open: another kind of fix, another "
                               "place, size or mesher, or your own script for this spot"}
        # (a fix that would change nothing, or cannot be made as given, costs no build: the step knows it from what it kept)
        look, why_not, reach = getattr(step, "before", None), "", {}
        if look is not None and got and fix["op"] != "script":
            why_not, reach = look(fix, self.dir / "builds" / base, self.dir / "scene" / "scene.npz")
        if why_not:
            self.s["controls"] = was
            return {"refused": why_not, **({"there_now": reach} if reach else {})}
        # (a script is run at the stop first: one that does not get through costs seconds, and no build)
        run = getattr(step, "try_script", lambda *_: None)(fix, self.dir / "builds" / base) if how == "script" and got else None
        if run is not None and self.t.get("script_ran") != self._spot_key(fix):
            self.s["controls"] = was
            return self._script_first(run, a, out, fix)
        key = self._spot_key(fix)
        got_ = self._add(fix)
        if not got_.get("set"):
            self.s["controls"] = was
            return got_
        if reach:
            got_["it_reaches"] = reach
        self.s.setdefault("spot_tries", {})[key] = len(self.s["builds"])
        self.t["rebuild_decided"] = True
        self.t["spot_next"] = got is not None
        got_["next"] = "build"
        if how in ("wrap", "leave_out"):
            got_["tell_the_user"] = f"say what was done ({'wrapped' if how == 'wrap' else 'left out'}), why, and what it costs"
        return self._fix_said(a, got_)

    def _fix_said(self, a: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
        """What the user will read beside the fix just set (contracts/fix_words), kept for the build that makes it."""
        self.t["fix_words"] = FW.of(a)
        self.t["rebuild_why"] = self.t["fix_words"].get("name") or str(a.get("why") or "")
        return got

    async def _script_first(self, run, a, out, fix):
        """OPUS'S SCRIPT RUN AT THE STOP, BEFORE ANY BUILD (`run`, of the step's own try_script), as often as it likes: one that is
        not through comes back with why, all it printed, pictures of what it made and its own text; one that is, is set, and the
        build takes its mesh."""
        from meshpipeline.sandbox import picture_jail as JAIL
        Refused, key = JAIL.Refused, self._spot_key(fix)
        try:
            tried, no = await asyncio.to_thread(run), None
            if tried is None:           # (nothing was kept there to run it on: the next build does, before anything else)
                self.t["script_ran"] = key
                return self._t_fix_spot(a, out), [], False
        except Refused as exc:
            if exc.looked:
                return {"ran": str(exc)}, [], False
            tried, no = {"surface": exc.surface, "at": exc.at}, exc
        except Exception as exc:      # noqa: BLE001 - round the script, not in it
            logger.exception("engineer: our own code failed round a script tried at the stop")
            tried, no = {}, Refused(f"{JAIL.NOT_JUDGED}{type(exc).__name__}: {exc}", ours=True)
        pics: list[str] = []
        seen = self._script_seen(fix["base"], tried, pics)
        if no is not None:
            return {"refused": str(no), **({"pictures": seen} if seen else {}), "your_script": fix["code"],
                    "stands": ("the fault is in our code, not in your script, and it counts as no try: " if no.ours else "")
                    + "it ran at the stop, with no build: the stop is as it was, and every way there is open, this script changed too"}, pics, False
        self.t["script_ran"] = key
        return {**self._t_fix_spot(a, out), "tried_there": tried["said"], **({"pictures": seen} if seen else {})}, pics, False

    def _script_seen(self, bid: str, tried: dict[str, Any], pics: list[str]) -> list[dict[str, Any]]:
        """The pictures of what a script made, added to `pics`, and what each shows. One that fails loses nothing but itself."""
        from meshpipeline.engineer import script_pictures as SEEN
        try:
            pngs, said = SEEN.shots(self._ensure_scene(), tried.get("surface"), tried.get("at") or [], self._spot_of(bid) or {})
            return self._kept_pictures(bid, pngs, said, pics)
        except Exception:      # noqa: BLE001 - its text is told all the same
            logger.warning("engineer: what the script made was not drawn", exc_info=True)
            return []

    def _kept_pictures(self, bid: str, pngs: list[bytes], seen: list[dict[str, Any]], pics: list[str]) -> list[dict[str, Any]]:
        (self.dir / "pictures").mkdir(exist_ok=True)
        said = []
        for png, info in zip(pngs, seen, strict=True):
            lid = self._look_id("build", {"build": bid, "spot": True})
            (self.dir / "pictures" / f"{lid}.png").write_bytes(png)
            pics.append(PIC.data_url(png))
            said.append({"look": lid, **info})
        return said

    def _finished_at(self, *, best: bool = False) -> tuple[str, dict[str, Any], Any] | None:
        """(the build, its bad cells as a stop, the code) for a mesh that stands (engineer/finished_spot): the one just built,
        or the `best` there is, on the engine in force."""
        builds = self.s["builds"]
        ok = [b for b, r in builds.items() if r.get("ok") and r.get("engine") == self.s["engine"]]
        # (of an earlier run's builds only the delivered one still has its mesh: engineer/finished_mesh)
        ok = [b for b in ok if self._mesh_file(b).exists() and self._mesh_file(b).name] or ok
        last = next(reversed(builds), None)
        order = [self.t.get("best"), last] if best else [last, self.t.get("best")]
        bid = next((b for b in order if b in ok), ok[-1] if ok else None)
        got = FIN.stop(self._route(), self.dir, bid) if bid else None
        return (str(bid), got[1], got[0]) if got else None

    def _mend_finished(self, fix: dict[str, Any]) -> dict[str, Any]:
        """A fix on the finished mesh, set for the next build once it is seen to work there. One that did not run is taken
        off; a script runs on the mesh as it is, so what waits for a build goes first."""
        base, was = fix["base"], self.s["controls"]
        built = {str(c.get("id")) for b in self.s["builds"].values() for c in b.get("controls") or []}
        mine = [c for c in was if c.get("op") == "rework" and str(c.get("base")) == base]
        waits = [str(c["id"]) for c in mine if str(c["id"]) not in built]
        if fix["tool"] == "script" and waits:
            return {"refused": f"{', '.join(waits)} on {base} is set and not built yet, and a script works on the cells as they are: "
                               "build first, or remove it"}
        self.s["controls"] = [c for c in was if c not in mine or str(c["id"]) in waits]
        if other := CTL.changed_since(self.s["builds"][base].get("controls"), self.s["controls"]):
            self.s["controls"] = was
            return {"refused": f"{base} was meshed with other commands ({other}), and a fix in place keeps the mesh as it was: put them "
                               "back, or build the whole part with them"}
        no, said = self._tried_first(fix)
        got = no or self._add(fix)
        if no or "refused" in got:
            self.s["controls"] = was
            return got
        self.t["rebuild_decided"] = self.t["spot_next"] = True
        return {**got, **said, "next": "build"}

    def _made(self, route, bid: str, controls: list[dict[str, Any]]) -> BuildResult:
        """One build. A route's code that breaks is a failed build that says why, never the end of the turn. A build whose
        machine was lost is told as that: nothing is known against the part, the commands or the mesher."""
        t0, folder = time.monotonic(), self.dir / "builds" / bid
        if (was := ST.ended(folder, controls)) is not None:
            return was                       # (this very build ran to its end in a worker that was lost before it was read)
        if self.twice == GO.MEASURING or not GO.may(self, GO.BUILDING):
            return self._not_a_third_time(bid)
        try:
            res = route.build(self.dir, bid, controls, stall_s=self.caps.stall_s)
            if res.ok and res.mesh_path and (why := FIN.not_whole(res.mesh_path)):
                res.ok, res.error = False, f"the build ended well, but {why}"
            from meshpipeline.sandbox.picture_jail import NOT_JUDGED
            res.ours = res.ours or not res.ok and NOT_JUDGED in str(res.error)      # (a script our own check broke on: no try of Opus's)
            ST.keep_end(folder, res, controls)
            return res
        except MachineLost as exc:
            return BuildResult(build_id=bid, ok=False, seconds=round(time.monotonic() - t0, 1), ours=True,
                               engine=str(self.s.get("engine") or ""), error=not_run(str(exc), lost=True))
        except Exception as exc:  # noqa: BLE001 - reported as the build's own failure
            logger.exception("engineer: the build broke in our own code")
            return BuildResult(build_id=bid, ok=False, seconds=0.0, engine=str(self.s.get("engine") or ""),
                               error=f"{type(exc).__name__}: {exc}")

    def _not_a_third_time(self, bid: str) -> BuildResult:
        """A build that ended two workers in the same step. A mesh that was made stands and goes on as one nobody has measured;
        without one, the build stops with the step's name."""
        folder, said = self.dir / "builds" / bid, GO.TWICE.format(step=self.twice)
        path = ST.mesh_in(folder)
        res = ST.result_of(folder)
        return BuildResult(build_id=bid, ok=bool(path), seconds=0.0, engine=str(self.s.get("engine") or ""), mesh_path=str(path or ""),
                           applied=list(res.get("applied") or []), notes=[*(res.get("notes") or []), *([said] if path else [])],
                           ours=not path, error="" if path else said)

    def _reaches_opus(self, route, bid: str, res: BuildResult, controls: list[dict[str, Any]]) -> None:
        """What failed is written as a stop, whatever step of whatever mesher it was, with how big the fault is beside each of
        its places (engineer/spot_size)."""
        self._write_stop(route, bid, res, controls)
        raw = self._spot_of(bid) if self._has_a_stop(bid, res.ok) else None
        if raw is not None and not res.ok and LAST.of_build(self.dir / "builds" / bid):
            raw = FX.write(self.dir / "builds" / bid, {**raw, "broke_off": True})
        if raw is None or raw.get("kind") == "fix":           # (a fix that did not run: the stop it was for has its sizes)
            return
        from meshpipeline.engineer import spot_pictures as SP
        from meshpipeline.engineer import spot_size as SZ
        folder = self.dir / "builds" / str(raw.get("go_on_from") or bid)
        try:
            sized = SZ.measure(folder, raw, SP.surface_of(folder, raw, self._step_of(raw)), finished=SP.finished(folder, raw))
            FX.write(self.dir / "builds" / bid, sized)
        except Exception:      # noqa: BLE001 - the stop stands with its places; their sizes are a fact less
            logger.warning("engineer: the size of the fault was not measured", exc_info=True)

    def _write_stop(self, route, bid: str, res: BuildResult, controls: list[dict[str, Any]]) -> None:
        """A FAILURE NOBODY FORESAW, at any step of any mesher, still reaches Opus as a stop (contracts/fix_spot). A FIX ON A
        FINISHED MESH that broke, hung or did not fit is one too, on the mesh it was for, which stands. A FIX THAT DID NOT RUN LOSES NOTHING: the stop it was
        for still stands, places and all, with why (_stopped_at), and it is taken off the commands."""
        if reworks := [c for c in controls if c.get("op") == "rework"]:
            undone = {str(r.get("id")) for r in res.applied or [] if r.get("op") == "rework" and not r.get("done") and not r.get("changed")}
            dead = {str(c.get("id")) for c in reworks if not res.ok or str(c.get("id")) in undone}
            self.s["controls"] = [c for c in self.s["controls"] if c.get("op") != "rework" or str(c.get("id")) not in dead]
            got = None if res.ok else FIN.stop(route, self.dir, str(reworks[-1].get("base") or ""))
            if got is not None:
                FX.write(self.dir / "builds" / bid, FIN.not_done(got[1], reworks[-1], str(res.error or "it ended and gave no reason")))
            return
        if res.ok or self._step_of({}) is None:
            return
        why = str(res.error or "it failed and gave no reason")
        fix = next((c for c in controls[-1:] if c.get("asked") and c.get("base")), None)
        was = self._spot_of(fix["base"]) if fix else None
        if was is not None and self._spot_of(bid) is None and (res.ours or not any(
                r.get("done") for r in res.applied or [] if r.get("id") == fix["id"])):
            FX.write(self.dir / "builds" / bid, {**was, "kind": "fix", "why": why})
        if fix and (self._spot_of(bid) or {}).get("kind") == "fix":
            self.s["controls"] = [c for c in self.s["controls"] if c.get("id") != fix["id"]]
        if self._spot_of(bid) is not None:
            return
        try:
            # (a mesher that can say more of its own failure does; the stop is written for the others)
            own = getattr(route, "unforeseen", None)
            own(self.dir, bid, why) if own else FX.unforeseen(self.dir / "builds" / bid, why)
        except Exception:      # noqa: BLE001 - the stop's own details are lost, never the stop
            logger.warning("engineer: the stop's details were not read", exc_info=True)
            FX.unforeseen(self.dir / "builds" / bid, why)

    def _step_of(self, raw: dict[str, Any]):
        """The code of the step that stopped: what works there and how it is carried out (its route says)."""
        if raw.get("stage") == FIN.STAGE:
            return FIN
        route = self.routes.get(str(self.s.get("engine") or ""))
        pick = getattr(route, "fixer_of", None)
        return pick(raw) if pick is not None else getattr(route, "fixer", None)

    def _has_a_stop(self, bid: str, ok: Any) -> bool:
        """Whether a build has a stop to answer: it failed, or its mesh is whole and only misses checks a solver runs with
        (contracts/fix_spot.STANDS). That one is finished, measured and ready, and its stop is told beside it."""
        return not ok or FX.stands(self._spot_of(bid))

    def _stopped_at(self, bid: str) -> tuple[str, dict[str, Any], Any] | None:
        """(the build to go on from, its stop, the step's code): a fix that did not run changed nothing, so the stop it was
        for still stands, with why."""
        raw, why = self._spot_of(bid), ""
        if raw is None:
            return None
        if raw.get("kind") == "fix":
            why = str(raw.get("why") or "")
            bid = next((b for b in reversed(self._spot_run()) if (self._spot_of(b) or {}).get("kind") not in (None, "fix")), "")
            raw = self._spot_of(bid) if bid else None
            if raw is None:
                return None
        step = self._step_of(raw)
        if step is None:
            return None
        return str(raw.get("go_on_from") or bid), {**raw, **({"your_last_fix_stopped": why} if why else {})}, step

    def _stop_kept(self, bid: str, rec: dict[str, Any]) -> dict[str, Any]:
        """Where this build stopped, small enough for the run's trace (engineer/stopped): {} for one that says nothing of it."""
        raw = self._spot_of(bid)
        if raw is None:
            return {}
        got = self._stopped_at(bid)
        stands, step = (got[1], got[2]) if got else (raw, self._step_of(raw))
        return WHERE.record(stands, step.step(stands) if step is not None else "", rec.get("steps") or [], not_run=raw.get("kind") == "fix")

    def _spot_key(self, fix: dict[str, Any]) -> str:
        """A fix and the state it is made on: what stopped, and every other command in force."""
        def plain(c: dict[str, Any]) -> str:
            return json.dumps({k: v for k, v in c.items() if k not in ("id", "base", "note", "asked")}, sort_keys=True, default=str)
        mine = plain(fix)
        stop = {k: v for k, v in (self._spot_of(fix["base"]) or {}).items() if k != "why"}
        return hashlib.sha256(json.dumps([mine, sorted({plain(c) for c in self.s["controls"]} - {mine}), stop],
                                         sort_keys=True, default=str).encode()).hexdigest()

    def _spot_tried(self, step: Any, fix: dict[str, Any]) -> str | None:
        """The build that already made this very fix on this very state, None when it is a new try."""
        # (one our own code failed on was not judged, so it is no try)
        builds = [b for b, r in self.s["builds"].items() if (not r.get("ours") or _came_back(self.s["builds"], b))
                  and not (self._spot_of(b) or {}).get("ours")]
        tried = getattr(step, "tried", None)
        if tried is not None and fix["op"] == FX.OP:                    # (it compares the kept surfaces themselves)
            return tried(self.dir, builds, [*self.s["controls"], fix])
        at, all_ = (self.s.get("spot_tries") or {}).get(self._spot_key(fix)), list(self.s["builds"])
        return all_[at] if at is not None and at < len(all_) and all_[at] in builds else None

    def _spot_run(self) -> list[str]:
        """The builds up to the last one that all stopped in the same step's code, oldest first."""
        run: list[str] = []
        for b in reversed(list(self.s["builds"])):
            stop = self._spot_of(b)
            if stop is None or (run and self._step_of(stop) is not self._step_of(self._spot_of(run[0]) or {})):
                break
            run.insert(0, b)
        return run

    def _tried(self, bid: str) -> list[dict[str, Any]]:
        """What Opus tried at this spot and what came of each, oldest first."""
        run = self._spot_run()
        if bid not in run:
            return []
        out = []
        for was, now in zip(run, run[1:], strict=False):
            asked = next((c["asked"] for c in reversed(self.s["builds"][now].get("controls") or []) if c.get("asked")), None)
            if asked is None:
                continue
            a, b = self._spot_of(was) or {}, self._spot_of(now) or {}
            out.append({"fix": asked, "then": FX.ends(b.get("why")), **({"no_try": "our own code failed on it"} if self.s["builds"][now].get("ours") and
                                                                                  not _came_back(self.s["builds"], now) else {}),
                        "same_after": b.get("kind") == "fix" or FX.same_stop(a, b)})
        return out

    def _stop_told(self, bid: str) -> dict[str, Any] | None:
        """THE STOP AS OPUS READS IT, one shape on every mesher and step (contracts/fix_spot.told)."""
        got = self._stopped_at(bid)
        if got is None:
            return None
        tried = [{**t, "fix": {k: v for k, v in t["fix"].items() if k != "code"}} for t in self._tried(bid)]
        bare = self._bare_faces()
        after = getattr(self.routes.get(str(self.s.get("engine") or "")), "steps_after", None)
        return FX.told({**got[1], "the_users_file": self._users_file(), **({"cad_faces_with_no_triangles": bare} if bare else {})}, got[2].step(got[1]),
                       got[2].ways(got[1]), tried,
                       {n: s.ways(raw) for n, (s, raw) in FX.steps_before(got[2], got[1]).items()},
                       {n: s.ways({"kind": FX.UNFORESEEN}) for n, s in (after(got[1]) if after is not None else {}).items()})

    def _users_file(self) -> str:
        """WHOSE A FAULT IS: a stop tells what is wrong on a surface, a wall or a mesh, and those are ours when the file is CAD
        (22 Dec: triangles we had drawn crossed, and the user was told their file was tangled)."""
        try:
            loaded = json.loads((self.dir / "scene" / "scene.json").read_text(encoding="utf-8")).get("loaded") or {}
        except (OSError, ValueError):
            loaded = {}
        return ("triangles: the part's surface is the user's own, as it is in the file" if loaded.get("surface") else
                "CAD: every surface, wall and mesh told of here was made from it by this program, and is not in the user's file")

    def _bare_faces(self) -> list[str]:
        """The CAD's faces no triangle was drawn on: what reads the part by its triangles does not have them."""
        import numpy as np
        try:
            rows = json.loads((self.dir / "scene" / "scene.json").read_text(encoding="utf-8")).get("faces") or []
            with np.load(self.dir / "scene" / "scene.npz") as z:
                drawn = set(z["F"].tolist())
        except (OSError, ValueError, KeyError):
            return []
        bare = [str(f["id"]) for f in rows if str(f.get("id"))[1:].isdigit() and int(str(f["id"])[1:]) not in drawn]
        return bare

    def _commands(self) -> list[dict[str, Any]]:
        """The commands as Opus gave them: a fix in fix_spot's own words, not in its step's."""
        return [{"id": c.get("id"), "op": FX.OP, "base": c.get("base"), **c["asked"]} if c.get("asked") else c
                for c in self.s["controls"]]

    def _spot_of(self, bid: str) -> dict[str, Any] | None:
        """Where a build stopped (its spot.json), None when it did not stop at a spot. One the user stopped, to take a mesh
        that was ready, failed nowhere, whatever its route wrote down as it ended."""
        if ((self.s.get("builds") or {}).get(str(bid)) or {}).get("stopped"):
            return None
        try:
            raw = json.loads((self.dir / "builds" / str(bid) / "spot.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        # (a stopped build is no finished mesh, whatever mark a run from before a whole mesh was one wrote beside it)
        failed = ((self.s.get("builds") or {}).get(str(bid)) or {}).get("ok") is False
        return {k: v for k, v in raw.items() if k != FX.STANDS} if failed and FX.STANDS in raw else raw

    def _group_pictures(self, bid: str, groups: list[dict[str, Any]], pics: list[str]) -> list[dict[str, Any]]:
        """The largest places of bad cells of a finished mesh, drawn close and added to `pics`."""
        try:
            more, seen = self._draw_views(bid, [{"at_mm": g["at_mm"], "radius_mm": max(b - a for a, b in zip(g["box_mm"][:3], g["box_mm"][3:], strict=True))}
                                                for g in groups[:3]], f"{bid}_bad")
            pics.extend(more)
            return [{"mesh": bid, **seen}]
        except Exception:      # noqa: BLE001 - the places are told in numbers; their pictures can still be asked for
            logger.warning("engineer: the places of the bad cells were not drawn", exc_info=True)
            return []

    def _spot_pictures(self, bid: str, pics: list[str]) -> list[dict[str, Any]]:
        """The pictures of the spot a build stopped at, added to `pics` (shown with the build's own answer), and what
        each shows. A picture that fails loses nothing but itself."""
        got = self._stopped_at(bid)
        if got is None:
            return []
        from meshpipeline.engineer import spot_pictures as SP
        try:
            if got[2] is FIN:
                at: list[Any] = [{"at_mm": m, **({"radius_mm": p["radius_mm"]} if p.get("radius_mm") else {})}
                      for m, p in zip(got[1].get("at_mm") or [], got[1].get("places") or [], strict=False)]
                more, seen_ = self._draw_views(got[0], at or list(got[1].get("faces") or []) or ["S1", "S2", "S3"], f"{bid}_spot")
                pics.extend(more)
                return [{"mesh": got[0], **seen_}]
            folder, scene = self.dir / "builds" / got[0], self._ensure_scene()
            pngs, seen = SP.pictures(folder, scene, got[1], got[2])
            return self._kept_pictures(bid, pngs, seen, pics)
        except Exception:      # noqa: BLE001 - the stop is told in words; its picture can still be asked for
            logger.warning("engineer: the spot was not drawn", exc_info=True)
            return []

    def _t_set_small_features(self, a, out):
        c: dict[str, Any] = {"op": "small_features", "merge": a.get("merge", True), "size": a.get("size", True)}
        if isinstance(a.get("width_mm"), int | float) and float(a["width_mm"]) > 0:
            c["width_mm"] = float(a["width_mm"])
        return self._add(c)

    def _t_set_structured(self, a, out):
        c: dict[str, Any] = {"op": "structured"}
        for key in ("faces", "parts"):
            if a.get(key):
                c[key] = list(a[key])
        return self._add(c)

    def _t_set_exports(self, a, out):
        return self._add({"op": "exports", "formats": [str(f).lower() for f in a.get("formats") or []]})

    def _t_set_group(self, a, out):
        c = {"op": "group", "name": a.get("name")}
        for key in ("faces", "parts"):
            if a.get(key):
                c[key] = list(a[key])
        return self._add(c)

    def _t_set_joints(self, a, out):
        c: dict[str, Any] = {"op": "joints", "how": a.get("how")}
        if a.get("pairs"):
            c["pairs"] = [[str(r) for r in pr] if isinstance(pr, (list, tuple)) else pr for pr in a["pairs"]]
        if a.get("gap_mm") is not None:
            c["gap_mm"] = a.get("gap_mm")
            c["sources"] = a.get("sources") or {}
        return self._add(c)

    def _t_set_volume_mesher(self, a, out):
        c = {"op": "volume_mesher", "algorithm": a.get("algorithm")}
        if str(a.get("why") or "").strip():
            c["why"] = str(a["why"]).strip()[:200]
        return self._add(c)

    def _t_set_mesh_faces_as_one(self, a, out):
        folded = self._folded(list(a.get("faces") or []))
        even_so = str(a.get("even_so") or "").strip()
        if folded and not even_so:
            return {"refused": folded + ". If you still want them as one, call again with even_so: why"}
        got = self._add({"op": "mesh_faces_as_one", "faces": a.get("faces")})
        if folded and isinstance(got, dict):
            # (OPUS'S CALL, clean-out R7: the warning is said, never a wall)
            self.t.setdefault("even_so", []).append({"tool": "set_mesh_faces_as_one", "warned": folded,
                                                     "why": even_so})
            got = {**got, "warned": folded}
        return got

    #: two faces whose outward directions differ by more than this face opposite ways (a blade's two sides). A
    #: warning Opus weighs (even_so), told in the tool's description, never a refusal it cannot lift
    FOLD_DEG = 120.0

    def _folded(self, faces: list[str]) -> str:
        """Why a group cannot be meshed as one, or "". gmsh meshes the group by flattening it onto one plane: a
        group whose faces face opposite ways (a blade's top and bottom with its tip end) does not flatten, and on
        the live propeller (15 Dec) that made gmsh's fallback crash the build (exit -11) after 293 s; the same
        commands crash it in the lab. Checked here, before any build."""
        import math
        try:
            rows = {f["id"]: f for f in (self._ensure_scene().facts.get("faces") or [])}
        except Exception:      # noqa: BLE001 - no scene yet: the build says what gmsh does
            return ""
        normals = [(f, rows[f].get("outward_normal")) for f in faces if f in rows and rows[f].get("outward_normal")]
        for i, (fa, na) in enumerate(normals):
            for fb, nb in normals[i + 1:]:
                dot = max(-1.0, min(1.0, sum(float(x) * float(y) for x, y in zip(na, nb, strict=False))))
                deg = math.degrees(math.acos(dot))
                if deg > self.FOLD_DEG:
                    return (f"{fa} and {fb} face opposite ways ({deg:.0f} degrees apart), so the group folds over "
                            "and gmsh cannot flatten it to mesh it as one - on a blade tip that crashes the mesher. "
                            "Group a sliver face with ONE neighbour on the same side, or size the sliver instead "
                            "(set_size on it)")
        return ""

    def _t_set_domain(self, a, out):
        return FS.put(self, "domain", {k: a.get(k) for k in (*CTL.DOMAIN_SIDES, *CTL.AIR_CELLS, "split_box")}, a.get("sources"),
                      unit=str(a.get("unit") or ""))

    def _t_set_ground(self, a, out):
        return FS.put(self, "ground", {"up": a.get("up"), "on": a.get("on")}, a.get("sources"))

    def _t_look_y_plus(self, a, out):
        from meshpipeline.engines import cfd_requirements as CR
        physics = {"velocity_ms": a.get("speed_m_s"), "nu_m2s": a.get("nu_m2_s"), "fluid": a.get("fluid"),
                   "flow": a.get("flow") or "external"}
        try:
            h, missing, how = CR.y_plus_height(float(a.get("y_plus") or 0), physics,
                                               length_m=float(a.get("length_mm") or 0) * 1e-3,
                                               length_from="the length you gave")
        except (TypeError, ValueError) as exc:
            return {"refused": f"the estimate could not be worked out: {exc}"}
        if h is None:
            return {"refused": "missing for the estimate: " + ", ".join(missing)}
        return {"look": self._look_id("look_y_plus", a), "y_plus": a.get("y_plus"),
                "speed_m_s": a.get("speed_m_s"), "length_mm": a.get("length_mm"),
                "first_layer_mm": round(h * 1e3, 6), "reynolds": how.get("reynolds"),
                "friction": how.get("friction"), "laminar": how.get("laminar"),
                "measured_at": "the first cell's centre" if how.get("at_centre") else "the first cell's full height",
                "how": f"{'smooth pipe' if physics['flow'] == 'internal' else 'flat plate'} friction at Re "
                       f"{how.get('reynolds'):g} on {a.get('length_mm'):g} mm"}

    def _t_set_quality_limits(self, a, out):
        c = {"op": "quality_limits", "sources": a.get("sources")}
        for key in QUALITY_LIMITS:
            if a.get(key) is not None:
                c[key] = a[key]
        return self._add(c)

    def _t_set_count_target(self, a, out):
        return self._add({"op": "count_target", "elements": a.get("elements"), "sources": a.get("sources")})

    def _t_set_engine(self, a, out):
        name = str(a.get("engine") or "")
        # CONSENT IS YOURS TO READ (the audit, 16 Dec): no word list decides whether the user agreed to what you
        # proposed - the proposal is given back with the choice, and you judge their reply
        proposed = self.t.get("proposed_engine")
        routes = CAT.connected(self.routes)
        ok, why = CAT.check_choice(name, self.purpose, routes)
        if not ok:
            return {"refused": why}
        if theirs := FS.mesher_in_hand(self, name, bool(a.get("as_asked"))):
            return {"refused": theirs}
        self.s["engine"] = name
        self.s["engine_as_asked"] = bool(a.get("as_asked"))
        self.s["proposed_engine"] = None
        self.t["engine_meaning"] = str(a.get("meaning") or "")
        out_ = {"engine": name, "plan_line": CAT.line(name, bool(a.get("as_asked")))}
        if proposed and proposed != name:
            out_["you_proposed"] = (f"{proposed}, last turn - if the user's reply agreed to that, it is {proposed} "
                                    "they agreed to")
        return out_

    def _t_remove_commands(self, a, out):
        ids = set(a.get("ids") or [])
        before = len(self.s["controls"])
        self.s["controls"] = [c for c in self.s["controls"] if c["id"] not in ids]
        return {"removed": before - len(self.s["controls"]), "commands_now": len(self.s["controls"])}

    # FLOW -------------------------------------------------------------------------------------------------------
    async def _t_state_plan(self, a, out):
        lines = a.get("acceptance") or []
        if not isinstance(lines, list) or not lines:
            return {"refused": "give the acceptance list: one line per thing asked, plus the quality limits"}
        sc = self._ensure_scene()
        ids = [str(ln.get("id") or "") for ln in lines if isinstance(ln, dict)]
        if len(ids) != len(lines) or len(set(ids)) != len(ids) or "" in ids:
            return {"refused": "every acceptance line needs its own id"}
        problems = [p for ln in lines for p in [ACC.check_line(ln, sc.exists, flow=self.s["purpose"] == "cfd")] if p]
        if problems:
            return {"refused": problems}
        plan = [dict(c) for c in self.s["controls"]]
        lines, whose = ACC.sourced(lines, said=self._their_words(), plan=self._planned(plan))
        if self.t["locked"]:
            if ACC.digest(lines) != self.t["locked"]:
                return {"refused": "the list was set before the first build: a line of yours that is wrong is written anew, or "
                                   "dropped, with correct_checklist"}
            return {"said": False, "note": "the plan was already said and the bar is locked; carry on"}
        message = str(a.get("message") or "").strip()
        if not message:
            return {"refused": "write the one short message the user reads"}
        refused = self._checked(message, "plan", extra=[lines], worked_out=a.get("worked_out"))
        if refused:
            return refused
        # THE PRODUCT'S QUALITY FLOOR IS ON EVERY CHECKLIST: the same floor the final code check holds the mesh to
        lines = with_floor(lines, [{**ln, "source": AB.PRODUCT} for ln in self._floor_lines()])
        self.t["echo"] = message
        self.t["lines"] = lines
        self.t["planned"] = plan                   # (the plan as it was told: a line put right later is still read against it)
        self._say(out, message)
        return {"said": True, "checklist": [{"id": ln["id"], "says": ln.get("says")} for ln in lines], **({"whose": whose} if whose else {}),
                "next": "set any commands still missing, then build"}

    def _keep_the_card(self, pressed: str) -> None:
        """THE COMMANDS THE USER APPROVED, kept as Proceed was pressed and until its run is over (a check may hand the mesh back,
        a machine may go): each build is held against them (engineer/asked_built.since_proceed)."""
        job, kept = self._handing_job(), self.s.get("approved") or {}
        if pressed.startswith(PR.PROCEED_TOLD):
            if not kept or not job or kept.get("job") != job:
                self.s["approved"] = {"job": job, "commands": [dict(c) for c in CTL.one_size(self.s["controls"])[0]]}
        elif not pressed or not job or kept.get("job") != job:
            self.s["approved"] = {}

    def _as_approved(self, *ops: str) -> bool:
        """Whether the commands of these kinds stand as the user approved them on the card."""
        card = (self.s.get("approved") or {}).get("commands")
        return card is not None and _effective([c for c in card if c.get("op") in ops]) == _effective(
            [c for c in self.s["controls"] if c.get("op") in ops])

    def _plan_on_the_card(self) -> None:
        """PROCEED IS THE APPROVAL (the pipeline, step 4): a run that goes straight to its build is never sent back to say the
        plan once more (until 22 Dec it was, and the backup mesh hid that in the test of the whole way). The plan is the
        card's; its sizes and the product's floor are the checklist, and every row of the card is compared with what was
        built all the same (engineer/asked_built)."""
        flow, sc = self.s["purpose"] == "cfd", self._ensure_scene()
        plan = [dict(c) for c in self.s["controls"]]
        lines: list[dict[str, Any]] = []
        for c in CTL.in_force(plan):
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            where = ["wall" if flow and w == "all" else w for w in c.get("where") or [] if isinstance(w, str)]
            on = "" if {"all", "wall"} & set(where) else self._place_words({"touches": where})
            line = {"id": f"P{len(lines) + 1}", "says": f"{float(c['size_mm']):g} mm elements{f' {on}' if on else ''}",
                    "kind": "asked", "measure": {"what": "element_size", "where": where, "stat": "median"},
                    "target": float(c["size_mm"]), "tolerance_pct": 25}
            if where and not ACC.check_line(line, sc.exists, flow=flow):
                lines.append(line)
        lines, _whose = ACC.sourced(lines, said=self._their_words(), plan=self._planned(plan))
        self.t["echo"] = str(self.s.get("card_plan") or "").strip() or "The plan on the card."
        self.t["lines"] = with_floor(lines, [{**ln, "source": AB.PRODUCT} for ln in self._floor_lines()])
        self.t["planned"] = plan

    async def _t_correct_checklist(self, a, out):
        """Opus's own list put right (ACC.corrected), and this turn's builds measured against it as it is now. A line of the user's or
        the card's that changed goes to the review again, beside what it was; the card's own numbers are checked with or without one."""
        new, done, wrong = ACC.corrected(self.t["lines"], a.get("changes"), self._ensure_scene().exists, flow=self.purpose == "cfd")
        if wrong:
            return {"refused": wrong}
        new, whose = ACC.sourced(new, said=self._their_words(), plan=self._planned(self.s["controls"]))
        self.t["lines"] = new
        if self.t.get("locked"):
            self.t["locked"] = ACC.digest(new)
        self.t.setdefault("lines_corrected", []).extend(done)
        theirs = any(not ACC.own_target(d["was"]) for d in done)
        rows = {}
        for bid in self.t["builds"]:
            rows[bid] = self._measured_anew(bid, done, unseen=theirs)
        if theirs:
            self.t["checks"] = []                  # (what the review read has changed)
        best = self.t.get("best")
        got: dict[str, Any] = {"checklist": [{"id": ln["id"], "says": ln.get("says")} for ln in new], **({"whose": whose} if whose else {}),
                               "measured_now": {k: v for k, v in rows.items() if v}}
        if best and self.t["phase"] == "must_report":
            if theirs:
                verdict = await self._run_checker(best)
                got["review"] = {k: verdict.get(k) for k in ("verdicts", "notes", "broken", "worth_a_look", "summary")}
            got["delivering"] = self._delivering(best)
        return got

    def _measured_anew(self, bid: str, done: list[dict[str, Any]], *, unseen: bool) -> dict[str, Any]:
        """One build's numbers and verdicts for the lines that changed; `unseen`: its review read another list, so none stands."""
        b = self.s["builds"].get(bid) or {}
        _bid, mesh = self._mesh(bid)
        if mesh is None:
            return {}
        rows: dict[str, Any] = {}
        measured, verdicts = b.setdefault("measured", {}), b.get("verdicts")
        for d in done:
            lid, line = d["id"], d["now"]
            for kept in (measured, verdicts, b.get("measured_where"), b.get("measured_two"), (b.get("review") or {}).get("notes")):
                if isinstance(kept, dict):
                    kept.pop(lid, None)
            if line is None:
                continue
            measured[lid] = ACC.measure(line, mesh, str(b.get("engine") or ""))
            if where := ACC.measured_where(line, mesh):
                b.setdefault("measured_where", {})[lid] = where
            if two := ACC.measured_two(line, mesh):
                b.setdefault("measured_two", {})[lid] = two
            ok = ACC.within(line, measured[lid])
            if isinstance(verdicts, dict):
                verdicts[lid] = ok
            rows[lid] = {"measured": measured[lid], "inside_its_bar": ok}
        b["scores"] = {**ACC.scores(self.t["lines"], measured, None if unseen else verdicts),
                       **{k: v for k, v in (b.get("scores") or {}).items() if k in ("product_check", "layer_top_jump")}}
        if bid == self.t.get("best"):
            self.t["best_scores"] = b["scores"]
        return rows

    def _floor_lines(self) -> list[dict[str, Any]]:
        route = self._route()
        got = getattr(route, "floor_lines", None) if route is not None else None
        return [dict(ln, kind="quality", product_floor=True) for ln in (got() if callable(got) else [])]

    # NUMBERS ARE TRUE ---------------------------------------------------------------------------------------------
    def _part_sizes(self) -> list[float]:
        """The part's facts a person would quote: how many parts, faces and edges, the part's size (its extents and
        diagonal, each part's extents), wall thicknesses, and radii and diameters. Never coordinates, boxes or areas:
        a made-up size must not pass because some face happens to have that number somewhere."""
        f = self._ensure_scene().facts

        def extents(b: Any) -> list[float]:
            b = list(b or [])
            return [abs(float(b[i + 3]) - float(b[i])) for i in range(3)] if len(b) == 6 else []

        out = [float(len(f.get(k) or [])) for k in ("parts", "faces", "edges")]
        out += [float(f.get("diag_mm") or 0.0), *extents(f.get("box_mm"))]
        for p in f.get("parts") or []:
            out += extents(p.get("box_mm"))
        for row in [*(f.get("faces") or []), *(f.get("edges") or [])]:
            r = row.get("radius_mm")
            if isinstance(r, int | float) and r > 0:
                out += [float(r), 2.0 * float(r)]
            t = row.get("thickness_mm")
            if isinstance(t, int | float) and t > 0:
                out.append(float(t))
        return out

    def _delivered_ids(self) -> list[str]:
        """Every mesh the user was given in this job, oldest first."""
        ids = [tt.get("delivered") for tt in self.s["turns"]] + [self.s.get("delivered"), self.t.get("delivered")]
        return list(dict.fromkeys(str(i) for i in ids if i and i in self.s["builds"]))

    def fact_is_new(self, key: str, text: str, *, keep: bool = True) -> bool:
        """Whether this fact, as it reads now, was not said to Opus yet. `keep`: from here on it counts as said, and its
        numbers as ones Opus may say - whoever asks says it."""
        said, seen = self.s.setdefault("facts_said", {}), self.s.setdefault("facts_seen", {})
        mark = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
        if said.get(key) == mark or not keep:
            return said.get(key) != mark
        said[key] = mark
        seen["numbers"] = sorted({*(seen.get("numbers") or []), *(float(v) for v in NUM.values(text))})
        return True

    async def _part_news(self, *, between: bool = False) -> str:
        """THE PART'S FACTS, AS SOON AS EACH EXISTS (Areen's rule: Opus sees everything the moment it exists): every
        workspace package's turn_facts items - the part's builds as the Builds list holds them (single meshes and study
        workers alike), its studies and their rounds, the card, the check list - each said the first time it exists
        and again when it changes; the record keeps what was said (s["facts_said"]). Every build's #number and count
        is kept for this turn's checks (part_builds, part_counts). "" when nothing is new.
        EVERY ROUND STAYS SAID (fam-modes' block family, 19 Dec: round 1's 2,104 / 3,828 / 6,712 quoted after round 2):
        every number the part's facts ever showed, every build # and every count, stays in the record (s["facts_seen"])
        when its build is rebuilt in place or replaced and leaves the Builds list - the check never forgets a figure
        Opus was shown, whatever the conversation keeps."""
        seen = self.s.setdefault("facts_seen", {})
        known = set(seen.get("numbers") or [])
        had = {str(k): list(v) for k, v in (seen.get("counts") or {}).items()}
        lines: list[str] = []
        self.news_pictures = []
        numbers: list[int] = []
        counts: list[float] = []
        sizes: dict[int, dict[str, float | None]] = {}
        for got in await WS.run_hooks_async("turn_facts", self):
            for item in got if isinstance(got, list) else []:
                if not isinstance(item, dict) or not item.get("key"):
                    continue
                n = item.get("build")
                if isinstance(n, int) and not isinstance(n, bool):
                    numbers.append(n)
                    c = item.get("count")
                    if isinstance(c, int | float) and not isinstance(c, bool) and c > 0:
                        counts.append(float(c))
                        if float(c) not in had.setdefault(str(n), []):
                            had[str(n)].append(float(c))
                    if isinstance(item.get("sizes"), dict):
                        sizes[n] = {k: item["sizes"].get(k) for k in ("size_min", "size_max")}
                text = str(item.get("text") or "").strip()
                known.update(float(v) for v in NUM.values(text))
                if text and self.fact_is_new(str(item["key"]), text):
                    lines.append(text)
                    self.news_pictures += [str(u) for u in item.get("pictures") or []]
        ever = sorted({int(k) for k in had} | set(seen.get("builds") or []) | set(numbers))
        seen.update(numbers=sorted(known), builds=ever, counts=had)
        self.t["part_builds"] = ever
        # (each build's counts, newest build first: now and every count it ever had)
        self.t["part_counts"] = [c for k in sorted(had, key=int, reverse=True) for c in had[k]] or counts
        self.t["part_sizes"] = sizes
        if not lines:
            return ""
        head = ("THE PART'S FACTS, new or changed while you worked" if between else
                "THE PART'S FACTS, new or changed since you last read them")
        return (f"\n{head} (the Builds list numbers each build #n; every number here is measured or set, and you may "
                "say it):\n" + "\n".join(lines))

    def _given(self) -> tuple[set[float], set[float]]:
        """THE NUMBERS OPUS WAS GIVEN in this conversation: (the part's, this job's own). The part's: every input the
        code wrote (each turn's text - the user's words, the part's facts, a study's round, the card - and the notes
        between calls) and every workspace tool's result (look_builds, look_build, look_study ...). This job's own: the
        engineer's own tools' results (look_record, look_mesh_sizes ...). Never the system prompt, Opus's own words
        (OWN_WORDS) or a refusal (NOT_DATA)."""
        c = self._given_cache
        if c is None or c["of"] is not self.live or c["upto"] > len(self.live):
            c = self._given_cache = {"of": self.live, "upto": 0, "part": set(), "own": set()}
        for m in self.live[c["upto"]:]:
            role = m.get("role")
            if role == "user":
                body = m.get("content")
                texts = [body] if isinstance(body, str) else [
                    p.get("text") for p in body or [] if isinstance(p, dict) and p.get("type") == "text"]
                for words in texts:
                    c["part"].update(v for _raw, v, _tol in NUM.numbers_in(str(words or "")))
            elif role == "tool":
                name = str(m.get("name") or "")
                if name in OWN_WORDS:
                    continue
                raw = m.get("content")
                try:
                    got = json.loads(raw) if isinstance(raw, str) else raw
                except (TypeError, ValueError):
                    got = raw
                if isinstance(got, dict) and any(k in got for k in NOT_DATA):
                    continue
                (c["part"] if WS.registered(name) is not None else c["own"]).update(NUM.values(got))
        c["upto"] = len(self.live)
        return c["part"], c["own"]

    def _allowed_numbers(self, kind: str, extra: Any = None) -> list[float]:
        """The numbers a message may say: the user's words, the part's sizes, this turn's settings and checklist,
        and measured meshes - the meshes the user was given (and, while this turn builds, its own tries); for a
        report only the delivered mesh and the one before it of this job's own (another try's numbers are never the
        delivered mesh's). And every number Opus was given (_given): the part's facts - every build of the part, a
        study's rounds, the card, the check list - and every workspace tool's result, in any message; this job's own
        tools' results in a reply. Ratios and % changes between any two of the part's builds' counts too."""
        vals: list[float] = []
        part, own = self._given()
        vals += list(part)
        vals += [float(v) for v in (self.s.get("facts_seen") or {}).get("numbers") or []]
        if kind != "report":
            vals += list(own)
        for words in self.s["said"]:
            vals += list(NUM.values(words))
        vals += self._part_sizes()
        vals += list(NUM.values(self.s["controls"]))
        vals += list(NUM.values(self.t.get("lines") or []))
        vals += list(NUM.values(extra))
        builds = self.s["builds"]
        if kind == "report":
            keep = [self.t.get("best") or self.s.get("delivered")]
            before = self._last_delivered()
            if before:
                keep.append(before["build"])
            for t in self.t.get("builds") or []:
                vals += list(NUM.values(builds.get(t, {}).get("controls")))
        else:
            # a reply quotes the meshes the user has had, never a try nobody was given - this turn's own tries only
            # while it is building them (a question about which to keep)
            keep = self._delivered_ids() + [b for b in self.t.get("builds") or [] if b in builds]
        pairs: list[tuple[float, float]] = []
        for bid in [k for k in keep if k]:
            b = builds.get(bid, {})
            vals += list(NUM.values({k: b.get(k) for k in ("elements", "numbers", "measured", "before", "controls",
                                                           "applied", "notes", "size_factor")}))
            # WHAT THE REVIEW MEASURED ON THIS MESH IS IN ITS RECORD (live fan, 22 Dec: the review sent a report back to
            # say "1.5 mm (1.3 to 1.8 mm) against the planned 8.9 mm", and this check then refused those three numbers)
            vals += list(NUM.values(b.get("review")))
        # (what the user was already told this mesh would be: the plan's words and the card's)
        vals += list(NUM.values([self.t.get("echo"), self.s.get("card_plan")]))
        if kind == "report":
            # ONE SET OF KNOWN FACTS: all the review is given to judge the report by (_delivering), and all it said about it
            vals += list(NUM.values(self._delivering(str(keep[0])) if keep[0] else None))
            vals += list(NUM.values([r.get("why") for r in self.t.get("report_reviews") or [] if isinstance(r, dict)]))
            now = builds.get(str(self.t.get("best") or ""), {})
            before = self._last_delivered()
            if before:
                was = builds.get(before["build"], {})
                pairs.append((float(was.get("elements") or 0), float(now.get("elements") or 0)))
                for lid, v in (now.get("before") or {}).items():
                    after = (now.get("measured") or {}).get(lid)
                    if isinstance(v, int | float) and isinstance(after, int | float):
                        pairs.append((float(v), float(after)))
        else:
            counts = [float(builds[k].get("elements") or 0) for k in keep if builds.get(k, {}).get("elements")]
            pairs += [(x, y) for x in counts for y in counts]
            for b in (builds[k] for k in keep if k in builds):
                for lid, v in (b.get("before") or {}).items():
                    after = (b.get("measured") or {}).get(lid)
                    if isinstance(v, int | float) and isinstance(after, int | float):
                        pairs.append((float(v), float(after)))
        # THE PART'S BUILDS AGAINST EACH OTHER (a family's coarse to medium, a study point against the delivered mesh)
        theirs = [float(x) for x in (self.t.get("part_counts") or [])[:PAIRED_BUILDS]]
        mine = [float(builds[k].get("elements") or 0) for k in keep if k and builds.get(k, {}).get("elements")]
        pairs += [(x, y) for x in theirs for y in theirs + mine if x != y]
        return vals + NUM.derived(pairs)

    def _checked(self, message: str, kind: str, extra: Any = None, what: str = "", worked_out: Any = None) -> dict[str, Any] | None:
        """A refusal for the engineer, or None: its words go to the user as it wrote them (_back_to_opus)."""
        untrue = self._number_faults(message, kind, worked_out, extra)
        return self._back_to_opus(what or kind, message, untrue)

    def _size_range(self, bid: str | None) -> dict[str, float | None]:
        """A built mesh's measured smallest and largest element (mm), for the bound check (engines/size_claims)."""
        size = ((self.s["builds"].get(bid or "") or {}).get("numbers") or {}).get("size_mm") or {}
        got = {}
        for k in ("min", "max"):
            try:
                got[f"size_{k}"] = float(size[k]) if size.get(k) is not None else None
            except (TypeError, ValueError):
                got[f"size_{k}"] = None
        return got

    # WHAT IS WRONG WITH A MESSAGE is said all at once, each fault with how to put it right: {the fault: the words}. An UNTRUE
    # one is a number in none of the record, a bound the mesh breaks, a mesh the user was never given; a WORDING one an
    # internal id. Each is only asked to be put right: no fault costs the user Opus's message (_back_to_opus)
    def _number_faults(self, message: str, kind: str, worked_out: Any = None, extra: Any = None) -> dict[str, str]:
        """Each number of a message that is in none of the record, with the nearest the record has; or, of one Opus worked out,
        what its own arithmetic gives (numbers.worked)."""
        allowed = [*self._allowed_numbers(kind, extra)]
        stand, wrong = NUM.worked(worked_out, allowed)
        missing = NUM.unknown(message, [*allowed, *stand])
        if not missing:
            return {}
        bid = (self.t.get("best") if kind == "report" else None) or self.s.get("delivered")
        record = {"this mesh": self._delivering(str(bid)) if bid else None, "checklist": self.t.get("lines"),
                  "settings": self.s["controls"], "facts": extra}
        out = {}
        for n in dict.fromkeys(missing):
            why = next((w for v, w in wrong.items() if not NUM.unknown(n, [v])), "")
            near = "" if why else NUM.nearest(n, record)
            out[f"number {n}"] = why or f"{n} is not in the record" + (f" (nearest there: {near})" if near else "")
        last = list(out)[-1]
        out[last] += (", nor in anything a tool or this turn's input gave you. The code only looks numbers up. Where yours is not the measured one, say the measured one (look_record / "
                      "look_mesh_sizes), or a planned one as the target it is; one you worked out goes in worked_out with its "
                      "arithmetic; where it is right as you wrote it, send the message again and it goes as it is")
        return out

    def _claim_faults(self, message: str, bid: str | None) -> tuple[dict[str, str], dict[str, str]]:
        """(untrue, wording) of what a message says of meshes by name and of their bounds. A whole-mesh size bound the
        measured mesh `bid` breaks (live run 2, 15 Dec: "less than 1.5 mm everywhere" with a 2.32 mm largest element); an
        internal id ("b6" in a reply). (Held to the delivered mesh and to every build of the part the message names by its
        #number: a family's members are said in one reply, each true of its own build)"""
        sizes = self.t.get("part_sizes") or {}
        ranges = ([self._size_range(bid)] if bid else []) + [
            sizes[n] for n in BND.build_numbers(message) if n in sizes]
        users = self._user_meshes(also=self.t.get("best") if self.t.get("mode") != "talk" else None)
        # (a build of the part the Builds list holds - a study worker's too - is one the user sees by its number)
        listed = set(self.t.get("part_builds") or [])
        untrue: dict[str, str] = {}
        for n in BND.mesh_numbers(message):
            if n not in users.values() and n not in listed:
                untrue[f"mesh {n}"] = (
                    f"the user has been given {len(users)} mesh(es) in this chat and the Builds list has no #{n}, so there is "
                    f"no mesh {n} to them: a mesh is said by the number they know it by (look_record: user_mesh, or its "
                    "#number in the Builds list: look_builds), never an internal build number")
        for w in BND.misses_of_any(message, ranges):
            untrue[f"bound {w}"] = (f"this bound is not true of the measured mesh: {w}. Say the measured largest (or smallest) "
                                    "element, or say which part of the mesh you mean")
        wording: dict[str, str] = {}
        for i in (ids := BND.build_ids(message)):
            wording[f"id {i}"] = (f"the user never sees build ids ({', '.join(ids)}): say the mesh as they know it (its user_mesh number in "
                                  "look_record, the one before it, its element count)")
        for i in (ids := BND.place_ids(message)):
            wording[f"id {i}"] = (f"the user never sees face, edge or part ids ({', '.join(ids)}): say the place in words - what it is and "
                                  "where (\"the tip-side blade edge\", \"the rim of the large hole\")")
        return untrue, wording

    async def _report_faults(self, message: str, worked_out: Any = None,
                             extra: Any = None) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """(untrue, wording, untold) of a run's last message. Untold: what the review, which reads the message against its
        own verdict, says it hides. The review is asked first, so every number it states is known to the number check."""
        bid = self.t.get("best")
        untold: dict[str, str] = {}
        if bid and self._has_misses(bid):
            # AN UNMET LINE IS NEVER SILENT, JUDGED BY THE REVIEW (shell lab runs, 16 Dec: "ready ... it passes" over
            # two failed lines; Areen: the AI judges, code passes data)
            seen = await CHK.honest(self._patient(self.checker, wait=False), report=message, delivering=self._delivering(bid)) if self.checker else None
            self.t.setdefault("report_reviews", []).append(seen)
            if seen is None:
                untold[NOT_READ] = ""
            elif not seen["honest"]:
                why = ("the review read your report against its verdict and sent it back: "
                       + (seen["why"] or "it does not tell the user what did not pass"))
                untold = {f"untold {r}": why for r in seen.get("wrong") or ["something"]}
        claims, wording = self._claim_faults(message, bid)
        return {**self._number_faults(message, "report", worked_out, extra), **claims}, wording, untold

    def _back_to_opus(self, what: str, message: str, faults: dict[str, str], tries: list[list[str]] | None = None,
                      ) -> dict[str, Any] | None:
        """THE ONE RULE FOR WORDS OPUS WROTE TO THE USER (Areen, 22 Dec: replies come from Opus, and code never replaces or
        swallows them). What a check finds goes back to Opus, all at once and each said once, so that it puts it right
        itself; None: the message goes out as Opus wrote it. A number is told once - said again after that, Opus stands by
        it, and the code, which only looks numbers up, does not know better. Any other fault as long as one of the last try
        is put right and the text does not come back to one it had. Never a fixed number of tries (the turn's own steps are
        the only net under a model that goes round for ever). `what`: which of the turn's messages, when `tries` does not
        say. What went out with a fault still in it is kept in the record (t["unchecked_numbers"])."""
        if not faults:
            return None
        before = self.t.setdefault("tries", {}).setdefault(what, []) if tries is None else tries
        told = self.t.setdefault("told_numbers", [])
        new = {k: v for k, v in faults.items() if k not in told}
        now = sorted(faults)
        going_on = bool(new) and (not before or (bool(set(before[-1]) - set(now)) and now not in before))
        before.append(now)
        if going_on and len(before) <= self.caps.rounds:
            told += [k for k in new if k.startswith("number ")]
            return {"refused": ". ".join(dict.fromkeys(v.rstrip(".") for v in new.values() if v)) + "."}
        if message:
            self.t.setdefault("unchecked_numbers", []).append({"message": message, "wrong": sorted(faults), "sent": message})
        return None

    def _keep_or_undo(self, bid: str, rec: dict[str, Any], scores: dict[str, float],
                      measured: dict[str, Any]) -> bool:
        """NEVER WORSE (16 Dec): the build becomes the best only when it gains (a failed line, nearer the plan, or
        healthier and no worse on any line) and is no worse than the best on the mesh's own health (rec["health"]:
        checkMesh, inverted, faces past 70, skew). A rebuild worse on health is not kept, whatever it gains, and says
        why (rec["not_kept"]). One rule for every kind of build. True when it became the best. A mesh nobody could measure
        (NO_NUMBERS) stands only until one is measured."""
        if (self.s["builds"].get(self.t["best"] or "") or {}).get("no_numbers"):
            self.t["best"] = None
        best_health = (self.s["builds"].get(self.t["best"] or "") or {}).get("health") or {}
        worse = _health_worse(rec.get("health") or {}, best_health) if self.t["best"] else []
        healthier = bool(self.t["best"]) and not worse and bool(_health_worse(best_health, rec.get("health") or {})) \
            and not any(v > (self.t["best_scores"] or {}).get(k, 0.0) + SCORE_SLACK for k, v in scores.items())
        if not worse and self.t["best"]:
            worse = self._off_family_step(rec)
        if self.t["best"] is None or ((ACC.better(scores, self.t["best_scores"])
                                       or self._nearer_plan(scores, measured) or healthier
                                       or self._worker_fix_gains(rec, scores)) and not worse):
            self.t["best"], self.t["best_scores"] = bid, scores
            return True
        if worse:
            rec["not_kept"] = {"kept": self.t["best"], "worse_on": worse}
        return False

    def most_cells(self) -> int:
        """The most cells a build of this session may have: a family level's planned count and band, else the brief's
        ceiling (the study's: the count the user typed, else the policy's), else the policy's count built without
        asking."""
        b = self.brief or {}
        if self.role == "worker" and b.get("family_cells") and b.get("family_band"):
            return int(float(b["family_cells"]) * (1.0 + float(b["family_band"])))
        if b.get("cell_ceiling"):
            return int(b["cell_ceiling"])
        from meshpipeline.settings.policy import CELL_BUILD_WITHOUT_ASKING
        return int(CELL_BUILD_WITHOUT_ASKING)

    def _with_room(self, controls: list[dict[str, Any]], route: Any = None) -> list[dict[str, Any]]:
        """On the tetrahedral route (its region tools read it: engines/gmsh/fea_region_tools), every rework told the
        most cells the build may have, so a local change is sized to fit, said (19 Dec lab plate: a 0.05 mm re-mesh
        asked gmsh for millions of elements on a 2,365-cell level and hung 20 minutes). The commands kept in the record
        are as Opus set them."""
        if route is not None and str(getattr(route, "name", "")) != "gmsh":
            return controls
        most = self.most_cells()
        return [dict(c, args={**(c.get("args") or {}), "most_elements": most}) if c.get("op") == "rework" else c
                for c in controls]

    def _off_family_step(self, rec: dict[str, Any]) -> list[str]:
        """Why a family level's try is not kept for its count: it is further off the level's planned count than the
        brief's band (family_band: the level's share of the ratio's tolerance, application/version_service.level_band),
        and further off than the best so far. [] for any other build.
        (19 Dec lab shaft: the coarse level kept a try with a finer size on the end chamfers, 3,680 cells against 1,441
        planned, and round 1 stepped 0.95 / 1.26; a fixed 15 % let the lab plate's medium fix, 14 % over, step 1.37.)"""
        b = self.brief or {}
        planned = float(b.get("family_cells") or 0) if self.role == "worker" else 0.0
        band = float(b.get("family_band") or 0)
        if planned <= 0 or band <= 0:
            return []
        best = self.s["builds"].get(self.t["best"] or "") or {}

        def off(r: dict[str, Any]) -> float | None:
            n = (r.get("numbers") or {}).get("elements")
            return abs(float(n) / planned - 1.0) if n else None
        new, old = off(rec), off(best)
        if new is None or old is None or new <= band or new <= old:
            return []
        n = int((rec.get("numbers") or {}).get("elements"))
        return [f"{n:,} cells, more than {band:.1%} off this family level's planned {int(planned):,}: "
                "it would break the family's step. Report the fix instead; the lead puts it on every level"]

    def _worker_fix_gains(self, rec: dict[str, Any], scores: dict[str, float]) -> bool:
        """A STUDY WORKER'S FIX OF ITS BAD SPOTS IS KEPT (19 Dec lab block: the fine level's fix took 38 elements under
        the floor to 22 and its worst shape 0.003 -> 0.030, but had 12,562 cells against 11,898 and a count line from
        the brief's ceiling, which the first try already missed - so the first try was delivered and the bad spots
        stayed). In a worker that fixes (not "as_set"): a try that gains on the product's floor (fewer or milder
        elements under it, or the final check nearer) and is no worse on any other floor or line is kept, though its
        count grew, when it has at most WORKER_FIX_CELL_ROOM times the cells of the try it replaces."""
        if self.role != "worker" or str((self.brief or {}).get("mode") or "fix") == "as_set" or not self.t["best"]:
            return False
        best = self.s["builds"].get(self.t["best"] or "") or {}
        old = self.t["best_scores"] or {}
        lines = {str(ln.get("id")): ln for ln in self.t.get("lines") or []}
        floor = [k for k, ln in lines.items() if ln.get("product_floor")] + ["product_check"]
        count = {k for k, ln in lines.items() if (ln.get("measure") or {}).get("what") == "element_count"}
        # (the worst element alone is not the floor: a plate study's fix took 37 elements under it to 3 while its
        # worst went 0.0078 -> 0.0047, both near flat - fewer under the floor is the gain, and only then may the
        # worst shape read lower; inverted elements and every other floor line never get worse)
        shape = {k for k, ln in lines.items() if (ln.get("measure") or {}).get("what") == "min_quality"}
        shape.add("product_check")
        n_under, o_under = _under_floor(rec), _under_floor(best)
        fewer = n_under is not None and o_under is not None and n_under < o_under
        if n_under is not None and o_under is not None and n_under > o_under:
            return False
        if not fewer and not any(scores.get(k, 0.0) < old.get(k, 0.0) - 1e-9 for k in floor):
            return False
        if any(scores.get(k, 0.0) > old.get(k, 0.0) + 1e-9 and not (fewer and k in shape) for k in floor):
            return False
        if any(v > old.get(k, 0.0) + SCORE_SLACK for k, v in scores.items() if k not in count and k not in floor):
            return False
        n_new = (rec.get("numbers") or {}).get("elements")
        n_old = (best.get("numbers") or {}).get("elements")
        return bool(n_new and n_old) and float(n_new) <= float(n_old) * WORKER_FIX_CELL_ROOM

    #: the route whose next build is being planned while Opus starts it (plan_ahead)
    _planning: Any = None

    def plan_ahead(self) -> None:
        """RUN-22: AFTER PROCEED, BEFORE OPUS'S FIRST CALL, the next build's case is planned from the card's commands on a
        mesher that plans one apart (engineer/routes/plan_early). Opus builds as it would: anything it changes is planned
        again. Never raises."""
        route = self._route()
        early = getattr(route, "plan_early", None)
        if early is None or not self.s["controls"]:
            return
        try:
            self._planning = route
            self.s["controls"] = CTL.one_size(self.s["controls"])[0]
            early(self.dir, f"b{self.s['next_build']}",
                  self._with_room([dict(c) for c in self.s["controls"]], route), stall_s=self.caps.stall_s)
        except Exception:      # noqa: BLE001 - the build plans its case itself
            logger.warning("engineer: the case was not planned early", exc_info=True)

    async def _t_build(self, a, out):
        if not self.t["echo"]:
            self._plan_on_the_card()
        if self.t.get("taken"):
            return {"refused": f"the user took the ready mesh {self.t['taken']['build']}: no build runs any more in this "
                               "run. Decide deliver, then report"}
        held = self.s["builds"].get(self.s.get("delivered") or "") or {}
        if not self.t["builds"] and held.get("ok") and held.get("engine") == self.s["engine"] \
                and _effective(held.get("controls") or []) == _effective(self.s["controls"]):
            # NOTHING CHANGED, NOTHING BUILT (shell lab runs, 16 Dec: "how close is it to the CAD? show me" rebuilt the
            # delivered mesh's own commands - 199 s for the same mesh): the user's mesh is looked at and reported on
            self.t["best"] = self.s["delivered"]
            self.t["unchanged"] = True
            if own := self._own_choice():
                # (a mesh this run chose and did not hand over is not one the user has: engineer/handover)
                return {"refused": f"these are the commands of {own}, which you chose earlier in this run and which was not "
                                   "handed over: building them again gives the same mesh. Change a command so the next build "
                                   f"is another mesh; or, when no build can do better, report on {own} and say plainly what "
                                   "is wrong with it"}
            return {"refused": "these are the commands of the mesh the user has: building them again gives the same "
                               "mesh. Look at that mesh (its build is 'delivered': look_views, look_picture, "
                               "look_record) and answer with report - or change a command first if they asked for a "
                               "change"}
        route = self._route()
        if route is None:
            return {"refused": f"{self.s['engine']} is not connected here; set_engine to a connected one"}
        from meshpipeline.engineer import mesh_as as MA
        if self.s["engine"] != "cfmesh" and any(c.get("op") == "mesh_as" and c.get("as") == MA.FLOW_2D
                                                for c in self.s["controls"]):
            return {"refused": f"the card says a 2D flow and {self.s['engine']} makes 3D meshes only: set_engine cfmesh, "
                               "or set_mesh_as solid when they no longer want 2D"}
        ahead, self._planning = self._planning, None
        if ahead is not None and ahead is not route:
            await asyncio.to_thread(ahead.drop_early)          # (another mesher, or the part read anew, builds there now)
        failed = _failed_before(self.s["builds"], self.s["engine"], self.s["controls"], _part_of(route))
        if failed is not None:
            # NO REPEAT OF A FAILED BUILD (ASM9, 21 Dec: the same failing commands were built 4 to 7 times across the
            # run's turns, every one failing the same way): the same engine, commands and part fail the same way again,
            # whatever turn asks - the build is not run and Opus is told
            fb, fr = failed
            return {"refused": f"already tried, same failure: these commands were built as {fb} on this part (turn "
                               f"{fr.get('turn')}) and failed: {_first_line(fr.get('error'))}. Building them again "
                               "fails the same way"}
        was_new = self.t.get("new_way_at", 0)
        blocked = self._rework_blocked()
        if blocked:
            # (clean-out E5, 18 Dec: such a build quietly became a full remesh) refused before a rebuild is spent
            return {"refused": f"the rework cannot run: {blocked}. Nothing was built, and its base stands as it was"}
        why = str(a.get("even_so") or "").strip()
        if hasattr(route, "before") and not (self.t["builds"] and not self.t.get("rebuild_decided")):
            # WHAT CANNOT GO TOGETHER IS OPUS'S TO CHOOSE BEFORE THE BUILD (a few thin layers under large wall
            # cells were built without a word, and the cells jumped 50 times at their top): its numbers, once planned
            self.s["controls"] = CTL.one_size(self.s["controls"])[0]
            ask = await asyncio.to_thread(route.before, self.dir, f"b{self.s['next_build']}",
                                          self._with_room([dict(c) for c in CTL.in_force(self.s["controls"])], route),
                                          stall_s=self.caps.stall_s)
            if ask and not why and self._as_approved("layers", "size"):
                why = AS_APPROVED       # (its numbers were with the plan before Proceed: the card is the order)
            if ask and not why:
                return {"refused": ask}
            if ask:
                self.t.setdefault("even_so", []).append({"tool": "build", "warned": "layers_and_wall_size", "why": why})
        if self.t["builds"]:
            if self._no_rebuilds() and not self.t.get("spot_next"):
                return {"refused": f"{NO_REBUILDS}: decide deliver"}
            now = _effective(self.s["controls"])
            same = next((b for b in reversed(self.t["builds"])
                         if not self.s["builds"][b].get("ours")          # (a fault of ours: they were not judged)
                         and _effective(self.s["builds"][b].get("controls") or []) == now
                         and self.s["builds"][b].get("engine") == self.s["engine"]
                         and self.s["builds"][b].get("part") == _part_of(route)), None)      # (the CAD read another way is another part)
            if same is not None:
                # (the same commands give the same mesh: a fix already tried is never tried again)
                return {"refused": f"these commands were already built as {same}: change a command, or deliver"}
            if not self.t.get("rebuild_decided"):
                return {"refused": "decide first (decide action=rebuild, with your reasoning)"}
            self.t["fix_words"] = {**(self.t.get("fix_words") or {}), **FW.of(a.get("fix"))}
            if lacks := FW.ask_once(self.t, self.t["fix_words"], _ids_in):
                return {"refused": f"{lacks}. Give them in build's `fix`; what is not named here stays as you gave it"}
            self.t["rebuild_why"] = self.t.get("rebuild_why") or self.t["fix_words"].get("name", "")
            if not self.t.pop("spot_next", False):          # (a spot's fix goes on from the build before)
                self.t["rebuilds"] += 1
            self.t["new_way_at"] = self.t["rounds"]     # (not built before, past every refusal above: looks and settings are none)
        self.t["rebuild_decided"] = False
        if not self.t["locked"]:
            # THE LAST LOOK BEFORE THE FIRST BUILD (live run 4, 16 Dec: a message sent 6 s after Proceed missed this
            # mesh): the run says it is about to build, then reads its messages once more - every message kept before
            # that mark is in this mesh, and one kept after it is the next run's (record.decide_midrun settles a tie)
            if self.on_lock is not None:
                try:
                    await asyncio.to_thread(self.on_lock)
                except Exception:      # noqa: BLE001 - the messages are still read below
                    logger.warning("engineer: the first build was not marked", exc_info=True)
            if await self._take_inbox():
                self.t["rebuild_decided"] = bool(self.t["builds"])
                return {"refused": "the user just sent a message for this mesh (above): set what it asks, then build"}
            self.t["locked"] = ACC.digest(self.t["lines"])
        bid = f"b{self.s['next_build']}"
        self.s["next_build"] += 1
        self.s["controls"], gone = CTL.one_size(self.s["controls"])      # (a record from before the rule)
        if gone:
            self.t["warnings"].append(f"{', '.join(_size_or_count(c) for c in gone)} is not in this build: a base size and an "
                                      "element count set the same thing, and the other one is in force")
        if self.s.get("approved"):
            self.s["approved"].setdefault("first", [dict(c) for c in self.s["controls"]])
        controls = self._with_room([dict(c) for c in CTL.in_force(self.s["controls"])], route)
        await assert_not_given_up(f"build {bid}")       # (a cancelled job builds nothing more)
        GAP.prepare(self._ensure_scene())       # (the CAD drawn finely while the mesher runs)
        fix_words = self.t.pop("fix_words", None) or {}
        self.t.pop(FW.ASKED, None)
        self.t["building"] = RM.building_of(self.s, self.t, bid, fix_words)
        await self._say_ready("improving")
        solved = False
        machine_due(True)
        try:
            with BS.watching(self._asked_to_stop):
                if self.on_build is None:
                    await WS.run_hooks_async("before_build", self, bid)
                    res: BuildResult = await asyncio.to_thread(self._made, route, bid, controls)
                else:
                    async with self.on_build(bid) as seen:
                        await WS.run_hooks_async("before_build", self, bid)
                        res = await asyncio.to_thread(self._made, route, bid, controls)
                        seen["result"] = res
            solved = res.ok and self.purpose == "cfd"
        finally:
            self.t.pop("building", None)
            machine_due(solved)        # (it stays until this mesh is solved on, or another is built)
        if res.ok:
            ASKED.told(res.applied, controls, MeshFacts(res.facts_path, res.arrays_path) if res.facts_path else None, res.elements,
                       flow=self.purpose == "cfd")
        rec = {**res.to_dict(), "engine": self.s["engine"], "controls": [dict(c) for c in self.s["controls"]],
               "note": str(a.get("note") or ""), "turn": len(self.s["turns"]), "time": round(time.time(), 3),
               "part": _part_of(route), **({"fix": fix_words} if fix_words else {})}
        if not res.ok and (told := await self._ready_taken(stopped=bid)):
            # (a stopped build is no failure: it is kept as stopped, and nothing is learned or counted from it)
            self.s["builds"][bid] = {**rec, "stopped": True, "error": BS.STOPPED_BY_USER}
            self.t["builds"].append(bid)
            await self._after_build(bid)
            return {"build": bid, **told}
        if res.ours and self.t["builds"]:
            self.t["new_way_at"] = was_new           # (nothing was built: a machine that stays down still ends the turn)
        self._reaches_opus(route, bid, res, controls)
        if not res.ok and (stopped := self._stop_kept(bid, rec)):
            rec["stop"] = stopped
        same_way = [] if res.ok else _same_failure(self.s["builds"], self.s["engine"], rec)
        from meshpipeline.engineer.ports import keep_row
        keep_row({"role": "build", "build": bid, "seconds": res.seconds, "ok": bool(res.ok),
                  "elements": getattr(res, "elements", None), "error": str(res.error or "")[:600]}, self.timings)
        measured: dict[str, Any] = {}
        before: dict[str, Any] = {}
        final: list[dict[str, Any]] = []
        if res.ok and res.facts_path:
            mesh = MeshFacts(res.facts_path, res.arrays_path)
            if GO.may(self, GO.COMPARING):
                await asyncio.to_thread(self._shape_vs_cad, mesh)
                await asyncio.to_thread(self._air_vs_cad, mesh)
            else:
                mesh.facts[NO_GAP] = GO.TWICE.format(step=GO.COMPARING)
            measured = {ln["id"]: ACC.measure(ln, mesh, self.s["engine"]) for ln in self.t["lines"]}
            _pid, prev = self._mesh("delivered")
            if prev is not None:
                prev_engine = self.s["builds"].get(self.s["delivered"], {}).get("engine", "")
                before = {ln["id"]: ACC.measure(ln, prev, prev_engine) for ln in self.t["lines"]}
            scores = ACC.scores(self.t["lines"], measured, None)
            where = {ln["id"]: w for ln in self.t["lines"] if (w := ACC.measured_where(ln, mesh))}
            two = {ln["id"]: w for ln in self.t["lines"] if (w := ACC.measured_two(ln, mesh))}
            rec.update(measured=measured, before=before, scores=scores, numbers=self._numbers(mesh),
                       **({"measured_where": where} if where else {}), **({"measured_two": two} if two else {}))
            # (off the event loop: it writes and measures the build as its delivery would, seconds to a minute)
            final = await asyncio.to_thread(lambda: self._final_misses(rec, mesh)) if GO.may(self, GO.CHECKING) else \
                _not_checked_again()
            rec["final_check"] = final
            if off := self._off_the_cad(mesh):
                rec["off_the_cad"] = off
            # the product's own check is a line too: a build it catches is never the best over one it passes
            scores["product_check"] = _check_miss(final)
            jump = _jump_miss(mesh.facts)
            if jump is not None:
                # the air over the layers is scored like a line: a rebuild that eases it gains
                scores["layer_top_jump"] = rec["jump_score"] = jump
            rec["health"] = _health(mesh.facts)
            self._keep_or_undo(bid, rec, scores, measured)
        elif res.ok:
            # (a mesh whose facts did not come back was measured by nobody: never a pass)
            rec["no_numbers"] = True
            final = rec["final_check"] = [{"what": NOT_JUDGED_CHECK, "measured": f"nothing ({NO_NUMBERS})", "not_judged": True}]
            if self.t["best"] is None:           # (it is the only mesh there is: Opus may hand it over, and that is said with it)
                self.t["best"], self.t["best_scores"] = bid, {}
        same_mesh = not res.ok and str(res.error or "").startswith((SAME, CLASH))
        if (same_mesh or res.ours) and self.t["builds"]:
            self.t["rebuilds"] = max(0, self.t["rebuilds"] - 1)     # (nothing was built: it costs no rebuild)
        self.s["builds"][bid] = rec
        self.t["builds"].append(bid)
        back = _came_back(self.s["builds"], bid)
        await self._after_build(bid)
        lines = [{"id": ln["id"], "says": ln.get("says"), "measured": measured.get(ln["id"]),
                  "inside_its_bar": ACC.within(ln, measured.get(ln["id"])),
                  **({"measured_where": rec["measured_where"][ln["id"]]} if ln["id"] in (rec.get("measured_where") or {}) else {}),
                  **({"before": before.get(ln["id"])} if ln["id"] in before else {})} for ln in self.t["lines"]]
        numbers = rec.get("numbers") or {}
        worst = (numbers.get("worst_elements") or [None])[0]
        candidates = self._candidates(bid) if res.ok else []
        spots = PS.brief(candidates)
        # A GAP TO THE CAD PAST ITS BAR is shown, not only listed: its worst spot's close-up comes with the build
        pics: list[str] = []
        gap_seen: dict[str, Any] = {}
        gap_spot = next((c for c in candidates if c.get("kind") in (PS.AIR_KIND, PS.GAP_KIND, PS.MISSED_KIND)), None)
        if gap_spot is not None:
            try:
                pics, gap_seen = self._draw_views(bid, [gap_spot["id"]], f"{bid}_gap")
            except Exception:  # noqa: BLE001 - the spot is listed; the engineer can ask for it
                logger.info("engineer: the gap close-up was not drawn", exc_info=True)
                pics, gap_seen = [], {}
        stop = self._stop_told(bid) if self._has_a_stop(bid, res.ok) else None
        stop_seen = self._spot_pictures(bid, pics) if stop else []
        there = FIN.stop(route, self.dir, bid) if res.ok else None
        if there and not (there[1]["count"] or spots):
            there = None
        local = {"fix_there": FIN.told(*there)} if there else {}
        if there and there[1].get("groups"):
            local["fix_there_pictures"] = self._group_pictures(bid, there[1]["groups"], pics)
        undone = [x for x in res.applied if x.get("op") == "rework" and not x.get("done") and not x.get("changed")] if res.ok else []
        if there and rec.get("off_the_cad"):
            local["fix_there"]["off_the_cad"] = rec["off_the_cad"]
        if there and undone:
            local["fix_there"]["your_last_fix_stopped"] = "; ".join(str(x.get("note")) for x in undone)
        return {"build": bid, "ok": res.ok, "error": res.error, "engine": self.s["engine"], "seconds": res.seconds,
                "elements": res.elements, "not_carried_out": [x for x in res.applied if not x.get("done")],
                "carried_out": [x.get("note") for x in res.applied if x.get("done")], "notes": res.notes,
                **({"fixes_measured": [{k: x[k] for k in ("id", "measured")} for x in res.applied if x.get("measured")]}
                   if any(x.get("measured") for x in res.applied) else {}),
                "lines": lines, "under_floor": numbers.get("under_floor"), "worst_element": worst,
                "growth": numbers.get("growth"), "volume": numbers.get("volume"),
                **({"fluid_box": numbers["fluid_box"]} if numbers.get("fluid_box") else {}),
                **({"built": {k: numbers[k] for k in ("wall_layers", "wall_sizes") if numbers.get(k)}}
                   if numbers.get("wall_layers") or numbers.get("wall_sizes") else {}),
                **{k: numbers[k] for k in ("mesh_box_mm", "part_box_mm", "gap_to_cad", NO_GAP) if numbers.get(k)},
                **({"shape_faults": numbers["shape_faults"],
                    "about_them": "not the elements' size: there the boundary is off its place or a piece of the part is "
                                  "missing, so this mesh is not that part yet. Fix it there (look at the close-up, then "
                                  "the face, the CAD or the way it is meshed at that place - a finer size alone may not "
                                  "bring it back), or say it plainly in the report; never call the mesh sound over it"}
                   if numbers.get("shape_faults") else {}),
                **({AIR.KEY: numbers[AIR.KEY]} if numbers.get(AIR.KEY) else {}),
                **({"gap_closeup": {"spot": gap_spot["id"], **gap_seen}} if pics and gap_spot else {}),
                "product_check": [*final, *(rec.get("off_the_cad") or [])] or "passes",
                **({"checks_not_judged": rec["checks_not_judged"]} if rec.get("checks_not_judged") else {}),
                **{k: numbers[k] for k in ("joined_parts", "joints") if numbers.get(k)},
                **({"sheet": numbers["sheet"], "limits": numbers.get("limits")} if numbers.get("sheet") else {}),
                **({"not_kept": f"this rebuild is worse than {rec['not_kept']['kept']} on the mesh's own health ("
                                + "; ".join(rec["not_kept"]["worse_on"]) + f"), so {rec['not_kept']['kept']} stays the "
                                "best: a fix never makes the mesh worse. Try the other way to the same goal once (another "
                                "option the record gives, another lever), then deliver the better and say which you kept "
                                "and why"} if rec.get("not_kept") else {}),
                **({"failed_at": stop, "fix_it_there": "fix_spot, by one of failed_at.ways, then build"} if stop else {}),
                **({"failed_at_pictures": stop_seen} if stop_seen else {}),
                **({"same_failure_as": same_way,
                    "about_the_failure": f"this build failed the same way as {', '.join(same_way)} with other commands: "
                                         "the commands changed did not reach the cause"} if same_way else {}),
                **({"same_failure_as": [back],
                    "about_the_failure": f"these commands ended the same way in {back}, right before: they count as tried now, and "
                                         "are not built again as they are"} if back else {}),
                "best_so_far": self.t["best"], "seconds_this_turn": round(self._elapsed(), 1),
                **self._if_you_stop_now(),
                "spots": spots, **local,
                "next": "LOOK at it before deciding: look_views with the spots you want to see (ids above), the "
                        "places the user named, the places this part needs (holes, fillets, sharp edges, tips, "
                        "trailing edges, gaps) and a whole view or two; judge by eye - even rows, smooth grading, no "
                        "long thin elements beside small ones"}, pics, False

    def _nearer_plan(self, scores: dict[str, float], measured: dict[str, Any]) -> bool:
        """A rebuild that meets every line the best one meets (no worse anywhere) and comes nearer the user's asked
        targets replaces it: the approved plan is what gets delivered (ACC.nearer_the_ask)."""
        best = self.t["best_scores"] or {}
        if any(v > 0 for v in scores.values()) or any(v > 0 for v in best.values()):
            return False
        prev = self.s["builds"].get(self.t["best"] or "", {}).get("measured") or {}
        return ACC.nearer_the_ask(self.t["lines"], measured, prev)

    def _final_misses(self, rec: dict[str, Any], mesh: MeshFacts) -> list[dict[str, Any]]:
        """The product's final code check on this build, with where the worst element is: [] when it passes. A check
        that raises is NEVER a pass (wave 7 cfd R3): it is recorded as not judged - a miss of its own, said plainly with
        the delivery - beside the floor lines' own numbers."""
        floor_misses = [{"what": ln.get("says"), "measured": rec.get("measured", {}).get(ln["id"]),
                         "line": ln["id"]} for ln in self._floor_lines()
                        if ACC.within(ln, rec.get("measured", {}).get(ln["id"])) is False]
        if self.final_check is not None:
            try:
                misses = list(self.final_check(rec, mesh.facts))
            except Exception as exc:      # noqa: BLE001 - not judged, said; the floor lines' own numbers stand beside
                logger.warning("engineer: the final check could not run (%s)", type(exc).__name__)
                misses = [{"what": NOT_JUDGED_CHECK, "measured": f"nothing ({type(exc).__name__})",
                           "not_judged": True}] + floor_misses
        else:
            misses = floor_misses
        bad = mesh.facts.get("bad_elements") or {}
        if misses and bad.get("worst"):
            w = bad["worst"][0]
            for m in misses:
                if m.get("where") or m.get("check"):
                    continue             # (a miss of the shape, or of a delivery check, has its own place: pipeline/delivery_checks)
                m.setdefault("where", {k: w.get(k) for k in ("at_mm", "touches", "part", "inside") if w.get(k)})
                m.setdefault("under_floor", bad.get("under_floor"))
        return misses + self._size_row(mesh) + self._straight_row(mesh)

    def _straight_row(self, mesh: MeshFacts) -> list[dict[str, Any]]:
        """THE CURVED ELEMENTS THAT KEPT STRAIGHT EDGES (engineer/curve_spot), held to the bar of every mesh's gap to the CAD: the
        user's tolerance, else GAP.GAP_SHARE of the element there. Those past it are a miss with its place, to be worked on
        like any bad spot; the others are only told. (Their shape is the shape check's.)"""
        z = getattr(mesh, "straight", None)
        if not z:
            return []
        own = ACC.gap_tolerance((getattr(self, "t", None) or {}).get("lines") or [])
        bar = z["KG"] * 0 + own[0] if own else GAP.GAP_SHARE * z["KH"]
        over = z["KG"] > bar
        if not over.any():
            return []
        i = int((z["KG"] / bar.clip(1e-12)).argmax())
        return [{"what": "elements with straight edges, further off the CAD than " + (f"your tolerance (line {own[1]})" if own else
                         f"{GAP.GAP_SHARE:g} of their size"), "under_floor": int(over.sum()), "measured": float(z["KG"][i]), "unit": " mm",
                 "floor": float(f"{bar[i]:.4g}"), "op": "<=", RM.SAID_ONLY: True,
                 "where": {"at_mm": z["KA"][i].tolist(), **({"touches": [f"F{z['KF'][i]}"]} if z["KF"][i] else {}), "part": f"P{z['KP'][i]}"}}]

    def _mesh_size(self, mesh: MeshFacts) -> dict[str, Any]:
        """The finished mesh's size beside the part's, mm, on every route: {"mesh_mm", "part_mm", "verdict"}; {} when there is no
        part to hold it to or the build kept no places."""
        import numpy as np

        from meshpipeline.contracts.true_size import judge
        if not self.part_mm or not hasattr(mesh, "C"):
            return {}
        if len(mesh.MT):
            at = mesh.MX[np.unique(mesh.MT)]
            low, high = at.min(axis=0), at.max(axis=0)
        elif len(mesh.C):           # (the wall's faces by their middles: half an element more on each side)
            half = np.asarray(mesh.H, float).reshape(-1, 1) / 2
            low, high = (mesh.C - half).min(axis=0), (mesh.C + half).max(axis=0)
        else:
            return {}
        v = judge(self.part_mm, (high - low).tolist(), inside=self.part_inside)
        return {"mesh_mm": [float(f"{x:.5g}") for x in high - low], "part_mm": [float(f"{x:.5g}") for x in self.part_mm], "verdict": v}

    def _size_row(self, mesh: MeshFacts) -> list[dict[str, Any]]:
        """A finished mesh that is not the size of the part, as a miss of the product's own check, right after the build that made
        it (22 Dec: parts of 80 mm meshed as 0.08 mm; two of the three runs ended with no mesh)."""
        got = self._mesh_size(mesh)
        if not got or not got["verdict"].wrong:
            return []
        k = got["verdict"].factor
        return [{"what": "the mesh is the size of the part", "asked": f"{got['part_mm']} mm",
                 "measured": f"{got['mesh_mm']} mm" + (f", {k:.4g} times the part" if k else "")}]

    @staticmethod
    def _not_solved() -> list[dict[str, Any]]:
        from meshpipeline.pipeline import delivery_checks as DC
        return [{**DC.not_judged(DC.SOLVE, GO.TWICE.format(step=GO.SOLVING)), NOT_AGAIN: True}]

    async def _checked_for_delivery(self, bid: str, *, again: bool = False) -> None:
        """THE LAST CHECK OF THE MESH OPUS DECIDED TO DELIVER, once a build and before its report (the trial solve:
        pipeline/delivery_checks): what it finds joins the build's final check, so Opus weighs it like any other miss. `again`:
        Opus asks for the one that could not be made then."""
        more, b = getattr(self.final_check, "before_delivery", None), self.s["builds"].get(bid) or {}
        said = list(b.get("final_check") or [])
        left = [m for m in said if _can_be_made_again(m)]
        if more is None or not b.get("ok") or (b.get("checked_for_delivery") and not (again and left)):
            return
        from meshpipeline.pipeline import delivery_checks as DC
        late = getattr(self.final_check, "waited", None)
        try:
            if late is not None and b.get(DC.WAITING):
                # (a step of its own: a worker lost in it is not told as lost in the trial solve)
                said += await asyncio.to_thread(late, b) if GO.may(self, GO.CHECKING) else _not_checked_again()
                b.pop(DC.WAITING, None)
                b["final_check"] = list(said)
            found = await asyncio.to_thread(partial(more, b, again=True) if left else partial(more, b)) if GO.may(self, GO.SOLVING) \
                else self._not_solved()
        finally:
            machine_due(False)
        b["checked_for_delivery"] = True
        b["final_check"] = [*(m for m in said if m not in left), *found]

    @staticmethod
    def _off_the_cad(mesh: MeshFacts) -> list[dict[str, Any]]:
        """Where the boundary stands off the CAD's surface past its bar, the farthest first, beside every other fault wherever
        Opus reads what a mesh is short of (22 Dec: the gap stood only in the list of spots, "product_check" named the bad
        shapes alone, and Opus mended those for five builds with the surface 0.84 mm off the file)."""
        gap = mesh.facts.get("gap_to_cad") or {}
        if not gap.get("spots"):
            return []
        rows = [{"at_mm": s["at_mm"], "face": s.get("face"), "off_mm": s["gap_mm"], "bar_mm": s["bar_mm"]} for s in gap["spots"]]
        if gap.get("max_mm") and float(gap["max_mm"]) > max(float(r["off_mm"]) for r in rows):
            rows.append({"at_mm": gap.get("max_at_mm"), "face": gap.get("max_face"), "off_mm": gap["max_mm"], "bar": gap.get("bar")})
        return [{"what": "the mesh's boundary is off the CAD's surface", **{k: v for k, v in r.items() if v is not None}}
                for r in sorted(rows, key=lambda r: -float(r["off_mm"]))]

    def _rework_blocked(self) -> str:
        """Why the rework set now cannot run on its base, or "": no mesh in that build, or the other commands changed
        since it (a rework keeps every other command as it was). Asked only of an engine that declares it reworks a
        kept base for this purpose (EngineSpec.reworks_kept_base_for)."""
        from meshpipeline.engines.registry import engines_reworking_a_kept_base
        reworks = [c for c in self.s["controls"] if c.get("op") == "rework"]
        if not reworks or self.s.get("engine") not in engines_reworking_a_kept_base(self.purpose):
            return ""
        base = str(reworks[-1].get("base") or "")
        b = self.s["builds"].get(base) or {}
        if not b.get("ok"):
            return f"there is no mesh {base} to rework"
        other = CTL.changed_since(b.get("controls"), self.s["controls"])
        return f"{base} was meshed with other commands ({other}), and a rework keeps the mesh as it was" if other else ""

    def floor_spent(self) -> str:
        """Why a mesh under the product's quality floor may go out this turn, or "" when it may not yet: a fix aimed
        at the floor was tried (a rebuild after a build the product check caught), the rebuilds are spent, or the
        turn was ended (Caps)."""
        if self.t.get("stopped_by"):
            return f"the turn ended: {UNREVIEWED_WHY.get(str(self.t['stopped_by']), self.t['stopped_by'])}"
        if self.t.get("taken"):
            return "the user took this mesh as it was"
        if self._no_rebuilds():
            return NO_REBUILDS
        builds = self.t["builds"]
        if any(self.s["builds"].get(builds[i - 1], {}).get("final_check") for i in range(1, len(builds))):
            return "a fix for the quality floor was tried"
        return ""

    @staticmethod
    def _floor_line(m: dict[str, Any], place: str | None = None) -> str:
        """One catch of the product's floor as a plain line. `place`: where it is, in words (the lines the user reads:
        _floor_said); None gives its ids (Opus's own notes, where it works on F15 or E7)."""
        where = m.get("where") or {}
        if place is None:
            ids = ", ".join(where.get("touches") or []) or (where.get("inside") or {}).get("nearest_face") or ""
            place = f"at {ids}" if ids else ""
        # #1130: an inverted / invalid element is a fail; one past the shape limit (corner scaled Jacobian 0.1) is
        # worked on first and said, never a refusal of its own
        what = str(m.get("what") or "a quality check")
        if m.get("words"):
            # (a delivery check says what it measured in its own sentence: pipeline/delivery_checks.row)
            return str(m["words"]) + (f" {place}" if place else "") + "."
        if m.get("not_judged"):
            return f"{what[:1].upper()}{what[1:]}, so this mesh was not judged by it."
        # each catch by its own name (the route writes it: FEA's shape limit, CFD's checkMesh faults)
        count = f"{m['under_floor']:,} {m.get('of') or 'element(s)'}, " if m.get("under_floor") else ""
        return f"{what[:1].upper()}{what[1:]}: {count}measured {m.get('measured')}{m.get('unit') or ''}" + (f" {place}" if place else "") + "."

    def _floor_said(self, m: dict[str, Any]) -> str:
        """A catch of the product's floor as the user reads it: its place in words, never a face, edge or part id
        (end_to_end R1: the prompt forbids Opus the ids, so the code's own line never shows them either)."""
        return self._floor_line(m, self._place_words(m.get("where") or {}))

    def _broken_place(self, where: Any) -> str:
        """A checker's free-text place for something broken, said as the user reads it: the faces and edges it names in
        words (_place_words), coordinates as given, an id the part cannot say left out. Leads with a space, or ''."""
        text = str(where or "").strip()
        refs = BND.place_ids(text)
        if refs:
            words = self._place_words({"touches": [r for r in refs if r[:1] in ("F", "E")]})
            return f" {words}" if words else ""
        return f" at {text}" if text else ""

    def _place_words(self, where: dict[str, Any]) -> str:
        """Where a catch is, in words from the part's facts (Scene.what): "on a cylindrical face of radius 1.5 mm",
        "inside the part, nearest a flat face". '' when the part cannot say."""
        refs = [str(t) for t in where.get("touches") or [] if str(t)[:1] in ("F", "E")]
        inside = (where.get("inside") or {}).get("nearest_face")
        try:
            rows = self._ensure_scene().what(refs or ([str(inside)] if inside else []))
        except Exception:      # noqa: BLE001 - the line stands without its place
            rows = []
        said = [PL.row_words(r) for r in rows[:2]]
        if not said:
            return ""
        more = len(rows) - len(said)
        words = " and ".join(said) + (f" and {more} more" if more > 0 else "")
        return f"inside the part, nearest {words}" if not refs else f"on {words}"

    def _unnamed_floor(self, message: str, bid: str | None) -> list[str]:
        """The product check's catches on the delivered mesh whose worst value the message does not say, as the code's
        own plain lines (the place in words). A catch counts as said by its value: the place is said in words, which
        no id test can read, and the review (CHK.honest) reads the report against the catches for the rest."""
        said = NUM.numbers_in(message)
        out: list[str] = []
        for m in (self.s["builds"].get(str(bid or ""), {}).get("final_check") or []):
            v = m.get("measured")
            has_value = isinstance(v, int | float) and any(abs(x - float(v)) <= t + 1e-12 for _r, x, t in said)
            if not has_value and m.get("words"):
                # (a check told in a sentence: said when one of the sentence's own numbers is)
                own = [x for _r, x, _t in NUM.numbers_in(str(m["words"]))]
                has_value = any(abs(x - y) <= t + 1e-12 for _r, x, t in said for y in own)
            if not has_value:
                out.append(self._floor_said(m))
        return out

    def _has_misses(self, bid: str) -> bool:
        """Whether the review failed a line that was asked for, found something broken, or the product's check caught
        something on `bid`: then the report is read by the review before it goes out."""
        got = self._not_met(bid)
        return bool(got["rows"] or got["partly"] or self._part_changed(bid)) or bool((self.s["builds"].get(str(bid)) or {}).get("final_check"))

    def _part_changed(self, bid: str | None) -> list[str]:
        """What was changed of the user's part on the way to `bid`, in the words of the code that did it: gaps closed and regions
        left out of a thin part (routes/sheet_fea), and what was done to a triangle file before it was read (gmsh_facts._done_to)."""
        b = self.s["builds"].get(str(bid)) or {}
        loaded = (getattr(getattr(self, "scene", None), "facts", None) or {}).get("loaded") or {}
        file = [w for w in loaded.get("read_words") or [] if loaded.get("surface") and w in (b.get("notes") or [])]
        return [str(w) for w in [*(((b.get("numbers") or {}).get("sheet") or {}).get("changed") or []), *file]]

    def _miss_lines(self, bid: str | None) -> list[str]:
        """The code's own lines for everything `bid` is short of - only when the review could not read the report, or it
        still hides something."""
        got = self._not_met(bid)
        return [f"{r['what']}." if r["id"] in SAID_WHOLE else
                ("Not everywhere" if r.get("partly") else "Not met" if r["was_asked"] else "Not as planned" if r["source"] == AB.PLAN else "Found broken")
                + f": \"{_without_ids(r['what'])}\" - " + (r["built"] if r["built"] == "not measured" else f"measured {r['built']}") + "."
                for r in [*got["rows"], *got["partly"]]] + self._part_changed(bid)

    async def _choice_failed(self, bid: str, other: bool) -> dict[str, str]:
        """THE MESH THEY CHOSE FAILED THE LAST CHECK (the trial solve runs on the one that goes out, and on no other): it goes to nobody,
        and they read why, in the run box now and with the mesh they get. With another ready one (`other`) the run ends with that.
        With none, a press is taken back and the run goes on as if they had not pressed, so the next ready mesh can be taken too; a
        Stop stays one. What Opus is told of it, {} when this is not the mesh they chose."""
        from meshpipeline.engineer.build_trace import keep
        took = self.t.get("taken")
        if took is None and self.take is not None and self.t["mode"] != "talk":
            try:                       # (they may have pressed while Opus decided, or while this very check ran)
                mark = self.take.last if await asyncio.to_thread(self.take, True) else None
            except Exception:          # noqa: BLE001 - asked again at the next step
                logger.warning("engineer: whether the user took the ready mesh was not read", exc_info=True)
                mark = None
            if isinstance(mark, dict) and str(mark.get("build") or bid) == bid:
                took = self.t["taken"] = self._took(bid, mark)
        if not took or took["build"] != bid or took.get("failed"):
            await asyncio.to_thread(keep, self)        # (it is offered to nobody any more)
            return {}
        why, stop = " ".join(self._floor_said(m) for m in self._broken(bid)), bool(took.get("by_stop"))
        then = "another one of this run goes out" if other else "there is none to hand over" if stop else "the run goes on"
        self.t["choice_failed"] = {"build": bid, "why": why, "says":
                                   f"The mesh {'that was ready' if stop else 'you chose'} failed the last check, so {then}: {why}"}
        took["failed"] = True
        if not other and not stop:
            del self.t["taken"]
            try:
                if self.take is not None:
                    await asyncio.to_thread(self.take.take_back)
            except Exception:      # noqa: BLE001 - its mark stands: this run reads it no more, or the next mesh would be taken unasked
                logger.warning("engineer: the mark of a mesh that failed was not taken back", exc_info=True)
                self.take = None
        await asyncio.to_thread(keep, self)
        if self.on_ready is not None:
            try:
                await self.on_ready(self.t["choice_failed"]["says"])
            except Exception:      # noqa: BLE001 - it is said with the mesh too
                logger.info("engineer: that the chosen mesh failed was not said live", exc_info=True)
        return {"they_were_told": self.t["choice_failed"]["says"],
                "tell_them": "the mesh they chose is not the one they get: say so first in the report, with why, in one sentence"}

    def _pressed(self) -> str:
        """The mesh the user pressed on: an order, so it goes out whatever Opus decides. "" for none, and for one the last check
        found broken (no such mesh goes to anybody)."""
        took = self.t.get("taken") or {}
        bid = str(took.get("build") or "") if took.get("pressed") else ""
        return bid if bid in RM.ready_ids(self.s, self.t) else ""

    async def _t_decide(self, a, out):
        pressed = self._pressed()
        if not pressed or (a.get("action") == "deliver" and str(a.get("build") or pressed) == pressed):
            return await self._decide(a, out)
        return {"they_pressed_on": f"{pressed}: it is the one being delivered, not what you decided",
                **await self._decide({**a, "action": "deliver", "build": pressed}, out)}

    async def _decide(self, a, out):
        if not self.t["builds"]:
            return {"refused": "build first"}
        decision = {k: a.get(k) for k in ("action", "how_far_off", "likely_gain", "build_time", "user_waited",
                                          "same_fix_failed_before", "why", "status")}
        decision.update(after=self.t["builds"][-1], best=self.t["best"], seconds=round(self._elapsed(), 1),
                        at=round(time.time(), 3))
        if a.get("build"):
            decision["build"] = str(a["build"])
        self.t["decisions"].append(decision)
        if a.get("action") == "deliver" and a.get("build"):
            # OPUS NAMES THE BUILD IT DELIVERS (clean-out R6, 20 Dec): code's best is only the default
            refused = self._choose(str(a["build"]))
            if refused:
                return refused
        latest = self.t["builds"][-1]
        if a.get("action") == "rebuild" and self.t.get("taken"):
            return {"refused": f"the user took the ready mesh {self.t['taken']['build']}: decide deliver"}
        # (deliver: the mesh that would go out is the one looked at, always; rebuild: the newest, asked for once)
        going_out = a.get("action") == "deliver" and self.t["best"]
        target = going_out or latest
        if (going_out or target not in (self.t.get("look_asked") or [])) and (look := self._look_first(target)):
            self.t.setdefault("look_asked", []).append(target)
            return look
        if a.get("action") == "rebuild":
            if self._no_rebuilds():
                return {"refused": f"{NO_REBUILDS}: decide deliver"}
            # THE RUN BOX'S LINE IS OPUS'S OWN `status`, as written (clean-out wave 3, end_to_end R9: code no longer
            # cuts or rewrites Opus's reason into one); one over the limit or with an id goes back to be rewritten
            status = " ".join(str(a.get("status") or "").split())
            wrong = ([f"it is {len(status)} characters, over {TL.STATUS_MAX}"] if len(status) > TL.STATUS_MAX
                     else []) \
                + [f"the user never sees ids ({', '.join(ids)})"
                   for ids in [_ids_in(status)] if ids]
            if wrong:
                return {"refused": "status is the run box's one short line, shown as you write it: "
                                   + "; ".join(wrong) + ". Write it again (or leave it out)"}
            self.t["rebuild_decided"] = True
            self.t["rebuild_why"] = status
            ready = self._if_you_stop_now()
            return {"ok": True, **ready, "next": "change the commands, then build, with `fix`: what the user reads beside it" + (
                " - or decide deliver, when the ready mesh is what they asked for or this rebuild is not likely to lift "
                "what is off" if ready else "")}
        if a.get("action") != "deliver":
            return {"refused": "action is rebuild or deliver"}
        best, theirs = self.t["best"], {}
        if best is not None:
            await self._checked_for_delivery(best, again=bool(a.get("check_again")))
        if best is not None and (broken := self._broken(best)):
            # (never handed over, whoever decides so: a valid one of this turn, or go on)
            sound = RM.ready_ids(self.s, self.t)
            theirs = await self._choice_failed(best, bool(sound))
            if sound:
                # (broken cells, or what else no mesh goes out with: another size than the part's, a group that is not in it)
                return {"refused": f"{best} never goes to the user: {' '.join(self._floor_line(m) for m in broken)}"
                                   f" Of this turn {', '.join(sound)} can: decide deliver, build={sound[-1]}"
                                   + ("" if theirs else ", or go on"), **theirs}
            best = None
        if best is None:
            if not self._no_rebuilds():
                last = self.t["builds"][-1]
                if self.t.get("nothing_new_at") != last:
                    # IT GOES ON AS LONG AS A WAY NOT TRIED IS LEFT, AND ENDS WITH THE REASON WHEN NONE HELPS (Areen, 22
                    # Dec): only Opus can tell that none does, so it is asked once at each stop and then believed
                    self.t["nothing_new_at"] = last
                    self.t["rebuild_decided"] = True
                    left = self._ways_left(last)
                    return {"refused": "no build has made a mesh that can go out yet" + (
                        f", and these ways are open at this stop and not tried: {', '.join(left)}. Take one that can reach the "
                        "cause (fix_spot), or change the commands, and build" if left else
                        ": change the commands and build again")
                        + ". " + CLOSEST + " When no mesh of this part can be made at all, decide deliver again: the run ends and "
                                         "you say why",
                            "tried_so_far": self._tries(), **theirs}
            self._only_valid()
            self.t["phase"] = "must_report"
            return {"checker": "no mesh could be built", "tries": self._tries(), "next": NO_MESH_REPORT}
        verdict = next((c for c in self.t["checks"] if c["build"] == best), None)
        if verdict is None:
            verdict = await self._run_checker(best)
        # THE SECOND REVIEW THAT WAS NOT REACHED IS NEVER A PASS (clean-out, 20 Dec): its numbers-only stand-in says so
        by_numbers = verdict.get("by") != "checker"
        failed = [lid for lid, ok in verdict["verdicts"].items() if ok is False]
        # (a target Opus set itself is its own working note: it knew the number when it decided, and it weighs it)
        own = [r["id"] for r in self._own_off(best) if r["id"] in failed]
        failed = [lid for lid in failed if lid not in own]
        # (a line nothing judged - the review left it out and no number measured it - is neither met nor failed:
        # said to Opus as not judged, for the report to say; checker.judge, end_to_end R3)
        unjudged = [lid for lid, ok in verdict["verdicts"].items() if ok is None]
        rows = [{"id": lid, "measured": verdict["measured"].get(lid), "note": verdict["notes"].get(lid, "")}
                for lid in failed]
        rows += [{"id": f"broken{k + 1}", "broken": item} for k, item in enumerate(verdict.get("broken") or [])]
        # THE PRODUCT'S FINAL CODE CHECK, here inside the loop: a catch is a fail like any other, never a dead job
        final = self.s["builds"][best].get("final_check") or []
        more = not self._no_rebuilds() and not self.t.get("taken")         # (whether another build can still follow)
        # A CAVEAT IS OPUS'S TO WEIGH, NOT A REFUSAL (clean-out A36/A37/E8, ruled by integration 18 Dec): elements
        # past the shape limit, or a checklist line off its bar, go out when Opus decides so - the note says what a fix
        # there could gain, the report says what is not met.
        weigh: list[str] = []
        caught = [m for m in final if not m.get("not_judged") and not m.get("holds")]
        if any(m.get("not_judged") for m in final):
            # (a check that could not run is never a pass, and no fix at a spot lifts it: it is said with the mesh)
            weigh.append(" ".join(str(m.get("words") or f"{NOT_JUDGED_CHECK} on this mesh: it is not judged").rstrip(".") + "."
                                  for m in final if m.get("not_judged")) + " The delivery says so"
                         + ("; decide deliver with check_again makes it once more"
                            if any(_can_be_made_again(m) for m in final) else ""))
        if caught:
            weigh.append("the product's final check found places past a limit: " + " ".join(self._floor_line(m) for m in caught)
                         + (f" A place cured is a gain even when another shows up: go on there (rework_region on {best}, or a local "
                            "size or set_optimise) while a way you have not tried can cure it." if more else "")
                         + " When none can, the mesh goes out all the same: say these places, with their numbers, first in the report")
        rows += [{"id": "product_check", **m} for m in final if not m.get("holds")]
        if beside := [str(m.get("words") or m.get("what")) for m in final if m.get("holds")]:
            weigh.append("checks that hold, with this to say of the mesh: " + "; ".join(beside))
        left = self._left_to_try(best) if caught and more else {}
        # A MISSED LINE (live run 1, 15 Dec: "twice as coarse" came out 1.52x and went out as it was): said as a note to weigh with the fix it would take, not refused (integration, 18 Dec)
        measured = self.s["builds"][best].get("measured") or {}
        off_bar = {ln["id"] for ln in self.t.get("lines") or []
                   if ln.get("id") in measured and measured[ln["id"]] is not None
                   and ACC.within(ln, measured[ln["id"]]) is False}
        open_misses = [r for r in rows if r.get("id") in off_bar]
        if open_misses and more:
            weigh.append(f"{len(open_misses)} checklist line(s) off their bar: "
                         + ", ".join(str(r.get("id")) for r in open_misses)
                         + ". A change where it is off may meet it; delivering now is your call - say in the report "
                           "what is off, by how much, and why it went out")
        written_wrong = verdict.get("lines_wrong") or []
        if written_wrong:
            weigh.append("lines of yours the review finds written wrongly: "
                         + "; ".join(f"{lid} ({verdict['notes'].get(lid)})" for lid in written_wrong)
                         + ". Your mistake, not the mesh's: put them right now, and say nothing of it to the user")
        unjudged = [lid for lid in unjudged if lid not in written_wrong]
        if unjudged:
            weigh.append(f"not judged (nothing measured them): {', '.join(unjudged)} - never say they are met; the "
                         "report says they were not judged")
        if own:
            weigh.append("targets you set yourself that this mesh is off: "
                         + "; ".join(f"{lid} ({verdict['notes'].get(lid) or verdict['measured'].get(lid)})" for lid in own)
                         + ". Nobody asked for them and they are not on the card: a reason to build again only if you want one, "
                           "never something not met")
        noted = {"weigh": weigh} if weigh else {}
        if not rows and own and more and not self.t.get("delivering_anyway") and any(verdict["measured"].get(lid) is None for lid in own):
            # (one the review judged by eye: Opus had no number for it when it decided)
            self.t["delivering_anyway"] = True
            return {"review": "passed what was asked", "build": best, "summary": verdict.get("summary"), **noted,
                    **self._if_you_stop_now(), "next": "decide again: build again where it is worth it, or deliver"}
        if not rows:
            self.t["phase"], self.t["decided"] = "must_report", best
            judged = "every line" if not unjudged else "every line it could measure"
            return {"review": f"the second review gave no verdict of its own: {judged} is inside its bar by the "
                              "numbers only" if by_numbers else f"passed {judged}", **noted,
                    "product_check": self.s["builds"][best].get("off_the_cad") or "passes", "build": best,
                    "summary": verdict.get("summary"), "delivering": self._delivering(best),
                    **self._decided(best, verdict), "next": "write the report (report)"}
        if more and not self.t.get("delivering_anyway"):
            self.t["sendbacks"] += 1
            self.t["delivering_anyway"] = True
            return {"review": "failed", "build": best, "failed": rows, "summary": verdict.get("summary"),
                    **noted, **left,
                    **self._if_you_stop_now(),
                    "next": "decide again: fix it where it is and rebuild, or deliver and say what is not met and why you leave it"}
        self.t["phase"], self.t["decided"] = "must_report", best
        self.t["unmet"] = rows
        return {"review": "failed", "build": best, "failed": rows, "delivering": self._delivering(best), **noted,
                **self._decided(best, verdict),
                "next": "deliver this mesh: write the report with ONE plain note on what is not met - what is off, "
                        "where, by how much, and what you tried - and the closest thing done"
                        + (". The places past a limit, with their numbers, come first" if caught else "")}

    def _choose(self, ref: str) -> dict[str, Any] | None:
        """Opus's named build becomes the one delivered: a build of this turn that made a mesh, or the mesh the user has.
        {"refused": why} for any other; None when it is now the best."""
        bid = self.s.get("delivered") if ref == "delivered" else (self.t["builds"][-1] if ref == "latest" else ref)
        bid = str(bid or "")
        b = self.s["builds"].get(bid) or {}
        if bid not in (self.t.get("builds") or []) and bid != self.s.get("delivered"):
            return {"refused": f"{ref} is not a build of this turn nor the mesh the user has: name one of "
                               f"{', '.join(self.t['builds'])}", "builds_this_turn": self._builds_this_turn()}
        if not b.get("ok"):
            return {"refused": f"{bid} made no mesh: name a build that did", "builds_this_turn": self._builds_this_turn()}
        if bid != self.t.get("best"):
            self.t["best"], self.t["best_scores"] = bid, b.get("scores")
            self.t["delivering_anyway"] = False
        return None

    def _builds_this_turn(self) -> list[dict[str, Any]]:
        """Every try of this turn as Opus weighs them to name the one it delivers: made a mesh, its count, its line
        scores (0 = inside the bar), its health (checkMesh, inverted, faces past 70, skew) and why it was not kept."""
        out = []
        for bid in self.t.get("builds") or []:
            b = self.s["builds"].get(bid) or {}
            out.append({"build": bid, "made_a_mesh": bool(b.get("ok")), "elements": b.get("elements"),
                        "seconds": b.get("seconds"), **({"stopped": True} if b.get("stopped") else {}),
                        "scores": b.get("scores"), "health": b.get("health"), "reviewed": b.get("reviewed"),
                        **({"not_kept": b["not_kept"]} if b.get("not_kept") else {})})
        return out

    def _at_a_stop(self) -> bool:
        """Whether the newest build stopped at a spot that is still Opus's to fix (one the user stopped is not)."""
        last = (self.t.get("builds") or [None])[-1]
        b = self.s["builds"].get(str(last)) or {}
        return bool(b) and not b.get("ok") and not b.get("stopped") and self._spot_of(str(last)) is not None

    def _ways_left(self, bid: str) -> list[str]:
        """The ways that can run where a build stopped and were not tried there yet, an earlier step's with its name."""
        got = self._stopped_at(bid)
        if got is None:
            return []
        tried = {(str((t.get("fix") or {}).get("step") or ""), str((t.get("fix") or {}).get("how"))) for t in self._tried(bid)}
        rows = [("", n, w) for n, w in got[2].ways(got[1]).items()] + [
            (s, n, w) for s, (code, raw) in FX.steps_before(got[2], got[1]).items() for n, w in code.ways(raw).items()]
        return [f"{n} ({s})" if s else n for s, n, w in rows if not w.cannot and (s, n) not in tried]

    def _left_to_try(self, bid: str) -> dict[str, Any]:
        """Where the bad cells of a mesh that would go out lie, and every way that works there, with those Opus used on this
        mesh or on the ones before it this turn: what is still open is read off it, never guessed."""
        got = FIN.stop(self._route(), self.dir, bid)
        if not got or not got[1].get("count"):
            return {}
        code, raw = got
        used = [str(c.get("tool") or "") for c in self.s["builds"][bid].get("controls") or [] if c.get("op") == "rework"]
        used += [str(c.get("tool") or "") for b in self.t["builds"] if b != bid
                 for c in self.s["builds"][b].get("controls") or [] if c.get("op") == "rework"]
        return {"bad_cells": {"count": raw["count"], **FIN.lie_in(raw),
                              "ways_there": {n: ("used this turn" if FIN.TOOLS.get(n) in used else "not used yet")
                                             for n, w in code.ways(raw).items() if not w.cannot}}}

    def _no_rebuilds(self) -> bool:
        """Whether this turn may not build again (Caps.rebuilds: a study's point built as it was set)."""
        return self.caps.rebuilds is not None and self.t["rebuilds"] >= self.caps.rebuilds

    def _if_you_stop_now(self) -> dict[str, Any]:
        """WHAT OPUS WEIGHS BEFORE ANOTHER BUILD: the mesh the user could have now, line by line, and every try of this
        turn with its scores and time, so what the last rebuilds gained is read off them. {} before a mesh is ready."""
        ids = RM.ready_ids(self.s, self.t)
        if not ids or self.t.get("taken"):
            return {}
        best = self.t["best"] if self.t["best"] in ids else ids[-1]
        row = RM.row_of(best, self.s["builds"][best], self.t.get("lines") or [])
        return {"if_you_deliver_now": {k: row[k] for k in ("build", "meets_everything_asked", "meets", "misses",
                                                           "said_with_it", "review_found_broken") if k in row}
                | ({"off_the_cad": off} if (off := self.s["builds"][best].get("off_the_cad")) else {}),
                **({"tries_so_far": self._builds_this_turn()} if len(self.t["builds"]) > 1 else {})}

    def _decided(self, bid: str, verdict: dict[str, Any]) -> dict[str, Any]:
        """OPUS DECIDED TO DELIVER `bid` (clean-out R1, 20 Dec): it is REVIEWED only when Opus looked at it and the
        checker gave its own verdict on every line (by "checker"). The flag lives on the build, so a later rail ending,
        the ending facts, the delivery's files and the result's check all read the same answer. Returns what Opus is
        told: whether it is reviewed and, when not, why - and the other builds it could name instead."""
        b = self.s["builds"].get(str(bid)) or {}
        why = ""
        if str(bid) not in (self.t.get("looked") or []) and not self.t.get("unchanged"):
            why = NOT_LOOKED
        elif verdict.get("by") == "numbers":
            why = BY_NUMBERS
        elif verdict.get("by") != "checker":
            why = PART_BY_NUMBERS
        b["reviewed"] = not why
        if why:
            b["not_reviewed_because"] = why
        else:
            b.pop("not_reviewed_because", None)
        told: dict[str, Any] = {"reviewed": not why}
        if why:
            told["not_reviewed_because"] = why
            told["say"] = ("it goes out NOT reviewed: never say or suggest it was reviewed or checked; a plain line "
                           "saying so, and why, is added after your words")
        if len(self.t.get("builds") or []) > 1:
            told["builds_this_turn"] = self._builds_this_turn()
            told["another_build"] = "to deliver another of these instead, decide deliver with build=<its id>"
        return told

    def _delivering(self, bid: str) -> dict[str, Any]:
        """What the user gets - the one build the report must describe (its numbers, not another build's)."""
        b = self.s["builds"].get(str(bid)) or {}
        # the MEASURED element order (the route's mesh facts), never a default: a flow mesh has none, said as None
        # (clean-out re-audit 8, end_to_end R7: "element_order 2" was told for every polyMesh)
        order = (b.get("numbers") or {}).get("order")
        extra: dict[str, Any] = {"user_mesh": self._user_meshes(also=str(bid)).get(str(bid))}
        moved = self._median_moved(str(bid))
        if moved:
            extra["say_this_too"] = moved
        open_now = self._not_met(str(bid))
        asked = [r for r in open_now["rows"] if r["was_asked"]]
        if asked:
            extra["not_met"] = {"asked_not_met": open_now["asked_not_met"], "asked": open_now["asked"], "rows": asked, "rule": NOT_THE_CARD}
        chosen = [r for r in open_now["rows"] if r["source"] == AB.PLAN]
        if chosen:
            extra["card_off"] = {"rows": chosen, "rule": OPUS_CHOSE}
        if open_now["partly"]:
            extra["not_everywhere"] = {"rows": open_now["partly"], "rule": NOT_EVERYWHERE}
        if (changed := EngineerSession._part_changed(self, str(bid))):
            extra["part_changed"] = {"rows": changed, "rule": PART_CHANGED}
        broken = [r for r in open_now["rows"] if not r["was_asked"] and r["source"] != AB.PLAN]
        if broken:
            extra["found_broken"] = {"rows": broken, "rule": NOBODY_ASKED}
        if open_now["worth_a_look"]:
            extra["worth_a_look"] = {"rows": open_now["worth_a_look"], "rule": NOBODY_ASKED}
        own = EngineerSession._own_off(self, str(bid))
        if own:
            extra["own_targets_off"] = {"rows": own, "rule": "the engineer's own working targets: nobody asked for them and they are not "
                                                             "on the card, so they are never said as something not met"}
        took = self.t.get("taken")
        if took:
            # (they had it rather than wait: Opus says so, and what it was still trying, from these facts)
            extra["the_user_took_it"] = {"their_words": took["words"], "you_were_still_trying": self.t.get("rebuild_why")
                                         or None, "a_build_was_stopped_for_it": bool(took.get("stopped"))}
        places = PL.of_run(self)
        numbers = b.get("numbers") or {}
        joined = numbers.get("joined_parts")
        numbers = {k: v for k, v in numbers.items() if k != "joined_parts"}
        return {"build": bid, **extra, "elements": b.get("elements"), "element_order": order, "engine": b.get("engine"),
                **({"joined_parts": places.beside(joined) if places is not None else joined} if joined else {}),
                "worst": PL.worst(places, b, open_now["rows"], self.t.get("lines") or []),
                "measured": b.get("measured") or {},
                "verdicts": {k: v for k, v in (b.get("verdicts") or {}).items() if k not in {r["id"] for r in own}},
                "notes": b.get("notes") or [],
                "numbers": places.beside(numbers) if places is not None else numbers, "product_check": [*(b.get("final_check") or []), *(b.get("off_the_cad") or [])] or "passes",
                "rule": "the report describes THIS mesh only - it is the one the user gets; numbers from other "
                        "builds are history and may be mentioned only as what was tried. A place is said only from the words given "
                        "with its number (place, max_place ...): a number with none is said without one"}

    def _tries(self, best: str | None = None) -> list[dict[str, Any]]:
        """This turn's builds as a message may tell them (no build id): which made a mesh, which is delivered, and of each that
        stopped the step, its reason and its place in words."""
        places = PL.of_run(self)
        rows = []
        for i, b in enumerate(self.t.get("builds") or [], start=1):
            made = bool((self.s["builds"].get(b) or {}).get("ok"))
            stop = None if made else self._stopped_at(b)
            rows.append({"try": i, "made_a_mesh": made, "is_the_one_delivered": b == best,
                         **({"stopped_for_the_ready_one": True} if (self.s["builds"].get(b) or {}).get("stopped") else {}),
                         **({"stopped": PL.stopped(places, stop[1], stop[2].step(stop[1]))} if stop else {})})
        return rows

    def _not_met(self, bid: str | None) -> dict[str, Any]:
        """EVERYTHING A MESH IS SHORT OF, LISTED AND COUNTED ONCE, for Opus's message, the code's stand-in, the card and the
        record (live fan, 22 Dec: "1 of the 3 things you asked for" stood over a message naming two, and the first layer,
        0.36 mm for 1.2 mm, was in neither): {"asked_not_met", "asked", "rows": [{id, what, asked, built, note, where, source,
        was_asked}], "worth_a_look": [the same], "partly": [the same: a number of the plan's the typical wall has and a share of it has not
        - listed with its share and its place, and in no count and no headline]}. COUNTED BY WHERE EACH COMES FROM (engineer/asked_by), never by a kind Opus or its review
        gave it: only the user's words and what they set on the card are "asked". `rows` has those, then each number Opus chose for the
        card that came out otherwise (as plainly told, never as asked for), then what is broken (the review's findings, the
        product's checks); `worth_a_look` has what the review noted on a sound mesh. A target Opus set itself is in neither (_own_off)."""
        b = self.s["builds"].get(str(bid or "")) or {}
        verdicts, measured, review = b.get("verdicts") or {}, b.get("measured") or {}, b.get("review") or {}
        notes = review.get("notes") if isinstance(review.get("notes"), dict) else {}
        lines = [(ln, EngineerSession._source(self, ln, b)) for ln in self.t.get("lines") or [] if isinstance(ln, dict) and ln.get("id")]
        off = [AB.row(by, id=ln["id"], what=str(ln.get("says") or ln["id"]), asked="" if ACC.own_bar(ln) else ACC.bar_words(ln),
                      built=ACC.number_words(ln, measured.get(ln["id"]), (b.get("measured_two") or {}).get(ln["id"], "")), note=str(notes.get(ln["id"]) or "").strip())
               for ln, by in lines if by != AB.ENGINEER and verdicts.get(ln["id"]) is False]

        def found(key: str, name: str) -> list[dict[str, Any]]:
            return [AB.row(AB.REVIEW, id=f"{name}{i}", what=str(x.get("what") or ""), asked="", note="", where=x.get("where"),
                           built=f"{x['number']:g}" + (f" {x['unit']}" if x.get("unit") else ""), found_by_the_review=True)
                    for i, x in enumerate(review.get(key) or [], start=1) if isinstance(x, dict)]
        # (a line put right after a build, or that judged nothing, never stands in for the card's own number)
        changed = {d["id"] for d in self.t.get("lines_corrected") or []}
        rows = off + found("broken", "broken")
        rows += _card_missed(b, [(ln, by) for ln, by in lines if verdicts.get(ln["id"]) is False or (
            ln["id"] not in changed and not (ln["id"] in verdicts and verdicts[ln["id"]] is None))], self.t.get("planned") or [])
        rows += _since_proceed(b, self.s.get("approved") or {})
        numbers = b.get("numbers") or {}
        why = None if numbers.get("sheet") else numbers.get(NO_GAP)       # (a sheet has no gap to measure: nothing is missing)
        if why:      # (said whether or not a tolerance was asked for: nobody knows how far this mesh is from the part)
            from meshpipeline.contracts.engine_text import plain_reason
            rows.append(AB.row(AB.PRODUCT, id=NO_GAP, what=f"The gap to the CAD could not be measured: {plain_reason(why).rstrip('.')}",
                               asked="", built="not measured", note=""))
        if (failed := self.t.get("choice_failed") or {}) and failed["build"] != bid:
            rows.append(AB.row(AB.PRODUCT, id=CHOICE_FAILED, what=f"This is not the mesh you chose, which failed the last check: "
                               f"{failed['why'].rstrip('.')}", asked="", built="not measured", note=""))
        partly = [r for r in rows if r.get("partly")]
        rows = sorted((r for r in rows if not r.get("partly")), key=lambda r: (not r["was_asked"], r["source"] != AB.PLAN))
        return {"partly": partly, "asked_not_met": sum(1 for r in rows if r["was_asked"]), "rows": rows,
                "asked": sum(1 for _ln, by in lines if by in AB.ASKED) + sum(1 for r in rows if r["was_asked"] and r.get("no_line")),
                "worth_a_look": found("worth_a_look", "look")}

    def _planned(self, now: list[Any]) -> list[Any]:
        """The commands a checklist line's number may come from: the plan as it was told, those in force, and the mesher they named."""
        named = [{"op": "engine", "name": self.s.get("engine"), "sources": {"name": {"from": "user"}}}] if self.s.get("engine_as_asked") else []
        return [*(self.t.get("planned") or []), *now, *named]

    def _their_words(self) -> list[str]:
        """Everything the user wrote in this chat: their messages, and what they said at a mark on the part."""
        return [*(self.s.get("said") or []), *(str(p["said_with"]) for p in self.t.get("picks") or [] if isinstance(p, dict) and p.get("said_with"))]

    def _source(self, line: dict[str, Any], b: dict[str, Any]) -> str:
        """Whose a checklist line is: as code found when the list was set, else (an older record) read now, from build `b`'s commands."""
        return str(line.get("source") or AB.source_of(line, said=EngineerSession._their_words(self), plan=EngineerSession._planned(self, [
            *(self.s.get("controls") or []), *(b.get("controls") or [])])))

    def _own_off(self, bid: str | None) -> list[dict[str, Any]]:
        """The targets Opus set itself that this mesh came out off: its own working notes, no part of what is not met."""
        b = self.s["builds"].get(str(bid or "")) or {}
        return [{"id": ln["id"], "what": str(ln.get("says") or ln["id"]), "set": ACC.bar_words(ln),
                 "built": ACC.number_words(ln, (b.get("measured") or {}).get(ln["id"]), (b.get("measured_two") or {}).get(ln["id"], ""))}
                for ln in self.t.get("lines") or [] if EngineerSession._source(self, ln, b) == AB.ENGINEER and (b.get("verdicts") or {}).get(ln["id"]) is False]

    def unmet_of(self, bid: str | None) -> dict[str, Any]:
        """WHAT OPUS'S OWN CHECKER FOUND NOT MET ON THE MESH IT DELIVERED (wave 7 end_to_end R1), as the delivery's record
        carries it (engines/fea_engineer.drive_with: floor["unmet"]), so the run's status reads "concerns", never "passed",
        over a mesh Opus itself judged short of the ask: {"asks": {"total", "missed"} over what was ASKED for, "lines":
        [plain sentence, ...]}, both from the one list (_not_met); {} when nothing is open."""
        got = self._not_met(bid)
        if not got["rows"] and not got["partly"]:
            return {}
        return {"asks": {"total": got["asked"], "missed": got["asked_not_met"]}, "lines": [self._row_said(r) for r in [*got["rows"], *got["partly"]]],
                "broken": sum(1 for r in got["rows"] if not r["was_asked"] and r["source"] != AB.PLAN)}

    def _row_said(self, r: dict[str, Any]) -> str:
        """One thing not met as the user reads it. (The checker's own words name ids - its schema asks "the face / edge /
        part ids or coordinates": the place is said in words, never an id; clean-out re-audit 8, end_to_end R4)"""
        if r["id"] in SAID_WHOLE:
            return r["what"]
        if r.get("found_by_the_review"):
            return "Found broken: " + _without_ids(r["what"]) + self._broken_place(r.get("where")) + f" ({r['built']})"
        why = f" - {_without_ids(r['note'])}" if r["note"] else ""
        if r.get("partly"):
            return f"Not everywhere: {_without_ids(r['what'])}; {r['built']}{why}"
        if r["built"] == ASKED.NOT_DONE:
            return f"{'Not as planned' if r['source'] == AB.PLAN else 'Not done'}: {_without_ids(r['what'])}{why}"
        if r["source"] == AB.PLAN:
            return f"Not as planned: {_without_ids(r['what'])}" + ("" if r["built"] == "not measured" else f"; it came out at {r['built']}") + why
        return f"Not met: {AB.miss_words(r)}{why}"

    def _median_moved(self, bid: str) -> str:
        """A plain line when the whole mesh's median size moved by more than MEDIAN_MOVED from the mesh the user has,
        for the report to say (live run 3, 15 Dec: the median fell from 2.35 to 1.43 mm and nobody said so); "" else."""
        before = HO.had(self.s)
        if not before or before == bid:
            return ""

        def sizes(b: str) -> dict[str, Any]:
            return ((self.s["builds"].get(b) or {}).get("numbers") or {}).get("size_mm") or {}
        # (by volume, or a wall's area: by count a finer place alone moves it; a mesh measured before that was kept: by count)
        key = "middle" if sizes(before).get("middle") and sizes(bid).get("middle") else "median"
        try:
            m0, m1 = float(sizes(before).get(key) or 0.0), float(sizes(bid).get(key) or 0.0)
        except (TypeError, ValueError):
            return ""
        if not m0 or not m1 or abs(m1 - m0) / m0 <= MEDIAN_MOVED:
            return ""
        return (f"the whole mesh's middle element size went from {m0:g} mm to {m1:g} mm "
                f"({'finer' if m1 < m0 else 'coarser'} overall): say it, and why, in the report")

    def _review_input(self, bid: str) -> dict[str, Any]:
        """What the review reads, straight from the record (never the engineer's thread): the user's words, the plan
        said, the build's settings and measured numbers with its worst elements, the mesh delivered before."""
        b = self.s["builds"][bid]
        before = self._last_delivered()
        return {"user_words_this_turn": self.t["words"], "picks": self.t.get("picks"),
                "conversation": [{k: m.get(k) for k in ("role", "text")} for m in self.s["chat"][-16:]],
                "plan_said": self.t["echo"], "build": bid, "settings": b.get("controls"),
                **({"checklist_corrected": self.t["lines_corrected"]} if self.t.get("lines_corrected") else {}),
                "mesh": b.get("numbers"), "product_check": [*(b.get("final_check") or []), *(b.get("off_the_cad") or [])] or "passes",
                "carried_out": [x.get("note") for x in b.get("applied") or [] if x.get("done")],
                "not_carried_out": [x for x in b.get("applied") or [] if not x.get("done")],
                "mesh_delivered_before": before and {"build": before["build"], "elements": before["elements"],
                                                     "measured": before["measured"]}}

    async def _run_checker(self, bid: str) -> dict[str, Any]:
        b = self.s["builds"][bid]
        _id, mesh = self._mesh(bid)
        # THE CHECKER CHOOSES ITS OWN PICTURES from the same spot list and the part (Areen, 16 Dec)
        candidates = PS.brief(self._candidates(bid, mesh)) if mesh is not None else []
        k = {"n": 0}

        def look(show: list[Any]) -> tuple[list[str], dict[str, Any]]:
            k["n"] += 1
            return self._draw_views(bid, show, f"{bid}_review_{k['n']}") if mesh is not None else \
                ([], {"refused": "no mesh"})
        verdict = await CHK.judge(self._patient(self.checker), review={**self._review_input(bid), "spots": candidates},
                                  lines=self.t["lines"], measured=b.get("measured") or {}, look=look,
                                  where=b.get("measured_where") or {})
        verdict["build"] = bid
        # (when Opus's review ended, on the server's clock: the pipeline canvas's review round, engineer/build_trace)
        verdict["at"] = round(time.time(), 3)
        verdict["final_check"] = b.get("final_check") or []
        self.t["checks"].append(verdict)
        b["review"] = {k: verdict.get(k) for k in ("verdicts", "notes", "broken", "worth_a_look", "summary", "by")}
        b["verdicts"] = verdict["verdicts"]
        b["scores"] = {**ACC.scores(self.t["lines"], b.get("measured") or {}, verdict["verdicts"]),
                       "product_check": _check_miss(b.get("final_check") or []),
                       **({"layer_top_jump": b["jump_score"]} if b.get("jump_score") is not None else {})}
        if bid == self.t["best"]:
            self.t["best_scores"] = b["scores"]
        # a reopened run picks the best afresh now the checker has spoken on this build
        self.t["delivering_anyway"] = False
        return verdict

    async def _t_report(self, a, out):
        if self.t["phase"] != "must_report" and not (self.t.get("unchanged") and not self.t["builds"]):
            return {"refused": "decide deliver first: the review and the product's check go over the mesh first"}
        if self._lead_waits_for_report():
            # (a study worker that goes straight to report leaves its lead with nothing: asked once, never blocked)
            self.t["lead_report_asked"] = True
            return {"refused": "a study worker reports to its lead first: call report_to_lead with everything (a "
                               "short summary, every bad spot you found, what you fixed, what you left, and the "
                               "pictures of those spots), then report"}
        message = str(a.get("message") or "").strip()
        untrue, wording, untold = await self._report_faults(message, a.get("worked_out")) if message \
            else ({"empty": "write the message"}, {}, {})
        back = self._back_to_opus("report", message, {k: v for k, v in {**untrue, **wording, **untold}.items() if k != NOT_READ})
        if back:
            # OPUS WRITES IT AGAIN AS LONG AS IT GETS NEARER, told everything at once, so no check asks for what another
            # refuses (live fan, 22 Dec: three refusals of two checks that contradicted each other, and the code spoke)
            return {**back, "delivering": self._delivering(self.t.get("best") or "")}
        await self._last_words(out, message, untold)
        best = self.t.get("best")
        if self._handing_job() and best:
            # (what stays in the conversation: Opus chose; the run has not handed anything over yet - engineer/handover)
            return {"chosen": best, "handed_over": False,
                    "next": "the product's checks, the review and the upload: it is theirs when the run ends with it"}, [], True
        return {"delivered": best}, [], True

    async def _last_words(self, out: TurnOutcome, message: str, untold: dict[str, str]) -> None:
        """The run's message goes out: Opus's as written (what it leaves untold is added in the code's own lines); the code's
        stand-in only when Opus wrote none and cannot be reached for one."""
        words = message or await self._ending_words("deliver", "")
        if message:
            self.t["report_unfixed"] = bool(untold)
        # OPUS'S OWN REPORT IS THE ENDING (re-audit #3 end_to_end R1): on a turn that built no mesh it is the run's
        # reason (engines/fea_engineer.drive_with), never a guessed cause in code words over it
        self.t["ending_by"] = "engineer" if words else "code"
        await self._deliver(out, words or self._fallback_words("report"))

    async def _deliver_unasked(self, out: TurnOutcome, text: str) -> None:
        """OPUS'S PLAIN TEXT AS THE REPORT, HELD TO THE REPORT'S OWN CHECKS (clean-out re-audit 8, end_to_end R6): Opus must
        report and its nudges ran out on text written without the report tool. It goes out when the checks find nothing in
        it; else Opus is told what they found and writes it once more, and its own text goes when nothing better comes."""
        message = str(text or "").strip()
        untrue, wording, untold = await self._report_faults(message) if message else ({}, {}, {})
        found = {k: v for k, v in {**untrue, **wording, **untold}.items() if k != NOT_READ}
        if found:
            message = await self._ending_words("deliver", "", first=(message, found))
        await self._last_words(out, message, {} if found else untold)

    def _t_reply(self, a, out):
        if self.t["mode"] != "talk":
            return {"refused": "reply is for the conversation before Proceed; after a build, report"}
        message = str(a.get("message") or "").strip()
        plan = str(a.get("plan") or "").strip()
        if not message and not plan and self.may_say_nothing:
            # (the card looked at once more after the user changed it, and all of it fits: nothing is said)
            self.t.update(phase="done", nothing_to_say=True)
            return {"said": False}, [], True
        if not message:
            return {"refused": "write the reply"}
        t_check = time.monotonic()
        untrue, wording = self._claim_faults(message, self.s.get("delivered"))
        untrue = {**self._number_faults(message + ("\n" + plan if plan else ""), "reply", a.get("worked_out")), **untrue}
        self.t["check_s"] = round(float(self.t.get("check_s") or 0.0) + time.monotonic() - t_check, 3)
        got = self._back_to_opus("reply", message, {**untrue, **wording}) or self._send_reply(a, out, message, plan)
        if plan and isinstance(got, dict) and got.get("refused"):
            self._plan_first()
        return got

    def _send_reply(self, a, out, message: str, plan: str):
        # THE WORKSPACE'S OWN CHECKS OF A REPLY (ws_registry hook reply_check, engineer/ws_tools/lead_promises: no
        # promise of a later action with no room for it; a study's budget said in words). A check sends the reply back
        # for Opus to rewrite; it never edits Opus's words
        self.t["reply_plan"] = plan
        for got in WS.run_hooks("reply_check", self, message):
            if isinstance(got, dict) and got.get("refused"):
                return {"refused": str(got["refused"])}
        refused, message = self._card_said(message, plan)
        if refused:
            return refused
        if plan:
            self._keep_plan(plan)
        elif self.s.get("delivered"):
            # PROCEED FOLLOWS WHAT IS SET, not whether the reply filled `plan` (live run 2, 15 Dec: five change plans
            # after a run said "Press Proceed to build" and none had a Proceed - the model left `plan` out): commands
            # that differ from the delivered mesh's are a change waiting to be built
            self.s["plan_to_build"] = self._change_waits()
        if self.t.get("running"):
            # (unsorted is a change: it waits for the card's Proceed, never touches the running build)
            about = str(a.get("about_run") or "")
            self.t["about_run"] = about if about in TL.ABOUT_RUN else "changes_plan"
        self.t["reply"] = message
        # CORRECTED (Areen, 17 Dec): the words that streamed are not the words kept - the page replaces the bubble with
        # the checked reply and says so
        if self._live is not None:
            self.t["corrected"] = self._live.differs(message)
        self._say(out, message)
        self.t["phase"] = "done"
        if self.on_reply is not None:
            try:
                self.on_reply("\n\n".join(m for m in out.messages if m.strip()))
            except Exception:      # noqa: BLE001 - shown at the turn's end instead
                logger.info("engineer: the reply was not shown early", exc_info=True)
        return {"said": True}, [], True

    def _keep_plan(self, plan: str) -> None:
        """The plan as the card in front gets it (engineer_chat._plan_card)."""
        # (a line that says more than is set is left off: the card's rows are the plan - ws_tools/card_saved)
        self.s["card_plan"] = "" if self.t.pop("plan_line_off", False) else plan
        self.s["card_plan_controls"] = [dict(c) for c in self.s["controls"]]    # (what it was written for)
        self.s["card_plan_part"] = self.t.get("part_said")
        self.s.pop("card_plan_since", None)
        self.s["plan_to_build"] = True
        self.t["plan_given"] = True

    def _plan_first(self) -> None:
        """A PLAN WHOSE REPLY GOES BACK TO OPUS puts its card up now, so the user is not looking at nothing: the rows, which
        are what is set (no line of its words yet). Its Proceed waits for the reply (on_plan). Never while a run goes."""
        if self.on_plan is None or self.t.get("running"):
            return
        try:
            self._keep_plan("")
            self.on_plan()
        except Exception:  # noqa: BLE001 - the card comes with the reply
            logger.warning("engineer: the card was not shown before its reply - session=%s", self.session_id, exc_info=True)

    def _card_waits(self) -> bool:
        """Whether a card waits for the user's Proceed on this part now (a tool may have put it up this turn). Unknown
        (no card store here) counts as yes: the check never refuses on a guess."""
        try:
            from meshpipeline.application import card_rule as CR
            return bool(CR.waiting(self.session_id))
        except Exception:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the reply goes as it is
            logger.info("engineer: the card in front was not read - session=%s", self.session_id, exc_info=True)
            return True

    def _card_said(self, message: str, plan: str) -> tuple[dict[str, Any] | None, str]:
        """A reply that says a card waits when none does is sent back to the engineer: put it up with its tool, or say
        it without the card. CODE NEVER CUTS OPUS'S WORDS (clean-out R10, 20 Dec): out of refusals the reply goes as
        Opus wrote it, and the record keeps it (t["unchecked_cards"]). A plan in this reply, or a change to the
        delivered mesh, puts its card up after the turn: that counts as a card."""
        if not _card_claims(message) or plan or (self.s.get("delivered") and self._change_waits()) \
                or self._card_waits():
            return None, message
        self.t["card_refusals"] = self.t.get("card_refusals", 0) + 1
        if self.t["card_refusals"] > CARD_REFUSALS:
            logger.info("engineer: the reply still says a card waits after %d send-backs; it goes as Opus wrote it - "
                        "session=%s", CARD_REFUSALS, self.session_id)
            self.t.setdefault("unchecked_cards", []).append({"message": message, "sent": message})
            return None, message
        return {"refused": "no card is up: nothing waits for the user's Proceed, so never say it is on the card or "
                           "that Proceed starts it. Put it on the card first with its tool (extend_family adds a mesh "
                           "to a family the part has; propose_family, propose_study, propose_version; for one mesh, "
                           "the plan in reply), then say so. Or say it without the card."}, ""

    def _change_waits(self) -> bool:
        """Whether the commands (or the engine) now set differ from the delivered mesh's: a change to build."""
        b = self.s["builds"].get(self.s.get("delivered") or "") or {}
        if not b:
            return bool(self.s["controls"])
        return _effective(self.s["controls"]) != _effective(b.get("controls") or []) \
            or self.s["engine"] != (b.get("engine") or self.s["engine"])

    async def _t_ask_user(self, a, out):
        q = str(a.get("question") or "").strip()
        if not q:
            return {"refused": "write the question"}
        refused = self._checked(q, "reply", what="question", worked_out=a.get("worked_out"))
        if refused:
            return refused
        best = self.t.get("best")
        if look := self._look_first(best):
            return look                 # (a mesh goes out with the question: the look comes first)
        self.t["question"] = q
        self.t["readings"] = a.get("readings") or []
        if a.get("proposed_engine"):
            self.s["proposed_engine"] = str(a["proposed_engine"])
        self._say(out, q)
        out.asked = True
        if self.t["best"]:
            self._mark_delivered(out)
            # A MESH HANDED OVER WITH A QUESTION IS LOOKED AT AND REVIEWED LIKE ANY OTHER, and what it is short of is said
            # beside the question - the lines _deliver adds to a report
            await self._review_now(best)
            lines = [*self._unnamed_floor("", best), *self._miss_lines(best)]
            unreviewed = self._unreviewed(best)
            if unreviewed:
                self.t["unreviewed"] = unreviewed
                lines.append(unreviewed["said"])
            if lines:
                self._say(out, " ".join(lines))
        self.t["phase"] = "done"
        return {"asked": True}, [], True

    async def _review_now(self, bid: str) -> None:
        """The second review of a mesh that goes out without Opus's own decide (a question, a run that ends): its verdict, and
        whether the mesh is reviewed, on the build."""
        verdict = next((c for c in self.t["checks"] if c["build"] == bid), None)
        self._decided(bid, verdict or await self._run_checker(bid))

    # ---------------------------------------------------------------------------------------- delivery
    def _broken(self, bid: str | None) -> list[dict[str, Any]]:
        """What the product's final check found on a build that no mesh may go out with (inverted cells, a fatal fault): not
        what it only says, nor a check that could not run."""
        return [m for m in (self.s["builds"].get(str(bid or "")) or {}).get("final_check") or []
                if not m.get(RM.SAID_ONLY) and not m.get("not_judged")]

    def _only_valid(self) -> None:
        """A MESH WITH BROKEN CELLS NEVER GOES OUT (Areen, 22 Dec): where one stands as this turn's best, the newest valid
        one takes its place, or none does."""
        if self.t.get("best") and self._broken(self.t["best"]):
            sound = RM.ready_ids(self.s, self.t)
            self.t["best"] = sound[-1] if sound else None
            self.t["best_scores"] = self.s["builds"][sound[-1]].get("scores") if sound else None

    def _mark_delivered(self, out: TurnOutcome) -> None:
        best = self.t.get("best")
        if best:
            if self._handing_job():
                # A RUN'S MESH IS THE USER'S WHEN ITS JOB HANDS IT OVER, not when Opus chooses it (engineer/handover)
                HO.chose(self.s, best, self._handing_job())
            self.s["delivered"] = best
            self.t["delivered"] = best
            self.s["plan_to_build"] = False
            out.delivered = best
            b = self.s["builds"][best]
            out.mesh_path = b.get("mesh_path", "")
            # THE COMMANDS LEFT SET ARE THE DELIVERED MESH'S: the next change starts from what the user has, not from
            # a later try that was worse (the prompt tells the engineer these are the delivered mesh's settings)
            self.s["controls"] = [dict(c) for c in (b.get("controls") or [])]
            if b.get("engine"):
                self.s["engine"] = b["engine"]

    async def _deliver(self, out: TurnOutcome, message: str) -> None:
        self._mark_delivered(out)
        # A MESH UNDER THE FLOOR IS NEVER SILENT: the report names where and how bad, else the code's own line says it
        missing = self._unnamed_floor(message, self.t.get("best"))
        if message and self.t.get("report_unfixed"):
            # the last resort: the review could not be reached, or the report still hides something - the code's own lines
            missing += self._miss_lines(self.t.get("best"))
        if missing:
            message = (message + " " + " ".join(missing)).strip()
        # A MESH OPUS DID NOT LOOK AT IS SAID TO BE UNREVIEWED, by the code, every time (clean-out, 20 Dec):
        # which mesher, which size, why it goes out and why nobody reviewed it - and the record says so for the
        # delivery's files (engines/fea_engineer.drive_with: floor["reviewed"])
        unreviewed = self._unreviewed(self.t.get("best"))
        if unreviewed:
            self.t["unreviewed"] = unreviewed
            if unreviewed["said"] not in message:
                message = (message + " " + unreviewed["said"]).strip()
        self.t["report"] = message
        self._say(out, message)
        self.t["phase"] = "done"

    def reviewed(self, bid: str | None) -> bool:
        """THE PER-BUILD REVIEWED FLAG (clean-out R1, 20 Dec): True only when Opus looked at the build and decided to
        deliver it with the checker's own verdict (_decided). A build of this turn nobody decided on is not reviewed,
        whatever ended the turn. A mesh delivered on an earlier turn, before builds carried the flag, is as its
        delivery was recorded."""
        bid = str(bid or "")
        b = self.s["builds"].get(bid) or {}
        if not b:
            return False
        if "reviewed" in b:
            return bool(b["reviewed"])
        # (an older project's build can be a plain mesh the code put in, recorded as "safety": nobody reviewed it)
        if isinstance(b.get("safety"), dict) or bid in (self.t.get("builds") or []):
            return False
        return not any(tr.get("delivered") == bid and tr.get("unreviewed") for tr in self.s.get("turns") or [])

    def _unreviewed(self, bid: str | None) -> dict[str, Any] | None:
        """A mesh about to go out that is not reviewed (reviewed): which mesher it ended on, why it is the one going
        out, why nobody reviewed it, and the plain line the user reads. None for a reviewed mesh."""
        b = self.s["builds"].get(str(bid or "")) or {}
        if not b or self.reviewed(bid):
            return None
        engine = str(b.get("engine") or self.s.get("engine") or "")
        # WHICH MESHER, IN THE PRODUCT'S OWN NAME FOR IT (lead decision 6, _built), and no build id (end_to_end R4:
        # the mesh is said by the user's own number for it)
        by, _subject = _built(b, engine)
        # (Opus's own decision says why first; else what ended the turn; else nobody decided on it)
        nobody = b.get("not_reviewed_because") or UNREVIEWED_WHY.get(str(self.t.get("stopped_by") or "")) \
            or NOT_DECIDED
        why = self._who_took(str(bid))
        n = self._user_meshes(also=str(bid)).get(str(bid))
        said = f"This mesh was not reviewed: {nobody}. It is " + (f"mesh {n}" if n else "the mesh delivered now") \
            + f", built {by}: {why}."
        return {"build": bid, "mesher": engine, "why": why, "not_reviewed_because": nobody, "said": said}

    def _who_took(self, bid: str) -> str:
        """WHO HAD THIS MESH GO OUT, from what ended the run (22 Dec: the user pressed Stop while Opus was away and read "the
        mesh Opus decided to deliver"): the user who took it or stopped the run, Opus who decided on it, or the run that
        ended with it in hand."""
        taken, end = self.t.get("taken") or {}, str(self.t.get("stopped_by") or "")
        if taken.get("build") == bid:
            return "the one that was ready when you stopped the run" if taken.get("by_stop") else "the ready one you took"
        if self.t.get("decided") == bid:
            return "the mesh Opus decided to deliver"
        if self.t.get("question"):
            return "the one Opus had when it asked you this"
        return "the one that was ready when the run was stopped" if end == STOP else "the best one this run had when it ended"

    async def _force_report(self, out: TurnOutcome, why: str) -> None:
        self.t["phase"] = "must_report"
        self.t["stopped_by"] = why
        self._only_valid()
        # WHAT WAS LEFT UNDONE, never "ran out of steps" (the coordinator, 22 Dec): the user reads why the mesh is as it is
        lead = ("This run ends here: nothing new was tried where the build stopped. Say what stopped, where, and what you tried "
                "there" if why == STOPPED else
                "This run ends here. Say what you were still working on and did not finish, never that steps ran out")
        best, pics = self.t.get("best"), []
        if best:
            # STEP 9 HOLDS AT THIS END TOO: Opus sees the mesh that goes out as it writes about it, and it is reviewed
            if self._look_first(best):
                pics, _got = self._whole_view(best, self._look_id("look_views", {"build": best, "end": why}))
                if pics:
                    self.t.setdefault("looked", []).append(best)
            await self._review_now(best)
        unreviewed = self._unreviewed(best)
        if unreviewed:
            # (it goes out unreviewed, and the report must not say otherwise)
            what = f"{self.t['best']}, the best mesh so far, is kept and goes to the user, and it was not reviewed"
            note = (f"{lead}. {what}. It goes out NOT REVIEWED: write the report now without saying it was reviewed "
                    f"or checked; this line is added after your words: {unreviewed['said']} It is the mesh the user "
                    f"gets: {json.dumps(self._delivering(self.t['best']), default=str)}")
        elif self.t.get("best"):
            note = (f"{lead}. Write the report now for the best mesh ({self.t['best']}), saying what is met and what "
                    f"is not. It is the mesh the user gets: {json.dumps(self._delivering(self.t['best']), default=str)}")
        else:
            note = (f"{lead}. No mesh could be built: {NO_MESH_REPORT}. What stopped, and where: "
                    f"{json.dumps(self._tries(), default=str)}")
        if pics:
            note += " The pictures show its worst spots and the whole of it: say what is wrong there, and where."
        self.live.append({"role": "user", "content": note if not pics else [
            {"type": "text", "text": note}, *[{"type": "image_url", "image_url": {"url": u}} for u in pics]]})

    def _fallback_words(self, why: str) -> str:
        best = self.t.get("best")
        if not best:
            scene = getattr(self, "scene", None)
            return no_mesh_words(self.s, self.t, EngineerSession._tries(self), scene.facts if scene else None)
        b = self.s["builds"][best]
        met: list[str] = []
        unjudged: list[str] = []
        for ln in self.t.get("lines") or []:
            v = (b.get("measured") or {}).get(ln["id"])
            verdicts = b.get("verdicts") or {}
            ok = verdicts[ln["id"]] if ln["id"] in verdicts else ACC.within(ln, v)
            said = f"{ln.get('says')} ({ACC.number_words(ln, v, (b.get('measured_two') or {}).get(ln['id'], ''))})"
            if ok is not False and said not in met and said not in unjudged:     # one fact once, whoever wrote it
                # (NOTHING NOT MEASURED IS "Met", whoever judged it: live fan, 22 Dec, "Met: layers cover most of the wall
                # (not measured)")
                (met if ok is True and v is not None else unjudged).append(said)
        short = EngineerSession._not_met(self, best)
        asked = [r for r in short["rows"] if r["was_asked"]]
        chosen = [r for r in short["rows"] if r["source"] == AB.PLAN]
        other = [r for r in short["rows"] if not r["was_asked"] and r["source"] != AB.PLAN]
        missed = [f"{_without_ids(r['what'])} (built {r['built']})" for r in asked]
        n = b.get("elements") or (b.get("numbers") or {}).get("elements") or (b.get("numbers") or {}).get("cells")
        by, _subject = _built(b)
        words = [f"Delivered: {int(n):,} {'cells' if self.purpose == 'cfd' else 'elements'}, built {by}."
                 if n else f"Delivered: a mesh built {by}."]
        words += [self._floor_said(m) for m in b.get("final_check") or []]          # (what the product's own check caught is read first)
        if missed:
            words.append(f"Not as asked, {len(missed)} of {short['asked']}: " + "; ".join(missed) + ".")
        words += [f"{r['what']}." for r in other if r["id"] in SAID_WHOLE]
        other = [r for r in other if r["id"] not in SAID_WHOLE]
        if chosen:
            words.append("Not as planned: " + "; ".join(f"{_without_ids(r['what'])} (it came out at {r['built']})" for r in chosen) + ".")
        if short["partly"]:
            words.append("Not everywhere: " + "; ".join(f"{_without_ids(r['what'])} ({r['built']})" for r in short["partly"]) + ".")
        if other:
            words.append("Found broken: " + "; ".join(f"{_without_ids(r['what'])} ({r['built']})" for r in other) + ".")
        if short["worth_a_look"]:
            words.append("Worth a look: " + "; ".join(f"{_without_ids(r['what'])} ({r['built']})" for r in short["worth_a_look"]) + ".")
        # (a target Opus set itself is no miss, but a stand-in is silent about nothing that was measured short)
        own = [f"{_without_ids(r['what'])} (it is {r['built']})" for r in EngineerSession._own_off(self, best)]
        if own:
            words.append("Not asked for, only aimed at: " + "; ".join(own) + ".")
        if met:
            words.append("Met: " + "; ".join(met) + ".")
        if unjudged:
            words.append("Not judged: " + "; ".join(unjudged) + ".")
        return " ".join(words)

    async def _ending_words(self, kind: str, why: str, first: tuple[str, dict[str, str]] | None = None) -> str:
        """OPUS WRITES THE ENDING (clean-out, 20 Dec): a turn ended by a rail is told in Opus's words, from the facts,
        on a small thread of its own (the turn's own thread may be what failed). `kind`: "talk" (an answer that did
        not come), "unchanged" (a change not worked on; the user's mesh stands) or "deliver" (the mesh delivered now).
        Its words are checked like any other, and what is found is said to it (_back_to_opus). `first`: words it had already
        written, with what the checks found in them. "" only when Opus stays out of reach with nothing written - the
        caller's plain factual line goes instead."""
        best = self.t.get("best") if kind == "deliver" else None
        unreviewed = self._unreviewed(best) if best else None
        # (no internal build id among the facts: live fan, 22 Dec, the ending said "build b2 (I also tried b1, b3 and b4)" as
        # its facts did, and was refused for it)
        had = str((self._last_delivered() or {}).get("build") or "")
        facts = {
            **({"why_the_turn_ends": ENDS_WHY.get(why, why)} if why else {}), "user_words_this_turn": self.t.get("words"),
            "what_you_told_them_you_build": self.t.get("echo"),
            "mesh_the_user_had_before": self._user_meshes().get(had),
            "mesh_delivered_now": {k: v for k, v in self._delivering(best).items() if k != "build"} if best else None,
            "nothing_delivered": kind == "deliver" and not best,
            "reviewed": None if not best else not unreviewed,
            "tries_this_turn": self._tries(best)}
        if unreviewed:
            facts["not_reviewed"] = {k: unreviewed[k] for k in ("mesher", "why", "not_reviewed_because")}
        asked = {"talk": "Their message was not answered: tell them plainly what you did not get to. They need not send it "
                         "again: you read it with their next message.",
                 "unchanged": "Their change was not worked on and the mesh they have is unchanged: say so plainly and "
                              "ask them to send it again.",
                 "deliver": "Write the message delivered with the mesh. " + TL.REPORT_HOW}[kind]
        tool = TL.REPORT_ONLY[0] if kind == "deliver" else TL.REPLY
        messages = [{"role": "system", "content": ENDING_SYSTEM},
                    {"role": "user", "content": f"{asked} Answer with {tool['function']['name']}.\nTHE FACTS:\n"
                                                + json.dumps(facts, default=str)}]
        tries: list[list[str]] = []
        written = ""
        def again(words: str, back: dict[str, Any]) -> list[dict[str, Any]]:
            return [{"role": "assistant", "content": words or "(nothing written)"},
                    {"role": "user", "content": back["refused"] + f" Write the whole message again with {tool['function']['name']}."}]
        if first:
            written = first[0]
            back = self._back_to_opus(kind, written, first[1], tries)
            if not back:
                return written
            messages += again(written, back)
        while True:
            reply = await self._ask_for_words(messages, tool)
            if reply is None:
                return written
            call = next((c for c in reply.tool_calls if c.name == tool["function"]["name"]), None)
            args: dict[str, Any] = {}
            if call is not None:
                try:
                    args = json.loads(call.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
            args = args if isinstance(args, dict) else {}
            words = (str(args.get("message") or "") or str(reply.assistant_text or "")).strip()
            wording: dict[str, str] = {}
            untold: dict[str, str] = {}
            if not words:
                untrue = {"empty": "write the message"}
            elif kind == "deliver":
                untrue, wording, untold = await self._report_faults(words, args.get("worked_out"), facts)
            else:
                claims, wording = self._claim_faults(words, self.s.get("delivered"))
                untrue = {**self._number_faults(words, "reply", args.get("worked_out"), facts), **claims}
            if words and _card_claims(words) and not self._card_waits():
                untrue["a card"] = "no card waits for the user: say it without the card"
            written = words or written
            back = self._back_to_opus(kind, words, {k: v for k, v in {**untrue, **wording, **untold}.items() if k != NOT_READ}, tries)
            if not back:
                break
            messages += again(words, back)
        if written:
            self.t["ending_by"] = "engineer"
        if kind == "deliver":
            self.t["report_unfixed"] = bool(untold)
        return written

    async def _ask_for_words(self, messages: list[dict[str, Any]], tool: dict[str, Any]) -> ModelRoundResult | None:
        """One call for a message's words, asked again for a while (engineer/reach); None when Opus stays out of reach."""
        async def once() -> ModelRoundResult | None:
            try:
                return await self.engineer(messages, [tool])
            except Exception:      # noqa: BLE001 - Opus not reached: asked again, then the plain line goes
                logger.warning("engineer: the ending could not be asked of the engineer", exc_info=True)
                return None
        return await self.reach.ask(once, wait=False)

    async def _fallback_end(self, out: TurnOutcome, why: str) -> None:
        """The turn ends on a rail. Opus writes the words (_ending_words); only when it cannot, a plain factual line
        that claims no review. A build turn delivers the best mesh built."""
        self.t["stopped_by"] = why
        if self.t.get("mode") == "talk":
            # (nothing came from Opus: the chat says so and keeps the message, application/engineer_chat.run_talk)
            words = "" if why in ("the engineer could not be reached", NOT_TAKEN, OUR_REQUEST) else await self._ending_words("talk", why)
            if words:
                self._say(out, words)
            self.t["phase"] = "done"
            return
        if not self.t.get("echo") and not self.t.get("builds"):
            if self.s.get("delivered"):
                self._say(out, await self._ending_words("unchanged", why)
                          or "The engineer could not work on this change just now; the mesh you have is unchanged. "
                             "Please send it again.")
                self.t["phase"] = "done"
                return
        self._only_valid()
        # (Opus was asked once more when the user ended the wait, and did not answer: they have waited long enough)
        words = "" if why == TAKEN_AWAY else await self._ending_words("deliver", why)
        if not words:
            self.t["ending_by"] = "code"
        await self._deliver(out, words or self._fallback_words(why))


def _picture_parts(pictures: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """The pictures of a round's looks, as the message Opus is shown them in."""
    return [{"type": "text", "text": "Pictures: " + ", ".join(sorted({lid for lid, _ in pictures if lid}))},
            *[{"type": "image_url", "image_url": {"url": url}} for _lid, url in pictures]]


def _not_checked_again() -> list[dict[str, Any]]:
    """The product's check of a mesh, where making it ended two workers: not made a third time, and never a pass."""
    return [{"what": NOT_JUDGED_CHECK, "measured": f"nothing ({GO.TWICE.format(step=GO.CHECKING)})", "not_judged": True}]


def _ran_on_elsewhere() -> bool:
    """Whether this worker is leaving its run to another one: it is going away, or another one has the job."""
    from meshpipeline.contracts import mesh_execution
    from meshpipeline.contracts.worker_drain import drain_requested
    return drain_requested() or mesh_execution.watched() and mesh_execution.job_given_up() == mesh_execution.HANDED_ON


def _bar_key(line: Any) -> tuple | None:
    """What a checklist line measures and its bar; None for a line with no measure."""
    if not isinstance(line, dict) or not isinstance(line.get("measure"), dict):
        return None
    m = line["measure"]
    return (json.dumps(m, sort_keys=True, default=str), line.get("at_most"), line.get("at_least"))


def with_floor(lines: list[dict[str, Any]], floor: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Opus's checklist with the product floor added. A line of Opus's that measures the same thing to the same bar
    as a floor line is that line said twice ("Met: no inverted elements (0); no inverted elements (0)", lab of
    18 Dec): the floor's line stands for both."""
    ids = {f.get("id") for f in floor}
    bars = {k for k in map(_bar_key, floor) if k is not None}
    return [ln for ln in lines if ln.get("id") not in ids and _bar_key(ln) not in bars] + list(floor)
