"""The fluid's skin parted where it touches itself (mesh hunt, 22 Dec): engines/netgen/netgen_sheets.py and the weld that
calls it. Netgen stops on an edge four triangles share."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.netgen.netgen_mesh import enclosed_volume, welded
from meshpipeline.engines.netgen.netgen_sheets import inside, sheets_apart


def _box(lo, hi) -> np.ndarray:
    """A box's twelve triangles, normals out."""
    (a, b, c), (d, e, f) = lo, hi
    v = np.array([[x, y, z] for x in (a, d) for y in (b, e) for z in (c, f)], float)
    q = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return np.array([[v[i] for i in t] for s in q for t in ((s[0], s[1], s[2]), (s[0], s[2], s[3]))])


def _uses(tris: np.ndarray) -> set[int]:
    _x, i = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
    f = np.asarray(i).reshape(-1, 3)
    e = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    return set(np.unique(e, axis=0, return_counts=True)[1].tolist())


def test_two_boxes_that_touch_along_an_edge_get_an_edge_each():
    two = np.concatenate([_box((0, 0, 0), (1, 1, 1)), _box((1, 1, 0), (2, 2, 1))])
    out, labels, rec = welded(two, np.repeat([0, 1], 12), part=True)
    assert _uses(two) == {2, 4} and _uses(out) == {2}
    assert rec["edges_not_of_two"] == 0 and rec["parted"] >= 1
    assert enclosed_volume(out) == pytest.approx(2.0, rel=1e-3)
    # every triangle keeps its own patch, and each side was drawn back into its own box
    assert set(labels) == {0, 1} and (out[labels == 0].max(axis=(0, 1))[:2] <= 1.0).all()
    assert (out[labels == 1].min(axis=(0, 1))[:2] >= 1.0).all()


def test_a_notch_down_to_a_line_keeps_the_fluid_joined_round_its_ends():
    # a box of fluid with two metal prisms in it whose edges meet on one line inside: one edge long, both its ends in one
    # piece of fluid, so only its middle can be parted
    def prism(x0: float, x1: float) -> np.ndarray:
        """A wedge from its edge at x0 to its back at x1, z 1..2, normals into it (the fluid is outside)."""
        a, b, c = (x0, 2.0), (x1, 1.5), (x1, 2.5)
        v = np.array([[*p, z] for p in (a, b, c) for z in (1.0, 2.0)])
        f = [(0, 1, 3), (0, 3, 2), (2, 3, 5), (2, 5, 4), (4, 5, 1), (4, 1, 0), (0, 2, 4), (1, 5, 3)]
        t = np.array([[v[i] for i in q] for q in f])
        return t if np.einsum("ij,ij->", t[:, 0], np.cross(t[:, 1], t[:, 2])) < 0 else t[:, ::-1]
    skin = np.concatenate([_box((0, 0, 0), (4, 4, 3)), prism(2.0, 1.0), prism(2.0, 3.0)])
    assert _uses(skin) == {2, 4}
    out, _labels, rec = welded(skin, np.zeros(len(skin), int), part=True)
    assert _uses(out) == {2} and rec["parted"] == 1
    assert enclosed_volume(out) == pytest.approx(enclosed_volume(skin), rel=1e-4)


def test_two_faces_that_meet_a_flat_one_at_nearly_no_angle_are_drawn_apart_sideways():
    # a round body resting on a floor: the fluid's two sides are cusps, their normals all but the same
    a = np.linspace(-0.3, 0.3, 7)
    top = np.column_stack([np.sin(a), 1.0 - np.cos(a)])                        # (the underside of a round of radius 1)
    lo, hi = top[0], top[-1]
    ring = [np.array([(x0, y0, 0.0), (x1, y1, 0.0), (x1, y1, 1.0), (x0, y0, 1.0)]) for (x0, y0), (x1, y1)
            in zip(top[:-1], top[1:])]
    floor = [np.array([(x1, 0.0, 0.0), (x0, 0.0, 0.0), (x0, 0.0, 1.0), (x1, 0.0, 1.0)])
             for x0, x1 in zip(top[:-1, 0], top[1:, 0])]
    ends = [np.array([(x, 0.0, 0.0), (x, y, 0.0), (x, y, 1.0), (x, 0.0, 1.0)])[::o] for (x, y), o in ((lo, 1), (hi, -1))]
    quads = [q for q in [*ring, *floor, *ends] if len(np.unique(q, axis=0)) == 4]
    side = [np.array([(x0, 0.0, z), (x1, 0.0, z), (x1, y1, z), (x0, y0, z)])[::o] for (x0, y0), (x1, y1)
            in zip(top[:-1], top[1:]) for z, o in ((0.0, -1), (1.0, 1))]
    tris = np.array([t for q in [*quads, *side] for t in (q[[0, 1, 2]], q[[0, 2, 3]])
                     if np.linalg.norm(np.cross(t[1] - t[0], t[2] - t[0])) > 1e-12])
    if np.einsum("ij,ij->", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])) < 0:
        tris = tris[:, ::-1]
    assert 4 in _uses(tris)
    out, _labels, rec = welded(tris, np.zeros(len(tris), int), part=True)
    x = np.unique(out.reshape(-1, 3), axis=0)
    at = np.sort(x[(np.abs(x[:, 0]) < 0.01)][:, 0])
    assert _uses(out) == {2} and rec["parted"] >= 1
    assert at[0] < 0.0 < at[-1] and at[-1] - at[0] > 1e-5, "further apart than any weld would join"


def test_boxes_that_touch_at_one_corner_get_a_corner_each():
    two = np.concatenate([_box((0, 0, 0), (1, 1, 1)), _box((1, 1, 1), (2, 2, 2))])
    out, _labels, rec = welded(two, np.zeros(24, int), part=True)
    assert rec["parted"] == 1 and len(np.unique(out.reshape(-1, 3), axis=0)) == 16


def test_a_sound_skin_and_an_open_one_come_back_as_they_were():
    for tris in (_box((0, 0, 0), (1, 1, 1)), _box((0, 0, 0), (1, 1, 1))[:-1]):
        X, i = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
        F = np.asarray(i).reshape(-1, 3)
        P, G, own, n = sheets_apart(X, F, 1e-6)
        assert n == 0 and P is X and G is F and own.tolist() == list(range(len(F)))


def test_a_film_of_fluid_with_no_thickness_goes_and_leaves_the_skin_closed():
    # a fin of fluid 1e-9 thick standing on the box: at the weld its two sides fall on each other
    box = _box((0, 0, 0), (1, 1, 1))
    t = 1e-9
    base = box[~((box[:, :, 2] == 1.0).all(axis=1))]
    a, b, c, d = (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)
    p, q, r, s = (0.5, 0.5, 1), (0.7, 0.5, 1), (0.7, 0.5 + t, 1), (0.5, 0.5 + t, 1)
    P, Q, R, S = ((x, y, 1.4) for x, y, _z in (p, q, r, s))
    top = [(a, b, q), (a, q, p), (b, c, r), (b, r, q), (c, d, s), (c, s, r), (d, a, p), (d, p, s)]
    fin = [(p, q, Q), (p, Q, P), (q, r, R), (q, R, Q), (r, s, S), (r, S, R), (s, p, P), (s, P, S), (P, Q, R), (P, R, S)]
    skin = np.concatenate([base, np.array(top + fin, float)])
    out, _labels, rec = welded(skin, np.zeros(len(skin), int), part=True)
    assert _uses(out) == {2} and rec["edges_not_of_two"] == 0
    assert out[:, :, 2].max() == pytest.approx(1.0) and enclosed_volume(out) == pytest.approx(1.0, rel=1e-4)


def test_a_wall_with_no_thickness_in_the_fluid_stays():
    plate = np.array([[(0.3, 0.3, 0.5), (0.7, 0.3, 0.5), (0.5, 0.7, 0.5)]], float)
    skin = np.concatenate([_box((0, 0, 0), (1, 1, 1)), plate, plate[:, ::-1]])
    out, _labels, _rec = welded(skin, np.zeros(14, int), part=True)
    assert len(out) == 13


def test_inside_is_told_by_the_solid_angle():
    tris = _box((0, 0, 0), (1, 1, 1))
    X, i = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
    F = np.asarray(i).reshape(-1, 3)
    assert inside(X, F, np.array([0.5, 0.4, 0.9])) and not inside(X, F, np.array([0.5, 0.4, 1.1]))


class _Netgen:
    """What name_faces asks of a Netgen mesh: its points, its surface elements by face, and the names it is given."""

    def __init__(self, tris: np.ndarray, face: np.ndarray):
        self.x, i = np.unique(np.round(tris.reshape(-1, 3), 12), axis=0, return_inverse=True)
        self.rows = np.zeros(len(tris), dtype=[("index", np.int64), ("nodes", np.int64, (3,))])
        self.rows["index"], self.rows["nodes"], self.names = face, np.asarray(i).reshape(-1, 3) + 1, {}

    def Coordinates(self):
        return self.x

    def Elements2D(self):
        return self

    def NumPy(self):
        return self.rows

    def SetBCName(self, i, name):
        self.names[i] = name


def _pipe_with_a_lid() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(the staged pipe of slivers and its lid, their patches 0 and 1, Netgen's elements by it, their faces 1 lid 2 wall)"""
    n, r, long = 60, 2.0, 600.0
    a = np.linspace(0.0, 2.0 * np.pi, n + 1)
    ring = np.column_stack([r * np.cos(a), r * np.sin(a)])
    p, q = ring[:-1], ring[1:]
    z0, z1 = np.zeros((n, 1)), np.full((n, 1), long)
    wall = np.concatenate([np.stack([np.hstack([p, z0]), np.hstack([q, z0]), np.hstack([q, z1])], axis=1),
                           np.stack([np.hstack([p, z0]), np.hstack([q, z1]), np.hstack([p, z1])], axis=1)])
    lid = np.stack([np.zeros((n, 3)), np.hstack([p, z0]), np.hstack([q, z0])], axis=1)
    # Netgen's own triangles: the lid in rings a tenth of its radius deep, the wall beside it as short
    ring3 = np.hstack([ring, np.zeros((n + 1, 1))])
    steps = np.linspace(0.0, 1.0, 11)
    fine = [np.stack(t, axis=1) for s0, s1 in zip(steps[:-1], steps[1:]) for t in (
        (ring3[:-1] * s0, ring3[:-1] * s1, ring3[1:] * s1), *(((ring3[:-1] * s0, ring3[1:] * s1, ring3[1:] * s0),) if s0 else ()))]
    up = np.array([0.0, 0.0, 0.2])
    beside = [np.stack(t, axis=1) for k in range(5) for t in (
        (ring3[:-1] + k * up, ring3[1:] + k * up, ring3[1:] + (k + 1) * up),
        (ring3[:-1] + k * up, ring3[1:] + (k + 1) * up, ring3[:-1] + (k + 1) * up))]
    els = np.concatenate([*fine, *beside])
    face = np.repeat([1, 2], [sum(map(len, fine)), sum(map(len, beside))])
    return np.concatenate([wall, lid]), np.repeat([0, 1], [2 * n, n]), els, face


def test_a_small_lid_on_a_long_pipe_of_slivers_is_named_as_the_lid():
    from meshpipeline.engines.netgen.netgen_mesh import name_faces
    tris, labels, els, face = _pipe_with_a_lid()
    mesh = _Netgen(els, face)
    got = name_faces(mesh, tris, labels, ["wall", "inlet"])
    assert not got["mixed"] and mesh.names == {0: "inlet", 1: "wall"}
    assert got["faces"][1]["share"] == 1.0


def test_an_opening_that_shares_a_face_with_the_wall_is_still_found_out():
    from meshpipeline.engines.netgen.netgen_mesh import name_faces
    tris, labels, els, face = _pipe_with_a_lid()
    got = name_faces(_Netgen(els, np.ones_like(face)), tris, labels, ["wall", "inlet"])
    assert [m["face"] for m in got["mixed"]] == [1] and set(got["mixed"][0]["names"]) == {"wall", "inlet"}
