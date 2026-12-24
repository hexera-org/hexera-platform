# Responsibility: Pick a job up again the moment the worker process running it dies mid-run, instead of when its lease runs out,
#                 and give it back when its worker shuts down and the run does not get to it.
# Boundaries: called by the lease keeper (application/lease_keeper) beside a run whose worker it saw die; ends that one claim and runs the stalled-job sweep - what the job becomes (re-run once, or failed truthfully) is the reaper's (application/maintenance/cleanup.py).
# Collaborates with: persistence/lease.py (end_lost_claim), runtime/maintenance_sweep.py (the ports a sweep publishes through).
"""dev, 3 Dec: the review's renderer segfaulted, the worker process died, and the job sat "running"
for forty minutes - a lease (15 min) lapsed for a whole further lease, then the next sweep - while the
user watched "Reviewing the mesh against your brief... Past 8 min - still running".

The lease keeper outlives its worker and holds the exact claim. When the worker dies it calls this:
the claim is ended as the reaper would find it a lease later (generation and token compared under
the row lock - persistence/lease.end_lost_claim), and the sweep runs at once, with the reaper's own
rules: one automatic re-run (said to the user), or a truthful failure for a job lost twice or out of
time. Seconds, not forty minutes. Double execution stays impossible: the dead worker's generation is
fenced by the reaper's release and the next claim's new generation, exactly as after a lapsed lease.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping

logger = logging.getLogger(__name__)

#: The longest the claim may take to end - the database may be slow, never a reason to hang the keeper.
END_CLAIM_TIMEOUT_S = 60.0


async def _end_claim(cfg: Mapping) -> bool:
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    import meshpipeline.settings.providers as provcfg
    from meshpipeline.application.lease_keeper import ownership_from
    from meshpipeline.persistence.lease import LeaseRepository
    own = ownership_from(cfg)
    engine = create_async_engine(provcfg.POSTGRES_DSN, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db:
            ended = await LeaseRepository().end_lost_claim(db, own)
            await db.commit()
        return bool(ended)
    finally:
        await engine.dispose()


def recover(cfg: Mapping, *, sweep=None) -> dict:
    """End the dead worker's claim and run the stalled-job sweep now. Returns what happened."""
    job = str(cfg["ownership"]["job_id"])
    ended = asyncio.run(asyncio.wait_for(_end_claim(cfg), END_CLAIM_TIMEOUT_S))
    if not ended:
        # over, cancelled or held by a newer worker meanwhile: nothing of this claim to pick up
        logger.info("lost worker: job %s is no longer this claim's - left as it is", job)
        return {"job_id": job, "claim_ended": False}
    if sweep is None:
        from meshpipeline.application.maintenance import cleanup
        from meshpipeline.runtime.maintenance_sweep import bind_ports
        bind_ports()
        sweep = cleanup.reap_stalled_jobs
    out = sweep()
    try:
        from meshpipeline.contracts import run_log
        run_log.flush(5.0)
    except Exception:  # noqa: BLE001 - a run-log line never holds the recovery
        pass
    return {"job_id": job, "claim_ended": True, "sweep": out}


def hold_machines(cfg: Mapping) -> bool:
    """RUN-4: the machines a running job holds, held on for it while its worker cannot (one long step in a CAD kernel stops
    every thread of the process, contracts/mesh_execution.hold_job_machines' own among them)."""
    from meshpipeline.adapters.mesh_execution.cloud_run_client import CloudRunMeshExecutor
    CloudRunMeshExecutor().renew_job(str(cfg["ownership"]["job_id"]))
    return True


async def _hand_back(cfg: Mapping) -> dict:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    import meshpipeline.settings.providers as provcfg
    from meshpipeline.application import worker_handoff
    from meshpipeline.application.lease_keeper import ownership_from
    engine = create_async_engine(provcfg.POSTGRES_DSN, poolclass=NullPool)
    try:
        return await worker_handoff.hand_back(async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False),
                                              ownership_from(cfg))
    finally:
        await engine.dispose()


def hand_back(cfg: Mapping) -> dict:
    """The worker of this claim is shutting down and its run has not stopped: give its job back now, from the keeper's process
    (application/lease_keeper), by the hand-back every run uses (application/worker_handoff.hand_back)."""
    from meshpipeline.adapters.delivery_guard.redis import RedisDeliveryGuard
    from meshpipeline.contracts import delivery_guard, run_log
    from meshpipeline.runtime.maintenance_sweep import bind_ports
    bind_ports()
    delivery_guard.set_delivery_guard(RedisDeliveryGuard())
    out = asyncio.run(_hand_back(cfg))
    try:
        run_log.flush(5.0)
    except Exception:  # noqa: BLE001 - a run-log line never holds the hand-back
        pass
    return out


__all__ = ["END_CLAIM_TIMEOUT_S", "hand_back", "recover"]
