# Responsibility: Verify a worker that is shut down while its run holds everything gives its job back to the queue well
#                 inside the seconds a machine going away has, against real PostgreSQL and Redis and a real SIGTERM.
# Boundaries: the worker is its main process, the process running the job, and the keeper; no mesh is made.
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
import uuid

import pytest

if not os.getenv("DATABASE_URL") or not os.getenv("REDIS_URL") or not os.getenv("MINIO_ENDPOINT"):
    pytest.skip("real PostgreSQL, Redis and MinIO endpoints are required", allow_module_level=True)

from tests._geometry_support import persisted_geometry

# dev-areen, 22 Dec 2026 14:16:58 PST: the shutdown of dev-areen-workers-vntn gave its containers 25 s; the run on it was
# not handed back in them, and its job stayed "running" for a worker that was gone.

_OWNER = "tenant-shutdown"
#: what a machine being taken back leaves a worker (deploy/gcp/scripts/create-worker-fleet.sh, WORKER_STOP_TIMEOUT)
_BUDGET_S = 25.0

_WORKER = r"""
import asyncio, json, os, signal, sys, time, uuid
from meshpipeline.runtime import worker_drain
if os.fork():                                                   # celery's main process
    signal.signal(signal.SIGTERM, lambda *_: worker_drain.request_drain())
    while True: time.sleep(60)
signal.signal(signal.SIGTERM, signal.SIG_IGN)                   # its pool process, running the job
from meshpipeline.application import lease_keeper
from meshpipeline.contracts.worker_drain import set_drain_probe
from meshpipeline.persistence.lease import LeaseRepository
from meshpipeline.persistence.session import get_db
from meshpipeline.runtime.composition import install_adapters
install_adapters()
set_drain_probe(worker_drain.drain_requested, worker_drain.drain_marks)
async def claim():
    async with get_db() as db:
        out = await LeaseRepository().claim_execution(db, uuid.UUID(sys.argv[1]), worker_token=uuid.uuid4(), backend="celery")
        await db.commit()
        return out[1]
keeper = lease_keeper.start(asyncio.run(claim()), interval_s=60)
print(json.dumps({"keeper": keeper.proc.pid}), flush=True)
while True: sum(range(1000000))                                 # one long step that lets nothing else run
"""


async def _rows(job_id: uuid.UUID) -> dict:
    from sqlalchemy import text

    from meshpipeline.persistence.session import dispose_engine, get_db
    async with get_db() as db:
        row = (await db.execute(text("select status::text as status, active_worker_token, lease_expires_at, "
                                     "execution_generation, pipeline_dispatch_state from simulation_jobs where id = :j"),
                                {"j": job_id})).mappings().one()
    await dispose_engine()
    return dict(row)


async def _claim_again(job_id: uuid.UUID):
    from meshpipeline.persistence.lease import LeaseRepository
    from meshpipeline.persistence.session import dispose_engine, get_db
    async with get_db() as db:
        got = await LeaseRepository().claim_execution(db, job_id, worker_token=uuid.uuid4(), backend="celery")
        await db.commit()
    await dispose_engine()
    return got


async def _seed(tmp_path) -> uuid.UUID:
    from meshpipeline.adapters.object_storage.factory import build_object_store
    from meshpipeline.application import dispatch_contract, pipeline_run  # noqa: F401  (registers the run's contract)
    from meshpipeline.contracts import object_storage
    from meshpipeline.contracts.geometry_units import LengthUnit, ResolutionBasis
    from meshpipeline.persistence.models import SimulationJob
    from meshpipeline.persistence.session import dispose_engine, get_db
    object_storage.set_object_store(build_object_store())
    jid = uuid.uuid4()
    async with get_db() as db:
        geom = await persisted_geometry(db, tmp_path=tmp_path, owner_id=_OWNER, filename="bracket.step", marker="shutdown",
                                        unit=LengthUnit.millimetre, basis=ResolutionBasis.file_declared)
        payload = dispatch_contract.build(
            job_id=str(jid), owner_id=_OWNER, geometry_source=geom.ref.to_payload(),
            geometry_interpretation=geom.interpretation_snapshot.to_payload(), request_txt="mesh it", mesh_engine="gmsh")
        db.add(SimulationJob(id=jid, owner_id=_OWNER, geometry_source_id=uuid.UUID(geom.source_id),
                             dispatch_payload=payload))
        await db.commit()
    await dispose_engine()
    return jid


def _queued(job_id: uuid.UUID) -> int:
    from meshpipeline.adapters._shared.redis_client import sync_client
    client = sync_client()
    return sum(1 for key in client.scan_iter("*simulation_jobs*") if client.type(key) in (b"list", "list")
               for message in client.lrange(key, 0, -1)
               if json.loads(message)["headers"].get("id") == str(job_id))


def test_a_worker_shut_down_in_one_long_step_gives_its_job_back_in_time(tmp_path):
    job = asyncio.run(_seed(tmp_path))
    worker = subprocess.Popen([sys.executable, "-c", _WORKER, str(job)], stdout=subprocess.PIPE, text=True,
                              start_new_session=True, env={**os.environ, "WORKER_STOP_SECONDS": str(_BUDGET_S)})
    try:
        assert worker.stdout is not None
        assert json.loads(worker.stdout.readline())["keeper"]
        assert asyncio.run(_rows(job))["status"] == "running"
        time.sleep(2.0)
        told = time.monotonic()
        os.kill(worker.pid, signal.SIGTERM)                     # what `docker stop` sends, to the main process alone
        row: dict = {}
        while time.monotonic() - told < _BUDGET_S:
            row = asyncio.run(_rows(job))
            if row["status"] == "pending" and row["lease_expires_at"] is None:
                break
            time.sleep(0.1)
        took = time.monotonic() - told
    finally:
        os.killpg(worker.pid, signal.SIGKILL)                   # ...and the end of the machine's seconds
        worker.wait()
    print(f"handed back after {took:.1f} s")
    assert row["status"] == "pending" and row["active_worker_token"] is None, f"not handed back in {_BUDGET_S:.0f} s: {row}"
    # the run had half of the time to stop by itself; the rest was the keeper's, with room to spare
    assert _BUDGET_S / 2 - 1 < took < _BUDGET_S - 5, f"handed back after {took:.1f} s of {_BUDGET_S:.0f}"
    assert _queued(job) == 1
    # a move, not a lost worker: the job's one automatic restart is still there for a real loss
    assert (row["pipeline_dispatch_state"] or "") != "rerun_worker_lost"
    # and the next worker takes it at once
    result, own = asyncio.run(_claim_again(job))
    assert own is not None, result
    assert own.execution_generation == row["execution_generation"] + 1
