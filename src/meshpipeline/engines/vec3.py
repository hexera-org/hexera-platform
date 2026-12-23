# Responsibility: The products and lengths of rows of three numbers (k, 3), an axis at a time: numpy's own cross and einsum take three times as long on them.
# Boundaries: pure numpy; the same numbers to rounding.
# Collaborates with: engines/bodyfit/crossings.py, engines/bodyfit/wall_net.py and engines/bodyfit/prism_layers.py (the wall's triangles, over and over).
from __future__ import annotations

import numpy as np


def cross(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    out = np.empty((len(a), 3))
    out[:, 0] = a[:, 1] * b[:, 2] - a[:, 2] * b[:, 1]
    out[:, 1] = a[:, 2] * b[:, 0] - a[:, 0] * b[:, 2]
    out[:, 2] = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    return out


def dot(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return a[:, 0] * b[:, 0] + a[:, 1] * b[:, 1] + a[:, 2] * b[:, 2]


def length(a: np.ndarray) -> np.ndarray:
    return np.sqrt(dot(a, a))


def unit(a: np.ndarray) -> np.ndarray:
    """Each row over its length (a row of no length stays as it is)."""
    return a / np.maximum(length(a), 1e-300)[:, None]


__all__ = ["cross", "dot", "length", "unit"]
