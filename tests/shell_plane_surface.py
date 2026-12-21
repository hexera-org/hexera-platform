"""A flat mid-surface for the shell region tool tests: point `origin`, normal `normal`. It stands in for the run's
MidSurface (engines/gmsh/shell_region_tools.py), which projects onto the part's real mid-surface."""
from __future__ import annotations

import numpy as np


class PlaneSurface:
    """A flat mid-surface: point `origin`, normal `normal`."""

    def __init__(self, origin, normal):
        self.o = np.asarray(origin, dtype=float)
        n = np.asarray(normal, dtype=float)
        self.n = n / np.linalg.norm(n)

    def project(self, P: np.ndarray) -> np.ndarray:
        P = np.atleast_2d(np.asarray(P, dtype=float))
        return P - np.outer((P - self.o) @ self.n, self.n)

    def faces_at(self, P: np.ndarray) -> np.ndarray:
        return np.zeros(len(np.atleast_2d(P)), dtype=np.int64)
