# Responsibility: Keep a mesh that is BUILT and has PASSED the executor's gates from being lost to
# anything that goes wrong after that point - a reviewer that crashes, a checkpoint write, a
# notification - by finishing the run from the last state the graph saved.
# Owns: running the graph, finishing it from its last saved state on a late crash, and the rescue rule.
# Boundaries: decides nothing about the mesh. The rescued state goes through the ordinary terminal
# path, where final_result.review_inconclusive_caveat delivers it with a note that the review did
# not conclude - on a kept route. On Opus's run it carries what the reviewer step records there
# (agents/reviewer/visual.node_reviewer): Opus's own review of a mesh it built, else the plain
# not-reviewed line - never the older visual reviewer's marker (application R4).
"""lp_base, dev-areen 25 Oct: a valid mesh three hours in the making passed every gate, then the
reviewer raised (`f"{None:g}"` in agents/reviewer/visual.py) and the job failed. kart_chassis the
same night: a reviewer PASS, then a checkpoint write met a dead connection, and the job failed. In
both the mesh was fine and was thrown away.

THE RULE: once the executor has passed the mesh, an exception in a later step never fails the job.
The run is finished from the latest state the graph saved (the checkpoint of the last step that
completed; in memory on a MemorySaver run), and delivered:
  - with no review verdict yet, on a kept route: marked `reviewer_crashed`, which the terminal path
    delivers as a mesh whose review did not conclude, saying so (final_result.review_inconclusive_caveat), and
    as NOT REVIEWED, as the reviewer's own non-verdict says it (agents/reviewer/visual._nonverdict): never
    "passed", on the result screen or in the Mesh report (wave 11 F, reviewer_render R2);
  - with no review verdict yet, on Opus's run: what the reviewer step would have recorded (_opus_review):
    Opus's own review when Opus built and looked at the mesh, else the plain not-reviewed line;
  - with a verdict already in hand (the crash came after the review): as that verdict says.
Never rescued: a run whose executor did not pass, a mesh a gate failed, a dispute (the engineer's
flags need a judgement), and a fence refusal or a drain (another owner, or a hand-back, decides
those). A review that rejected the mesh does not block it: the measured limits decide (VER-5), the
rejection is a note and no rebuild follows it."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: The non-verdict a rescued run carries when its review never concluded. A `reviewer_` marker, so
#: the delivery predicate treats it as a review that did not finish (never as a mesh failure).
REVIEWER_CRASHED = "reviewer_crashed"


def _never_rescued(exc: BaseException) -> bool:
    from meshpipeline.application.worker_handoff import WorkerDraining
    from meshpipeline.contracts.event_stream import StaleExecutionPublish
    from meshpipeline.contracts.execution_guard import StaleWorkerFenced
    return isinstance(exc, (StaleWorkerFenced, StaleExecutionPublish, WorkerDraining))


def rescue(state: dict | None, exc: BaseException) -> dict | None:
    """The state to finish the run from, when `exc` came after the executor passed the mesh in
    `state` (the latest state the graph saved); None when it must be raised as before."""
    if not isinstance(state, dict) or _never_rescued(exc):
        return None
    if state.get("executor_success") is not True or state.get("executor_failed_gate"):
        return None
    verdict = str(state.get("reviewer_verdict") or "").strip().upper()
    if state.get("user_dispute"):
        return None
    # A review FAIL never blocks the rescue: the measured limits decide (VER-5), the review is a
    # note and no rebuild follows it, so the mesh the gates passed is delivered as the limits say.
    out = dict(state)
    if not verdict:
        opus = _opus_review(state)
        if opus is None:
            out["api_failure"] = REVIEWER_CRASHED
            # (a kept review that did not conclude is "not reviewed", as visual._nonverdict records it: the measured
            # limits then deliver the mesh as "delivered, not reviewed" - final_result NOT_REVIEWED)
            out["review_not_done"] = str(state.get("review_not_done") or "") or crashed_words()
        else:
            out.update(opus)
    return out


def crashed_words() -> str:
    """The plain line of a kept mesh whose review crashed before it concluded."""
    from meshpipeline.contracts.failure_cause import review_stopped_reason
    return (f"The final review of this mesh did not finish ({review_stopped_reason(REVIEWER_CRASHED)}), so it was "
            "not reviewed. Check the mesh before you rely on it.")


def _mark(rescued: dict) -> None:
    """The not-reviewed line of a rescued mesh, left in its workspace where the viewer payload reads it for the Mesh
    report (agents/reviewer/visual._mark_not_reviewed): the crash may have come before the reviewer wrote it."""
    words = str(rescued.get("review_not_done") or "")
    if not words:
        return
    from meshpipeline.agents.reviewer.visual import _mark_not_reviewed
    _mark_not_reviewed(str(rescued.get("openfoam_workspace") or ""), words, str(rescued.get("job_id") or ""))


def _opus_review(state: dict) -> dict | None:
    """On Opus's run, the review fields the reviewer step records there (agents/reviewer/visual.node_reviewer's Opus
    branches): a not-reviewed line already recorded stays; a mesh Opus built and looked at carries Opus's own review;
    a safety mesh Opus never looked at, or a mesh another mesher built, carries its plain not-reviewed line. None off
    Opus's run (the kept route's `reviewer_crashed` marker). Nothing is shown as reviewed when it was not."""
    from meshpipeline.pipeline import opus_run
    if not opus_run.owns(state):
        return None
    from meshpipeline.agents.reviewer.visual import (
        _ENGINEER_REVIEWED,
        _NOT_REVIEWED,
        _refused_check,
        not_built_by_opus_words,
    )
    done = str(state.get("review_not_done") or "")
    if done:
        return {**_NOT_REVIEWED, "review_not_done": done}
    if opus_run.builds(state):
        from meshpipeline.engines.fea_engineer import unreviewed_said
        unreviewed = unreviewed_said(str(state.get("openfoam_workspace") or ""))
        if not unreviewed:
            return dict(_ENGINEER_REVIEWED)
        words = unreviewed
    else:
        # (a check that refused the kept mesh is named, as the reviewer step names it: never "the checks passed")
        words = not_built_by_opus_words(str(state.get("engine") or ""), refused=_refused_check(state))
    return {**_NOT_REVIEWED, "reviewer_result": f"NOT REVIEWED\n(not reviewed: {words})",
            "reviewer_feedback": words, "review_not_done": words}


async def _say_quiet(said: str, rescued: dict, jlog: Any) -> None:
    """Why the run ended and that its finished mesh goes out, as one line of the run."""
    try:
        from meshpipeline.application.execution_publisher import execution_publisher
        await execution_publisher(str(rescued.get("job_id") or ""), agent="executor").anote(
            f"{said} The mesh it had finished is delivered.", op_id="went-quiet")
    except Exception:  # noqa: BLE001 - a line not said never changes the delivery
        jlog.warning("post-gate rescue: why the run ended was not said", exc_info=True)


async def run_to_end(graph, graph_input, config, *, jlog: Any = logger) -> dict:
    """graph.ainvoke - and if a step raises after the executor passed the mesh, the run finishes
    from the latest state the graph saved (graph.aget_state: the checkpoint of the last step that
    completed, read through the retrying saver) instead of failing (see `rescue`). Otherwise, or
    when that state cannot be read, the exception is raised unchanged. A graph nothing moves in any more
    (contracts/job_silence) ends the same way."""
    from meshpipeline.contracts.job_silence import JobSilent, unless_silent
    try:
        # (sync: a step is saved before the next one starts, so a worker lost in the next has lost nothing of it)
        return await unless_silent(graph.ainvoke(graph_input, config=config, durability="sync"))
    except Exception as exc:
        if _never_rescued(exc):
            raise
        try:
            snap = await graph.aget_state(config)
            latest = dict(getattr(snap, "values", None) or {})
        except Exception as read_exc:  # noqa: BLE001 - nothing to finish from: the crash stands
            jlog.warning("post-gate rescue: the last saved state could not be read (%s)", read_exc)
            raise exc from None
        rescued = rescue(latest, exc)
        if rescued is None:
            raise
        try:
            _mark(rescued)
        except Exception:  # noqa: BLE001 - the mark is a reading aid for the report; the mesh is the deliverable
            jlog.warning("post-gate rescue: the not-reviewed mark was not written")
        how = ("its review marked as not concluded" if rescued.get("api_failure") == REVIEWER_CRASHED
               else "marked not reviewed" if rescued.get("review_not_done")
               else f"with its {rescued.get('reviewer_verdict')} verdict")
        jlog.error("A step after the executor passed the mesh failed (%s: %s) - the mesh is "
                   "delivered from the last saved state, %s", type(exc).__name__, exc, how)
        if isinstance(exc, JobSilent):
            await _say_quiet(exc.said, rescued, jlog)
        try:
            from meshpipeline.metrics import inc as _minc
            _minc("post_gate_rescue", "pipeline")
        except Exception:  # noqa: BLE001 - metrics never change an outcome
            pass
        return rescued


__all__ = ["REVIEWER_CRASHED", "crashed_words", "rescue", "run_to_end"]
