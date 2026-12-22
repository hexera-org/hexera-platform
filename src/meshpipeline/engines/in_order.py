# Responsibility: Run one function over the pieces of an array on this process's cores, the results handed back in the pieces' own order, holding no more pieces at once than the memory allows.
# Boundaries: threads only (numpy and scipy leave the interpreter's lock while they compute); what a piece is and what it means are the caller's. Same results as one piece after another.
# Collaborates with: cad/fork_map.limits (the cores and the memory this process may use), engines/cfd_cell_measures.py and engines/bodyfit/hexcore_block.py (their blocks).
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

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


__all__ = ["at_once", "in_order"]
