# Responsibility: Hand gmsh a fill's size law as a field of its own (the law's values on an octree as fine as the law asks), so gmsh reads the sizes itself, on all its threads, instead of asking a Python function for every point.
# Boundaries: it changes no size: the law is the caller's (engines/bodyfit/internal_mesh.py), its values are read at the octree's corners and gmsh interpolates between them. A law that cannot be read many points at once stays gmsh's callback.
# Collaborates with: engines/bodyfit/internal_mesh.py (the inside fills), engines/determinism.py (the threads of a fill gmsh sizes itself).
from __future__ import annotations

import logging
import time
from collections.abc import Callable

import numpy as np

logger = logging.getLogger(__name__)

#: an octree cell is at most this many of the smallest cells asked in it long: the law is straight lines between places,
#: so what gmsh reads inside a cell is off by a share of the law's slope over that length only
CELLS_LONG = 1.5
#: what gmsh holds of a field: 32 numbers of each leaf (its corners and their sizes), kept twice while it is handed over
LEAF_BYTES = 2 * 32 * 8
#: ...at most this share of the free memory: the fill needs the rest
MEMORY_SHARE = 0.25
_CORNERS = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], np.int64)


class Law:
    """A size law: gmsh's size callback (called with one point), and the same law over many points at once: `many(X)`, and
    `many(X, within)`, the smallest it is within that distance of each, which the octree needs."""

    def __init__(self, one: Callable[..., float], many: Callable[..., np.ndarray] | None = None) -> None:
        self.one, self.many = one, many

    def __call__(self, dim, tag, x, y, z, lc) -> float:
        return self.one(dim, tag, x, y, z, lc)


def octree(law: Law, lo, hi, *, most: int) -> tuple[np.ndarray, np.ndarray] | None:
    """(each leaf's low corner on the finest lattice's own steps and its length in them, as (n, 4) integers; the lattice's
    origin and step) of an octree over the box, split wherever a cell is longer than CELLS_LONG of the smallest size the
    law can have in it. None past `most` leaves."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    ext = np.maximum(hi - lo, 1e-9 * float((hi - lo).max()))
    edge = max(float(ext.min()), float(ext.max()) / 64.0)
    n = np.maximum(np.ceil(ext / edge * (1.0 + 1e-9)).astype(np.int64), 1)
    at = np.stack(np.meshgrid(*[np.arange(k) for k in n], indexing="ij"), -1).reshape(-1, 3)
    many = law.many
    assert many is not None, "an octree needs a law read many points at once (its callers check)"
    levels: list[np.ndarray] = []
    done, e = 0, edge
    while len(at):
        split = e > CELLS_LONG * np.asarray(many(lo + (at + 0.5) * e, 0.5 * np.sqrt(3.0) * e), float)
        levels.append(at[~split])
        done += int((~split).sum())
        if done + 8 * int(split.sum()) > most:
            return None
        at = (2 * at[split][:, None, :] + _CORNERS[None]).reshape(-1, 3)
        e *= 0.5
    fine = len(levels) - 1
    leaves = np.vstack([np.column_stack([a << (fine - i), np.full(len(a), 1 << (fine - i))]) for i, a in enumerate(levels)])
    return leaves, np.array([*lo, edge / 2 ** fine])


def native(gmsh, law, lo, hi) -> dict | None:
    """The law as gmsh's background field over the box: {leaves, corners, seconds}. None when it stays a callback (set by
    the caller): a law with no `many`, or an octree past MEMORY_SHARE of the free memory."""
    if getattr(law, "many", None) is None:
        return None
    from meshpipeline.cad.fork_map import limits
    t = time.monotonic()
    try:
        most = int(MEMORY_SHARE * float(limits()["free_mb"]) * 2 ** 20 / LEAF_BYTES)
        pad = 0.01 * float((np.asarray(hi, float) - np.asarray(lo, float)).max())
        got = octree(law, np.asarray(lo, float) - pad, np.asarray(hi, float) + pad, most=most)
        if got is None:
            return None
        leaves, frame = got
        at = leaves[:, None, :3] + _CORNERS[None] * leaves[:, None, 3:]                    # (leaf, corner, axis)
        flat = at.reshape(-1, 3)
        span = flat.max(axis=0) + 1
        key = (flat[:, 0] * span[1] + flat[:, 1]) * span[2] + flat[:, 2]
        _u, first, back = np.unique(key, return_index=True, return_inverse=True)
        X = frame[:3] + flat[first] * frame[3]
        size = np.asarray(law.many(X), float)
        data = np.concatenate([np.moveaxis(frame[:3] + at * frame[3], 2, 1), size[back.ravel()].reshape(len(leaves), 1, 8)], axis=1)
        view = gmsh.view.add("sizes")
        gmsh.view.addListData(view, "SH", len(leaves), data.ravel())
        f = gmsh.model.mesh.field.add("PostView")
        gmsh.model.mesh.field.setNumber(f, "ViewTag", view)
        gmsh.model.mesh.removeSizeCallback()
        gmsh.model.mesh.field.setAsBackgroundMesh(f)
    except Exception:  # noqa: BLE001 - then gmsh asks the law itself, slower
        logger.warning("the size law was not handed to gmsh as a field", exc_info=True)
        return None
    return {"leaves": int(len(leaves)), "corners": int(len(X)), "seconds": round(time.monotonic() - t, 1)}


__all__ = ["CELLS_LONG", "Law", "native", "octree"]
