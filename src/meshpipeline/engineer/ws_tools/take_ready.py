# Responsibility: THE USER TAKES A MESH THAT IS READY WHILE ITS RUN GOES ON (own manifold run, 22 Dec: the first mesh was
#   finished, a long rebuild was running, the user wrote "that's good enough, just give me the mesh you already have", and
#   Opus answered that there was no mesh and that it could not stop the build): the chat's Opus is told the run as it
#   stands - the step the page shows and for how long, whether anything was handed over, the mesh being gone over, every
#   ready mesh with its numbers and misses, the build running now, what it tries and why - and has one tool that has the
#   run stop that build and deliver a ready mesh.
# Owns: the take_ready_mesh tool, the turn_context hook that says the run (run_now), and their prompt text.
# Boundaries: no word of the user is read here: Opus reads them and calls the tool, or answers. The tool writes one mark
#   (engineer/ready_mesh.ask) and stops nothing itself; the run reads it, stops its build and delivers
#   (engineer/session._ready_taken). It starts no run: only the card's Proceed does.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/run_state.py (how the run stands, by its job),
#   engineer/build_trace.py (the run's trace), application/build_graph.py (its readers), application/engineer_chat.py
#   (sets session.run_job), engineer/session.py (reads run_now once, at the turn's start).
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from meshpipeline.engineer import ready_mesh as RM
from meshpipeline.engineer import ws_registry as R
from meshpipeline.engineer.tools import _tool

logger = logging.getLogger(__name__)


async def run_now(job_id: str, session_id: str = "") -> dict[str, Any]:
    """The run as it stands: how it stands by its own job (application/run_state.state_of: {going, handed_over, status,
    their_build, running_for | took, why, step, in_review, sent_back, waits}), its builds so far, and while Opus still works
    on it {ready, building | between_builds, already_taken}. A value nothing recorded is left out."""
    from meshpipeline.application import build_graph as BG
    from meshpipeline.application import run_state as RS
    from meshpipeline.contracts.narration import STAGES, UNKNOWN_STAGE
    out, trace, log = await RS.read(session_id, job_id)
    builds = [
        {k: v for k, v in {"build": b.get("id"), "made_a_mesh": bool(b.get("ok")), "elements": b.get("elements"),
                           "took": RS.spell(b["seconds"]) if b.get("seconds") else None,
                           "why_none": b.get("error")}.items() if v is not None}
        for b in trace.get("builds") or [] if isinstance(b, dict)]
    if builds:
        out["builds_so_far"] = builds
    if out["going"] is False or out.get("in_review"):
        return out
    out["ready"] = list(trace.get("ready") or [])
    now = trace.get("building")
    if isinstance(now, dict):
        row = {k: v for k, v in now.items() if k != "started_at"}
        if now.get("last_build_took_s"):
            row["last_build_took"] = RS.spell(row.pop("last_build_took_s"))
        if now.get("started_at"):
            row["running_for"] = RS.spell(time.time() - float(now["started_at"]))
        runs = BG.mesher_runs(BG.parse_events(log))
        steps = runs[-1]["steps"] if runs and runs[-1].get("running") else []
        if steps:
            row["doing_now"] = {"step": STAGES.get(steps[-1]["key"], UNKNOWN_STAGE)[1],
                                **{k: steps[-1][k] for k in ("n", "unit") if steps[-1].get(k)}}
        out["building"] = row
    elif builds and not trace.get("done"):
        out["between_builds"] = "no build is running this moment: the run is looking at its last mesh and deciding"
    try:
        mark = await asyncio.to_thread(RM.taken, job_id)
    except Exception:  # noqa: BLE001 - said without it
        logger.info("take ready: the mark was not read - job=%s", job_id, exc_info=True)
        mark = None
    if mark:
        out["already_taken"] = {k: mark[k] for k in ("build", "words") if mark.get(k)}
    return out


def _job(session: Any) -> str:
    return str(getattr(session, "run_job", "") or "")


#: what each part of THE RUN NOW is, told only when it is there
_READS = (
    ("step", "`step`: what their page shows the run doing, and for how long; `running_for` counts from their Proceed."),
    ("in_review", "`in_review`: the mesh you chose. The product's checks and the review go over it now: it becomes theirs only "
                  "if it passes them, and the run builds again if it does not. No build is running and none is needed."),
    ("sent_back", "`sent_back`: the checks its last mesh did not pass, so the run builds again."),
    ("waits", "`waits`: the run is moving to another machine and has none now. Nothing is being built, whatever `status` says, until "
              "that one is up (`waiting_for` so far); the run then starts over there. Of what you made or chose in it before, "
              "only a mesh under `ready` can still reach them."),
    ("started_over", "`started_over`: the run moved to another machine and began again there from its first step. Of what you made "
                     "or chose in it before that, only a mesh under `ready` can still reach them."),
    ("builds_so_far", "`builds_so_far`: your own builds inside this run (b1, b2, ...); on their page the whole run is one "
                      "build, `their_build`."),
    ("building", "`building`: the build running now, what it tries to lift and why."),
    ("ready", "`ready`: finished meshes they could be given with no more building, with what each meets and misses (a line under "
              "`not_measured` is neither). If they mean to have one "
              "instead of waiting, however they say it, call take_ready_mesh; that is the one thing you can do to this run. "
              "If they ask what waiting would bring, say what is off now, what this build may gain and how long the last one "
              "took."),
)
#: ... and what "handed over" is, by how the run stands (its `going`)
_HANDED = {
    True: "`handed_over` false: the run still goes on and nothing of it is theirs yet - no mesh, no file - whatever your own "
          "record or your report calls it.",
    False: "The run has ended. `handed_over` says whether its mesh is theirs; `why` how it went. When it is false they got "
           "nothing from it, whatever your own record or your report calls it.",
    None: "How the run stands could not be read just now: say neither that it goes on nor that its mesh is theirs.",
}


@R.hook("turn_context")
async def say_run(session: Any) -> str | None:
    if not _job(session):
        return None
    now = (getattr(session, "t", None) or {}).get("run_now")
    if not isinstance(now, dict):
        now = await run_now(_job(session), str(getattr(session, "session_id", "") or ""))
    said = {k: v for k, v in now.items() if v not in (None, {})}
    told = [_HANDED[now.get("going")], *(words for key, words in _READS if said.get(key))]
    if said.get("ready") == []:
        told.append("`ready` is empty: there is no finished mesh to give them now.")
    return ("THE RUN NOW, from the records their page shows (newer than your record and than anything said before this): "
            + json.dumps(said, default=str) + ". " + " ".join(told))


@R.tool(_tool(
    "take_ready_mesh",
    "Only while a run is going: the user wants a mesh that is ready now rather than wait for the build running. The run "
    "stops that build and delivers the ready mesh; it takes its last look and writes its report as always. Call it when "
    "that is what their message means, in any words; never for a question about the meshes or the wait - answer those. "
    "With nothing ready it stops nothing and says so. Then answer with reply (about_run question, unless they also "
    "asked for a change), in one short sentence.",
    {"build": {"type": "string", "description": "the ready build they want (an id of THE RUN NOW's `ready`). Leave out "
                                                "for the run's best"},
     "first_one": {"type": "boolean", "description": "true only when nothing is ready yet and they said they "
                                                     "want the first usable mesh as soon as it is made, with no improving "
                                                     "after it. Asking for the mesh is not that: say none is ready and "
                                                     "offer it"},
     "why": {"type": "string", "description": "what they said that means this, in their words"}},
    ["why"], {"why": "that's good enough, give me the one you have"}), lists=("running",), roles=("lead",))
async def take_ready_mesh(session: Any, a: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.engineer import record as REC
    job = _job(session)
    if not job:
        return {"refused": "no run is going: the meshes they have are in the record, and a new one starts with Proceed"}
    sid = str(session.session_id or "")
    now = await run_now(job, sid)
    if now["going"] is False or (now["going"] is None and await asyncio.to_thread(REC.run_over, sid, job)):
        return {"run_is_over": True, **{k: now[k] for k in ("handed_over", "status", "why") if k in now}}
    if now.get("in_review"):
        return {"already_chosen": now["in_review"], "stopped": "nothing: no build is running", "step": now.get("step"),
                "next": "this mesh is in the product's checks and the review. It is not theirs yet: the run hands it over by "
                        "itself if it passes them, and builds again if it does not"}
    ready = [str(r.get("build")) for r in now.get("ready") or []]
    build = str(a.get("build") or "")
    if build and build not in ready:
        return {"refused": f"{build} is not a ready mesh of this run", "ready": ready}
    first_one = bool(a.get("first_one")) and not ready
    if not ready and not first_one:
        return {"nothing_ready": True, "stopped": "nothing, the run goes on", "builds_so_far": now.get("builds_so_far"),
                "building": now.get("building"),
                "say": "no mesh of this run is finished yet, so there is none to give. The run can deliver the first "
                       "usable one with no improving after it (first_one), when they want that. Stop on the run ends it "
                       "with no mesh"}
    try:
        mark = await asyncio.to_thread(RM.ask, job, build=build, words=str(a.get("why") or ""))
    except Exception as exc:  # noqa: BLE001 - said, never promised
        logger.warning("take ready: the mark was not kept - job=%s", job, exc_info=True)
        return {"error": f"it could not be passed to the run ({type(exc).__name__}): the build goes on. Tell them, and "
                         "that they can ask again"}
    if first_one:
        return {"asked": True, "next": "the run goes on: its first usable mesh is delivered as it is made"}
    if now.get("waits"):
        then = ("no machine has the run and no build is running. Once the next machine is up the run builds nothing more and hands "
                "this mesh over with its report in this chat. Nothing is theirs yet, and how long the machine takes is not known")
    elif now.get("building"):
        then = ("the run reads this within seconds; then it stops its build and delivers this mesh with its report in this chat. At "
                "this moment the build still runs and nothing is theirs: the stop and the mesh are both still to come, so say them "
                "as coming, never as done (\"it stops now\", not \"I've stopped it\")")
    else:
        then = ("no build is running this moment. The run reads this at its next step, builds nothing more and delivers this mesh "
                "with its report in this chat. Nothing is theirs yet")
    return {"asked": True, **({} if mark.get("first") else {"already_asked": "they had asked before: it stands"}),
            "delivers": str(mark.get("build") or "the run's best ready mesh"),
            "next": then}


__all__ = ["run_now", "take_ready_mesh"]
