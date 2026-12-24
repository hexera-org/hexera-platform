# Responsibility: the two searches of the inside staging (cad/internal_surface) end early and look only nearby, with the
#   same answer: the point proven inside the fluid, and the lids that pass through a face.
# Boundaries: numpy triangles built here; no CAD kernel, no engine, no files.
from __future__ import annotations

import math

import numpy as np
import pytest

from meshpipeline.cad import internal_surface as ISF

SIDES, ROWS = 32, 4


def _tube_with_ends(r=0.05, length=0.3):
    """A closed round bar along x, its ends fans round their middle."""
    def ring(x):
        a = 2 * math.pi * np.arange(SIDES + 1) / SIDES
        return np.stack([np.full(SIDES + 1, x), r * np.cos(a), r * np.sin(a)], axis=1)
    tris, rings = [], [ring(length * j / ROWS) for j in range(ROWS + 1)]
    for lo, hi in zip(rings[:-1], rings[1:]):
        for k in range(SIDES):
            tris += [(lo[k], hi[k + 1], hi[k]), (lo[k], lo[k + 1], hi[k + 1])]
    for k in range(SIDES):
        tris += [((0, 0, 0), rings[0][k + 1], rings[0][k]), ((length, 0, 0), rings[-1][k], rings[-1][k + 1])]
    return np.asarray(tris, dtype=float)


class _End:
    def __init__(self, x, n, d=0.1):
        self.centroid, self.normal, self.diameter = np.array([x, 0.0, 0.0]), np.array([n, 0.0, 0.0]), d


def test_the_point_inside_is_proven_one_at_a_time_and_the_search_ends_at_the_first_with_room(monkeypatch):
    xyz, f = _welded(_tube_with_ends())
    named = np.array(["wall"] * len(f), dtype=object)
    asked = []
    real = ISF._winding
    monkeypatch.setattr(ISF, "_winding", lambda T, p: asked.append(len(p)) or real(T, p))
    seed, said = ISF._seed(xyz, f, named, {"feed": _End(0.0, -1.0), "exit": _End(0.3, 1.0)})
    # half a radius in from the first opening, on its axis: 25 mm from the lid, so nothing further is looked at
    assert seed == pytest.approx([0.025, 0.0, 0.0]) and said["from"] == "feed"
    assert sum(asked) == 2                                                     # that point, and its last word


def _welded(tris):
    p, inv = np.unique(np.round(np.asarray(tris).reshape(-1, 3), 9), axis=0, return_inverse=True)
    return p, inv.reshape(-1, 3)


def test_a_lid_that_passes_through_a_face_is_found_beside_faces_of_any_size():
    small = np.array([[[0.0, 0, 0], [1, 0, 0], [0, 1, 0]]]) * 0.01
    lid = small + np.array([0.0, 0.0, 0.5])
    through = np.array([[[0.002, 0.002, 0.49], [0.003, 0.002, 0.51], [0.002, 0.003, 0.51]]])   # as small as the lid
    huge = np.array([[[-50.0, 0.004, -50], [50, 0.004, -50], [0, 0.004, 90]]])                  # 10,000 times larger
    far = small + np.array([5.0, 5.0, 5.0])
    for extra, want in ((far, 0), (through, 1), (huge, 1), (np.vstack([through, huge]), 1)):
        xyz, f = _welded(np.vstack([lid, far + 1.0, extra]))
        assert ISF._lid_crossings(xyz, f, np.arange(len(f)) == 0) == want
