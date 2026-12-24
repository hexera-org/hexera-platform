# Responsibility: The reductions the model's facts make over rows of floats, as numpy makes them.
# Owns: numpy's box of points (their minimum and maximum), its column mean, row lengths, mean and spread.
# Boundaries: pure; the standard library and numpy only. It decides nothing about a part.
# Collaborates with: application/model_spec_facts (a part's box, a ring of hole centres); the Rust reductions
# (rust/array-stats-rs) are checked against this module.
"""numpy 1.26's reductions over floats as the model's facts take them: the minimum and maximum of points in rows of 3
(a later equal value wins, a NaN stays), a column's mean (summed row by row from zero; a single column pairwise), each
row's length, and a row's mean and spread (pairwise from zero)."""
from __future__ import annotations

import numpy as np


def box_corners(points: list[list[float]]) -> list:
    """`[p.min(axis=0), p.max(axis=0)]` of `p = np.asarray(points, dtype=float).reshape(-1, 3)`: a part's box."""
    p = np.asarray(points, dtype=float).reshape(-1, 3)
    return [p.min(axis=0).tolist(), p.max(axis=0).tolist()]


def column_mean(rows: list[list[float]]):
    """`np.asarray(rows, dtype=float).mean(axis=0)`."""
    return np.asarray(rows, dtype=float).mean(axis=0).tolist()


def row_norms(rows: list[list[float]]) -> list:
    """`np.linalg.norm(np.asarray(rows, dtype=float), axis=1)`."""
    return np.linalg.norm(np.asarray(rows, dtype=float), axis=1).tolist()


def mean(xs: list[float]) -> float:
    """`np.asarray(xs, dtype=float).mean()`."""
    return float(np.asarray(xs, dtype=float).mean())


def std(xs: list[float]) -> float:
    """`np.asarray(xs, dtype=float).std()`."""
    return float(np.asarray(xs, dtype=float).std())


__all__ = ["box_corners", "column_mean", "mean", "row_norms", "std"]
