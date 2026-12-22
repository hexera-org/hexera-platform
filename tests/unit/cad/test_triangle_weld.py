# Responsibility: Pin the triangle file's weld (cad/triangle_solid.weld, 21 Dec mesh hunt): corners at the same spot are
# one corner; a closed file is never welded further (a real small feature survives); cracks along open rims are closed
# by a measured, escalating weld that never collapses a triangle and never makes an edge over-used.
from __future__ import annotations

import numpy as np

from meshpipeline.cad import triangle_solid as TS


def _box(lo, hi) -> np.ndarray:
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], dtype=float)
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    t = np.array([tri for a, b, c, d in quads for tri in ((a, b, c), (a, c, d))])
    return v[t]


def test_a_closed_part_with_a_feature_far_below_the_old_grid_keeps_every_triangle():
    """A 100 mm box with a 10 nm box sitting apart from it: the old grid (1e-7 of the diagonal, ~20 nm) collapsed the
    small box; a closed file is welded only where corners coincide, whatever their size."""
    big = _box((0, 0, 0), (100, 100, 100))
    small = _box((150, 0, 0), (150.00001, 0.00001, 0.00001))
    xyz, f = TS.weld(np.vstack([big, small]))
    assert len(f) == 24 and TS.edge_use(f) == (0, 0)


def test_a_crack_a_tenth_of_a_micrometre_wide_is_closed():
    """The box's top face written with its corners moved 1e-4 mm (a CAD exporter's rounding): the four top corners
    are cracks along every top edge until the rims are joined."""
    t = _box((0, 0, 0), (10, 10, 10))
    top = np.isclose(t[:, :, 2], 10).all(axis=1)
    t[top] += 1e-4
    xyz0, f0 = TS.weld(t)
    assert TS.edge_use(f0) == (0, 0)
    assert len(f0) == 12


def test_a_hole_wider_than_the_largest_weld_stays_open():
    """A missing face is a hole, never a crack: no corner is moved across it."""
    t = _box((0, 0, 0), (10, 10, 10))
    xyz, f = TS.weld(t[2:])
    assert TS.edge_use(f) == (4, 0)


def test_a_weld_never_collapses_a_triangle_smaller_than_the_crack():
    """A crack 0.6 micrometre wide on a box 1 micrometre across: joining across it would come within half its shortest
    edge of collapsing it, so nothing is joined and every triangle stays."""
    t = _box((0, 0, 0), (10, 10, 10))
    tiny = _box((20, 0, 0), (20.001, 0.001, 0.001))
    tiny[np.isclose(tiny[:, :, 2], 0.001).all(axis=1)] += np.array([0.0, 0.0, 0.0006])
    xyz, f = TS.weld(np.vstack([t, tiny]))
    assert len(f) == 24 and TS.edge_use(f)[0] > 0


def test_a_cracked_file_is_staged_welded_so_every_later_reader_sees_it_closed(tmp_path):
    """The staged surface itself is rewritten welded (the engineer's gmsh reads input.stl, not the weld's arrays): a
    real file, 21 Dec, closed by the weld but left cracked on disk, was read as open and given no volume."""
    from meshpipeline.cad.stl_io import write_stl_binary

    t = _box((0, 0, 0), (0.01, 0.01, 0.01))                       # metres, as staged
    top = np.isclose(t[:, :, 2], 0.01).all(axis=1)
    t[top] += 1e-7
    write_stl_binary(tmp_path / TS.SURFACE_FILE, t)
    rec = TS.stage(tmp_path)
    assert rec["closed"] and rec["welded"]["cracks_closed"] > 0 and not rec["mended"] and not rec["wrapped"]
    assert any("joined" in w for w in rec["words"])
    assert (tmp_path / TS.UPLOADED_STL).exists()
    exact = np.unique(TS.read_triangles(tmp_path / TS.SURFACE_FILE).reshape(-1, 3), axis=0, return_inverse=True)[1]
    assert TS.edge_use(exact.reshape(-1, 3)) == (0, 0)
