# Responsibility: THE PLOT VIEW'S SPREADS OF ONE MESH - how many elements sit at each value of each number measured on
#   them (shape, size, angles, the step in size between neighbours, and on a flow mesh's walls the layers) - counted on
#   the worker where the values are, and read back for the page as counts only.
# Owns: `quality_fields.spreads` (one record per measure), the bars every mesh shares (so two builds lie over each other
#   bar on bar), the step in size between neighbours, the words and order of the measures, and what an older mesh's
#   stored arrays still give.
# Boundaries: counting and packing only. It judges nothing: a limit and which elements are past it are the caller's, the
#   ones the result reads. Today's `metrics` and their spreads are never changed. A measure not taken is absent, never
#   zero, and nothing that goes wrong here may cost the user the mesh or the heatmap.
# Collaborates with: render/face_quality.py (a flow mesh's faces and cells), engines/fea_view_quality.py (an FEA mesh's
#   elements), render/surface_extras.py (the walls' layers), render/grid_payload.py (the stored payload),
#   api/v1/workspace/builds.py (serves them), engineer/ws_tools/chat_screen.py (Opus's plot).
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from meshpipeline.render.spread_records import (  # noqa: F401 - re-exported: its callers read them here
    DEFAULTS,
    KEY,
    MAX_BARS,
    MEASURES,
    MM,
    VERSION,
    _bars,
    count,
    label_of,
    spreads_of,
)

logger = logging.getLogger(__name__)

NAME = "viewer_spreads.json"
#: the step in size is counted up to this many elements (about 100 bytes an element while it runs)
MAX_ELEMENTS = 5_000_000


def add(fields: dict, key: str, values, **how: Any) -> None:
    """Count `key` into the fields' own records; nothing is added when nothing was measured."""
    got = count(key, values, **how)
    if got:
        fields.setdefault(KEY, {})[key] = got


# ------------------------------------------------------------------------------------- the step between neighbours ----

def on_surface(n: int, *behind: np.ndarray) -> np.ndarray:
    """Which of `n` elements are on the surface, from the element behind each drawn face (-1: none)."""
    out = np.zeros(int(n), dtype=bool)
    for ids in behind:
        ids = np.asarray(ids, dtype=np.int64)
        out[ids[ids >= 0]] = True
    return out


def step_between(sizes: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Per element, the larger size over the smaller between it and the neighbour it differs from most (1: they are the
    same). `a`, `b`: the two elements of every shared side. NaN for an element with no neighbour."""
    h = np.asarray(sizes, dtype=np.float64)
    out = np.full(len(h), -np.inf)
    ha, hb = h[a], h[b]
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.maximum(ha, hb) / np.minimum(ha, hb)
    r[~np.isfinite(r)] = -np.inf
    np.maximum.at(out, a, r)
    np.maximum.at(out, b, r)
    out[~np.isfinite(out)] = np.nan
    return out


def shared_sides(blocks: Sequence[tuple[np.ndarray, Sequence[Sequence[int]]]]) -> tuple[np.ndarray, np.ndarray] | None:
    """The pairs of elements that share a side. `blocks`: (corner rows, each side as corner positions) - a solid's faces
    (3 or 4 corners) or a plate's edges (2). None past MAX_ELEMENTS or with more corners than a side's key holds."""
    blocks = [(np.asarray(c, dtype=np.int64), s) for c, s in blocks if len(c)]
    total = sum(len(c) for c, _s in blocks)
    if not total or total > MAX_ELEMENTS:
        return None
    top = max(int(c.max()) for c, _s in blocks) + 1
    used = np.zeros(top, dtype=bool)
    for c, _s in blocks:
        used[c] = True
    small = np.cumsum(used) - 1                                  # each corner's number among the corners used
    if int(used.sum()) >= 1 << 21:
        return None
    keys, owner, at = [], [], 0
    for c, sides in blocks:
        ids = np.arange(at, at + len(c), dtype=np.int32)
        for s in sides:
            # three corners name a face, two an edge (a four-sided face by its three smallest)
            k = np.sort(small[c[:, list(s)]], axis=1)[:, :3]
            keys.append(k[:, 0] if k.shape[1] == 1 else (k[:, 0] << 42) | (k[:, 1] << 21) | (k[:, 2] if k.shape[1] > 2 else 0))
            owner.append(ids)
        at += len(c)
    K, O = np.concatenate(keys), np.concatenate(owner)
    del keys, owner
    order = np.argsort(K, kind="stable")
    K, O = K[order], O[order]
    same = np.flatnonzero(K[1:] == K[:-1])
    return (O[same], O[same + 1]) if len(same) else None


def add_step(fields: dict, sizes: np.ndarray, blocks: Sequence[tuple[np.ndarray, Sequence[Sequence[int]]]],
             seen: np.ndarray | None = None) -> None:
    """Count the step in size between neighbours of a solid's elements or a shell's. Never raises."""
    try:
        pairs = shared_sides(blocks)
        if pairs is not None:
            add(fields, "size_step", step_between(sizes, *pairs), seen=seen)
    except Exception:  # noqa: BLE001 - a plot is never worth the mesh
        logger.warning("the step in size between neighbours was not counted", exc_info=True)


def add_plates(fields: dict, points: np.ndarray, polys: Sequence[Sequence[int]], *, unit_mm: float) -> None:
    """A shell's element sizes (each element's mean edge) and the step between neighbours. Never raises."""
    try:
        P = np.asarray(points, dtype=np.float64)
        blocks, sizes = [], []
        for n in (3, 4):
            rows = np.asarray([p for p in polys if len(p) == n], dtype=np.int64).reshape(-1, n)
            if not len(rows):
                continue
            sides = tuple((i, (i + 1) % n) for i in range(n))
            blocks.append((rows, sides))
            sizes.append(sum(np.linalg.norm(P[rows[:, i]] - P[rows[:, j]], axis=1) for i, j in sides) / n)
        if blocks:
            h = np.concatenate(sizes)
            add(fields, "size", h, scale=unit_mm)
            add_step(fields, h, blocks)
    except Exception:  # noqa: BLE001
        logger.warning("a shell's sizes were not counted for the plots", exc_info=True)


# ------------------------------------------------------------------------------------------------ read for the page ----


# ------------------------------------------------------------------------------------- kept beside the stored mesh ----

async def stored(key: str, surface: Mapping | None = None, read=None) -> dict | None:
    """The spreads kept at `key` in the object store, else made now from `surface` (or what `read()` gives) and kept:
    a mesh of millions of elements is read once, never again for each plot. None when there is no mesh to read."""
    import asyncio
    import json

    from meshpipeline.contracts.object_storage import get_object_store
    from meshpipeline.render.grid_payload import _put_json
    store = get_object_store()
    try:
        if await asyncio.to_thread(lambda: store.exists(object_key=key)):
            got = json.loads(await asyncio.to_thread(lambda: store.get_bytes(object_key=key)))
            if isinstance(got, dict) and got.get("v") == VERSION:
                return {k: got[k] for k in ("default", "measures", "note")}
    except Exception:  # noqa: BLE001 - a copy that cannot be read is made again
        logger.info("kept spreads unreadable at %s", key, exc_info=True)
    if surface is None and read is not None:
        surface = await read()
    if not surface:
        return None
    got = await asyncio.to_thread(spreads_of, surface)
    try:
        await asyncio.to_thread(_put_json, key, {"v": VERSION, **got})
    except Exception:  # noqa: BLE001 - served all the same; the next ask makes them again
        logger.warning("spreads not kept at %s", key, exc_info=True)
    return got


def job_key(job_id: str) -> str:
    return f"jobs/{job_id}/{NAME}"


async def of_job(job_id: str, *, surface: Mapping | None = None) -> dict | None:
    """A job's spreads: the kept ones, else from its stored viewer payload. Raises only on a store it cannot read."""
    async def read():
        from meshpipeline.render.grid_payload import viewer_payload
        return ((await viewer_payload(str(job_id))) or {}).get("surface")
    return await stored(job_key(str(job_id)), surface, read)


__all__ = ["DEFAULTS", "KEY", "MEASURES", "NAME", "VERSION", "add", "add_plates", "add_step", "count", "job_key",
           "label_of", "of_job", "on_surface", "shared_sides", "spreads_of", "step_between", "stored"]
