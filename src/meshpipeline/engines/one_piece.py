# Responsibility: Whether a finished flow mesh is in one piece for each space it was meshed as: cells that touch no other piece have no flow
#   into them, and no other check refuses them.
# Boundaries: a finished mesh. checkMesh counts the pieces on every mesh; they are counted here only where its record has no number.
# Collaborates with: engines/bodyfit/solvability.py and engines/snappy/solvability.py (each with its own checkMesh), pipeline/delivery_checks.py.
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines import child_says
from meshpipeline.engines.foam_labels import read_foam_labels

logger = logging.getLogger(__name__)


def recorded(workspace: Path) -> bool:
    """Whether the mesh check's record says how many pieces there are, so that nothing of the mesh is to be read."""
    try:
        return bool(json.loads((Path(workspace) / "mesh_quality.json").read_text(encoding="utf-8")).get("regions"))
    except (OSError, ValueError, AttributeError):
        return False


def count(workspace: Path) -> int | None:
    """The pieces the cells hang together in, from which cells touch; None when that cannot be read (a binary mesh)."""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    mesh = Path(workspace) / "constant" / "polyMesh"
    child_says.say("trial_solve", "Reading which cells touch")
    neigh, owner = read_foam_labels(mesh / "neighbour"), read_foam_labels(mesh / "owner")
    if owner is None or neigh is None or owner.size == 0:
        logger.warning("the pieces of the mesh were not counted: which cells touch could not be read")
        return None
    n_cells = 1 + max(int(owner.max()), int(neigh.max()) if neigh.size else 0)
    a, b = owner[:neigh.size].astype(np.int32, copy=False), neigh.astype(np.int32, copy=False)
    del owner, neigh
    child_says.say("trial_solve", "Counting the pieces they hang together in")
    return int(connected_components(sp.coo_matrix((np.ones(a.size, dtype=np.int8), (a, b)), shape=(n_cells, n_cells)), directed=False)[0])


def check(workspace: Path, check_mesh: Callable[[Path], dict], metrics: dict[str, Any] | None = None) -> tuple[bool, str] | None:
    """(whether it is, what is wrong); None when it cannot be told. `check_mesh`: the mesher's own checkMesh, whose record on the mesh is
    taken when there is one. `metrics` gets `regions` and `passages`, the spaces the mesh was made for."""
    from meshpipeline.cad.fluid_passages import passages_side_by_side
    ws, said = Path(workspace), metrics if metrics is not None else {}
    if not (ws / "constant" / "polyMesh" / "owner").exists():
        return False, "[UNSOLVABLE] constant/polyMesh/owner is missing: there is no volume mesh"
    try:
        q = check_mesh(ws)
    except Exception as exc:  # noqa: BLE001 - told as what it is
        return False, f"[UNSOLVABLE] checkMesh could not run on the polyMesh: {type(exc).__name__}: {exc}"
    if fatal := q.get("fatal"):
        return False, (f"[UNSOLVABLE] checkMesh reports fatal topology defects ({', '.join(fatal)}) in the polyMesh - no solver or scheme "
                       "can integrate over cells with these errors.")
    pieces, spaces = q.get("regions") or count(ws), passages_side_by_side(ws)
    if pieces is None:
        return None
    said.update(regions=int(pieces), passages=spaces)
    logger.info("the mesh is in %d piece(s), made for %d space(s)", pieces, spaces)
    return (True, "") if pieces <= spaces else (False, (
        f"[UNSOLVABLE] the mesh falls apart into {int(pieces)} disconnected regions where it was meshed as {spaces} passage(s): a "
        "pocket of cells no flow can reach, so the pressure equation has no single solution there."))


__all__ = ["check", "count", "recorded"]
