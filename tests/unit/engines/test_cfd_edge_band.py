"""A wall edge is followed through its pieces (a ring, a corner): cfd_edge_band.follow, used by the FEA size field
and gmsh region tools."""
from __future__ import annotations

import numpy as np

from meshpipeline.engines import cfd_edge_band as EB


def test_an_edge_is_followed_round_a_ring_and_stopped_by_a_corner():
    a = np.linspace(0.0, 2 * np.pi, 33)[:-1]
    P = np.c_[np.cos(a), np.sin(a), 0 * a]
    ring = np.c_[np.arange(32), (np.arange(32) + 1) % 32]
    assert EB.follow(P, ring, np.array([5])).all()                               # a circle comes back to itself
    P = np.array([[0.0, 0, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0], [2, 2, 0]])
    ell = np.array([[0, 1], [1, 2], [2, 3], [3, 4]])
    assert EB.follow(P, ell, np.array([0])).tolist() == [True, True, False, False]
