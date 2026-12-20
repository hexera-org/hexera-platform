# Responsibility: Verify LAD-cfd-tmp11 - a wall-function first layer planned no taller than the hex core's layer builder
# holds, the delivered wall judged by y+ on its AREA (never refused for it, the all-y+ advice where the band holds too
# little), and the cell kinds by volume beside their counts.
# Boundaries: pure functions and synthetic polyMeshes; no mesher runs.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import layer_census as LC

# #
# LAD-cfd-tmp11: y+ by wall area
# #

def test_y_plus_shares_are_by_wall_area_in_the_three_ranges():
    yp = np.array([1.0, 10.0, 50.0, 500.0])
    area = np.array([1.0, 2.0, 6.0, 1.0])
    out = LC.y_plus_area(yp, area)
    assert out["resolved"] == pytest.approx(0.1) and out["buffer"] == pytest.approx(0.2)
    assert out["band"] == pytest.approx(0.6) and out["over"] == pytest.approx(0.1)
    assert out["median"] == pytest.approx(50.0)


def test_the_band_starts_at_the_named_floor():
    assert LC.WALL_FUNCTIONS_FLOOR == 27.0 and LC.Y_PLUS_RESOLVED_MAX == 5.0 and LC.WALL_FUNCTIONS_CEIL == 300.0
    out = LC.y_plus_area(np.array([26.9, 27.0]), np.array([1.0, 1.0]))
    assert out["buffer"] == pytest.approx(0.5) and out["band"] == pytest.approx(0.5)


def test_the_figures_pool_every_wall_patch_by_its_area():
    per = {"a": {"area_m2": 3.0, "y_plus_area": {"resolved": 0.0, "buffer": 0.0, "band": 1.0, "over": 0.0,
                                                 "median": 40.0}},
           "b": {"area_m2": 1.0, "y_plus_area": {"resolved": 0.0, "buffer": 1.0, "band": 0.0, "over": 0.0,
                                                 "median": 12.0}}}
    fig = LC.y_plus_figures(per)
    assert fig["band"] == pytest.approx(0.75) and fig["buffer"] == pytest.approx(0.25)
    assert fig["floor"] == LC.wall_functions_floor() and fig["rule"] == LC.RULE_Y_PLUS_AREA
    assert LC.y_plus_figures({}) == {}


def test_a_wall_mostly_in_the_band_says_nothing_and_one_under_it_gets_the_all_y_plus_advice():
    assert LC.y_plus_words({"band": 0.95, "buffer": 0.05, "resolved": 0.0, "over": 0.0, "floor": 27.0}) == ""
    said = LC.y_plus_words({"band": 0.4, "buffer": 0.5, "resolved": 0.1, "over": 0.0, "floor": 27.0})
    assert "40% of the wall" in said and "60%" in said
    assert "Spalding-type wall function" in said and "rather than standard wall functions" in said
    for word in ("engine", "snappy", "cfMesh", "LAD-", "CFDREQ"):
        assert word not in said


def test_the_census_measures_y_plus_on_the_first_cell_when_given_the_viscous_length(tmp_path):
    from tests.unit.engines.test_layer_census import _write_column_mesh
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 0.06, 0.072, 1.0, 1.0, 1.0])
    per, _why = LC.census(pm, 3, ["wall"], visc_m=0.001)
    fig = per["wall"]["y_plus_area"]
    # y+ at the centre of a 0.05 first cell over a viscous length of 0.001: 25 -> the buffer range
    assert fig["median"] == pytest.approx(25.0) and fig["buffer"] == pytest.approx(1.0)
    per0, _ = LC.census(pm, 3, ["wall"])
    assert "y_plus_area" not in per0["wall"]


# #
# LAD-cfd-tmp11: the wall-function stack is judged by y+ (the plan's hold went with the old reader, 20 Dec)
# #

def test_a_wall_function_stack_is_never_refused_by_the_layer_row_a_resolved_one_still_is():
    from meshpipeline.engines.bodyfit.flow_gates import wall_function_judged_by_y_plus
    assert wall_function_judged_by_y_plus({"treatment": "functions", "coverage_pct": 34.4})
    assert not wall_function_judged_by_y_plus({"treatment": "resolved", "coverage_pct": 34.4})
    assert not wall_function_judged_by_y_plus({})


# #
# LAD-cfd-tmp11: the cell kinds by volume
# #

def test_cells_are_kinded_by_their_faces():
    from meshpipeline.engines.cfd_cell_measures import kind_of_cells
    # four cells, every face a boundary face: a hexahedron, a prism, a tetrahedron, a pyramid, then a polyhedron
    sizes = [4] * 6 + [3, 3, 4, 4, 4] + [3] * 4 + [3, 3, 3, 3, 4] + [4] * 7
    owner = [0] * 6 + [1] * 5 + [2] * 4 + [3] * 5 + [4] * 7
    m = {"n_cells": 5, "owner": np.array(owner), "neighbour": np.zeros(0, np.int64), "size": np.array(sizes)}
    assert kind_of_cells(m).tolist() == [0, 1, 2, 3, 4]


def test_the_kinds_by_volume_of_an_all_cube_mesh(tmp_path):
    from tests.unit.engines.test_layer_census import _write_column_mesh

    from meshpipeline.engines.cfd_cell_measures import kind_volume_shares
    _write_column_mesh(tmp_path / "constant" / "polyMesh", [0.1, 1.0, 2.0])
    assert kind_volume_shares(tmp_path) == {"hexahedra": 100.0}
    assert kind_volume_shares(tmp_path / "nothing") == {}
