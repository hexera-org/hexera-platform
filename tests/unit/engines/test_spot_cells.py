# Responsibility: Opus's own script on the cells of a finished mesh (engines/spot_cells): what it is given, and that what
#   it leaves is taken only when it closes on the cells kept, fills the same room once and stands on the wall.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import spot_cells as SC
from meshpipeline.sandbox import picture_jail

pytestmark = pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")


def block(n: int = 4, side: float = 1.0) -> SC.Cells:
    """n x n x n cubes; the bottom is the wall "wall", the other sides "far"."""
    at = lambda i, j, k: i + (n + 1) * (j + (n + 1) * k)  # noqa: E731
    P = np.array([(i, j, k) for k in range(n + 1) for j in range(n + 1) for i in range(n + 1)], float) * side
    cube = lambda i, j, k: i + n * (j + n * k)  # noqa: E731
    faces: dict = {}
    for k in range(n):
        for j in range(n):
            for i in range(n):
                c = [at(i, j, k), at(i + 1, j, k), at(i + 1, j + 1, k), at(i, j + 1, k),
                     at(i, j, k + 1), at(i + 1, j, k + 1), at(i + 1, j + 1, k + 1), at(i, j + 1, k + 1)]
                for f in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
                    v = [c[x] for x in f]
                    faces.setdefault(tuple(sorted(v)), []).append((cube(i, j, k), v))
    inner = [f for f in faces.values() if len(f) == 2]
    skin = [f[0] for f in faces.values() if len(f) == 1]
    V = [f[0][1] for f in inner] + [v for _c, v in skin]
    own = [f[0][0] for f in inner] + [c for c, _v in skin]
    nei = [f[1][0] for f in inner] + [-1] * len(skin)
    label = [-1] * len(inner) + [0 if (P[v][:, 2] == 0).all() else 1 for _c, v in skin]
    size = np.array([len(v) for v in V])
    fixed = np.unique([v for (_c, v), b in zip(skin, label[len(inner):], strict=True) if b == 1])
    return SC.Cells(P, np.concatenate(V), np.cumsum(size) - size, size, np.array(own), np.array(nei), np.array(label), n ** 3,
                    {0: "wall", 1: "far"}, fixed)


def spot(m: SC.Cells, *cells: int) -> np.ndarray:
    out = np.zeros(m.n, bool)
    out[list(cells)] = True
    return out


def run(m: SC.Cells, code: str, cells=(21,), *, split: bool = True, wall=None) -> SC.Taken:
    got, _said = SC.run(code, m, spot(m, *cells), {"why": "a bad cell"})
    return SC.taken(m, got, split=split, wall=wall)


STAR = """
faces = around(SPOT["cells"])
top = len(NODES)
NODES = np.vstack([NODES, NODES[np.unique(np.concatenate(faces))].mean(axis=0)])
GONE = SPOT["cells"]
NEW = [[f] + [[f[i - 1], f[i], top] for i in range(len(f))] for f in faces]
"""
FILL = """
faces = around(SPOT["cells"])
more, tets = fill(faces)
NODES, GONE, NEW = np.vstack([NODES, more]), SPOT["cells"], tets
"""


def test_cells_by_their_faces_take_the_place_of_the_spot():
    m = block()
    t = run(m, STAR, (21, 22))
    assert t.n_new == 10 and t.gone.sum() == 2 and len(t.inner) == 20 and len(t.meets) == 10 and not len(t.split)


def test_cells_that_do_not_close_are_taken_out_and_the_room_is_what_the_faces_round_them_hold():
    # (a face given to a wrong cell: two cells that do not close, as a broken mesh has them; the faces round the three are the same)
    m = block()
    k = int(np.flatnonzero((m.owner == 21) & (m.neighbour == 22))[0])
    m.neighbour[k] = 23
    t = run(m, STAR, (21, 22, 23))
    assert t.gone.sum() == 3 and t.n_new == len(t.meets) + len(t.wall)


def test_wall_faces_held_the_wrong_way_round_do_not_change_the_room():
    # (as a broken mesh holds them: 23 Dec, a right fill of 288,577 mm3 with 136 of 943 faces round it turned was refused)
    m = block()
    for c in (0, 1, 2):
        k = int(np.flatnonzero((m.owner == c) & (m.neighbour < 0))[0])
        r = slice(int(m.start[k]), int(m.start[k] + m.size[k]))
        m.verts[r] = m.verts[r][::-1].copy()
    t = run(m, STAR, (0, 1, 2, 3))
    assert t.gone.sum() == 4 and t.n_new == len(t.meets) + len(t.wall)


def test_the_ready_fill_puts_tetrahedra_there_and_a_flow_mesh_takes_them():
    m = block()
    t = run(m, FILL)
    assert t.n_new >= 5 and len(t.split) == 12 and not len(t.meets)
    with pytest.raises(SC.NotTaken, match="have no new cell on them.*never cut in two"):
        run(m, FILL, split=False)               # (an element with a side cut in two is none)


def test_nodes_alone_may_move():
    m = block()
    k = int(np.flatnonzero((m.P == 2).all(axis=1))[0])
    t = run(m, f"NODES[{k}] += 0.2")
    assert t.gone.sum() == 8 == t.n_new and t.moved.sum() == 1
    with pytest.raises(SC.NotTaken, match="node.s. of FIXED moved"):
        run(m, "NODES[FIXED[0]] += 0.1")


def test_the_wall_may_be_meshed_again_when_it_ends_on_the_wall_round_it_and_stands_on_the_part():
    m = block()
    code = """
c = SPOT["cells"][0]
floor = next(f for name, cell, f in WALL if cell == c and name == "wall")
rest = [f for f in CELLS[c] if set(map(int, f)) != set(map(int, floor))]
mid, top = len(NODES), len(NODES) + 1
NODES = np.vstack([NODES, NODES[floor].mean(axis=0) + [0, 0, LIFT], NODES[floor].mean(axis=0) + [0, 0, 0.5]])
GONE = [c]
NEW = [[f] + [[f[i - 1], f[i], top] for i in range(4)] for f in rest] \\
    + [[floor[i - 1], floor[i], mid, top] for i in range(4)]
"""
    on_part = lambda P, faces, labels: (np.zeros(len(faces), int), np.array([np.abs(P[f][:, 2]).max() for f in faces]))  # noqa: E731
    t = run(m, code.replace("LIFT", "0.0"), (5,), wall=on_part)
    assert len(t.wall) == 4 and set(t.wall[:, 1]) == {0} and len(t.wall_gone) == 1 and t.off_mm == 0
    with pytest.raises(SC.NotTaken, match="stand off the part"):
        run(m, code.replace("LIFT", "0.3"), (5,), wall=on_part)


def test_a_wall_that_stood_off_the_part_may_be_put_back_on_it_though_the_room_grows():
    """22 Dec, a pipe whose wall stood 1.78 mm off the bore: the right script was refused for the room it gained."""
    m = block(6)
    dent = np.flatnonzero((m.P[:, 2] == 0) & (np.abs(m.P[:, :2] - 3).max(axis=1) <= 1))
    m.P[dent, 2] = 0.4
    m.P[dent[4], 2] = 0.7
    on_part = lambda P, faces, labels: (np.zeros(len(faces), int), np.array([np.abs(P[f][:, 2]).max() for f in faces]))  # noqa: E731
    t = run(m, "NODES[np.flatnonzero((NODES[:, 2] > 0) & (NODES[:, 2] < 1)), 2] = 0.0", (14, 15, 20, 21), wall=on_part)
    assert t.moved.sum() == 9 and t.off_mm == 0
    with pytest.raises(SC.NotTaken, match="stand off the part"):
        run(m, "NODES[np.flatnonzero((NODES[:, 2] > 0) & (NODES[:, 2] < 1)), 2] += 0.2", (14, 15, 20, 21), wall=on_part)


@pytest.mark.parametrize(("code", "why"), [
    ("pass", "took out no cell, put none in and moved no node"),
    ("GONE = SPOT['cells']", "have no new cell on them"),
    (STAR + "NEW = NEW[1:]", "have no new cell on them|meet nothing"),
    (STAR + "NEW = NEW + NEW[:1]", "three or more|on both sides"),
    (STAR + "NEW[0] = NEW[0][:-1]", "not closed"),
    (STAR + "NODES[top] += [0, 0, 5]", "inside out|no volume|filled twice"),
    (STAR + "NEW[0][0] = [0, 1, 999]", "names node 999"),
    (STAR + "NODES = NODES[:10]", "came back with 10 rows"),
    ("raise ValueError('I looked and gave up')", "I looked and gave up"),
])
def test_what_does_not_fit_is_refused_with_what_is_wrong(code, why):
    with pytest.raises(SC.NotTaken, match=why):
        run(block(), code)


def test_a_face_between_two_parts_stays_between_two_cells():
    m = block()
    c, d = 21, 22
    k = next(i for i in range(len(m.size)) if {int(m.owner[i]), int(m.neighbour[i])} == {c, d})
    m.label[k], m.names = 7, {**m.names, 7: "F7"}
    with pytest.raises(SC.NotTaken, match="between two parts"):
        run(m, STAR, (c, d))
    each = "\n".join(line for one in ("SPOT['cells'][:1]", "SPOT['cells'][1:]") for line in (
        f"faces, top = around({one}), len(NODES)",
        "NODES = np.vstack([NODES, NODES[np.unique(np.concatenate(faces))].mean(axis=0)])",
        "NEW += [[f] + [[f[i - 1], f[i], top] for i in range(len(f))] for f in faces]", f"GONE += {one}"))
    assert run(m, each, (c, d)).n_new == 12
