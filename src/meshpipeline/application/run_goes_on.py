# Responsibility: Let a run whose worker was lost go on from its last good step, instead of from its first.
# Owns: which finished step of an earlier worker is the last good one, whether it still counts, and handing it to this one.
# Boundaries: it reads and copies saved states; it runs no step, and what is kept inside a build is the engineer's (engineer/goes_on).
# Collaborates with: application/fenced_checkpointer.py (what a thread holds), application/pipeline_run.py (its one caller),
#   persistence/lease.py (whose run it is now).
"""A RUN THAT IS TAKEN UP AGAIN GOES ON FROM ITS LAST GOOD STEP, whatever took its worker away: memory, a machine taken back,
a deploy, a crash. Every step's end is saved as the graph's own checkpoint; each worker's claim has a thread of its own, so a
worker that was given up on can never write into the run of the one that has it now. The worker that takes a run up reads the
last thread before its own and copies the newest state in it whose files are at hand.

A KEPT STATE COUNTS ONLY FOR THE SAME INPUT AND THE SAME SETTINGS: a digest of each is saved with every step (`settings_of`).
What differs from one worker to the next and changes no mesh is left out, and only that (NOT_THE_INPUT).

THE SAME DEATH AT THE SAME STEP TWICE IS NOT A LOST MACHINE (`lost`): the state a worker goes on from says how many were lost
going on from it, and how far the build had come. A run that got further since is taken up as often as it takes.

THE RUN KEEPS THE NUMBER IT WAS BEGUN UNDER (`began`): its folder, its steps and what was said of them carry it, so nothing is
made or shown twice. What fences one worker from another stays the claim's own."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application.run_folder import Stands

logger = logging.getLogger(__name__)

#: in a checkpoint's metadata, beside the run's identity: what each part of its input and settings was
SETTINGS = "settings"
#: and beside it: the number under which the files it stands on were copied to the store (application/run_folder)
FILES = "files"
#: fields of a run's first state that say nothing of what is asked: whose claim it is, when it has to be over, which models this
#: deployment calls, and where a file lies on this machine (the part itself is held by its bytes: `settings_of`)
NOT_THE_INPUT = frozenset({"execution_generation", "pipeline_deadline_epoch", "builder_deadline_epoch", "agent_model_configs",
                           "geometry", "openfoam_workspace"})
#: how a graph names the step that comes next (langgraph's own channel)
_TO = "branch:to:"
#: with the state a worker goes on from, and with no other: how many workers in a row were lost since it was saved, and how far the
#: build had come when the last of them was
LOST = "lost"
#: a channel no step has: this worker gave its run back (a deploy, a machine about to be taken), so it was not lost
GIVEN_BACK = "__given_back__"
#: the steps that begin with a finished mesh
_WITH_A_MESH = ("node_executor", "node_reviewer", "node_deliver_sound", "node_review_retry")
#: said to the user, once, by the worker that takes a run up and finds nothing it can go on from
STARTS_AGAIN = "The machine was lost, so the run starts again from the beginning."


class GoesOn(NamedTuple):
    """The step a run goes on from."""
    began: int                  # the claim the run was begun under
    after: str                  # the step that ended last
    checkpoint: dict[str, Any]
    metadata: dict[str, Any]
    writes: list[Any]           # what a step had handed over when its worker went, not yet in a checkpoint
    next: str | None = None     # the step that comes now; "" when only what follows the last one is left, None: not known yet
    lost: int = 1               # how many workers in a row were lost here, with nothing finished between
    back: bool = False          # the last of them was not lost: it gave the run back

    @property
    def has_a_mesh(self) -> bool:
        state = _state_with(self.checkpoint.get("channel_values") or {}, self.writes)
        return self.next in _WITH_A_MESH or not self.next and state.get("executor_success") is True


def line(found: GoesOn) -> str:
    """The user's one line: from what the run goes on."""
    from meshpipeline.engineer import goes_on as GO
    return (GO.BACK_LINE if found.back else GO.LINE).format(what=GO.FINISHED if found.has_a_mesh else GO.LAST_STEP)


def stage_of(node: str) -> str:
    """The name a step speaks under (events.STAGES)."""
    name = node.removeprefix("node_")
    return "repair" if name.startswith("repair") else name if name in ("intake", "engine_select", "geometry_admission", "builder",
                                                                       "executor", "classifier", "reviewer") else "outcome"


def settings_of(state: Mapping[str, Any], *, source: Any = None, interpretation: Any = None) -> dict[str, str]:
    """A digest of each thing a run was asked with. The part is the file the user gave, by its bytes, and the unit it is read
    in: what a worker makes of it for itself carries the time it was written. A field nobody named here counts, unless it is empty:
    one that a later version has and nobody filled asks for nothing."""
    root = str(rtcfg.WORKSPACE_BASE)

    def plain(value: Any) -> str:
        return json.dumps(value, sort_keys=True, default=str).replace(json.dumps(root)[1:-1], "<work>")
    asked: dict[str, Any] = {k: v for k, v in state.items() if k not in NOT_THE_INPUT}
    asked["part"] = {"sha256": getattr(source, "sha256", ""), "unit": getattr(interpretation, "unit", ""),
                     "scale": getattr(interpretation, "scale_to_metres", "")}
    return {k: hashlib.sha256(plain(v).encode()).hexdigest()[:16] for k, v in asked.items() if v}


def _state_with(values: Mapping[str, Any], writes: list[Any]) -> dict[str, Any]:
    return {**values, **{channel: value for _task, channel, value in writes if not channel.startswith(("__", _TO))}}


def _files_at_hand(state: Mapping[str, Any], source_sha: str, holds: bool) -> bool:
    """Whether the files this state stands on are here: the part it goes on with (the one the user gave is fetched for every
    worker; a repaired one must be the very bytes), and the folder its mesh was built in. `holds`: the run's folder on this
    machine goes as far as this state."""
    from meshpipeline.contracts.geometry_source import MaterializedGeometry, sha256_of
    geometry = MaterializedGeometry.from_state(state.get("geometry") or None)
    if geometry is not None and geometry.ref.sha256 != source_sha:
        path = Path(geometry.path)
        if not holds or not path.is_file() or sha256_of(path)[0] != geometry.ref.sha256:
            return False
    built = str(state.get("openfoam_workspace") or "")
    return not built or holds and Path(built).is_dir()


def _last_step(metadata: Mapping[str, Any], writes: list[Any], checkpoint: Mapping[str, Any]) -> str:
    """The step that ended last: the one that wrote the state's newest channel."""
    seen = checkpoint.get("versions_seen") or {}
    ran = [n for n in seen if not n.startswith("__")]

    def newest(name: str) -> str:
        return max((str(v) for v in (seen.get(name) or {}).values()), default="")
    if writes:                      # (handed over and not yet saved: the step the state before it was going to)
        to = [c[len(_TO):] for c in checkpoint.get("channel_values") or {} if c.startswith(_TO)]
        return to[0] if to else ""
    return max(ran, key=newest, default="")


async def look(saver: Any, *, job_id: str, schema: Any, generation: int) -> int:
    """The claim the newest saved run of this job was begun under; 0 when no earlier worker saved a step."""
    for g in range(int(generation) - 1, 0, -1):
        got = await saver.aget_tuple(_thread(job_id, schema, g))
        if got is not None and (got.metadata or {}).get("source") != "input":
            return int((got.checkpoint.get("channel_values") or {}).get("execution_generation") or g)
    return 0


def _thread(job_id: str, schema: Any, generation: int) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{job_id}:s{schema}:g{int(generation)}", "checkpoint_ns": ""}}


def _to(checkpoint: Mapping[str, Any]) -> list[str]:
    return [c[len(_TO):] for c in checkpoint.get("channel_values") or {} if c.startswith(_TO)]


async def was_lost(saver: Any, *, job_id: str, schema: Any, generation: int) -> bool:
    """Whether the worker before this claim went before its run was over: one whose run had come to its end was asked anew."""
    for g in range(int(generation) - 1, 0, -1):
        got = await saver.aget_tuple(_thread(job_id, schema, g))
        if got is not None:
            return (got.metadata or {}).get("source") == "input" or bool(_to(got.checkpoint))
    return int(generation) > 1


async def _times_lost(saver: Any, found: GoesOn, *, job_id: str, schema: Any, generation: int, far: str) -> tuple[int, bool]:
    """How many workers in a row were lost going on from this state, the build no further than `far` each time; and whether the last
    of them gave the run back."""
    for g in range(int(generation) - 1, 0, -1):
        got = await saver.aget_tuple(_thread(job_id, schema, g))
        if got is None:                 # (lost before it had taken the run up)
            continue
        back = any(w[1] == GIVEN_BACK for w in got.pending_writes or [])
        was = ((got.metadata or {}).get("meshpipeline") or {}).get(LOST) if got.checkpoint["id"] == found.checkpoint["id"] else None
        before = int(was["n"]) if was and was["far"] == far else 0
        return before + (0 if back else 1), back
    return 1, False


async def given_back(saver: Any, config: Mapping[str, Any]) -> None:
    """This worker gives its run back: said with the state it stands at, so that nobody takes it for lost there. Never raises."""
    try:
        got = await saver.aget_tuple(config)
        if got is not None:
            await saver.aput_writes(got.config, [(GIVEN_BACK, True)], "given-back")
    except Exception as exc:  # noqa: BLE001 - the run is given back all the same
        logger.warning("that the run was given back is not written down (%s)", type(exc).__name__)


async def _newest_good(saver: Any, steps: Any, *, job_id: str, schema: Any, generation: int, settings: dict[str, str],
                       source_sha: str, here: Stands) -> GoesOn | None:
    for g in range(int(generation) - 1, 0, -1):
        newest = True
        async for got in saver.alist(_thread(job_id, schema, g)):
            meta = dict(got.metadata or {})
            if meta.get("source") == "input":
                break
            said = meta.get("meshpipeline") or {}
            kept = said.get(SETTINGS)
            if kept != settings:
                differ = sorted(k for k in {*settings, *(kept or {})} if (kept or {}).get(k) != settings.get(k))
                logger.warning("job %s begins again: what it was asked is not what the run before was asked (%s)", job_id,
                               ", ".join(differ) if kept else "not known")
                return None
            values = got.checkpoint.get("channel_values") or {}
            if all(n in steps for n in _to(got.checkpoint)):
                began = int(values.get("execution_generation") or g)
                writes = [w for w in got.pending_writes or [] if not w[1].startswith("__")] if newest else []
                holds = here.holds(g, int(said.get(FILES) or 0))
                for use in ([writes, []] if writes else [[]]):
                    if await asyncio.to_thread(_files_at_hand, _state_with(values, use), source_sha, holds):
                        return GoesOn(began, _last_step(meta, use, got.checkpoint), got.checkpoint, meta, use,
                                      next=None if use else next(iter(_to(got.checkpoint)), ""))
            newest = False
        # (nothing of that worker's can be gone on from here, its files went with its machine: the one before it)
    return None


async def go_on(saver: Any, steps: Any, *, job_id: str, schema: Any, generation: int, settings: dict[str, str], source: Any,
                now: Mapping[str, Any], here: Stands, how_far: Callable[[int], str] = lambda _began: "") -> GoesOn | None:
    """The last good step of an earlier worker's run, copied into this claim's own thread; None when there is none, and the run
    begins at its start. `saver`: this claim's fenced writer. `now`: what is this worker's own in the state (its deadline, its
    models, the part it fetched). `here`: how far the run's folder on this machine goes (application/run_folder.stands).
    `how_far`: how far the build of the run begun under that number had come."""
    sha = str(getattr(source, "sha256", "") or "")
    found = await _newest_good(saver, steps, job_id=job_id, schema=schema, generation=generation, settings=settings,
                               source_sha=sha, here=here)
    if found is None:
        return None
    far = await asyncio.to_thread(how_far, found.began)
    lost, back = await _times_lost(saver, found, job_id=job_id, schema=schema, generation=generation, far=far)
    found = found._replace(lost=lost, back=back)
    values = dict(found.checkpoint["channel_values"])
    mine = {k: v for k, v in now.items() if k != "geometry" and v is not None}
    # (the time for the model's own rounds is counted anew: what a lost worker had spent of it says nothing of this one's)
    mine["builder_deadline_epoch"] = 0.0
    if ((values.get("geometry") or {}).get("ref") or {}).get("sha256") == sha and now.get("geometry"):
        mine["geometry"] = now["geometry"]
    values.update({k: v for k, v in mine.items() if k in values})
    checkpoint = {**found.checkpoint, "channel_values": values}
    into = await saver.aput(_thread(job_id, schema, generation), checkpoint,
                            {**found.metadata, "meshpipeline": {LOST: {"n": lost, "far": far}}}, checkpoint["channel_versions"])
    by_task: dict[str, list[Any]] = {}
    for task, channel, value in found.writes:
        by_task.setdefault(task, []).append((channel, value))
    for task, writes in by_task.items():
        await saver.aput_writes(into, writes, task)
    logger.warning("job %s goes on after %s: an earlier worker %s (claim %d, begun under %d, lost here %d)", job_id,
                   found.after or "its start", "gave it back" if back else "was lost", generation, found.began, lost)
    return found


__all__ = ["FILES", "LOST", "NOT_THE_INPUT", "SETTINGS", "STARTS_AGAIN", "GoesOn", "given_back", "go_on", "line", "look",
           "settings_of", "stage_of", "was_lost"]
