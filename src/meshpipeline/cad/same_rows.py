# Responsibility: which rows of a table are the same row, as np.unique(axis=0) says it, in a fraction of its time.
# Owns: unique_rows, for the tables with a row for every corner or every side of a big triangle file.
# Boundaries: numpy only. The answer is np.unique's to the last number and in its order: a caller that changes over gets the
#   same points, edges and groups under the same numbers.
# Collaborates with: cad/ingest/surface.py (the cleaning of an uploaded triangle file) and whoever matches corners or edges.
from __future__ import annotations

from typing import Any

import numpy as np


def unique_rows(rows: np.ndarray, *, return_index: bool = False, return_inverse: bool = False, return_counts: bool = False) -> Any:
    """np.unique(rows, axis=0, ...) of a table (n, k): its different rows, sorted, then as asked where each first stands, which
    of them every row is (always (n,)), how often each comes.

    np.unique compares two rows number by number through a function call, 60 million of them for the sides of 600,000
    triangles (4.2 s). Whole numbers fit in one number a row together, sorted as such (0.3 s); others are sorted column by
    column (1.0 s for the corners, not 4.0)."""
    a = np.asarray(rows)
    key = _one_number(a)
    order = np.argsort(key, kind="stable") if key is not None else np.lexsort(a.T[::-1])
    new = np.zeros(len(a), dtype=bool)
    new[:1] = True
    for column in a.T if key is None else [key]:
        s = column[order]
        new[1:] |= s[1:] != s[:-1]
    at = np.flatnonzero(new)
    first = order[at]
    out: list[Any] = [a[first]]
    if return_index:
        out.append(first)
    if return_inverse:
        inverse = np.empty(len(a), dtype=np.intp)
        inverse[order] = np.cumsum(new) - 1
        out.append(inverse)
    if return_counts:
        out.append(np.diff(np.r_[at, len(a)]))
    return out[0] if len(out) == 1 else tuple(out)


def _one_number(a: np.ndarray) -> np.ndarray | None:
    """Every row as one whole number that sorts as the row does; None where the columns are no whole numbers, or do not fit."""
    if a.dtype.kind not in "iub" or not len(a):
        return None
    lo = [int(c.min()) for c in a.T]
    span = [int(c.max()) - b + 1 for c, b in zip(a.T, lo, strict=True)]
    room = 1
    for s in span:
        room *= s
    if room > np.iinfo(np.int64).max or any(abs(b) > np.iinfo(np.int64).max for b in lo):
        return None
    key = np.zeros(len(a), dtype=np.int64)
    for c, b, s in zip(a.T, lo, span, strict=True):
        key = key * s + (c.astype(np.int64) - b)
    return key
