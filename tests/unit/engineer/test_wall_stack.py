# Subsystem: engineer (the hex core's stack nobody asked a height for, and the numbers a plan's layers come to)
from __future__ import annotations

import pytest

from meshpipeline.engineer import wall_stack as WS
from meshpipeline.engineer.routes import hexcore as H
from meshpipeline.engines.bodyfit import plan as P

SCENE = {"parts": [{"id": "P1", "faces": ["F1", "F2"], "box_mm": [0, 0, 0, 200, 40, 40]}],
         "faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}], "edges": []}
ALL = {"op": "layers", "where": ["all"]}


def _plan(*controls, wall_m=2e-3, **kw):
    lay, rows = P.layer_plan(wall_m), []
    plan = {"wall_m": wall_m, "min_m": 1e-4, "far_m": 0.1, "layers": lay["layers"], "first_m": lay["first_m"],
            "first_own": lay["first_own"], "layer_growth": lay["growth"], **kw}
    return H.plan_overrides(plan, [{"id": f"C{i}", **c} for i, c in enumerate(controls)], SCENE, rows), rows


def _last(plan):
    return plan["first_m"] * plan["layer_growth"] ** (plan["layers"] - 1)


@pytest.mark.parametrize(("count", "growth"), [(3, 1.2), (5, 1.2), (15, 1.25), (20, 1.1), (1, 1.2)])
def test_with_no_height_asked_the_last_layer_is_the_same_share_of_the_wall_cell_for_every_stack(count, growth):
    # 22 Dec: 15 layers growing 1.25 stood on the first layer of 5 growing 1.2: 48 mm of layers on a 4 mm blade
    plan, rows = _plan({**ALL, "count": count, "growth": growth})
    assert _last(plan) == pytest.approx(P.LAST_LAYER_REL * plan["wall_m"])
    assert "none was asked" in rows[0]["note"] and f"{plan['first_m'] * 1e3:.3g} mm" in rows[0]["note"]


def test_the_layers_nobody_gave_a_height_stand_on_the_wall_cell_that_is_built():
    # (set before or after them: a size on the wall left the layers of the planner's own cell where they were)
    size, lay = {"op": "size", "where": ["all"], "size_mm": 5.0}, {**ALL, "count": 8, "growth": 1.3}
    for controls in ((size, lay), (lay, size), (size,)):
        plan, _rows = _plan(*controls)
        assert _last(plan) == pytest.approx(P.LAST_LAYER_REL * 5e-3), controls


def test_a_height_that_was_asked_is_the_one_planned():
    size = {"op": "size", "where": ["all"], "size_mm": 5.0}
    first, rows = _plan({**ALL, "count": 8, "first_mm": 0.05}, size)
    assert first["first_m"] == pytest.approx(5e-5) and "first layer 0.05 mm" in rows[0]["note"] and "none was asked" not in rows[0]["note"]
    total, _rows = _plan({**ALL, "count": 8, "total_mm": 3.0}, size)
    assert P.stack_height(total["first_m"], total["layer_growth"], 8) == pytest.approx(3e-3)
    none, _rows = _plan({**ALL, "count": 0}, size)
    assert none["layers"] == 0 and none["layer_words"] == "no boundary layers"


def test_layers_on_chosen_faces_have_each_their_own():
    plan, rows = _plan({"op": "layers", "where": ["F1"], "count": 10, "growth": 1.2}, {"op": "layers", "where": ["F2"], "count": 4, "first_mm": 0.1},
                       {**ALL, "count": 3}, {"op": "size", "where": ["all"], "size_mm": 4.0})
    a, b = plan["layer_groups"]
    assert a["first_m"] * 1.2 ** 9 == pytest.approx(P.LAST_LAYER_REL * 4e-3) and b["first_m"] == pytest.approx(1e-4)
    assert plan["layers_rest_first_m"] * 1.2 ** 2 == pytest.approx(P.LAST_LAYER_REL * 4e-3)
    assert plan["first_m"] == pytest.approx(plan["layers_rest_first_m"]) and plan["layers"] == 10
    assert ["none was asked" in r["note"] for r in rows[:3]] == [True, False, True]
    assert "10 on F1" in plan["layer_words"] and "4 on F2" in plan["layer_words"] and "3 on the rest of the wall" in plan["layer_words"]


CONTROLS = [
    [], [{**ALL, "count": 15, "growth": 1.25}], [{**ALL, "count": 6, "first_mm": 0.07}], [{**ALL, "count": 6, "total_mm": 2.0}],
    [{**ALL, "count": 7}, {"op": "size", "where": ["all"], "size_mm": 5.0}], [{**ALL, "count": 0}],
    [{"op": "size", "where": ["P1"], "size_mm": 3.0}, {**ALL, "count": 12, "growth": 1.1}],
]


@pytest.mark.parametrize("controls", CONTROLS)
def test_the_numbers_before_the_build_are_the_ones_it_plans(controls):
    extent, width = 200.0, 6.0
    plan, _rows = _plan(*controls, wall_m=P.wall_size(extent * 1e-3, width * 1e-3)[0])
    got = WS.own_stacks("bodyfit", inside=False, controls=controls, parts=["P1"], extent_mm=extent, width_mm=width)
    (s,) = got["stacks"]
    assert got["wall_mm"] == pytest.approx(1e3 * plan["wall_m"]) and got["wall_sure"] and s["count"] == plan["layers"]
    if s["count"]:
        assert s["first_mm"] == pytest.approx(1e3 * plan["first_m"]) and s["growth"] == pytest.approx(plan["layer_growth"])
        assert s["total_mm"] == pytest.approx(1e3 * P.stack_height(plan["first_m"], plan["layer_growth"], plan["layers"]))
        assert s["by"]["first_mm"] == (WS.ASKED if any(c.get("first_mm") for c in controls) else WS.OWN)


def test_a_number_only_the_build_finds_is_none_never_a_guess():
    count = [{"op": "count_target", "elements": 1_000_000}]
    assert WS.own_stacks("bodyfit", inside=False, controls=count, extent_mm=200.0)["wall_mm"] is None
    assert not WS.own_stacks("bodyfit", inside=False, extent_mm=200.0)["wall_sure"]                # (its narrowest width not measured)
    for mesher in ("cfmesh", "netgen", "vmtk"):
        got = WS.own_stacks(mesher, inside=True, controls=[{**ALL, "count": 4}])
        assert got["stacks"][0]["first_mm"] is None and got["stacks"][0]["total_mm"] is None and got["rule"]
    (s,) = WS.own_stacks("snappy", inside=True, controls=[{**ALL, "count": 5}], bore_mm=48.0)["stacks"]
    from meshpipeline.engines.snappy import snappy_runner as SN
    assert s["last_mm"] == pytest.approx(SN.INTERNAL_LAST_LAYER_REL * 48.0 / SN.INTERNAL_CELLS_ACROSS / 2.0)
