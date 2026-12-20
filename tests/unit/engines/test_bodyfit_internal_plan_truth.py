# Responsibility: Verify the internal hex core plan tells the truth: its estimate counts the wall the route meshes and
# the sharp edges' finer bands (PLAN-cfd-907) and its size points reach the whole wall (CFDREQ-911). (The old
# reader's wall-switch and thin-first words went with that reader, clean-out 20 Dec.)
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import internal_plan as IP


def _cube(s: float = 1.0):
    v = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], float) * s
    f = np.array([(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                  (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)])
    return v, f


def test_the_sharp_edges_of_a_box_are_its_twelve_edges():
    v, f = _cube(2.0)
    mid, length = IP.sharp_edges(v, f)
    assert len(length) == 12 and float(length.sum()) == pytest.approx(24.0)


def test_sharp_edges_add_wall_triangles_finer_than_the_wall():
    v, f = _cube(0.1)
    edges = IP.sharp_edges(v, f)
    h = np.full(len(v), 0.01)
    assert IP.edge_band_triangles(edges, v, h, floor=0.001) > 0.0
    assert IP.edge_band_triangles(None, v, h, floor=0.001) == 0.0
    assert IP.edge_band_triangles(edges, v, h, floor=0.01) == 0.0          # the edge cell is the wall cell: no band


def _grid(n: int = 6, size: float = 0.05):
    xs = np.linspace(0.0, size, n)
    pts = np.array([(x, y, 0.0) for y in xs for x in xs])
    faces = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = i + n * j
            faces += [(a, a + 1, a + n + 1), (a, a + n + 1, a + n)]
    return pts, np.array(faces)


def _sizes(**kw):
    pts, faces = _grid()
    args = {"points": pts, "faces": faces, "radius": np.full(len(pts), 0.01), "port_diameters": [0.02],
            "volume_m3": 1e-5, "wall_area_m2": 0.0025, "layers": 5, "cell_limit": 10_000_000}
    args.update(kw)
    return IP.make_sizes(**args)


def test_the_estimate_counts_the_whole_wetted_wall():
    small, whole = _sizes(), _sizes(wall_area_m2=0.0025 * 2.5)
    assert whole["estimated_cells"] > 2.0 * small["estimated_cells"] - small["volume_cells"]
    assert whole["wall_triangles"] > 2.0 * small["wall_triangles"]


def test_wall_the_plan_points_miss_gets_sizes_by_the_same_rule():
    pts, _f = _grid()
    far = np.array([(0.3, 0.0, 0.0), (0.31, 0.0, 0.0)])
    miss = IP.uncovered(pts, np.vstack([pts[:3], far]))
    assert list(miss) == [3, 4]
    s = _sizes(extra=(far, np.array([0.01, 0.005])))
    assert s["extra_sizes"][0] == pytest.approx(float(np.median(s["sizes"])))
    assert s["extra_sizes"][1] < s["extra_sizes"][0]
    assert _sizes()["extra_sizes"] is None
