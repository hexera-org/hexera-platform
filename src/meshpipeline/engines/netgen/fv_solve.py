# Responsibility: the FV pressure-Poisson solve netgen/solvability.check_solvability runs on a Netgen polyMesh.
# Boundaries: numbers only; checkMesh and the passage count are netgen/solvability's.
# ENGINE-LOCAL copy of engines/cfmesh/solvability.py (each OpenFOAM-family bundle owns its stack; divergence allowed).
# Netgen hands over a finished polyMesh (gmshToFoam), so the delivery, quality and solvability machinery is cfMesh's;
# comments that tell cfMesh's history are kept as they were.
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pyamg
import scipy.sparse.linalg as spla

logger = logging.getLogger(__name__)

_REQUIRED_REDUCTION = 1.0e-6

_MAX_ITERS = 5000


def _read_foam_labels(path: Path):
    from meshpipeline.engines.foam_labels import read_foam_labels
    return read_foam_labels(path)


def _assemble_pinned_laplacian(owner, neigh, n_cells: int, pins=(0,)):
    """The FV graph Laplacian L = D - A (A[i,j] = A[j,i] = 1 per internal face, duplicates
    summed) with cell 0 pinned as the reference pressure: row 0 and column 0 cleared, L[0,0] = 1,
    so the pure-Neumann operator is SPD. Every other diagonal keeps its full degree.

    Assembled ONCE, straight into CSR with 32-bit indices. The previous route went COO -> CSR ->
    +diag -> CSR -> LIL -> CSR, and the LIL copy - two Python lists per row, ~50 M Python objects
    on shell_tube_bundle_009's 7.3 M-cell mesh - is what took the worker past its 8 GiB limit;
    the kernel killed it (WorkerLostError) and the job sat 'running' for four hours.
    """
    import scipy.sparse as sp

    idx = np.int32 if n_cells < 2**31 - 1 else np.int64
    owner = np.asarray(owner, dtype=np.int64)
    neigh = np.asarray(neigh, dtype=np.int64)
    # Degree counts every internal face, including those on cell 0's row/column: pinning clears
    # cell 0's couplings, not its neighbours' diagonals.
    deg = (np.bincount(owner, minlength=n_cells) + np.bincount(neigh, minlength=n_cells)).astype(np.float64)
    # one reference pressure per passage: a mesh of several separate passages (each with its own
    # openings) is solvable when every passage is, and each one's pressure is fixed on its own
    pinned = np.zeros(n_cells, dtype=bool)
    pinned[np.asarray(list(pins), dtype=np.int64)] = True
    deg[pinned] = 1.0
    keep = ~pinned[owner] & ~pinned[neigh]
    o = owner[keep].astype(idx, copy=False)
    n = neigh[keep].astype(idx, copy=False)
    diag = np.arange(n_cells, dtype=idx)
    rows = np.concatenate([o, n, diag])
    cols = np.concatenate([n, o, diag])
    del o, n, diag
    data = np.concatenate([np.full(rows.size - n_cells, -1.0), deg])
    del deg
    L = sp.csr_matrix((data, (rows, cols)), shape=(n_cells, n_cells))
    del rows, cols, data
    L.sum_duplicates()
    return L


def _passage_pins(owner, neigh, n_cells: int, passages: int) -> tuple[int, ...]:
    """The cells whose pressure is pinned: cell 0, or - for a mesh of `passages` separate passages
    (engines/cfmesh/native.PASSAGES_FILE) whose cells fall into exactly that many connected groups -
    the first cell of each group. Any other split stays pinned at cell 0 alone, so an orphan region
    in a one-passage mesh is still found unsolvable."""
    if passages <= 1:
        return (0,)
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    g = coo_matrix((np.ones(len(owner)), (owner, neigh)), shape=(n_cells, n_cells))
    n, lab = connected_components(g, directed=False)
    if n != passages:
        return (0,)
    first = np.full(n, -1, dtype=np.int64)
    order = np.arange(n_cells)[::-1]
    first[lab[order]] = order            # the smallest cell index of each group wins
    return tuple(int(c) for c in first)


def _solve_fv_laplacian(owner, neigh, n_cells: int, metrics_out: dict, passages: int = 1) -> tuple[bool, str] | None:

    if n_cells < 2:
        return None  # trivial mesh: nothing solved, so no solve is claimed (the executor skips None)
    # cfMesh/OpenFOAM may store `neighbour` as length-nFaces with -1 marking
    # boundary faces (which create no cell-cell coupling). Keep only faces whose
    # owner AND neighbour are real interior cells in [0, n_cells); otherwise a -1
    # index detonates coo_matrix ("negative axis index").
    owner = np.asarray(owner, dtype=np.int64)
    neigh = np.asarray(neigh, dtype=np.int64)
    valid = (owner >= 0) & (neigh >= 0) & (owner < n_cells) & (neigh < n_cells)
    if not bool(valid.all()):
        owner = owner[valid]
        neigh = neigh[valid]
    if owner.size == 0:
        return None  # no internal connectivity to test (degenerate): nothing solved, nothing claimed
    L = _assemble_pinned_laplacian(owner, neigh, n_cells, pins=_passage_pins(owner, neigh, n_cells, passages))
    del owner, neigh

    rng = np.random.default_rng(0)
    b = rng.random(n_cells)
    b[0] = 0.0
    b_norm = float(np.linalg.norm(b))
    if b_norm <= 0.0:
        return False, "[UNSOLVABLE] internal error: zero RHS norm"

    try:
        ml = pyamg.smoothed_aggregation_solver(L)
        M = ml.aspreconditioner()
    except Exception as exc:
        logger.exception("solvability(polyMesh): pyamg setup failed")
        return False, (
            f"[UNSOLVABLE] AMG preconditioner setup failed on the FV pressure "
            f"operator: {type(exc).__name__}: {exc}. The cell-connectivity graph "
            f"is too degenerate to coarsen - typically a disconnected/orphan region.")

    iters_count = [0]
    try:
        # A singular operator (disconnected region) makes CG diverge - silence the
        # expected overflow/invalid-value warnings; we detect non-convergence below.
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            x, info = spla.cg(L, b, rtol=_REQUIRED_REDUCTION, maxiter=_MAX_ITERS, M=M,
                              callback=lambda _xk: iters_count.__setitem__(0, iters_count[0] + 1))
            final_residual = float(np.linalg.norm(L @ x - b) / b_norm)
    except Exception as exc:
        logger.exception("solvability(polyMesh): PCG raised")
        return False, f"[UNSOLVABLE] PCG raised on the FV pressure operator: {type(exc).__name__}: {exc}"

    iters = iters_count[0]
    if not np.isfinite(final_residual):
        final_residual = 1e30  # JSON-safe sentinel for a diverged (singular) solve
    converged = (info == 0) and (final_residual < _REQUIRED_REDUCTION * 10)
    metrics_out.update({"iters": iters, "residual": final_residual, "info": int(info)})

    if converged:
        logger.info("solvability(polyMesh): PASS - n_cells=%d iters=%d residual=%.2e",
                    n_cells, iters, final_residual)
        return True, ""
    logger.info("solvability(polyMesh): REJECT - n_cells=%d iters=%d residual=%.2e info=%d",
                n_cells, iters, final_residual, info)
    return False, (
        f"[UNSOLVABLE] The discrete pressure-Poisson operator assembled from the "
        f"polyMesh did not converge under PCG+AMG (residual {final_residual:.2e}, "
        f"target {_REQUIRED_REDUCTION:.0e}, {iters} iters over {n_cells} cells). "
        f"This usually means a disconnected region or near-singular connectivity. "
        f"Check for orphan cells / multiple mesh regions and rebuild with a single "
        f"connected domain.")


