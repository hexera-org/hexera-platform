# cfMesh EXTERNAL flow with no wall size from the builder: the wall is sized from the measured
# wetted area and the cell budget, not L/20 (an airliner came out with 452 wall faces and 49k cells
# in a 4M budget; HOME-TURF lab, 2026-10-05).
from __future__ import annotations

import pytest

from meshpipeline.engines.cfmesh import cfmesh_runner as R


def test_the_wall_spends_the_budget():
    # an Ahmed body: 1.6 m2 wetted, 1.044 m long, 2M cells, 2 layers
    cell = R.external_wall_cell(1.6, 2_000_000, 2, 1.044)
    faces = 1.6 / cell ** 2
    shell = faces * (R.EXTERNAL_SHELL_DEPTH + 2)
    assert shell == pytest.approx(R.EXTERNAL_WALL_BUDGET_SHARE * 2_000_000, rel=1e-6)
    assert cell < 1.044 / 20.0 / 10.0                     # far finer than the old L/20


def test_never_coarser_than_the_old_default_and_safe_without_facts():
    tiny = (1e-6 * (R.EXTERNAL_SHELL_DEPTH + 2) / (R.EXTERNAL_WALL_BUDGET_SHARE * 2_000_000)) ** 0.5
    assert R.external_wall_cell(1e-6, 2_000_000, 2, 1.0) == pytest.approx(tiny)
    assert R.external_wall_cell(1e6, 100, 2, 1.0) == pytest.approx(1.0 / 20.0)
    assert R.external_wall_cell(0.0, 2_000_000, 2, 1.0) == pytest.approx(1.0 / 20.0)
    assert R.external_wall_cell(1.6, 0, 2, 1.0) == pytest.approx(1.0 / 20.0)


def test_more_layers_or_less_budget_coarsen_the_wall():
    base = R.external_wall_cell(10.0, 4_000_000, 2, 10.0)
    assert R.external_wall_cell(10.0, 4_000_000, 5, 10.0) > base
    assert R.external_wall_cell(10.0, 1_000_000, 2, 10.0) > base


def _box(tmp_path, wall: float, **kw) -> dict:
    return R.render_cfmesh_case(tmp_path, surface_file="geom.fms", wall_patch="body", patches=[{"name": "body", "type": "wall"}],
                                body_bbox=None, L=1.0, domain_min=[0, 0, 0], domain_max=[14, 11, 11], strategy={"wall_cell": wall},
                                cell_budget=2_000_000, **kw)


@pytest.mark.parametrize("wall", [0.0007, 0.0031, 0.004, 0.0055, 0.031, 0.09, 0.4])
def test_a_wall_size_that_was_set_is_the_one_cfmesh_halves_down_to(tmp_path, wall):
    # (lab, 22 Dec: 3.1 mm set outside a bar was built as 1.9 mm, the next halving of the background)
    out = _box(tmp_path, wall)
    assert out["wall_cell_size"] == pytest.approx(wall, rel=0.002)
    assert R.octree_cell(out["max_cell_size"], out["wall_cell_size"]) == pytest.approx(wall, rel=0.002)


def test_a_wall_the_rule_sized_sits_no_deeper_than_the_halvings_allowed(tmp_path):
    for deep in (4, R.EXTERNAL_MAX_HALVINGS):
        out = _box(tmp_path, 0.0004, max_halvings=deep, snap_wall=True)
        assert out["wall_cell_size"] == pytest.approx(out["max_cell_size"] / 2 ** deep, rel=0.002)


def test_the_wall_cell_snaps_down_the_octree_to_the_level_at_or_above_it():
    # cfMesh halves until a cell is no larger than asked: 1.16 mm and 1.64 mm both land on level 8
    # under a 0.294 m background (1.148 mm); the snap takes level 7 (2.30 mm) for both
    for asked in (0.001158, 0.001638):
        got = R.snap_to_octree(0.294, asked)
        assert got == pytest.approx(0.294 / 128 * 1.001) and got >= asked
    assert R.snap_to_octree(0.294, 0.3) == 0.3              # coarser than the background: as is
    exact = R.snap_to_octree(0.256, 0.001)                     # 0.256 / 256 = 0.001 exactly
    assert exact == pytest.approx(0.001 * 1.001)
