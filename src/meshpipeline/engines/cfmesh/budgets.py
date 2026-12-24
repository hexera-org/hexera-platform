# Responsibility: Decide before cfMesh starts whether the plan's cells can fit the memory of the machine it runs on, and
# keep the case's record of what the run planned and did by itself (its count drive, its early stop).
# Owns: the memory estimate against the machine, the words of an early stop, and the record's file.
# Boundaries: pure arithmetic over the plan's numbers, plus one read of the case's run plan and of the machine's memory.
# It starts nothing and stops nothing: engines/cfmesh/native reads it.
"""EARLY STOP (LAD-cfd-32): before the mesher starts, the cells the plan asks for are priced in memory at the product's
own FLOW_GIB_PER_MCELL (contracts/mesh_machine, RUN-9) against what the machine the run is on allows. A plan that
cannot fit is not started: it goes one machine up at once (RUN-3's step up, minutes earlier than an out-of-memory
stop), and on the largest machine it is told with both numbers. The lab's wing planned 17.5 M cells (about 44 GiB) on
an 18 GB slot and was stopped twice for memory after 29 and 38 minutes.

There is no budget of time: cfMesh is stopped only when it no longer gets anywhere
(native.UntangleWatch, the shared stall window).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

#: LAD-cfd-32: a plan that cannot fit the machine's memory is not started.
EARLY_RULE = "LAD-cfd-32"
# TIME-29: a running cfMesh step says how far it is, from the tool's own log (passes, bad faces left).
#: Where a case records what its run planned and did by itself (beside the mesh, for the run's record).
BUDGET_FILE = "cfmesh_budget.json"


def planned_cells(workspace) -> int | None:
    """The cells the case in `workspace` was planned at (its run plan's `estimated_cells`), None when it has none."""
    from meshpipeline.engines.cfmesh.cfmesh_runner import planned_cells_on_record
    try:
        return planned_cells_on_record(workspace)
    except Exception:  # noqa: BLE001 - no plan read: nothing is priced
        return None


def cells_words(n: float) -> str:
    """'about 2.5 million cells', 'about 79,000 cells'."""
    n = float(n or 0.0)
    if n >= 1e6:
        return f"about {n / 1e6:.1f} million cells"
    if n >= 1e4:
        return f"about {round(n, -3):,.0f} cells"
    return f"about {n:,.0f} cells"


def record(workspace, **facts) -> None:
    """Add `facts` to the case's record (BUDGET_FILE). Never raises."""
    path = Path(workspace) / BUDGET_FILE
    try:
        have = json.loads(path.read_text()) if path.exists() else {}
        have = have if isinstance(have, dict) else {}
        have.update(facts)
        path.write_text(json.dumps(have, default=str))
    except (OSError, ValueError, TypeError):
        logger.debug("cfMesh record not written", exc_info=True)


def read_record(workspace) -> dict:
    try:
        got = json.loads((Path(workspace) / BUDGET_FILE).read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


# #
# the early stop (LAD-cfd-32)
# #

#: Share of what the machine allows that a run may plan to use (the memory watch stops a run at 92%: sandbox/liveness).
MEMORY_PLAN_SHARE = 0.9


def memory_need_gib(cells: float | None) -> float:
    """The memory a cfMesh run of `cells` planned cells needs (GiB), at the product's own per-cell figure."""
    from meshpipeline.contracts.mesh_machine import FLOW_GIB_PER_MCELL
    return max(0.0, float(cells or 0.0)) / 1e6 * float(FLOW_GIB_PER_MCELL)


def machine_gib() -> float | None:
    """What the machine (or container) this runs on allows, in GiB; None when it cannot be read."""
    try:
        from meshpipeline.sandbox.liveness import memory_in_use
        got = memory_in_use()
    except Exception:  # noqa: BLE001 - an unread machine starts the run as before
        return None
    if not got:
        return None
    return float(got[1]) / 2 ** 30


def memory_stop(cells: float | None, *, allowed_gib: float | None = None) -> dict | None:
    """LAD-cfd-32: {"need_gib", "allowed_gib", "words"} when a plan of `cells` cells cannot fit the memory the machine
    allows (`allowed_gib`, else read here) - the run is then not started; None when it fits or nothing is known."""
    need = memory_need_gib(cells)
    have = machine_gib() if allowed_gib is None else float(allowed_gib)
    if not cells or need <= 0.0 or not have or have <= 0.0:
        return None
    if need <= MEMORY_PLAN_SHARE * have:
        return None
    words = (f"a mesh of {cells_words(cells)} needs about {need:.0f} GB of memory, more than the "
             f"{have:.0f} GB this machine has")
    return {"need_gib": round(need, 1), "allowed_gib": round(have, 1), "cells": int(cells), "words": words,
            "rule": EARLY_RULE}


__all__ = ["BUDGET_FILE", "EARLY_RULE", "cells_words", "memory_need_gib", "memory_stop", "planned_cells",
           "read_record", "record"]
