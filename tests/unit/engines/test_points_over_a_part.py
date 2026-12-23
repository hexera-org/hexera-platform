# Responsibility: Points are spread over a picked place in no time and never without an end, however many triangles it has.
# Boundaries: a sphere of triangles made here; no mesher.
# Collaborates with: meshpipeline.engines.cfd_picked, engineer/routes/hexcore.points_over.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engineer.routes.hexcore import points_over
from meshpipeline.engines import cfd_picked as CP
from meshpipeline.engines.bodyfit.mark_sizing import MAX_POINTS


def _ball(n: int, r: float = 0.025) -> np.ndarray:
    u, v = np.meshgrid(np.linspace(0, 2 * np.pi, 2 * n + 1), np.linspace(0, np.pi, n + 1), indexing="ij")
    P = r * np.stack([np.cos(u) * np.sin(v), np.sin(u) * np.sin(v), np.cos(v)], axis=-1)
    a, b, c, d = P[:-1, :-1], P[1:, :-1], P[1:, 1:], P[:-1, 1:]
    return np.concatenate([np.stack(x, axis=2).reshape(-1, 3, 3) for x in ((a, b, c), (a, c, d))])


@pytest.mark.parametrize("n", [8, 60, 260])                     # 256, 14,400 and 270,400 triangles
def test_a_part_of_any_number_of_triangles_gets_its_points(n, monkeypatch):
    sampled = CP._samples
    calls = []

    def once(t, h):
        calls.append(h)
        assert len(calls) == 1, "sampled again and again: a part of many triangles never gets few enough points"
        return sampled(t, h)
    monkeypatch.setattr(CP, "_samples", once)
    t = _ball(n)
    pts = points_over(t, 0.0004)
    assert MAX_POINTS / 20 < len(pts) <= MAX_POINTS
    from scipy.spatial import cKDTree
    far = cKDTree(pts).query(t.mean(axis=1))[0].max()
    assert far <= 3 * np.sqrt(4 * np.pi * 0.025 ** 2 / len(pts))        # nowhere on the part without a point near


def test_samples_are_no_farther_apart_than_asked():
    t = np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [0.01, 0, 0], [0, 0.01, 0]]], float)
    pts = CP._samples(t, 0.1)
    from scipy.spatial import cKDTree
    w = np.random.default_rng(0).dirichlet([1, 1, 1], 400) @ t[0]
    assert cKDTree(pts).query(w)[0].max() <= 0.1 and len(CP._samples(t[:0], 0.1)) == 0
