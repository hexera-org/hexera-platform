# Responsibility: THE PLACES OF A STOP, ONE WAY FOR EVERY STEP OF EVERY MESHER (Areen, 22 Dec: "every place, the reason, no hint").
#   The record holds every place; what Opus reads is how many there are, the ones that hold most of what is bad, and what the
#   rest comes to.
# Owns: bad points taken together as places (gather, rows), which places are written out and what is said of the others
#   (told), and a long list of names cut to a few with how many more (few, short, names).
# Boundaries: pure; it knows no mesher and reads no file. HOW MANY ROWS COMES FROM HOW MANY PLACES THERE ARE, never from a
#   number a step keeps for itself: two and one more for each doubling, and places are joined until those rows hold most of it.
# Collaborates with: contracts/fix_spot.py (told), engineer/spot.py, foam_spot.py, cfd_wall.py, routes/hexcore_spot.py,
#   engines/shell_spot.py (the steps that measure the places).
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

#: how much of what is bad a place holds, by the names the steps have for it
_MANY = ("how_many", "crossings")
#: what a joined row says its own way, or cannot say of several places at once
_OWN = ("at_mm", "faces", "face", "parts", "box", "places", *_MANY)


def few(n: int) -> int:
    """How many of `n` rows are enough to read: two, and one more for each doubling."""
    return n if n < 3 else 2 + math.ceil(math.log2(n))


def _all_told(n: int) -> bool:
    """Whether all of `n` are written out: what would be left out is no more than what is told."""
    return n <= 2 * few(n)


def gather(points_mm: Any, near_mm: float, weight: Sequence[float] | np.ndarray | None = None) -> list[np.ndarray]:
    """Points taken together: each group is what lies within `near_mm` of one of its points, the most crowded point first,
    every point in one group; as rows of the points, the group that holds most first."""
    from scipy.spatial import cKDTree
    P = np.asarray(points_mm, dtype=float).reshape(-1, 3)
    if not len(P):
        return []
    w = np.ones(len(P)) if weight is None else np.asarray(weight, dtype=float)
    tree, left, out = cKDTree(P), np.ones(len(P), bool), []
    crowd = tree.query_ball_point(P, near_mm, return_length=True)
    for k in np.argsort(-crowd, kind="stable"):
        if left[k]:
            at = np.asarray(tree.query_ball_point(P[k], near_mm), dtype=np.int64)
            out.append(np.sort(at[left[at]]))
            left[at] = False
    return sorted(out, key=lambda on: -float(w[on].sum()))


def rows(points_mm: Any, near_mm: float) -> list[tuple[dict[str, Any], np.ndarray]]:
    """Every place of a stop: ({at_mm, how_many, and across_mm where it has more than one}, its rows of the points). at_mm is one of the bad points itself,
    the one nearest their middle: the middle alone may lie on nothing."""
    P, out = np.asarray(points_mm, dtype=float).reshape(-1, 3), []
    for on in gather(P, near_mm):
        off = np.linalg.norm(P[on] - P[on].mean(axis=0), axis=1)
        at = P[on[int(off.argmin())]]
        out.append(({"at_mm": [round(float(v), 4) for v in at], "how_many": len(on),
                     **({"across_mm": round(2.0 * float(off.max()), 4)} if off.max() > 0 else {})}, on))
    return out


def many(p: Mapping[str, Any]) -> int:
    return next((int(p[k]) for k in _MANY if p.get(k)), 1)


def _names_of(p: Mapping[str, Any], k: str) -> list[str]:
    got = p.get(k) or ([p["face"]] if k == "faces" and p.get("face") else [])
    return [str(x) for x in (got if isinstance(got, list | tuple) else [got])]


def by_name(places: Iterable[Mapping[str, Any]], k: str) -> Counter[str]:
    """How much of what is bad is on each face or part (`k`) the places name."""
    out: Counter[str] = Counter()
    for p in places:
        for f in dict.fromkeys(_names_of(p, k)):
            out[f] += many(p)
    return out


def names(all_: Sequence[Any], on: Mapping[str, int] | None = None) -> Any:
    """Faces or parts as Opus reads them: all their names when they are few; else how much is on the worst, and how many more."""
    if _all_told(len(all_)):
        return list(all_)
    k, rest = few(len(all_)), len(all_)
    if not on:
        return [*all_[:k], f"and {rest - k:,} more"]
    top = sorted(((str(f), int(on.get(str(f), 0))) for f in all_), key=lambda x: -x[1])
    return {**dict(top[:k]), f"{rest - k:,} more": sum(n for _f, n in top[k:])}


def words(all_: Sequence[Any]) -> str:
    """The same in a sentence."""
    return ", ".join(map(str, names(all_)))


def short(v: Any) -> Any:
    """Anything a step measured, its long lists cut to a few with how many more there are."""
    if isinstance(v, Mapping):
        if _all_told(len(v)):
            return {k: short(x) for k, x in v.items()}
        k = few(len(v))
        return {**{a: short(b) for a, b in list(v.items())[:k]}, "more": f"{len(v) - k:,} more"}
    if isinstance(v, list | tuple):
        k = len(v) if _all_told(len(v)) else few(len(v))
        return [short(x) for x in v[:k]] + ([f"and {len(v) - k:,} more"] if k < len(v) else [])
    return v


def _span(v: list[Any]) -> Any:
    """One value for several places: the same one, the least to the most of a number, or how many have each."""
    have = [x for x in v if x is not None]
    if all(isinstance(x, int | float) and not isinstance(x, bool) for x in have):
        lo, hi = f"{min(have):.4g}", f"{max(have):.4g}"
        return have[0] if lo == hi else f"{lo} to {hi}"
    said = Counter(str(x).lower() if isinstance(x, bool) else str(x) for x in have)
    if len(said) == 1:
        return have[0]
    top = said.most_common(few(len(said)))
    return ", ".join(f"{x} at {n}" for x, n in top) + (f", others at {len(have) - sum(n for _x, n in top)}" if len(top) < len(said) else "")


def _joined(places: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Several places as one row: the worst of them, how much is in all, how far they reach, on what, and their numbers'
    least and most."""
    if len(places) == 1:
        return {k: short(v) for k, v in places[0].items()}
    worst = max(places, key=many)
    P = np.array([p["at_mm"][:3] for p in places], dtype=float)
    out: dict[str, Any] = {"at_mm": worst["at_mm"], "how_many": sum(map(many, places)), "places": len(places),
                           "box": [float(f"{v:.5g}") for v in (*P.min(axis=0), *P.max(axis=0))]}
    for k in ("faces", "parts"):
        if on := by_name(places, k):
            out[k] = names([f for f, _n in on.most_common()], on)
    for k in dict.fromkeys(k for p in places for k in p if k not in _OWN):
        out[k] = short(v) if isinstance(v := worst.get(k), dict | list) else _span([p.get(k) for p in places])
    return out


def told(places: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """(the rows Opus reads, the worst first; the rest in one clause, "" when every place is among them). Few places are all
    told. Of many, the worst; and when those hold less than half of what is bad, places that lie together are told as one,
    ever wider, until the rows do. The worst holds most, or stands first in the record where they hold the same: its row is
    the first one, however few lie round it."""
    order = sorted(places, key=lambda p: -many(p))
    if _all_told(len(order)):
        return [_joined([p]) for p in order], ""
    k, w = few(len(order)), np.array([many(p) for p in order], dtype=float)
    groups = [np.array([i]) for i in range(len(order))]
    at = [p.get("at_mm") for p in order]
    P = np.array([p[:3] for p in at if p], dtype=float) if all(at) else None         # (one known by its face alone lies beside none)
    near = 0.0 if P is None else apart(P)
    while P is not None and 2.0 * w[np.concatenate(groups[:k])].sum() < w.sum():
        got, near = [np.sort(on) for on in gather(P, near, w)], 2.0 * near
        groups = sorted(got, key=lambda on: on[0] != 0)
    rest = np.concatenate(groups[k:]) if len(groups) > k else np.zeros(0, np.int64)
    out = [_joined([order[i] for i in on]) for on in groups[:k]]
    if not len(rest):
        return out, ""
    return out, (f"{len(rest):,} more places with {int(w[rest].sum()):,}, no more than {int(w[rest].max()):,} at one: the record "
                 "holds every one")


def apart(P: np.ndarray) -> float:
    """How far a place is from the one nearest it, the middle of them all."""
    from scipy.spatial import cKDTree
    U = np.unique(P, axis=0)
    if len(U) < 2:
        return 1.0
    return float(np.median(cKDTree(U).query(U, k=2)[0][:, 1]))


__all__ = ["apart", "by_name", "few", "gather", "many", "names", "rows", "short", "told", "words"]
