# Responsibility: THE USER TAKES A MESH THAT IS READY WHILE ITS RUN GOES ON (own manifold run, 22 Dec: the first mesh was
#   finished, a long rebuild was running, the user wrote "that's good enough, just give me the mesh you already have", and
#   Opus answered that there was no mesh and that it could not stop the build): the chat's Opus is told the run as it
#   stands - every ready mesh with its numbers and misses, the build running now, what it tries and why - and has one
#   tool that has the run stop that build and deliver a ready mesh.
# Owns: the take_ready_mesh tool, the turn_context hook that says the run (run_now), and their prompt text.
# Boundaries: no word of the user is read here: Opus reads them and calls the tool, or answers. The tool writes one mark
#   (engineer/ready_mesh.ask) and stops nothing itself; the run reads it, stops its build and delivers
#   (engineer/session._ready_taken). It starts no run: only the card's Proceed does.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), engineer/build_trace.py (the run's trace),
#   application/build_graph.py (its readers), application/engineer_chat.py (sets session.run_job).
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


def _spell(seconds: Any) -> dict[str, Any]:
    """A length of time in seconds and in minutes, as Opus may say either."""
    s = float(seconds)
    return {"seconds": round(s), "minutes": round(s / 60.0, 1)}


async def run_now(job_id: str) -> dict[str, Any]:
    """The run as it stands: {ready, building | between_builds, builds_so_far, already_taken, over}. A value nothing
    recorded is left out; {} when the run has kept nothing yet."""
    from meshpipeline.application import build_graph as BG
    from meshpipeline.contracts.narration import STAGES, UNKNOWN_STAGE
    trace = await asyncio.to_thread(BG.read_trace, job_id) or {}
    if not trace:
        return {}
    out: dict[str, Any] = {"ready": list(trace.get("ready") or [])}
    now = trace.get("building")
    if isinstance(now, dict):
        row = {k: v for k, v in now.items() if k != "started_at"}
        if now.get("last_build_took_s"):
            row["last_build_took"] = _spell(row.pop("last_build_took_s"))
        if now.get("started_at"):
            row["running_for"] = _spell(max(0.0, time.time() - float(now["started_at"])))
        runs = BG.mesher_runs(BG.parse_events(await BG.aevents(job_id)))
        steps = runs[-1]["steps"] if runs and runs[-1].get("running") else []
        if steps:
            row["doing_now"] = {"step": STAGES.get(steps[-1]["key"], UNKNOWN_STAGE)[1],
                                **{k: steps[-1][k] for k in ("n", "unit") if steps[-1].get(k)}}
        out["building"] = row
    elif not trace.get("done"):
        out["between_builds"] = "no build is running this moment: the run is looking at its last mesh and deciding"
    out["builds_so_far"] = [
        {k: v for k, v in {"build": b.get("id"), "made_a_mesh": bool(b.get("ok")), "elements": b.get("elements"),
                           "took": _spell(b["seconds"]) if b.get("seconds") else None,
                           "why_none": b.get("error")}.items() if v is not None}
        for b in trace.get("builds") or [] if isinstance(b, dict)]
    if trace.get("done"):
        out["over"] = True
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


@R.hook("turn_context")
async def say_run(session: Any) -> str | None:
    if not _job(session):
        return None
    now = await run_now(_job(session))
    if not now:
        return ("THE RUN NOW: it has kept no build yet, so no mesh is ready. Its first build is still being planned or "
                "running.")
    return ("THE RUN NOW, measured (this is newer than your record, which stops before this run): "
            + json.dumps(now, default=str) + ". `ready`: finished meshes they could be given at once, with what each "
            "meets and misses. `building`: the build running now, what it tries to lift and why. If they mean to have "
            "a ready mesh instead of waiting, however they say it, call take_ready_mesh; that is the one thing you can "
            "do to this run. If they ask what waiting would bring, say what is off now, what this build may gain and "
            "how long the last one took.")


@R.tool(_tool(
    "take_ready_mesh",
    "Only while a run is going: the user wants a mesh that is ready now rather than wait for the build running. The run "
    "stops that build and delivers the ready mesh; it takes its last look and writes its report as always. Call it when "
    "that is what their message means, in any words; never for a question about the meshes or the wait - answer those. "
    "With nothing ready it stops nothing and says so. Then answer with reply (about_run question, unless they also "
    "asked for a change), in one short sentence.",
    {"build": {"type": "string", "description": "the ready build they want (an id of THE RUN NOW's `ready`). Leave out "
                                                "for the run's best"},
     "first_one": {"type": "boolean", "description": "true only when nothing is ready yet and they want the first "
                                                     "usable mesh as soon as it is made, with no improving after it"},
     "why": {"type": "string", "description": "what they said that means this, in their words"}},
    ["why"], {"why": "that's good enough, give me the one you have"}), lists=("running",), roles=("lead",))
async def take_ready_mesh(session: Any, a: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.engineer import record as REC
    job = _job(session)
    if not job:
        return {"refused": "no run is going: the meshes they have are in the record, and a new one starts with Proceed"}
    now = await run_now(job)
    if now.get("over") or await asyncio.to_thread(REC.run_over, str(session.session_id or ""), job):
        return {"run_is_over": True, "say": "the run has ended by itself: its mesh is in the chat, or its report says "
                                            "why there is none"}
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
        return {"asked": True, "next": "the running build goes on: the first usable mesh is delivered as it is made"}
    return {"asked": True, **({} if mark.get("first") else {"already_asked": "they had asked before: it stands"}),
            "delivers": str(mark.get("build") or "the run's best ready mesh"),
            "next": "the run stops its build within seconds, then delivers this mesh with its report in this chat. "
                    "It is not delivered yet: say it is on its way"}


__all__ = ["run_now", "take_ready_mesh"]
