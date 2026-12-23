# Responsibility: Which of many places in a CAD face's parameters lie on the face itself, inside its borders.
# Boundaries: gmsh handed in with its CAD in the model; it only reads. What is done at the places is the caller's.
# Collaborates with: engineer/bends.py (where a solid's round face bends tighter), engines/bodyfit/bend_sizing.py (a flow wall's).
from __future__ import annotations

import logging

import numpy as np

logger = logging.getLogger(__name__)

#: places of a face asked of the kernel one by one, to see that its borders were drawn right; so many may lie across a border
CHECKED, ACROSS = 32, 3
#: segments drawn of one border curve, and of all of a face's together
DRAWN, DRAWN_ALL = 64, 2048


def on_face(gmsh, s: int, uv: np.ndarray) -> np.ndarray:
    """Which places (parameters) of face `s` lie on it, by its border curves drawn in its own parameters: the kernel takes
    0.2 ms a place, 35 s on an aircraft (22 Dec). It is asked for a few, and for all where the drawing says otherwise."""
    ask = lambda rows: np.array([gmsh.model.isInside(2, s, uv[i].tolist(), True) > 0 for i in rows], bool)   # noqa: E731
    if len(uv) <= 2 * CHECKED:
        return ask(range(len(uv)))
    some = np.random.default_rng(0).choice(len(uv), CHECKED, replace=False)
    try:
        on = _within(uv, *_borders(gmsh, s))
        if np.count_nonzero(on[some] != ask(some)) <= ACROSS:
            return on
    except Exception:      # noqa: BLE001 - a border the kernel cannot lay on its face
        logger.info("face %s: its borders were not drawn in its parameters", s, exc_info=True)
    return ask(range(len(uv)))


def _borders(gmsh, s: int) -> tuple[np.ndarray, np.ndarray]:
    """The face's border curves as segments in its parameters: (their starts, their ends)."""
    curves = [abs(int(c)) for _d, c in gmsh.model.getBoundary([(2, s)], combined=False, oriented=False)]
    n = max(4, min(DRAWN, DRAWN_ALL // max(len(curves), 1)))
    a, b, seen = [], [], set()
    for c in curves:
        if gmsh.model.getType(1, c) in ("", "Unknown") and not gmsh.model.getBoundary([(1, c)], combined=False):
            continue
        (lo,), (hi,) = gmsh.model.getParametrizationBounds(1, c)
        # (a seam bounds its face twice, a period apart)
        p = np.asarray(gmsh.model.reparametrizeOnSurface(1, c, np.linspace(lo, hi, n + 1).tolist(), s, int(c in seen)), float)
        seen.add(c)
        p = p.reshape(-1, 2)
        a.append(p[:-1])
        b.append(p[1:])
    return np.vstack(a), np.vstack(b)


def _within(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Which points lie inside the closed borders: a line from one crosses them an odd number of times."""
    out = np.zeros(len(p), bool)
    for i in range(0, len(p), 1024):
        x, y = p[i:i + 1024, :1], p[i:i + 1024, 1:]
        over = (a[:, 1] > y) != (b[:, 1] > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            at = a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
        out[i:i + 1024] = (over & (x < at)).sum(axis=1) % 2 == 1
    return out


__all__ = ["on_face"]
