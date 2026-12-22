"""A wall point's passage is the one it borders: a small branch is not read on the wide pipe round its mouth."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import radius_field as RF


def _tube(radius, z0, z1, h, axis=2):
    """(points, half chords' middles, half chords) of a round pipe's wall along an axis."""
    n = max(12, int(2 * np.pi * radius / h))
    a = np.arange(n) / n * 2 * np.pi
    z = np.arange(z0, z1 + 1e-9, h)
    A, Z = np.meshgrid(a, z)
    ring = np.column_stack([radius * np.cos(A.ravel()), radius * np.sin(A.ravel()), Z.ravel()])
    mid = np.column_stack([np.zeros(len(ring)), np.zeros(len(ring)), Z.ravel()])
    order = [2, 0, 1] if axis == 0 else [0, 1, 2]
    return ring[:, order], mid[:, order], np.full(len(ring), float(radius))


def test_the_pipe_round_a_small_branchs_mouth_keeps_its_own_radius():
    trunk, m1, r1 = _tube(25.0, -60.0, 60.0, 2.0, axis=0)
    branch, m2, r2 = _tube(4.0, -40.0, -25.0, 0.6)
    pts, mid, r = np.vstack([trunk, branch]), np.vstack([m1, m2]), np.concatenate([r1, r2])
    got = RF._passage_min(pts, r, mid, r)
    off = np.hypot(trunk[:, 0], trunk[:, 1])
    low = trunk[:, 2] < -20.0
    assert (got[:len(trunk)][low & (off > 8.0)] == 25.0).all()          # a branch's width away: the pipe's own
    assert got[len(trunk):] == pytest.approx(4.0)                       # the branch: its own
    # (everywhere within its own radius, as the other engines size from: the branch's, 24 mm round the mouth)
    old = RF._ball_min(pts, r, RF.RADIUS_MIN_REACH)
    assert (old[:len(trunk)][low & (off < 20.0)] == 4.0).all()
    assert (got >= old - 1e-12).all()


def test_a_flat_ducts_side_walls_take_its_narrow_height():
    # 545 x 88 (transition_013): the top and bottom read 44, the side walls look across the width and read 272
    x, y = np.meshgrid(np.arange(0.0, 545.1, 10.0), np.arange(0.0, 300.1, 10.0))
    top = np.column_stack([x.ravel(), y.ravel(), np.full(x.size, 88.0)])
    bottom = top * [1, 1, 0]
    z, y2 = np.meshgrid(np.arange(0.0, 88.1, 8.0), np.arange(0.0, 300.1, 10.0))
    side = np.column_stack([np.zeros(z.size), y2.ravel(), z.ravel()])
    pts = np.vstack([top, bottom, side])
    r = np.concatenate([np.full(2 * len(top), 44.0), np.full(len(side), 272.5)])
    mid = np.vstack([top - [0, 0, 44], bottom + [0, 0, 44], side + [272.5, 0, 0]])
    assert RF._passage_min(pts, r, mid, r) == pytest.approx(44.0)


def test_a_wall_already_made_finer_by_the_plans_own_points_gets_no_second_helping():
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    from meshpipeline.engines.bodyfit import internal_plan as IP
    P = np.array([[0.0, 0, 0], [50.0, 0, 0]])
    plan = IP.SizeLaw(P, np.array([1.0, 1.0]), h_max=5.0, growth=1.2)
    nodes, across = np.array([[0.0, 0, 0], [20.0, 0, 0]]), np.array([9.75, 9.75])       # 3/4 of the 13 asked
    new, n = IM.gate_scaled_sizes(P, np.array([1.0, 1.0]), nodes[:1], across[:1], 13.0)
    scaled = IP.SizeLaw(P, new, h_max=5.0, growth=1.2)
    at, size, hold = IM.gate_added_points(plan, nodes, across, 13.0, scaled=scaled)
    assert n == 1 and new[0] == pytest.approx(0.75)
    # the first node has its size from the plan's scaled point; the second, too far from it, gets one: 3/4 of the
    # plan's size there, held across the passage as it was read
    assert len(at) == 1 and at[0, 0] == 20.0
    assert size[0] == pytest.approx(0.75 * float(plan.many(nodes[1:])[0]))
    assert hold[0] == pytest.approx(0.5 * 9.75 * float(plan.many(nodes[1:])[0]))
