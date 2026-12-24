# Responsibility: Run the builder node: one build attempt, from prepared context to a submitted mesh or a refusal.
# Boundaries: the node seam; the attempt's mechanics belong to attempt.py and the loop, and the tools belong to tools/.
# Collaborates with: agents/builder/attempt.py, agents/loop/ and agents/builder/tools/.
from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.application.execution_publisher import execution_publisher

logger = logging.getLogger(__name__)

# PipelineState is the inter-node contract (defined in graph.py). Imported under
# TYPE_CHECKING only - annotations are strings here, so this adds typing/IDE support
# without a runtime import (which would cycle: graph imports these node modules).
if TYPE_CHECKING:
    from meshpipeline.contracts.event_stream import ExecutionEventPublisher
    from meshpipeline.contracts.pipeline_state import PipelineState

from meshpipeline.agents.builder import attempt as attempt_mod
from meshpipeline.agents.builder import attempt_capture, invoke, no_progress, turn_patch
from meshpipeline.agents.builder import budget as budget_mod
from meshpipeline.agents.builder import noop as noop_mod


async def _until_silent(work, *, job_id: str) -> invoke.TurnOutcome:
    """The attempt's work, for as long as anything moves in it. A silent attempt is stopped and ends as the job's own
    guard's trip, so the run goes on: to a sound mesh an earlier attempt left, when there is one (CFDREQ-28)."""
    from meshpipeline.contracts.job_silence import JobSilent, unless_silent
    try:
        return await unless_silent(work)
    except JobSilent as quiet:
        logger.warning("Builder: %s The attempt is stopped - job_id=%s", quiet.said, job_id)
        return invoke.TurnOutcome(timed_out=True, quiet_s=quiet.quiet_s)


async def node_builder(state: PipelineState) -> dict:
    mode = state.get("builder_mode", "initial")
    job_id = state["job_id"]

    # FENCE - before ANY builder work (model calls, workspace scaffolding, geometry staging).
    # A superseded worker must not spend model budget or touch a workspace a newer generation owns.
    # This stays in the node because it is the ADMISSION point: anywhere later, preparation would
    # already have begun.
    from meshpipeline.application import execution_fence as _fence
    await _fence.assert_current_owner("builder node admission")

    logger.info("Builder starting - job_id=%s mode=%s", job_id, mode)
    # THE one publisher for this build. Every event the builder reaches - its own, the
    # shared loop's, the Snappy driver's, the planner's and the trace - is published
    # through this object, so a generation that has lost the job cannot narrate it.
    _publish = execution_publisher(job_id, agent="builder")

    from meshpipeline.contracts import narration
    kind, words = narration.stage_words("staging")
    # (what is said before a run's first attempt begins stands on the page's first row; a later attempt says it itself)
    speaks = [_publish if mode == "retry" else _of_the_part(job_id)]
    await narration.astep(speaks[0], kind, words, op_id=f"staging:{state.get('retry_count', 0) + 1}")
    # what the run says of itself while no mesher of it is listened to: the part's surface drawn for a plan
    from meshpipeline.contracts import mesh_progress
    between = mesh_progress.narrating(lambda: speaks[0], asyncio.get_running_loop(), op_prefix=f"between:{state.get('retry_count', 0) + 1}")
    # (a CAD kernel works here: never on the loop, where it would hold the run's own sign of life)
    with mesh_progress.relaying(between):
        attempt = await asyncio.to_thread(attempt_mod.prepare, state, job_id=job_id, mode=mode)
    from meshpipeline.contracts.progress_clock import native_seconds
    budget = budget_mod.settle(carried_epoch=state.get("builder_deadline_epoch", 0.0), native_s=native_seconds())

    def _patch(*, retry_count: int, noop_count: int = 0, api_failure: str = "",
               stop: str = "", workspace: str = "") -> dict:
        return turn_patch.TurnPatch(
            workspace=workspace or str(attempt.workspace), request_txt=attempt.request_txt,
            review_brief_txt=attempt.review_brief_txt, deadline_epoch=budget.deadline_epoch,
            retry_count=retry_count, noop_count=noop_count, api_failure=api_failure,
            flag_responses=attempt_mod.flag_responses(attempt.workspace), stop=stop).state()

    # A DRIVER (Opus, or an engine's own) has no clock: it ends when nothing moves in it (TIME-5). The budget is
    # the older model loop's alone
    if budget.exhausted and not invoke.takes_driver(attempt, state):
        # Aggregate budget exhausted: fail TRUTHFULLY without another expensive attempt. Nothing
        # is authored, and no execution success is written - the executor still owns that verdict.
        logger.error("Builder aggregate budget exhausted (%ds total) - job_id=%s: failing "
                     "truthfully", bcfg.BUILDER_TOTAL_TIMEOUT_SECONDS, job_id)
        # a JOB GUARD (docs/RULES.md TIME-5): it ends the run as ran out of time, and decides
        # nothing else - recorded so the run's record says a clock ended it
        from meshpipeline.contracts.work_limits import TIME_JOB_GUARD
        from meshpipeline.engines.determinism import note_guard_trip
        note_guard_trip("builder.total", rule=TIME_JOB_GUARD,
                        guard_s=float(bcfg.BUILDER_TOTAL_TIMEOUT_SECONDS))
        await _publish.anote("Mesh design exceeded its overall time budget",
                             op_id=f"budget-exhausted:{attempt.retry_count}")
        # the run ends on what the LAST attempt ended on, never on this attempt's empty workspace
        # (attempt.stop_without_building: an FEA guard trip used to read as a mesher crash)
        return _patch(noop_count=state.get("builder_noop_count", 0),
                      **attempt_mod.stop_without_building(attempt.workspace, state,
                                                          stopped=attempt_mod.STOPPED_TIME_SPENT))

    if attempt.is_retry:
        # No-progress stop: the same gate rejecting for the same reason twice means the last
        # attempt changed nothing about the outcome - another attempt re-buys the same
        # rejection (the combining-wye bought four). Record the failure that caused THIS
        # attempt, and halt truthfully if it is identical to the one that caused the last.
        _sig = no_progress.failure_signature(state)
        no_progress.record_failure(attempt.workspace, _sig)
        if no_progress.repeats_previous(attempt.workspace, _sig):
            logger.error("Builder no-progress stop: gate '%s' rejected identically on two "
                         "consecutive attempts - failing truthfully instead of retrying - "
                         "job_id=%s", (_sig or {}).get("gate"), job_id)
            await _publish.anote(
                "Stopping: the last attempt failed the same check, the same way. Retrying "
                "cannot fix this - the failure needs a different input or a code change.",
                op_id=f"no-progress:{attempt.retry_count}")
            return _patch(noop_count=state.get("builder_noop_count", 0),
                          **attempt_mod.stop_without_building(
                              attempt.workspace, state, stopped=attempt_mod.STOPPED_NO_PROGRESS))

    # THE ENGINE COULD NOT PREPARE ITS INPUT (attempt._record_staging_failure): nothing is run, and
    # the attempt's closing note says why. Running the builder on without the staged input only
    # spends model time looking for a file that was never written (job a76e3ca1: 15 minutes), and
    # the recorded reason - not "the mesher stopped" - is what the executor reports.
    _staging = attempt_mod.staging_failure(attempt.workspace)
    if _staging is not None and (_staging.facts or {}).get("ours"):
        # ...unless the failure was OURS (a disk write, memory, a time limit): nothing about the
        # file, and possibly gone next time. It goes to the infrastructure replay, which prepares
        # this same attempt again - never to the executor as the file's refusal.
        logger.error("Builder: engine staging failed on our side - handing the attempt to the "
                     "infrastructure replay - job_id=%s: %s", job_id, _staging.builder_text)
        return _patch(retry_count=attempt.retry_count,
                      api_failure=attempt_mod.STAGING_SYSTEM_FAILURE)

    authored_before = (noop_mod.authored_digest(attempt.workspace, attempt.engine)
                       if attempt.is_retry else "")

    async def begins() -> None:
        speaks[0] = _publish
        await _publish.aattempt(attempt.retry_count)
        await _publish.anote("Designing the mesh", op_id=f"designing:{attempt.retry_count}")
    # A RUN'S FIRST ATTEMPT BEGINS ONCE THE PART IS READ (contracts/attempt_start): what is said until then is the part being
    # made ready, on the page's first row
    from meshpipeline.contracts import attempt_start as START
    waits = _staging is None and not attempt.is_retry and invoke.reads_the_part_first(attempt, state)
    if not waits:
        await begins()
    # this attempt has not said its design yet (contracts/mesh_design)
    from meshpipeline.contracts import mesh_design
    mesh_design.begin(job_id)

    # THE ATTEMPT'S RECORD OF NATIVE RUNS opens here: every mesher this attempt starts is recorded
    # (contracts/mesh_execution.run_mesh), so the executor can tell "no mesher was started" from "a
    # mesher crashed", and the closing note below says which.
    from meshpipeline.contracts.mesh_execution import meshers_started, native_runs, open_native_record
    open_native_record(attempt.workspace)

    # Supersession and cancellation propagate out of here untouched: a stale generation writes
    # nothing, and a cancelled attempt is not a failed one.
    if _staging is None:
        # THE ATTEMPT'S GUARD TRIPS (docs/RULES.md TIME-3, TIME-5): every guard clock that trips
        # while this attempt is built - a measurement in the driver, the attempt's own clock - is
        # written beside its case, where the executor reads it and ends the attempt as ours.
        from meshpipeline.contracts.work_limits import TIME_JOB_GUARD
        from meshpipeline.engines import determinism as _det
        # ...and the workspace as the attempt found it, so a guard replay starts from there
        _det.mark_attempt_start(attempt.workspace)
        with (_det.recording() as _attempt_rec, mesh_progress.relaying(between),
              START.held(begins, _of_the_part(job_id)) if waits else contextlib.nullcontext()):
            outcome = await _until_silent(
                invoke.run_attempt(attempt, state, job_id=job_id, publish=_publish,
                                   timeout_s=int(budget.attempt_timeout_s)), job_id=job_id)
            await START.open_now()
            if outcome.timed_out:
                _det.note_guard_trip("builder.attempt", rule=TIME_JOB_GUARD, quiet_s=outcome.quiet_s, guard_s=(
                    float(budget.attempt_timeout_s) if outcome.quiet_s is None else None))
        _det.write_guard_trips(attempt.workspace, [
            t for t in _attempt_rec.guard_trips
            if t not in _det.guard_trips(attempt.workspace)])
    else:
        logger.error("Builder: engine staging failed - the attempt ends on it, nothing runs - "
                     "job_id=%s: %s", job_id, _staging.builder_text)
        outcome = invoke.TurnOutcome()

    if outcome.provider_failed:
        attempt_capture.record_attempt(job_id, attempt=attempt, outcome=outcome)
        # An API failure routes to the failure sink; execution truth is the executor's to write.
        return _patch(retry_count=attempt.retry_count, api_failure=outcome.api_failure)

    if outcome.asked_user:
        # OPUS ASKED THE USER A QUESTION before it built (invoke.STOP_ASKED_USER): its question is already said, so no
        # closing note follows it; the stop reaches the graph, which ends the run waiting on the answer - never the
        # executor, whose "nothing built" would read as a mesher failure
        logger.info("Builder stop: the engineer asked the user a question - the run waits on the answer - "
                    "job_id=%s", job_id)
        attempt_capture.record_attempt(job_id, attempt=attempt, outcome=outcome)
        return _patch(retry_count=attempt.retry_count, noop_count=state.get("builder_noop_count", 0),
                      stop=outcome.driver_stop)

    # (wave 5 B, reviewer D1: the "review's retry wrote the reviewed case again" stop is gone - since VER-5 no review
    # sends a validated mesh back to the builder but a user's dispute, and a dispute asks for a new mesh)
    if _staging is not None:
        # an ordinary turn that authored nothing - never a no-op of the builder's making
        verdict = noop_mod.NoopVerdict(
            repeated=False, consecutive=int(state.get("builder_noop_count", 0) or 0),
            retry_count=attempt.retry_count)
    else:
        verdict = noop_mod.assess(
            before=authored_before,
            after=(noop_mod.authored_digest(attempt.workspace, attempt.engine)
                   if authored_before else ""),
            carried_count=state.get("builder_noop_count", 0),
            retry_count=attempt.retry_count)
        if verdict.repeated:
            logger.warning("Builder retry no-op: authored mesh spec unchanged - hash=%s "
                           "consecutive_noops=%d - job_id=%s",
                           authored_before, verdict.consecutive, job_id)
        if verdict.budget_exhausted:
            logger.error("Builder: %d consecutive no-ops - exhausting retry budget - job_id=%s",
                         verdict.consecutive, job_id)
        logger.info("Builder finished - job_id=%s mode=%s attempt=%d workspace=%s",
                    job_id, mode, attempt.retry_count, attempt.workspace)

    # THE ATTEMPT'S ONE CLOSING NOTE, whichever way it ended. An engine's deterministic driver
    # takes no tool steps, so "0 steps" read as "did nothing" on every snappy attempt - count
    # steps only where there are steps to count. And only a mesh is "built": an attempt that
    # stopped before its mesher said "Mesh built" too (jobs d20ad762, 26f5429a).
    _steps = len(attempt.tool_calls)
    # THE DESIGN THIS ATTEMPT MESHED, for every engine (contracts/mesh_design): the engine's own
    # path says it as its mesher starts; this catches a path that never did.
    if _staging is None:
        from meshpipeline.engines.live_estimate import planned_live_count
        from meshpipeline.pipeline import opus_run
        await mesh_design.apublish(_publish, job_id=job_id, workspace=attempt.workspace,
                                   planned=planned_live_count(attempt.engine, attempt.workspace),
                                   attempt=attempt.retry_count, unsaid_only=True, opus=opus_run.owns(state))
    await _publish.anote(
        _staging_note(attempt, _staging) if _staging is not None
        else _closing_note(attempt, _steps,
                           meshers_started(native_runs(attempt.workspace))),
        op_id=f"built:{attempt.retry_count}")

    attempt_capture.record_attempt(job_id, attempt=attempt, outcome=outcome, noop=verdict)
    return _patch(retry_count=verdict.retry_count, noop_count=verdict.consecutive)


def _of_the_part(job_id: str) -> ExecutionEventPublisher:
    """Who says what goes on while the part is made ready, before the attempt begins: the page's first row."""
    return execution_publisher(job_id, agent="geometry_admission")


def _staging_note(attempt, refusal) -> str:
    from meshpipeline.contracts.failure_cause import clean_reason, engine_who
    facts = refusal.facts or {}
    who = engine_who(facts, str(attempt.engine or ""), "the engine", article="the")
    return (f"{who[:1].upper()}{who[1:]} could not prepare its input from your file: "
            f"{clean_reason(facts.get('reason')) or 'staging failed'}. No mesher was started.")


def _closing_note(attempt, steps: int, started: int | None) -> str:
    """What the attempt produced, said as what it was: a mesh on disk (the engine's declared
    deliverable marker), no mesher started at all, or no mesh on disk otherwise. A record this
    process does not have (None) claims nothing beyond whether the mesh is on disk."""
    from meshpipeline.engines.registry import get_spec
    try:
        d = get_spec(attempt.engine).deliverable
        built = d is not None and (attempt.workspace / d.marker).exists()
    except Exception:  # noqa: BLE001 - a note never decides anything
        built = True
    if built:
        return f"Mesh built - {steps} steps" if steps else "Mesh built"
    if started == 0:
        return "No mesh was built: the mesher was not started in this attempt"
    return "No mesh came out of this attempt"
