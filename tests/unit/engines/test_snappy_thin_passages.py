# Responsibility: Verify the internal snappy case sizes its near-wall band for the passage and the
# budget, measures its local refinements against the cell AT the wall, and answers a mesh short of the
# resolution floor by raising its narrow passages first.
# Boundaries: snappy_runner's band planner and case renderer, the driver's retry arithmetic, and the
# driver after an under-resolved attempt with the mesher, the staging and the planner model stubbed.
"""annular_001 (a 13.2 mm gap between a 151 mm bore and a centre rod, 820 mm long): the near-wall band
- every cell within eight wall cells (or 2% of the part) of the wall one level finer - is deeper than
the gap is wide, so it filled the whole annulus at twice the planned resolution: ~30 M cells and a
quartered wall carrying 5 prism layers, against a 2 M budget. The retry raised the whole part and
was killed for memory three times.

The Fluent aorta: its narrow-passage boxes, held back by the budget to one level past the wall level
- the level the band already gives every cell there - refined nothing, and the retry raised the
whole part (24 -> 44 cells across the bore, 1.3 -> 6.5 M cells) with the smallest branch still at 10
cells across."""
from __future__ import annotations

import math
import re

import numpy as np
import pytest

import meshpipeline.engines.snappy.snappy_runner as R

# the band planner


def _pipe(D=0.1, L=1.0, n=400):
    """A round pipe's wall, per point: (areas, radius)."""
    return np.full(n, math.pi * D * L / n), np.full(n, D / 2.0)


def test_a_round_pipe_at_its_planned_resolution_keeps_the_band_it_always_had():
    D = 0.1
    areas, radius = _pipe(D, L=0.6)
    h = D / 24
    default = R.default_near_band_depth(h, (0, 0, 0), (0.6, D, D))
    depth, note = R.plan_near_band(wall_cell=h, default_depth=default, budget_cells=2_000_000,
                                   areas=areas, radius=radius, n_layers=5)
    assert depth == default and note == ""


def test_an_annulus_thinner_than_the_band_gets_no_band():
    # annular_001: 151 mm bore, 124.8 mm rod, 820 mm long, sized at 24 across its 26.4 mm Dh
    wall = math.pi * (0.1512 + 0.1248) * 0.82
    areas, radius = np.full(100, wall / 100), np.full(100, 0.0066)
    h = 0.0264 / 24
    default = R.default_near_band_depth(h, (0, -0.081, -0.081), (0.82, 0.081, 0.081))
    assert default > 0.0132, "the default band is deeper than the whole gap"
    full = R.near_band_cost(default, wall_cell=h, areas=areas, radius=radius, n_layers=5)
    assert full > 20e6                                       # the ~30 M the lab saw, and layers
    depth, note = R.plan_near_band(wall_cell=h, default_depth=default, budget_cells=2_000_000,
                                   areas=areas, radius=radius, n_layers=5, hard_cells=8_000_000)
    assert depth == 0.0 and "no near-wall band" in note


def test_a_band_the_budget_cannot_carry_but_the_limit_can_keeps_its_wall_cell():
    # one wall cell of band is over half the budget but well within the hard limit: the wall
    # keeps its finer cells (its cells across), only the depth goes
    areas, radius = _pipe(D=0.02, L=0.3)
    h = 0.02 / 24
    one = R.near_band_cost(h, wall_cell=h, areas=areas, radius=radius, n_layers=5)
    depth, note = R.plan_near_band(wall_cell=h, default_depth=8 * h, budget_cells=one,
                                   areas=areas, radius=radius, n_layers=5, hard_cells=8_000_000)
    assert depth == pytest.approx(h) and "one wall cell" in note


def test_a_band_over_its_share_is_made_shallower_to_fit():
    areas, radius = _pipe(D=0.02, L=0.3)
    h = 0.02 / 24
    default = 8 * h
    budget = 1.2 * R.near_band_cost(default, wall_cell=h, areas=areas, radius=radius, n_layers=5)
    depth, note = R.plan_near_band(wall_cell=h, default_depth=default, budget_cells=budget,
                                   areas=areas, radius=radius, n_layers=5)
    assert h <= depth < default and "held to" in note
    assert R.near_band_cost(depth, wall_cell=h, areas=areas, radius=radius,
                            n_layers=5) <= 0.5 * budget + 1


def _render(tmp_path, **kw):
    ws = tmp_path / "case"
    (ws / "system").mkdir(parents=True)
    names = {"wall": "wall", "inlet": "inlet", "outlet": "outlet"}
    s = R.render_internal_case(
        ws, names=names, features={k: f"{k}.eMesh" for k in names},
        interior_point=(0.3, 0.01, 0.01), bbox_min=(0, -0.05, -0.05), bbox_max=(0.6, 0.05, 0.05),
        base_cell=0.0166, surface_level=2, feature_level=3, n_layers=5, wall_key="wall", **kw)
    return (ws / "system" / "snappyHexMeshDict").read_text(), s


def test_no_band_means_the_wall_is_meshed_at_its_own_level(tmp_path):
    with_band, s = _render(tmp_path / "a")
    assert re.search(r"wall \{ mode distance; levels \(\([\d.e-]+ 3\)\); \}", with_band)
    assert s["near_band_level"] == 3 and s["near_band_m"] > 0
    without, s0 = _render(tmp_path / "b", near_band_depth=0.0)
    assert "mode distance" not in without.split("refinementRegions", 1)[1].split("locationInMesh")[0]
    assert s0["near_band_m"] == 0.0 and s0["near_band_level"] == 2
    held, s1 = _render(tmp_path / "c", near_band_depth=0.004)
    assert "wall { mode distance; levels ((0.004 3)); }" in held


def test_the_default_band_writes_the_case_as_it_always_was(tmp_path):
    a, s = _render(tmp_path / "a")
    b, _ = _render(tmp_path / "b", near_band_depth=None)
    assert a == b


def _cylinder(r, length, n, *, inward):
    """A faceted cylinder along x, as a CAD tessellation stages it: n long facets round, each
    split in two triangles, wound so the normal points to (inward) or away from the axis."""
    tris = []
    for k in range(n):
        a0, a1 = 2 * math.pi * k / n, 2 * math.pi * (k + 1) / n
        p = [(x, r * math.cos(a), r * math.sin(a)) for x in (0.0, length) for a in (a0, a1)]
        t1, t2 = (p[0], p[1], p[3]), (p[0], p[3], p[2])
        if inward:
            t1, t2 = (t1[0], t1[2], t1[1]), (t2[0], t2[2], t2[1])
        tris += [t1, t2]
    return tris


def test_a_tube_bore_and_its_outer_skin_are_not_a_thin_plate():
    # annular_001's tube as its hollow-wall staging carries it: the bore and the outer skin,
    # 5.4 mm apart; the probe paired a bore facet with an outer one 21 degrees round and read
    # 0.42 mm. A gap reads the same from both faces, so there is no thin feature here.
    from meshpipeline.cad.thin_features import thin_refinement_boxes
    tris = (_cylinder(0.0756, 0.82, 63, inward=True) + _cylinder(0.081, 0.82, 63, inward=False)
            + _cylinder(0.0624, 0.82, 63, inward=False))
    boxes = thin_refinement_boxes(tris, cell_m=0.0011, budget_cells=1_000_000)
    assert len(boxes) == 0 and not boxes.thinnest_m


def test_a_real_plate_still_reads_its_thickness():
    from meshpipeline.cad.stl_io import _box_triangles
    from meshpipeline.cad.thin_features import thin_refinement_boxes
    plate = _box_triangles([0.0, 0.0, 0.0], [0.2, 0.2, 0.002])      # 2 mm thick
    boxes = thin_refinement_boxes(plate, cell_m=0.004, budget_cells=1_000_000)
    assert boxes and boxes.thinnest_m == pytest.approx(0.002, rel=1e-6)


# the retry, narrow passages first

GATED = {"approach": "pass 1", "cells_across_diameter": 24, "surface_level": 2, "n_layers": 5,
         "max_cells": 1_000_000, "near_band_m": 0.0}
FACTS = {"cells_across": 10.0, "needed": 12, "scope": "narrowest", "cells": 1_319_728,
         "cell_limit": 8_000_000, "rebuild_cells": 1_900_000}


# where the last mesh measured short

def test_the_measure_names_where_the_wall_falls_under_the_floor():
    from meshpipeline.engines.passage import under_floor_regions
    x = np.linspace(0.0, 0.3, 300)
    trunk = np.stack([x, np.zeros_like(x), np.full_like(x, 0.010)], axis=1)
    branch = np.stack([np.full(50, 0.1), np.linspace(0.01, 0.04, 50), np.full(50, 0.0015)], axis=1)
    pts = np.concatenate([trunk, branch])
    r = np.concatenate([np.full(300, 0.010), np.full(50, 0.0015)])
    h = np.full(len(pts), 0.0005)                  # trunk 40 across, branch 6 across
    out = under_floor_regions(pts, r, h)
    assert out["points"] == 350
    assert sum(g["points"] for g in out["regions"]) == 50
    for g in out["regions"]:
        assert g["cells"] == pytest.approx(6.0) and g["edge_m"] == pytest.approx(0.0005)
    # boxed tight along the branch, in bins about a passage wide: together they span it
    assert min(g["min"][1] for g in out["regions"]) <= 0.01
    assert max(g["max"][1] for g in out["regions"]) >= 0.04
    assert all(g["max"][0] - g["min"][0] < 0.005 for g in out["regions"])
    assert under_floor_regions(pts, np.full(len(pts), 0.010), h) == {}


# the driver, after an attempt the floor refused


