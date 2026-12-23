"""CHAT-N3 (dev, 12 Dec, job 7208969d): "what changed on that face?" said "Before: about 1.77 mm, After: about 0.90 mm,
Delivered measured size: about 0.91 mm" - the change's row measured Face_31 by the MEAN of every triangle's edges, while
the size-here answer (engines/place_index) had said 1.8501 mm, the MEDIAN distinct edge. One face, one measure.
"""
from __future__ import annotations

import numpy as np

from meshpipeline.engines import mark_measure as MM
from meshpipeline.engines import place_index as PI


def _strip():
    """A face of 12 triangles whose edges are far from uniform (mean != median)."""
    xs = [0.0, 0.001, 0.002, 0.004, 0.008, 0.009, 0.010]
    P = np.array([[x, y, 0.0] for y in (0.0, 0.002) for x in xs])
    n = len(xs)
    t = []
    for i in range(n - 1):
        t += [[i, i + 1, n + i], [i + 1, n + i + 1, n + i]]
    return P, np.array(t, dtype=np.int64)


def test_the_change_and_the_size_here_answer_measure_a_face_alike(monkeypatch):
    P, t = _strip()
    monkeypatch.setattr(MM, "surface", lambda d: {"xyz": P, "faces": {"Face_31": t}, "cells": 10} if d else None)
    got = MM.size_at("ws", ["Face_31"])
    index = PI.build({"points": P.tolist(), "patches": [("Face_31", t.tolist())]}, units="m")
    assert index and abs(got - index["faces"]["Face_31"]["measured_size_mm"]) < 1e-3
    # (half the strip's area is of finer triangles: engines/cell_size)
    size = np.linalg.norm(P[t] - P[np.roll(t, 1, axis=1)], axis=2).mean(axis=1) * 1000.0
    a = np.array([1.0, 1, 1, 1, 2, 2, 4, 4, 1, 1, 1, 1])
    k = np.argsort(size, kind="stable")
    assert abs(got - size[k][np.searchsorted(np.cumsum(a[k]), 10.0)]) < 1e-9
    # the old measure (every triangle's edges, shared ones twice, averaged) is not what is said
    e = np.concatenate([np.linalg.norm(P[t[:, a]] - P[t[:, b]], axis=1) for a, b in ((0, 1), (1, 2), (2, 0))])
    assert abs(got - float(e.mean()) * 1000.0) > 0.05


