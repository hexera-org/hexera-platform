# Responsibility: The speed table as the running product holds it: the measured seed (engineer/mesher_speed.json) folded with
#   every build's logged sample from the build ledger (part_builds.facts: volume mesher, threads, mesh seconds, count),
#   refreshed at most every REFRESH_S per process; and the machines a build may run on, with their recorded boot.
# Boundaries: reads only; a read that fails keeps what the process had (the seed at least). It decides nothing: the
#   options and their finish times are engineer/mesher_speed's, the pick is Opus's.
# Collaborates with: engineer/mesher_speed.py, engineer/session.py (state_plan refreshes it; set_* results read it),
#   persistence/repositories/build_repository.facts_with, application/build_ledger_record.speed_of (writes the sample),
#   contracts/mesh_machine.py (the big machines).
from __future__ import annotations

import logging
import time
from typing import Any

from meshpipeline.engineer import mesher_speed as MS

logger = logging.getLogger(__name__)

#: how long a process keeps the builds' samples before it reads the ledger again
REFRESH_S = 600.0
#: the newest builds read (every part's): the table keeps at most mesher_speed.BUILD_SAMPLES per cell of them
LEDGER_ROWS = 500
#: THE BIG-MACHINE PATH IS NOT CONNECTED FOR THE ENGINEER'S FEA BUILDS (21 Dec): they run in a child on the worker
#: (engineer/routes/gmsh_fea); the mesh job / VM route (contracts/mesh_execution, mesh_machine) runs the platform's
#: engines and the CFD routes' cases, not this build. Until a build can be sent there, its machines are listed to
#: Opus as not offered, with why, and never as a finish time it could pick.
BIG_MACHINES_CONNECTED = False

_CACHE: dict[str, Any] = {"seed": None, "observations": [], "at": 0.0}


def _seed() -> dict[str, Any]:
    if _CACHE["seed"] is None:
        _CACHE["seed"] = MS.seed()
    return _CACHE["seed"]


def cached() -> tuple[dict[str, Any], dict[str, Any]]:
    """(the seed, the table) from what this process last read: the seed alone before the first refresh."""
    seed_doc = _seed()
    return seed_doc, MS.table(seed_doc, _CACHE["observations"])


def observations_of(rows: list[dict]) -> list[dict]:
    """Each ledger facts row's sample (mesher_speed.observation), the ones that logged one, in the rows' order."""
    return [o for o in (MS.observation(f) for f in rows) if o]


async def refresh(db_factory: Any = None, *, force: bool = False) -> None:
    """Read the newest builds' samples from the ledger when this process's are older than REFRESH_S. Only on the
    database ledger (the product's); never raises."""
    if not force and time.monotonic() - float(_CACHE["at"] or 0.0) < REFRESH_S and _CACHE["at"]:
        return
    try:
        from meshpipeline.application import build_ledger as BL
        from meshpipeline.application.build_ledger_db import DbLedger
        if db_factory is None:
            if not isinstance(BL.backend(), DbLedger):
                return
            from meshpipeline.persistence.session import get_db as db_factory  # noqa: N813
        from meshpipeline.persistence.repositories.build_repository import BuildRepository
        async with db_factory() as db:
            rows = await BuildRepository().facts_with(db, "mesh_seconds", limit=LEDGER_ROWS)
        _CACHE["observations"] = observations_of(rows)
        _CACHE["at"] = time.monotonic()
    except Exception:  # noqa: BLE001 - the table stands on what it had
        logger.info("speed table: the builds' samples were not read", exc_info=True)


def machines(seed_doc: dict[str, Any] | None = None, *, worker_vcpus: int | None = None) -> list[MS.Machine]:
    """The machines an engineer's build may run on: this worker (warm, its own vCPUs), then the big-machine path's -
    the Cloud Run mesh job, the speed machine's fallback and the speed machine (contracts/mesh_machine) - each with the
    boot the seed records (None: never recorded) and whether the build can run there (BIG_MACHINES_CONNECTED)."""
    from meshpipeline.contracts import mesh_machine as MM
    if worker_vcpus is None:
        from meshpipeline.engineer.routes.gmsh_fea import machine_cpus
        worker_vcpus = machine_cpus()
    seed_doc = _seed() if seed_doc is None else seed_doc
    fallback = MM.speed_fallback()
    return [
        MS.Machine("worker", "this worker", int(worker_vcpus), warm=True, boot_s=0.0),
        MS.Machine("cloud_run_job", "the standard mesh machine", MM.CLOUD_RUN_CPUS,
                   boot_s=MS.boot_of(seed_doc, "cloud_run_job"), connected=BIG_MACHINES_CONNECTED),
        MS.Machine(fallback.name, f"a {fallback.cores}-core machine", fallback.cpus,
                   boot_s=MS.boot_of(seed_doc, fallback.name), connected=BIG_MACHINES_CONNECTED),
        MS.Machine(MM.SPEED_MACHINE.name, f"a faster machine ({MM.SPEED_MACHINE.cores} cores)", MM.SPEED_MACHINE.cpus,
                   boot_s=MS.boot_of(seed_doc, MM.SPEED_MACHINE.name), connected=BIG_MACHINES_CONNECTED),
    ]


def reset() -> None:
    """Forget what this process read (tests)."""
    _CACHE.update(seed=None, observations=[], at=0.0)


__all__ = ["BIG_MACHINES_CONNECTED", "LEDGER_ROWS", "REFRESH_S", "cached", "machines", "observations_of", "refresh",
           "reset"]
