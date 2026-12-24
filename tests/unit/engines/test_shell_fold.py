"""Elements of a shell mesh turned over onto their neighbour (SHMESH-mh4): engines/shell_fold."""
from __future__ import annotations

import numpy as np

from meshpipeline.engines import shell_quality as SQ
from meshpipeline.engines.shell_fold import turned_pairs, unfold
from meshpipeline.engines.shell_mesh import ShellMesh

NO_T = np.zeros((0, 3), dtype=np.int64)


def _grid(n: int = 6) -> tuple[np.ndarray, np.ndarray]:
    xyz = np.array([[float(i), float(j), 0.0] for j in range(n + 1) for i in range(n + 1)])
    at = lambda i, j: j * (n + 1) + i  # noqa: E731
    return xyz, np.array([[at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)] for j in range(n) for i in range(n)])


def _area(xyz, q, t) -> float:
    a = 0.5 * np.linalg.norm(np.cross(xyz[q[:, 2]] - xyz[q[:, 0]], xyz[q[:, 3]] - xyz[q[:, 1]]), axis=1).sum()
    return a + 0.5 * np.linalg.norm(np.cross(xyz[t[:, 1]] - xyz[t[:, 0]], xyz[t[:, 2]] - xyz[t[:, 0]]), axis=1).sum()


def _inside(n: int = 6) -> np.ndarray:
    return np.array([0 < i < n and 0 < j < n for j in range(n + 1) for i in range(n + 1)])


def test_a_flat_sheet_and_a_sharp_bend_hold_nothing_turned_over():
    xyz, q = _grid()
    assert not len(turned_pairs(xyz, q, NO_T, np.zeros(len(q))))
    bent = xyz.copy()
    far = bent[:, 0] > 3.0
    bent[far] = np.stack([3.0 - 0.3 * (xyz[far, 0] - 3.0), xyz[far, 1], xyz[far, 0] - 3.0], axis=1)
    assert not len(turned_pairs(bent, q, NO_T, np.zeros(len(q))))          # (107 degrees across one edge)


def test_a_node_dragged_over_its_neighbours_is_eased_back_and_every_quad_stays():
    xyz, q = _grid()
    xyz[3 * 7 + 3] = (5.5, 3.0, 0.0)
    q = q.copy()
    q[5] = q[5][::-1]                                                      # (the winding of an element says nothing)
    face = np.zeros(len(q), dtype=np.int64)
    assert len(turned_pairs(xyz, q, NO_T, face))
    x, q2, t2, qf, tf, told = unfold(xyz, q, NO_T, face.tolist(), [], _inside())
    assert told["left"] == 0 and told["mended"] == told["found"] > 0
    assert (q2 == q).all() and not len(t2) and len(qf) == len(q) and not tf
    assert not len(turned_pairs(x, q2, t2, face)) and abs(_area(x, q2, t2) - 36.0) < 1e-9


def test_a_spot_whose_nodes_cannot_be_eased_is_cut_again_over_the_same_outline():
    """A notch in the outline: the middle of the neighbours lies outside the sheet, so the spot is cut again."""
    xyz = np.array([[0, 0, 0], [4, 0, 0], [4, 4, 0], [2, 0.4, 0], [0, 4, 0], [2, 3, 0]], dtype=float)
    t = np.array([[0, 1, 5], [1, 2, 5], [2, 3, 5], [3, 4, 5], [4, 0, 5]])
    face = np.zeros(len(t), dtype=np.int64)
    assert len(turned_pairs(xyz, np.zeros((0, 4), dtype=np.int64), t, face))
    movable = np.array([False] * 5 + [True])
    x, q2, t2, _qf, tf, told = unfold(xyz, np.zeros((0, 4), dtype=np.int64), t, [], face.tolist(), movable)
    assert told["left"] == 0 and len(tf) == len(t2)
    assert not len(turned_pairs(x, q2, t2, np.zeros(len(t2))))
    outline = 16.0 - 0.5 * 4.0 * (4.0 - 0.4)
    assert abs(_area(x, q2, t2) - outline) < 1e-9
    assert (x[:5] == xyz[:5]).all()


def test_what_cannot_be_mended_stays_as_it_was_and_the_record_says_so():
    """The sheet's own edge runs over itself: no cut of it is right, so nothing is changed and the mesh is not valid."""
    xyz = np.array([[0, 0, 0], [2, 0, 0], [2, 2, 0], [1.8, -1, 0]], dtype=float)
    t = np.array([[0, 1, 2], [1, 3, 2]])
    held = np.zeros(4, dtype=bool)
    assert len(turned_pairs(xyz, np.zeros((0, 4), dtype=np.int64), t, np.zeros(2)))
    x, _q, t2, _qf, _tf, told = unfold(xyz, np.zeros((0, 4), dtype=np.int64), t, [], [0, 0], held)
    assert (t2 == t).all() and (x == xyz).all() and told == {"found": 2, "mended": 0, "left": 2}
    mesh = ShellMesh(xyz=xyz, quads=np.zeros((0, 4), dtype=np.int64), trias=t, wall=np.ones(2), mid=["Mid_1"] * 2,
                     part=["Part_1"] * 2)
    mesh.face_of = np.zeros(2, dtype=np.int64)
    got = SQ.measure(mesh)
    assert got["turned_over"] == 2 and not got["valid"] and "turned over onto the element beside them" in got["notes"][0]


def test_a_bend_that_sharp_across_a_cad_edge_is_told_and_never_called_a_fault():
    """A blade's edge at 30 degrees: the same two elements are a fold on one CAD face and the part's own shape on two."""
    c, s = np.cos(np.radians(30.0)), np.sin(np.radians(30.0))
    xyz = np.array([[0, 0, 0], [0, 2, 0], [2, 1, 0], [2 * c, 1, 2 * s]], dtype=float)
    t = np.array([[0, 1, 2], [1, 0, 3]])
    mesh = ShellMesh(xyz=xyz, quads=np.zeros((0, 4), dtype=np.int64), trias=t, wall=np.ones(2), mid=["Mid_1"] * 2,
                     part=["Part_1"] * 2)
    mesh.face_of = np.array([1, 2])
    got = SQ.measure(mesh)
    assert got["valid"] and got["turned_over"] == 0 and got["doubled_back"] == 2
    assert any("doubled back" in n for n in got["notes"])
    mesh.face_of = np.array([1, 1])
    got = SQ.measure(mesh)
    assert not got["valid"] and got["turned_over"] == 2 and "doubled_back" not in got


def test_two_faces_lying_back_to_back_are_not_a_fold():
    xyz = np.array([[0, 0, 0], [2, 0, 0], [1, 1, 0], [1, 1.1, 0]], dtype=float)
    t = np.array([[0, 1, 2], [0, 1, 3]])
    assert not len(turned_pairs(xyz, np.zeros((0, 4), dtype=np.int64), t, np.array([0, 1])))
    assert len(turned_pairs(xyz, np.zeros((0, 4), dtype=np.int64), t, np.array([0, 0])))


def test_a_quad_with_a_corner_inside_it_is_cut_where_neither_triangle_turns_over():
    xyz = np.array([[0, 0, 0], [4, 0, 0], [1, 0.6, 0], [0, 4, 0]], dtype=float)      # (corner 2 inside 0-1-3)
    _keep, tri, _came = SQ.split_past_quads(xyz, np.array([[0, 1, 2, 3]]))
    assert len(tri) == 2 and not len(turned_pairs(xyz, np.zeros((0, 4), dtype=np.int64), tri, np.zeros(2)))
    assert sorted(map(sorted, tri.tolist())) == [[0, 1, 2], [0, 2, 3]]
