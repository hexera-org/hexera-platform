# Responsibility: What never changes of a wall's triangles while layers are grown on them - the edges, the two triangles at each edge, the triangles and the edges round each node - worked out once and kept for whoever asks next.
# Owns: the net of the wall last asked for (net_of, let_go).
# Boundaries: triangle corner ids only; no point, no height and no rule.
# Collaborates with: engines/bodyfit/prism_layers.py (every pass over the wall), engines/bodyfit/bodyfit_mesh.py (lets it go before the fill).
from __future__ import annotations

from collections.abc import Callable
from functools import cached_property
from typing import Any, TypeVar

import numpy as np

R = TypeVar("R")


class WallNet:
    """The net of triangles `T` (nt, 3) over nodes 0 .. nv - 1."""

    def __init__(self, T: np.ndarray, nv: int) -> None:
        self.T = T
        self.nv = max(int(nv), int(T.max()) + 1 if len(T) else 0, 1)
        self._kept: dict[str, tuple[Any, Any]] = {}

    @cached_property
    def _sides(self) -> tuple[np.ndarray, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
        T, nt = self.T, max(len(self.T), 1)
        a = np.concatenate([T[:, 0], T[:, 1], T[:, 2]]).astype(np.int64)
        b = np.concatenate([T[:, 1], T[:, 2], T[:, 0]]).astype(np.int64)
        # every triangle's three sides in the order of their lower, then their higher node
        key = np.minimum(a, b) * self.nv + np.maximum(a, b)
        o = np.argsort(key, kind="stable")
        key = key[o]
        i = np.flatnonzero(key[1:] == key[:-1])
        one = key[np.r_[True, key[1:] != key[:-1]]] if len(key) else key
        t1, t2 = o[i], o[i + 1]
        return (np.stack([one // self.nv, one % self.nv], axis=1),
                (t1 % nt, t2 % nt, np.stack([a[t1], b[t1]], axis=1), np.stack([a[t2], b[t2]], axis=1)))

    @property
    def edges(self) -> np.ndarray:
        """(ne, 2) the edges, each once, its lower node first, in order."""
        return self._sides[0]

    @property
    def pairs(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(t1, t2, the edge (a, b) as wound in t1, the same as wound in t2) of every edge two triangles share."""
        return self._sides[1]

    @cached_property
    def faces_at(self) -> tuple[np.ndarray, np.ndarray]:
        """(start, faces): node i's triangles are faces[start[i]:start[i + 1]]."""
        return _around(self.T.ravel(), np.repeat(np.arange(len(self.T)), 3), self.nv)

    def once(self, what: str, make: Callable[[], R], *given: object) -> R:
        """make()'s answer to `what`, handed out again for as long as it is asked with the same `given` (arrays by their
        numbers): the wall is built on twice where the first stack leaves much of it bare."""
        got = self._kept.get(what)
        if got is None or not _same(got[0], given):
            got = self._kept[what] = (_copied(given), make())
        return got[1]

    def faces_of(self, nodes: np.ndarray) -> np.ndarray:
        """The triangles with a corner among `nodes`, each once, in order."""
        start, faces = self.faces_at
        on = np.zeros(len(self.T), bool)
        on[faces[spans(start, nodes)]] = True
        return np.flatnonzero(on)


def spans(start: np.ndarray, nodes: np.ndarray) -> np.ndarray:
    """The places start[i] .. start[i + 1] of every node i of `nodes`, one node after another."""
    n = start[nodes + 1] - start[nodes]
    return np.repeat(start[nodes] - (np.cumsum(n) - n), n) + np.arange(int(n.sum()))


def _copied(x: object) -> object:
    return tuple(_copied(v) for v in x) if isinstance(x, tuple) else x.copy() if isinstance(x, np.ndarray) else x


def _same(a: object, b: object) -> bool:
    if isinstance(a, tuple) and isinstance(b, tuple):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return isinstance(a, np.ndarray) and isinstance(b, np.ndarray) and np.array_equal(a, b)
    return bool(a == b)


def _around(node: np.ndarray, what: np.ndarray, nv: int) -> tuple[np.ndarray, np.ndarray]:
    """(start, what sorted by node): what belongs to node i is [start[i]:start[i + 1]]."""
    o = np.argsort(node, kind="stable")
    return np.r_[0, np.cumsum(np.bincount(node, minlength=nv))], what[o]


def ends_at(E: np.ndarray, nv: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(start, other, edge): node i's edges among E are edge[start[i]:start[i + 1]], their far ends other[the same]."""
    ne = len(E)
    start, row = _around(np.concatenate([E[:, 0], E[:, 1]]), np.arange(2 * ne), nv)
    return start, np.concatenate([E[:, 1], E[:, 0]])[row], row % max(ne, 1)


_LAST: list[WallNet] = []


def net_of(T: np.ndarray, nv: int) -> WallNet:
    """The net of these triangles: the one made last when they are the same array."""
    if not _LAST or _LAST[0].T is not T or _LAST[0].nv < nv:
        _LAST[:] = [WallNet(T, nv)]
    return _LAST[0]


def let_go() -> None:
    _LAST.clear()


__all__ = ["WallNet", "ends_at", "let_go", "net_of", "spans"]
