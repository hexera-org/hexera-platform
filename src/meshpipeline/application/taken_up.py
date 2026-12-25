# Responsibility: What the worker that takes a run up says and settles before the run's next step: the user's one line, whether the
#   run got further since the worker before, and the step that is not run again.
# Boundaries: which state the run goes on from is application/run_goes_on's; inside a build the engineer says and settles it
#   itself (engineer/goes_on).
# Collaborates with: application/pipeline_run.py (its one caller), contracts/ended_twice.py, contracts/delivery_guard.py.
from __future__ import annotations

import logging
from pathlib import Path

import meshpipeline.settings.providers as provcfg
import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application import run_goes_on
from meshpipeline.application.execution_publisher import execution_publisher
from meshpipeline.contracts import delivery_guard, ended_twice
from meshpipeline.contracts.event_stream import StaleExecutionPublish

logger = logging.getLogger(__name__)


def turns_came(job_id: str, began: int) -> tuple[bool, str]:
    """How far the builds of the run begun under this claim came (engineer/goes_on.how_far)."""
    from meshpipeline.engineer.goes_on import how_far
    return how_far(Path(rtcfg.WORKSPACE_BASE) / str(job_id) / f"generation_{int(began)}", str(job_id))


async def say(job_id: str, generation: int, words: str, stage: str = "") -> None:
    """The one line of a worker that takes a run up. Under no stage the run box begins its steps again (contracts/run_rows.moves)."""
    try:
        await execution_publisher(job_id, agent=stage or None).anote(words, op_id=f"taken-up:g{generation}")
    except StaleExecutionPublish:
        raise
    except Exception:  # noqa: BLE001 - a line not said never stops the run
        logger.warning("the line of the run taken up was not said - job_id=%s", job_id, exc_info=True)


async def goes_on(job_id: str, generation: int, found: run_goes_on.GoesOn) -> None:
    """A run that goes on from an earlier worker's last good step: what its user reads, whether it got further since the worker
    before that, and the step that is not run again. Inside a build that is the engineer's own (engineer/goes_on)."""
    in_a_turn = found.next == "node_builder" and turns_came(job_id, found.began)[0]
    if found.lost <= 1:
        delivery_guard.got_further(job_id)
    if in_a_turn:
        return
    if found.lost <= 1 or found.next is None:
        await say(job_id, generation, run_goes_on.line(found), run_goes_on.stage_of(found.next or found.after))
        return
    await say(job_id, generation, ended_twice.said(found.next), run_goes_on.stage_of(found.next))
    if not found.next:
        raise ended_twice.StepEndedTwice("")
    ended_twice.not_again(job_id, found.next)


async def begun_before(job_id: str, generation: int) -> int:
    """The claim an earlier worker's run of this job was begun under (application/run_goes_on.look); 0 when there is none, or it
    cannot be read: the run then begins at its start."""
    if generation <= 1:
        return 0
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from meshpipeline.contracts.pipeline_state import STATE_SCHEMA_VERSION
    try:
        async with AsyncPostgresSaver.from_conn_string(
                provcfg.POSTGRES_DSN.replace("+asyncpg", "").replace("+psycopg", "")) as cp:
            return await run_goes_on.look(cp, job_id=job_id, schema=STATE_SCHEMA_VERSION, generation=generation)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not look for an earlier worker's run of job %s: %s", job_id, exc)
        return 0


__all__ = ["begun_before", "goes_on", "say", "turns_came"]
