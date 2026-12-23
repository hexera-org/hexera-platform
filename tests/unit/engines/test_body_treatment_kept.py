# Responsibility: NOTE-39 / NOTE-40 - a body the user set solid beside the shells is joined where it sits on a
# shell's face, and each body's treatment is a promise judged on the delivered mesh (H02, 11 Dec).
# Boundaries: synthetic meshes and records only (no CAD file, no mesher, no customer file).
# Collaborates with: engines/mixed_mesh.face_join, engines/promises (treatment_rows, check_shell, settle_shell),
# application/model_spec.for_shell_run.
"""A BLOCK SET SOLID ON A SHELLED BASE PLATE: TIED THERE, AND EACH PART'S TREATMENT SAID."""
from __future__ import annotations

import numpy as np

from meshpipeline.engines import mixed_mesh as mm
from meshpipeline.engines.shell_mesh import ShellMesh

_EDGES = ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))     # solver order of the midpoints 4..9


def _plate(n: int = 4, size: float = 20.0, wall: float = 2.0) -> ShellMesh:
    """A flat shell, n x n quads over [0, size]^2 at z = 0 (the plate's mid-surface), one body Part_1."""
    xs = np.linspace(0.0, size, n + 1)
    xyz = np.array([[x, y, 0.0] for y in xs for x in xs])
    quads = np.array([[j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i]
                      for j in range(n) for i in range(n)], dtype=np.int64)
    k = len(quads)
    return ShellMesh(xyz=xyz, quads=quads, trias=np.zeros((0, 3), dtype=np.int64), wall=np.full(k, wall),
                     mid=["Mid_1"] * k, part=["Part_1"] * k)


def _cube(lo, side: float) -> mm.SolidPart:
    """A cube of 6 ten-node tetrahedra (Kuhn's split), 1-based ids."""
    lo = np.asarray(lo, dtype=float)
    corners = [lo + side * np.array([(c >> 0) & 1, (c >> 1) & 1, (c >> 2) & 1], dtype=float) for c in range(8)]
    tets4 = [(0, 1, 3, 7), (0, 1, 5, 7), (0, 2, 3, 7), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 6, 7)]
    xyz = list(corners)
    mid: dict[tuple[int, int], int] = {}
    tets = []
    for t in tets4:
        row = [v + 1 for v in t]
        for a, b in _EDGES:
            key = (min(t[a], t[b]), max(t[a], t[b]))
            if key not in mid:
                xyz.append(0.5 * (corners[key[0]] + corners[key[1]]))
                mid[key] = len(xyz)
            row.append(mid[key])
        tets.append(row)
    return mm.SolidPart(xyz=np.array(xyz), tets=np.array(tets, dtype=np.int64))


def _mixed(solid: mm.SolidPart) -> mm.MixedMesh:
    return mm.MixedMesh(shell=_plate(), solid=solid, part="Part_2", ties=[], links=[], n_overlap=0)


# ------------------------------------------------------------------ NOTE-39: the face join ------------------------
def test_a_block_on_a_shelled_plate_is_tied_where_it_sits():
    joined = _mixed(_cube([5.0, 5.0, 1.0], 10.0))         # its bottom on the plate's top face (half the 2 mm wall up)
    tied = mm.face_join(joined)
    # the bottom face's 4 corners and the midpoints of its 4 sides and its diagonal: each rides on the plate
    assert tied == {"Part_2": 9}
    assert len(joined.ties) == 27 and mm.ties_by_body(joined) == {"Part_2": 27}
    base = len(joined.shell.xyz)
    for t in joined.ties:
        assert t.node > base                                # the solid's node is the dependent side
        moved = sum(c for n, d, c in t.terms if d == t.dof)
        assert abs(moved - 1.0) < 1e-9                      # a rigid move of the plate moves it the same
    # the 1 mm lever from the mid-surface: u_x picks up theta_y x 1 mm
    tx = next(t for t in joined.ties if t.dof == 1)
    lever = sum(c for n, d, c in tx.terms if d == 5)
    assert abs(lever - 1.0) < 1e-9


def test_a_block_clear_of_the_plate_is_not_tied():
    joined = _mixed(_cube([5.0, 5.0, 4.0], 10.0))          # 3 mm above the plate's top face
    assert mm.face_join(joined) == {} and joined.ties == []


def test_a_body_not_allowed_and_a_node_already_tied_are_left_alone():
    joined = _mixed(_cube([5.0, 5.0, 1.0], 10.0))
    assert mm.face_join(joined, allowed=["Part_9"]) == {}
    first = mm.face_join(joined)
    again = mm.face_join(joined)                            # every node on the face is in a tie now
    assert first == {"Part_2": 9} and again == {}


# ------------------------------------------------------------------ NOTE-40: the per-part rows --------------------
_NAMES = ["Bottom_Plate", "Y_Panel", "mY_Panel", "Z_Panel", "mZ_Panel", "Block"]


# ------------------------------------------------------------------ the shell run keeps a "solid" the user said ---
