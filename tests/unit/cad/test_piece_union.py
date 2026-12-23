# Responsibility: closed pieces of a triangle file that run into each other become one closed skin (cad/piece_union), and
#   only those: pieces apart, a hollow's inner wall and a file whose pieces do not close are left as drawn.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.cad import piece_union as PU
from meshpipeline.cad import triangle_solid as TS

pytest.importorskip("manifold3d")

_QUADS = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]


def box(lo, hi, inward=False):
    a, b = np.array(lo, float), np.array(hi, float)
    c = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]) * (b - a) + a
    t = np.array([t for q in _QUADS for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))])
    return c[t[:, ::-1] if inward else t]


def joined(*parts, **how):
    xyz, f = TS.weld(np.vstack(parts))
    return PU.join(xyz, f, diag=float(np.linalg.norm(np.ptp(xyz, axis=0))), **how)


def test_two_boxes_through_each_other_become_one_skin():
    p, t, rec = joined(box((0, 0, 0), (4, 1, 1)), box((1, -1, 0.2), (2, 2, 0.8)))
    p, t = TS.weld(p[t])
    assert TS.edge_use(t) == (0, 0)
    assert TS._signed_volume(p, t) == pytest.approx(4 + 1.8 - 0.6, rel=1e-6)
    assert rec["joined"] == 2 and rec["left_out"] == 0


def test_a_piece_drawn_inside_out_counts_as_what_it_was_drawn_as():
    # a box with a hollow, and a rod through its wall: the hollow stays hollow where the rod is not
    p, t, _rec = joined(box((0, 0, 0), (4, 4, 4)), box((1, 1, 1), (3, 3, 3), inward=True),
                        box((3.5, 1.5, 1.5), (6, 2.5, 2.5)))
    assert abs(TS._signed_volume(p, t)) == pytest.approx(64 + 2.5 - 0.5 - 8, rel=1e-6)


def test_pieces_apart_and_one_piece_are_left_as_drawn():
    assert joined(box((0, 0, 0), (1, 1, 1)), box((3, 0, 0), (4, 1, 1))) is None
    assert joined(box((0, 0, 0), (1, 1, 1))) is None


def test_boxes_that_touch_along_an_edge_each_close_on_their_own():
    p, t, rec = joined(box((0, 0, 0), (1, 1, 1)), box((1, 1, 0), (2, 2, 1)))
    p, t = TS.weld(p[t].astype(np.float32))
    assert TS.edge_use(t) == (0, 0) and len(np.unique(TS.pieces(p, t)[0])) == 2
    assert rec["apart_mm"] > 0 and TS._signed_volume(p, t) == pytest.approx(2, rel=1e-3)


def test_a_hole_is_closed_across_its_own_edge_only_when_asked():
    b = box((0, 0, 0), (4, 4, 4))
    assert joined(b[1:]) is None and joined(b[1:], box((3, 3, 3), (6, 6, 6))) is None
    p, t, rec = joined(b[1:], fill=True)
    assert rec["holes"] == 1 and TS.edge_use(t) == (0, 0)
    assert TS._signed_volume(p, t) == pytest.approx(64, rel=1e-6)


def test_a_pipe_open_at_both_ends_is_closed_round_its_wall():
    a = np.linspace(0, 2 * np.pi, 16, endpoint=False)
    def tube(r, inward):
        lo, hi = (np.column_stack([r * np.cos(a), r * np.sin(a), np.full(16, z)]) for z in (0.0, 10.0))
        t = [x for i in range(16) for x in ([lo[i], lo[i - 15], hi[i - 15]], [lo[i], hi[i - 15], hi[i]])]
        return np.array(t)[:, ::-1] if inward else np.array(t)
    p, t, rec = joined(tube(3, False), tube(2, True), fill=True)
    area = 0.5 * 16 * np.sin(2 * np.pi / 16)
    assert TS._signed_volume(p, t) == pytest.approx((9 - 4) * area * 10, rel=1e-6)


def test_a_file_whose_big_piece_is_open_is_left_as_drawn():
    sheet = box((1, -1, 0.2), (2, 2, 0.8))[:1]                       # one lone triangle of a size
    why: list[str] = []
    assert joined(box((0, 0, 0), (1, 1, 1)), sheet * 5, fill=True, why=why) is None
    assert "1 of 2 piece(s) do not close" in why[0] and "of the surface's area" in why[0]
    p, t, rec = joined(box((0, 0, 0), (1, 1, 1)), sheet * 5, fill=True, leave_out=True)
    assert rec["left_out"] == 1 and TS._signed_volume(p, t) == pytest.approx(1, rel=1e-6)


def test_the_staged_surface_is_the_joined_one_and_it_is_said(tmp_path):
    from meshpipeline.cad.stl_io import write_stl_binary

    write_stl_binary(tmp_path / TS.SURFACE_FILE,
                     np.vstack([box((0, 0, 0), (4, 1, 1)), box((1, -1, 0.2), (2, 2, 0.8))]) * 1e-3)
    rec = TS.stage(tmp_path)
    assert rec["joined"]["joined"] == 2 and rec["closed"] and rec["bodies"] == 1
    assert rec["volume_m3"] == pytest.approx(5.2e-9, rel=1e-4)
    assert any("run into each other" in w for w in rec["words"])
    assert json.loads((tmp_path / TS.RECORD_FILE).read_text())["wrapped"] is None
