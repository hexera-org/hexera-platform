# Responsibility: Verify the far field the card shows is the one every mesher lays: a side nobody set has this body's own room (engines/far_field.own_margins), a side somebody set is built as set however small or large, what a small one means is said, and the cubes of the hex core fit a box of any shape.
# Boundaries: plans and boxes only, over triangles made here; no mesher is run.
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from meshpipeline.application import card_part as CARD
from meshpipeline.cad.stl_io import write_stl_binary
from meshpipeline.engineer.routes import foam_cfd
from meshpipeline.engineer.routes import hexcore as ROUTE
from meshpipeline.engines import far_field as FF
from meshpipeline.engines.bodyfit import driver
from meshpipeline.engines.bodyfit import hexcore as HX

#: bodies of different kinds, in mm: a block, a long beam across the flow, a wing, a rotor disc, a tower
BODIES = {"block": (200.0, 120.0, 80.0), "beam": (30.0, 3000.0, 60.0), "wing": (250.0, 1500.0, 30.0),
          "disc": (110.0, 1400.0, 1400.0), "tower": (40.0, 40.0, 4000.0)}


def _box(size_mm) -> np.ndarray:
    """A closed box of this size with its low corner at 0, as triangles in metres."""
    x, y, z = (v * 1e-3 for v in size_mm)
    v = np.array([[a, b, c] for a in (0, x) for b in (0, y) for c in (0, z)], float)
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return np.array([v[list(t)] for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])


@pytest.fixture(autouse=True)
def _only_the_box(monkeypatch):
    """The body's thin places and curves size the wall, never the far field: not measured here (seconds a plan)."""
    from meshpipeline.engines.bodyfit import edge_sizing, staging
    monkeypatch.setattr(staging, "narrowest_width", lambda _tris: None)
    monkeypatch.setattr(edge_sizing, "curve_sizes", lambda _tris, **_k: None)


def _stage(size, axis="+x", ref=None, ground=False) -> dict:
    return {"flow": "external", "size_mm": list(size), "flow_axis": axis, "up_axis": "+z", "grounded": ground,
            **({"reference_length_mm": ref, "reference_length_typed": True} if ref else {})}


def _card(stage, **sides) -> dict:
    """The card's rows for this part: what was set on it, and what it shows for the rest."""
    from meshpipeline.application.card_form import _setting, with_live
    unit = sides.pop("unit", "body lengths")
    form = {"settings": [_setting(f"domain.{k}", v, editable=True, unit=unit) for k, v in sides.items()]}
    return with_live(form, CARD.default_rows(form, stage))


def _value(form, key):
    return next(r["value"] for r in form["settings"] if r["key"] == key)


def _planned(ws, size, axis="+x", ref=None, ground=False, sides=None) -> dict:
    """The hex core's own plan of this body, from the case a run stages and the sides the build's command set."""
    ws.mkdir(parents=True, exist_ok=True)
    write_stl_binary(ws / "input.stl", _box(size))
    ff = {"flow_axis": axis, "up_axis": "+z", **({"requested_extents": sides} if sides else {}),
          **({"reference_length_m": ref * 1e-3, "reference_length_typed": True} if ref else {})}
    (ws / "far_field_request.json").write_text(json.dumps(ff))
    state = {"flow_topology": "external", "up_axis": "+z",
             "intake_patches": [{"name": "ground", "type": "wall"}] if ground else []}
    return driver.plan_case(ws, state)


@pytest.mark.parametrize("ground", [False, True])
@pytest.mark.parametrize("axis", ["+x", "-y"])
@pytest.mark.parametrize("name", sorted(BODIES))
def test_the_sides_nobody_set_are_built_as_the_card_shows_them(name, axis, ground, tmp_path):
    size, stage = BODIES[name], _stage(BODIES[name], axis, ground=ground)
    form = _card(stage)
    plan = _planned(tmp_path / "ws", size, axis, ground=ground)
    shown = {k: _value(form, f"domain.{key}") for k, key in
             (("up", "upstream"), ("down", "downstream"), ("side", "sides"), ("vert", "top"))}
    assert plan["margins"] == pytest.approx(shown)
    assert plan["blocked_share"] <= FF.BLOCKAGE_MAX and CARD.tight(form, stage) == ""
    # the meshers that lay the box themselves lay the same one
    tris = _box(size)
    body = {"bbox_min": tris.min(axis=(0, 1)).tolist(), "bbox_max": tris.max(axis=(0, 1)).tolist()}
    lo, hi = foam_cfd.far_box(body, [], {"flow_axis": axis, "up_axis": "+z"}, [], [], floor=ground)
    along = FF.flow_axis_of(axis)[0]
    side = 1 - along
    assert (lo[side], hi[side], lo[along], hi[along]) == pytest.approx(
        (plan["domain_min"][side], plan["domain_max"][side], plan["domain_min"][along], plan["domain_max"][along]))
    assert hi[2] == pytest.approx(plan["domain_max"][2])


def test_a_body_that_would_block_the_flow_has_more_room_and_the_card_shows_it():
    got = _card(_stage(BODIES["beam"]))
    assert _value(got, "domain.sides") > FF.DEFAULT_MARGINS["side"]
    assert _value(got, "domain.top") > FF.DEFAULT_MARGINS["vert"]
    assert _value(got, "domain.upstream") == FF.DEFAULT_MARGINS["up"]
    plain = _card(_stage(BODIES["block"]))
    assert _value(plain, "domain.sides") == FF.DEFAULT_MARGINS["side"]


@pytest.mark.parametrize("room", [0.001, 0.4, 3.0, 5000.0])
@pytest.mark.parametrize("name", sorted(BODIES))
def test_a_side_that_was_set_is_built_as_set(name, room, tmp_path):
    size, stage = BODIES[name], _stage(BODIES[name])
    form = _card(stage, sides=room, top=room)
    plan = _planned(tmp_path / "ws", size, sides={"lateral": room, "vertical": room})
    assert plan["margins"]["side"] == plan["margins"]["vert"] == room
    ruler = plan["ruler_m"]
    assert plan["domain_max"][1] == pytest.approx(size[1] * 1e-3 + room * ruler)
    assert plan["domain_min"][2] == pytest.approx(-room * ruler)
    # what it means is said, on the card and to Opus, exactly where the part blocks more than usual
    tight = plan["blocked_share"] > FF.BLOCKAGE_MAX
    assert bool(CARD.tight(form, stage)) == tight
    assert ("fills" in ROUTE._domain_words(plan, {})) == tight


def test_one_side_set_leaves_the_others_as_they_were():
    before, after = _card(_stage(BODIES["block"])), _card(_stage(BODIES["block"]), sides=0.2)
    assert _value(after, "domain.top") == _value(before, "domain.top")


def test_the_card_says_what_too_little_room_means_in_either_unit():
    stage = _stage(BODIES["block"])
    said = CARD.tight(_card(stage, sides=0.05, top=0.05), stage)
    assert said == CARD.tight(_card(stage, sides=10.0, top=10.0, unit="mm"), stage) and "%" in said
    assert CARD.tight({"settings": []}, stage) == "" and CARD.tight(_card(stage), {"flow": "internal"}) == ""


# --------------------------------------------------------------------------------------- the cubes of a box this shape
@pytest.mark.parametrize("ref", [0.006, 1.0, 200.0, 60_000.0, 5e6])
@pytest.mark.parametrize("sides", [None, {"upstream": 5000.0}, {"lateral": 0.5, "vertical": 40.0}])
def test_the_cubes_stay_cubes_and_few_in_a_box_of_any_size_and_shape(ref, sides, tmp_path):
    plan = _planned(tmp_path / "ws", BODIES["block"], ref=ref, sides=sides)
    core = HX.plan_core(plan)
    span = [b - a for a, b in zip(plan["domain_min"], plan["domain_max"], strict=True)]
    cell = [s / n for s, n in zip(span, core["block_counts"], strict=True)]
    if core["levels"]:
        assert max(cell) / min(cell) <= (1 + HX.OFF_CUBE) / (1 - HX.OFF_CUBE)
    # the far air is never filled with small cubes: their number follows the box's shape, not its size
    assert math.prod(core["block_counts"]) < 40 * 40 * 40 * max(span) / min(span)


def test_a_usual_box_has_the_cubes_it_had():
    plan = {"domain_min": [-0.41985, -0.41987, -0.39988], "domain_max": [0.41988, 0.81974, 0.59988]}
    assert HX.block_levels(0.003125, 0.0826, plan["domain_min"], plan["domain_max"]) == HX.levels(0.003125, 0.0826) == 4
    assert HX.block_levels(0.003125, 13.4, [-0.42, -200.0, -0.4], [0.42, 0.82, 0.6]) < HX.levels(0.003125, 13.4)
