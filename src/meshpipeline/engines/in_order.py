# Responsibility: Run one function over the pieces of an array on this process's cores, the results handed back in the pieces' own order, holding no more pieces at once than the memory allows.
# Boundaries: threads only (numpy and scipy leave the interpreter's lock while they compute); what a piece is and what it means are the caller's. Same results as one piece after another.
# Collaborates with: cad/fork_map.limits (the cores and the memory this process may use), engines/cfd_cell_measures.py, engines/bodyfit/hexcore_block.py and engines/bodyfit/prism_layers.py (their blocks and their rows).
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

import numpy as np

T = TypeVar("T")
R = TypeVar("R")


def at_once(piece_bytes: float, room_bytes: float) -> int:
    """How many pieces of `piece_bytes` may be worked on together: one to a core, within `room_bytes` and never more than
    is free now. Always one."""
    from meshpipeline.cad.fork_map import limits
    lim = limits()
    room = min(float(room_bytes), float(lim["free_mb"]) * 2 ** 20) / max(float(piece_bytes), 1.0)
    return max(1, int(min(float(lim["cpus"]), room)))


def in_order(fn: Callable[[T], R], pieces: Iterable[T], *, piece_bytes: float, room_bytes: float) -> Iterator[R]:
    """fn(piece) for every piece, in order. A piece's error is raised where its result would have come."""
    n = at_once(piece_bytes, room_bytes)
    if n < 2:
        yield from map(fn, pieces)
        return
    with ThreadPoolExecutor(n) as pool:
        waiting: deque = deque()
        try:
            for p in pieces:
                waiting.append(pool.submit(fn, p))
                if len(waiting) >= n:
                    yield waiting.popleft().result()
            while waiting:
                yield waiting.popleft().result()
        finally:
            for w in waiting:
                w.cancel()


#: rows sorted together: under this many, sharing them out costs more than it saves
ROWS = 200_000


def row_order(key: np.ndarray) -> np.ndarray:
    """The order that sorts the rows of `key` (n, k) by their first number, then the next: np.lexsort's own order, equal
    rows in the order they came, each core sorting the rows whose first number lies in its range."""
    parts = min(at_once(1.0, float("inf")), len(key) // ROWS)
    if parts < 2:
        return np.lexsort(key.T[::-1])
    first = key[:, 0]
    cuts = np.unique(np.quantile(first[::max(1, len(first) // ROWS)], np.arange(1, parts) / parts, method="nearest"))
    share = np.searchsorted(cuts, first, side="right").astype(np.int32)

    def of(k: int) -> np.ndarray:
        rows = np.flatnonzero(share == k)
        return rows[np.lexsort(key[rows].T[::-1])]
    return np.concatenate(list(in_order(of, range(len(cuts) + 1), piece_bytes=1.0, room_bytes=float("inf"))))


__all__ = ["at_once", "in_order", "row_order"]
