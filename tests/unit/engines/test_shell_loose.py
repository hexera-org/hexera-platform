"""engines/shell_loose: where a finished shell mesh is not joined and the part is - along a line, or a whole piece of a body."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.shell_loose import loose_lines, loose_pieces

NONE = np.zeros((0, 3), int)


def _grid(at, us, vs):
    """A mapped sheet of quads: at(u, v) -> a point."""
    X = np.array([at(u, v) for v in vs for u in us], float)
    n = len(us)
    return X, np.array([[j * n + i, j * n + i + 1, (j + 1) * n + i + 1, (j + 1) * n + i] for j in range(len(vs) - 1) for i in range(n - 1)])


def _together(*sheets, tol=1e-6):
    """Sheets in one mesh, their nodes at one place made one (tol 0: each keeps its own)."""
    X, Q = np.vstack([s[0] for s in sheets]), []
    n = 0
    for x, q in sheets:
        Q.append(q + n)
        n += len(x)
    Q = np.vstack(Q)
    if not tol:
        return X, Q
    _u, first, inv = np.unique(np.round(X / tol).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    return X[first], inv.reshape(-1)[Q]


def _plate(us=np.linspace(0, 100, 21)):
    return _grid(lambda u, v: (u, v, 0.0), us, np.linspace(0, 60, 13))


def _rib(us, y=30.0):
    return _grid(lambda u, v: (u, y, v), us, np.linspace(0, 20, 5))


def _lines(X, Q, t=2.0, part=None):
    return loose_lines(X, Q, NONE, np.full(len(Q), t), part)


def test_a_rib_joined_to_its_plate_is_no_loose_line():
    assert _lines(*_together(_plate(), _rib(np.linspace(20, 80, 13)))) == []


@pytest.mark.parametrize(("us", "y"), [(np.linspace(20, 80, 13), 30.0), (np.linspace(20, 80, 11), 30.0), (np.linspace(20, 80, 11), 31.3)])
def test_a_rib_that_only_stands_on_its_plate_is_told_with_its_place_and_length(us, y):
    # (its nodes on the plate's, between them, and in the middle of the plate's elements)
    X, Q = _together(_plate(), _rib(us, y), tol=0)
    (r,) = _lines(X, Q)
    assert r["mm"] == pytest.approx(60.0) and r["at_mm"] == pytest.approx([50.0, y, 0.0], abs=6.0) and not r["slit"]
    assert sorted(p[0] for p in r["ends_mm"]) == pytest.approx([20.0, 80.0])
    n = len(_plate()[1])
    assert r["element"] >= n > r["on"]


def test_a_rib_joined_only_past_its_ends_is_told_where_it_is_loose():
    # (the nodes of the first and last ten mm are the plate's)
    X, Q = _together(_plate(), _rib(np.linspace(20, 80, 13)), tol=0)
    n = len(_plate()[0])
    for k in range(n, len(X)):
        x, _y, z = X[k]
        if z == 0 and not 30 < x < 70:
            Q[Q == k] = int(np.argmin(np.linalg.norm(X[:n] - X[k], axis=1)))
    (r,) = _lines(X, Q)
    assert r["mm"] == pytest.approx(40.0) and sorted(p[0] for p in r["ends_mm"]) == pytest.approx([30.0, 70.0])


@pytest.mark.parametrize("n", [13, 10])
def test_a_slit_through_a_plate_is_one_line_as_long_as_the_slit(n):
    # (its two sides with the same places for their nodes, and with others)
    us = np.linspace(0, 100, 21)
    X, Q = _together(_grid(lambda u, v: (u, v, 0.0), us, np.linspace(0, 30, 7)), _grid(lambda u, v: (u, v, 0.0), np.linspace(0, 100, n), np.linspace(30, 60, 7)), tol=0)
    (r,) = _lines(X, Q)
    assert r["slit"] and r["mm"] == pytest.approx(100.0) and r["at_mm"][1] == pytest.approx(30.0)


def test_a_tube_standing_loose_on_a_plate_is_told_all_round():
    a = np.linspace(0, 2 * np.pi, 25)
    tube = _grid(lambda u, v: (50 + 15 * np.cos(u), 30 + 15 * np.sin(u), v), a, np.linspace(0, 20, 5))
    X, Q = _together(tube)                                           # (closed on itself)
    X, Q = _together(_plate(), (X, Q), tol=0)
    (r,) = _lines(X, Q)
    assert r["mm"] == pytest.approx(2 * np.pi * 15, rel=0.01) and not r["slit"]


def test_a_curved_wall_and_a_ring_on_it_with_other_nodes_are_told():
    # (the ring's nodes and the wall's chords stand off each other by 0.4 mm of a 5 mm element, more than a twentieth of the wall)
    a, b = np.linspace(0, np.pi, 13), np.linspace(0, np.pi, 18)
    wall = _grid(lambda u, v: (20 * np.cos(u), 20 * np.sin(u), v), a, np.linspace(-20, 20, 9))
    ring = _grid(lambda u, v: ((20 + v) * np.cos(u), (20 + v) * np.sin(u), 1.0), b, np.linspace(0, 8, 3))
    (r,) = _lines(*_together(wall, ring, tol=0), t=4.0)
    assert r["mm"] == pytest.approx(np.pi * 20, rel=0.02)


def test_edges_beside_a_wall_or_across_it_are_no_loose_line():
    # a flat end, a hole's rim, a gap of half a wall, a rib's upright end that starts on the plate, and an edge that only crosses it
    joined = _together(_plate(), _rib(np.linspace(20, 80, 13)))
    assert _lines(*joined) == []
    lifted = _together(_plate(), _grid(lambda u, v: (u, 30.0, v + 1.0), np.linspace(20, 80, 13), np.linspace(0, 20, 5)), tol=0)
    assert _lines(*lifted) == []
    through = _together(_plate(), _grid(lambda u, v: (u, 30.0, v), np.linspace(20, 80, 13), np.linspace(-11, 11, 7)), tol=0)
    assert _lines(*through) == []


def test_two_bodies_that_only_touch_are_not_looked_at():
    X, Q = _together(_plate(), _rib(np.linspace(20, 80, 13)), tol=0)
    part = np.r_[np.zeros(len(_plate()[1]), int), np.ones(len(Q) - len(_plate()[1]), int)]
    assert _lines(X, Q, part=part) == [] and len(_lines(X, Q)) == 1


def test_fine_and_coarse_elements_in_one_mesh_are_searched_alike():
    X, Q = _together(_plate(np.r_[np.linspace(0, 10, 201), np.linspace(12, 100, 12)]), _rib(np.linspace(20, 80, 7)), tol=0)
    assert [r["mm"] for r in _lines(X, Q)] == [pytest.approx(60.0)]
    assert loose_lines(np.zeros((0, 3)), np.zeros((0, 4), int), NONE, np.zeros(0)) == []


def _flange(gap):
    """A plate, and a flange of the same body that stands off its end by `gap`: no element of the one touches the other."""
    return _together(_plate(), _grid(lambda u, v: (100.0 + u, v, gap), np.linspace(0, 20, 5), np.linspace(0, 60, 13)), tol=0)


def test_a_body_in_one_piece_has_no_loose_piece():
    X, Q = _together(_plate(), _rib(np.linspace(20, 80, 13)))
    assert loose_pieces(X, Q, NONE, np.ones(len(Q), int)) == []


def test_a_flange_one_wall_off_its_plate_is_a_piece_of_its_own_and_told_with_the_nearest_place():
    X, Q = _flange(2.0)
    assert _lines(X, Q) == []                                        # (no line lies on another wall: only the count sees it)
    (r,) = loose_pieces(X, Q, NONE, np.ones(len(Q), int))
    assert r["elements"] == 48 and r["gap_mm"] == pytest.approx(2.0) and r["part"] == 1
    assert r["at_mm"][0] == pytest.approx(100.0) and r["at_mm"][2] == pytest.approx(2.0) and r["element"] >= len(Q) - 48


def test_two_bodies_are_two_pieces_and_no_fault():
    X, Q = _flange(2.0)
    n = len(Q) - 48
    assert loose_pieces(X, Q, NONE, np.r_[np.ones(n, int), np.full(48, 2)]) == []
    assert loose_pieces(X, Q, NONE, np.zeros(len(Q), int)) == []   # (a surface file has no body to hold together)


def test_a_piece_the_solver_is_told_to_move_with_the_rest_is_not_loose():
    X, Q = _flange(2.0)
    first = int(Q[len(Q) - 48][0])
    assert loose_pieces(X, Q, NONE, np.ones(len(Q), int), ties=[np.array([first, int(Q[0][0]), int(Q[1][0])])]) == []


def test_past_a_number_a_piece_has_its_count_and_a_place_in_it():
    sheets = [_grid(lambda u, v, k=k: (u, v, 10.0 * k), np.linspace(0, 10, 3), np.linspace(0, 10, 3 + k)) for k in range(6)]
    X, Q = _together(*sheets, tol=0)
    got = loose_pieces(X, Q, NONE, np.ones(len(Q), int), told=2)
    assert [r["elements"] for r in got] == [12, 10, 8, 6, 4] and ["gap_mm" in r for r in got] == [True, True, False, False, False]
    assert [r["at_mm"][2] for r in got[2:]] == [20.0, 10.0, 0.0]


def test_a_flange_that_holds_on_one_node_is_a_piece_of_its_own():
    X, Q = _flange(0.0)
    n = len(Q) - 48
    corner = int(Q[n][0])
    Q = np.where(Q == corner, int(np.argmin(np.linalg.norm(X[:corner] - X[corner], axis=1))), Q)
    (r,) = loose_pieces(X, Q, NONE, np.ones(len(Q), int))
    assert r["elements"] == 48 and r["gap_mm"] == 0.0


def test_a_flange_held_by_a_solid_between_is_one_piece_with_the_plate():
    X, Q = _flange(2.0)
    n = len(Q) - 48
    tet = np.array([[int(Q[0][0]), int(Q[1][0]), int(Q[n][0]), int(Q[n + 1][0])]])
    part = np.ones(len(Q) + 1, int)
    assert loose_pieces(X, Q, NONE, part, tet) == []
    apart = np.array([[int(Q[n][0]), int(Q[n + 1][0]), int(Q[n + 2][0]), int(Q[n + 5][0])]])
    (r,) = loose_pieces(X, Q, NONE, part, apart)
    assert r["elements"] == 49                                       # (the flange with the solid on it: what that solid holds is one)
