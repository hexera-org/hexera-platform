# Responsibility: a finer place on a finished shell, by cutting the elements that stand there (engines/gmsh/shell_split).
"""Every element in the place is cut, the mesh stays joined, all quads where it was all quads, inside the solver's limits, and
no node that stood moves - over a bend, a joint of three sheets, a rim and beside a triangle."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.gmsh import shell_region_tools as RT
from meshpipeline.engines.gmsh import shell_split as SS
from meshpipeline.engines.shell_mesh import ShellMesh


def _grid(nx, ny, at=lambda i, j: (i, j, 0.0), first=0):
    X = np.asarray([at(i, j) for j in range(ny + 1) for i in range(nx + 1)], float)
    n = nx + 1
    return X, np.asarray([[j * n + i, j * n + i + 1, (j + 1) * n + i + 1, (j + 1) * n + i] for j in range(ny) for i in range(nx)]) + first


def _mesh(X, Q, T=(), **more):
    n = len(Q) + len(T)
    return ShellMesh(xyz=np.asarray(X, float), quads=np.asarray(Q, np.int64).reshape(-1, 4), trias=np.asarray(T, np.int64).reshape(-1, 3),
                     wall=np.full(n, 1.0), mid=["Mid_1"] * n, part=["Part_1"] * n, **more)


def _bent(nx=12, ny=10, at=6):
    """A sheet folded square at column `at`."""
    return _mesh(*_grid(nx, ny, lambda i, j: (min(i, at), j, max(i - at, 0))))


def _tee(n=8):
    """A sheet with a second one standing on its middle line: three elements on every edge there."""
    X, Q = _grid(n, n)
    row = [n // 2 * (n + 1) + i for i in range(n + 1)]
    up = np.asarray([(X[v][0], X[v][1], k) for k in range(1, 4) for v in row], float)
    ids = [row] + [[len(X) + (k - 1) * (n + 1) + i for i in range(n + 1)] for k in range(1, 4)]
    U = [[ids[k][i], ids[k][i + 1], ids[k + 1][i + 1], ids[k + 1][i]] for k in range(3) for i in range(n)]
    return _mesh(np.vstack([X, up]), np.vstack([Q, U]))


def _area(m):
    out = 0.0
    for c in m.elements():
        P = m.xyz[c]
        out += sum(0.5 * float(np.linalg.norm(np.cross(P[i] - P[0], P[i + 1] - P[0]))) for i in range(1, len(c) - 1))
    return out


def _open_edges(m):
    n: dict = {}
    for c in SS.conn_of(m):
        for a, b in SS._sides(c):
            n[SS._key(a, b)] = n.get(SS._key(a, b), 0) + 1
    return n


def _sound(was, now):
    """Joined as it was (no edge open that did not lie on an open edge), the same metal, valid, inside the limits, nothing moved."""
    assert np.array_equal(now.xyz[:len(was.xyz)], was.xyz)
    assert abs(_area(now) - _area(was)) < 1e-6 * _area(was)
    assert RT._limits(now)["past"] <= RT._limits(was)["past"]
    old = np.asarray([[was.xyz[a], was.xyz[b]] for (a, b), n in _open_edges(was).items() if n == 1])
    for (a, b), n in _open_edges(now).items():
        if n == 1:
            p = 0.5 * (now.xyz[a] + now.xyz[b])
            d = old[:, 1] - old[:, 0]
            t = np.clip(((p - old[:, 0]) * d).sum(1) / (d * d).sum(1), 0, 1)
            assert np.linalg.norm(old[:, 0] + t[:, None] * d - p, axis=1).min() < 1e-9, "a hanging node"
    assert len(now.wall) == len(now.mid) == len(now.part) == now.n_elements


@pytest.mark.parametrize("by", [2, 3])
@pytest.mark.parametrize("make,at,r", [
    (lambda: _mesh(*_grid(10, 10)), (5.2, 5.1, 0), 1.4), (lambda: _mesh(*_grid(10, 10)), (0.3, 0.3, 0), 1.6),
    (lambda: _mesh(*_grid(10, 10)), (5.5, 0.2, 0), 1.2), (_bent, (6, 5, 0.3), 1.6), (_tee, (4.1, 4.1, 0.2), 1.3)],
    ids=["inside", "at a corner", "at a rim", "over a bend", "at a joint of three"])
def test_a_place_is_cut_finer_all_quads_and_everything_else_stands(make, at, r, by):
    was = make()
    now = SS.split_to(was, None, at, r, [], [by])
    assert not isinstance(now, str), now
    assert not len(now.trias)
    _sound(was, now)
    conn = SS.conn_of(was)
    C = np.asarray([was.xyz[c].mean(axis=0) for c in conn])
    asked = SS.linked(conn, np.nonzero(np.linalg.norm(C - np.asarray(at), axis=1) <= r)[0], int(np.argmin(np.linalg.norm(C - np.asarray(at), axis=1))))
    new, gone = RT.changed_elements(was, now)
    assert set(asked) <= set(gone) and len(new) >= by * by * len(asked)


def test_two_cuts_lie_one_inside_the_other():
    was = _mesh(*_grid(16, 16))
    now = SS.split_to(was, None, (8.1, 8.1, 0), 1.5, [], [2, 2])
    assert not isinstance(now, str)
    _sound(was, now)
    C = np.asarray([now.xyz[c].mean(axis=0) for c in now.quads])
    near = [now.quads[i] for i in np.nonzero(np.linalg.norm(C - [8.1, 8.1, 0], axis=1) < 1.2)[0]]
    assert np.allclose([np.linalg.norm(now.xyz[c[0]] - now.xyz[c[1]]) for c in near], 0.25, atol=0.08)


def test_a_triangle_beside_the_place_is_cut_with_it():
    X, Q = _grid(6, 6)
    c = Q[21]
    was = _mesh(X, np.delete(Q, 21, 0), [[c[0], c[1], c[2]], [c[0], c[2], c[3]]])
    for by in (2, 3):
        now = SS.split_to(was, None, X[Q[14]].mean(axis=0), 0.5, [], [by])
        assert not isinstance(now, str), now
        _sound(was, now)


def test_the_wall_beside_it_is_no_part_of_the_place():
    X, Q = _grid(8, 8)
    was = _mesh(np.vstack([X, X + [0, 0, 0.4]]), np.vstack([Q, Q + len(X)]))
    now = SS.split_to(was, None, (4.1, 4.1, -0.1), 1.5, [], [2])
    _new, gone = RT.changed_elements(was, now)
    assert gone and max(gone) < len(Q)


def test_what_an_element_carries_goes_to_its_pieces():
    X, Q = _grid(6, 6)
    was = _mesh(X, Q, groups={"mine": np.arange(12)}, node_wall=np.linspace(1, 2, len(X)), zoffs=np.arange(36.0))
    was.mid = [f"Mid_{1 + (e >= 18)}" for e in range(36)]
    now = SS.split_to(was, None, (3.1, 3.1, 0), 1.2, [], [2])
    C = np.asarray([now.xyz[c].mean(axis=0) for c in now.quads])
    assert [m == "Mid_2" for m in now.mid] == (C[:, 1] > 3).tolist()
    assert set(now.groups["mine"].tolist()) == set(np.nonzero(C[:, 1] < 2)[0].tolist())
    assert np.allclose(now.zoffs, np.floor(C[:, 1] - 1e-9) * 6 + np.floor(C[:, 0] - 1e-9))
    assert len(now.node_wall) == len(now.xyz) and 1 <= now.node_wall.min() and now.node_wall.max() <= 2


def test_the_split_nearest_the_size_asked_is_tried_first():
    assert [np.prod(w) for w in SS.steps(1.46)][:1] == [2]
    assert [np.prod(w) for w in SS.steps(2.9)][:3] == [3, 4, 2]
    assert SS.steps(1.2) == [] and SS.steps(0.5) == []
    # (nearest in mm: 4.2 mm stands, 3 asked - 2.1 is nearer than leaving it)
    assert [np.prod(w) for w in SS.steps(4.2 / 3.0)] == [2]


def test_a_skewed_sheet_is_cut_inside_the_solvers_limits():
    """Quads near the skew the solver still takes: cut at their middles they would go past it."""
    was = _mesh(*_grid(10, 10, lambda i, j: (i + 0.5 * j, j, 0.0)))
    assert not RT._limits(was)["past"]
    res = RT.apply_tool(was, None, "split_in_place", {"centre_mm": [8.2, 5.1, 0.0], "core_mm": 1.4, "ratio": 2.0})
    assert res.ok, res.note
    _sound(was, res.mesh)
