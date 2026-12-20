# Responsibility: Verify the thin-feature probe measures known fixture geometry truthfully.
# Boundaries: measurement only - what an engine does with the reading is tested beside the engine.
from __future__ import annotations

import numpy as np

from meshpipeline.cad.thin_features import measure_from_triangles

# -- procedural fixtures: geometry whose thickness is KNOWN by construction -------------------


def _sheet(z_of, nx, ny, L, W, flip):
    tris = []
    for i in range(nx):
        for j in range(ny):
            x0, x1 = L * i / nx, L * (i + 1) / nx
            y0, y1 = W * j / ny, W * (j + 1) / ny
            a = [x0, y0, z_of(x0)]
            b = [x1, y0, z_of(x1)]
            c = [x1, y1, z_of(x1)]
            d = [x0, y1, z_of(x0)]
            if flip:
                tris.append((a, c, b))
                tris.append((a, d, c))
            else:
                tris.append((a, b, c))
                tris.append((a, c, d))
    return tris


def razor_plate(t=1e-4, nx=20, ny=8, L=1.0, W=0.4):
    """Two parallel sheets a hair apart - every face's opposing surface is at distance t."""
    return (_sheet(lambda x: 0.0, nx, ny, L, W, False)
            + _sheet(lambda x: t, nx, ny, L, W, True))


def wedge(t_min=0.0005, t_max=0.08, nx=40, ny=8, L=1.0, W=0.4):
    """Two sheets converging linearly: local thickness h(x) = t_min + (t_max - t_min) x / L,
    razor-sharp at x=0 and chunky at x=L - a trailing edge in miniature."""
    def h(x):
        return t_min + (t_max - t_min) * x / L
    return (_sheet(lambda x: +0.5 * h(x), nx, ny, L, W, False)
            + _sheet(lambda x: -0.5 * h(x), nx, ny, L, W, True))


def chunky_box(s=1.0):
    from meshpipeline.cad.stl_io import _box_triangles
    return _box_triangles([0.0, 0.0, 0.0], [s, s, s])


# -- the probe --------------------------------------------------------------------------------


def test_razor_plate_measures_its_own_thickness():
    f = measure_from_triangles(razor_plate(t=1e-4))
    assert f.measured
    finite = np.isfinite(f.thickness_m)
    assert finite.all(), "every plate face sees the opposing sheet"
    assert abs(float(np.median(f.thickness_m)) - 1e-4) < 2e-5


def test_wedge_thickness_tracks_the_analytic_gradient():
    tris = wedge()
    f = measure_from_triangles(tris)
    assert f.measured
    T = np.asarray(tris, dtype=float)
    x = T.mean(axis=1)[:, 0]
    h = 0.0005 + (0.08 - 0.0005) * x
    band = (x > 0.05) & (x < 0.5) & np.isfinite(f.thickness_m)
    assert band.any()
    rel = np.abs(f.thickness_m[band] - h[band]) / h[band]
    assert float(np.median(rel)) < 0.5, "measured thickness must track the built-in gradient"


def test_chunky_box_reads_as_chunky():
    f = measure_from_triangles(chunky_box())
    assert f.measured
    # the opposing wall is a full box-length away wherever the probe finds one at all
    finite = np.isfinite(f.thickness_m)
    assert (f.thickness_m[finite] > 0.9).all()
    assert not f.sharp.any(), "a 90-degree box edge is not a sharp fold"


def test_degenerate_input_degrades_to_unmeasured_never_raises():
    f = measure_from_triangles([])
    assert not f.measured and f.n_triangles == 0
    z = [([0, 0, 0], [0, 0, 0], [0, 0, 0])]  # zero-area only
    f2 = measure_from_triangles(z)
    assert not f2.measured
    assert not np.isfinite(f2.thickness_m).any(), "unmeasured means NO thin features, never a guess"
