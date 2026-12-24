# Responsibility: Verify the card shows what the run takes though nobody set it (22 Dec: five layers and a wall size of the
#   mesher's own, a leak size, an air box, which way is up and the holes it closes were on no row): each a row the user
#   can change, marked as assumed, with the number the build uses; a change of one is what the run gets.
# Boundaries: the harness is test_card_part's (the real card record, Save and part check); the numbers are held against the
#   hex core's own plan (engineer/routes/hexcore), not against a copy.
# ruff: noqa: F811 - the fixtures are imported from the harness
from __future__ import annotations

import pytest

from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_rule as CR
from meshpipeline.contracts.workspace import LiveCard
from meshpipeline.engineer.ws_tools import stage_inputs as SI
from meshpipeline.engines.bodyfit import plan as P

from .test_card_part import CAR, PIPE, SIDES, _rows, _set, part  # noqa: F401
from .test_live_card_rule import live  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

ALL = ["all"]
LAYERS = [f"layers.{k}@all" for k in ("count", "first", "growth", "total")]


def _by(card: dict) -> dict:
    LiveCard.model_validate(card)
    return {r["id"]: r for r in card["form"]["settings"]}


def _run(card: dict) -> dict:
    row = CR.front(str(SID))
    return CARD.run_of(row["form"], row["part"])


def _commands(op: str) -> list[dict]:
    """The commands the next turn or build of Opus's record holds, from the card's Saves."""
    from types import SimpleNamespace
    s = {"controls": [], "engine": "bodyfit"}

    def add(c):
        s["controls"] = [x for x in s["controls"] if (x["op"], x.get("where")) != (c["op"], c.get("where"))] + [c]
        return {}
    CF.take(SimpleNamespace(s=s, t={}, _add=add, purpose="cfd", routes={}), str(SID))
    return [c for c in s["controls"] if c["op"] == op]


# ------------------------------------------------------------------------------------------------- the mesher's own layers
async def test_the_layers_and_the_wall_cell_nobody_set_are_rows_with_the_numbers_the_build_uses(part):
    card = await part.up(CAR)
    got = _by(card)
    wall = 1e3 * P.wall_size(max(CAR["size_mm"]) * 1e-3, None)[0]
    first = 1e3 * P.own_first(wall * 1e-3, P.DEFAULT_GROWTH, P.DEFAULT_LAYERS)
    want = {CF.BASE: wall, LAYERS[0]: P.DEFAULT_LAYERS, LAYERS[1]: first, LAYERS[2]: P.DEFAULT_GROWTH,
            LAYERS[3]: 1e3 * P.stack_height(first * 1e-3, P.DEFAULT_GROWTH, P.DEFAULT_LAYERS)}
    assert {k: got[k]["value"] for k in want} == pytest.approx(want, rel=6e-3)
    assert all(got[k]["editable"] and got[k]["assumed"].startswith(CARD.ASSUMED) for k in want)
    # (the build measures the part's narrowest place, which can make the wall cell finer: said)
    assert got[CF.BASE]["assumed"] == got[LAYERS[1]]["assumed"] == CARD.ABOUT and got[LAYERS[0]]["assumed"] == CARD.ASSUMED
    assert [k for k in got if k.startswith("layers.")] == LAYERS
    # (nothing of it is the plan's: a plan with a size drawn next has the layers that size makes)
    # (what the plan does hold is what Opus set: the mesher and how the flow meets the part, and none of that is assumed)
    kept = CR.front(str(SID))["form"]["settings"]
    assert [r["key"] for r in kept] == ["mesher", "flow.direction", "ground", *SIDES] and not any(r.get("assumed") for r in kept)
    assert not any(c["metric"] == CF.BASE for c in card["form"]["limit_choices"])


async def test_the_narrowest_width_measured_at_upload_makes_the_wall_cell_the_build_s(part):
    from meshpipeline.application.card_details import about
    stage = {"flow": "external", "size_mm": CAR["size_mm"]}

    def base(width):
        form = {"goal": {"analysis": "cfd", "flow": "external"}, "settings": [{"key": "mesher", "value": "bodyfit"}],
                "about": about({"narrow_width_mm": width}, {})}
        return next(r for r in CARD.own_rows(form, stage) if r["key"] == CF.BASE)
    long = max(CAR["size_mm"]) * 1e-3
    for width, said in ((None, CARD.ABOUT), (400.0, CARD.ASSUMED), (3.0, CARD.ABOUT)):
        row = base(width)
        assert row["value"] == pytest.approx(1e3 * P.wall_size(long, width and width * 1e-3)[0], rel=6e-3) and row["assumed"] == said, width


async def test_a_size_that_is_set_is_what_the_layers_nobody_set_stand_on(part):
    got = _by(await part.up(CAR, [{"op": "size", "where": ALL, "size_mm": 4.0}]))
    assert got[CF.BASE]["value"] == 4 and not got[CF.BASE].get("assumed")
    assert got[LAYERS[1]]["value"] == pytest.approx(0.4 * 4.0 / 1.2 ** 4, rel=6e-3) and got[LAYERS[1]]["assumed"] == CARD.ASSUMED
    # (with a cell count the wall cell is what that count comes to: no size is said, and no height)
    count = _by(await part.up(CAR, [{"op": "count_target", "elements": 2_000_000}]))
    assert CF.BASE not in count and count[LAYERS[1]]["value"] is None and count[LAYERS[1]]["assumed"] == CARD.LATER


async def test_a_change_of_one_of_them_is_what_is_built_and_the_rest_follows_it(part):
    size = {"op": "size", "where": ALL, "size_mm": 4.0}
    card = await part.up(CAR, [size])
    card = (await part.save(card, [_set("layers.first", 0.05, "all")])).card.model_dump()
    got = _by(card)
    assert got[LAYERS[1]]["value"] == 0.05 and not got[LAYERS[1]]["assumed"] and not got[LAYERS[0]]["assumed"]
    assert got[LAYERS[3]]["value"] == pytest.approx(1e3 * P.stack_height(5e-5, 1.2, 5), rel=6e-3) and got[LAYERS[3]]["assumed"]
    (c,) = _commands("layers")
    # (as many layers as the card showed: a command with no count is none on some meshers)
    assert (c["where"], c["count"], c["first_mm"]) == (ALL, P.DEFAULT_LAYERS, 0.05) and "total_mm" not in c
    # the height of them all, set after it, is the one built: the first layer follows
    card = (await part.save(card, [_set("layers.total", 2.0, "all"), _set("layers.count", 8, "all")])).card.model_dump()
    got = _by(card)
    assert (got[LAYERS[0]]["value"], got[LAYERS[3]]["value"]) == (8, 2) and got[LAYERS[1]]["assumed"]
    assert got[LAYERS[1]]["value"] == pytest.approx(2.0 / P.stack_height(1.0, 1.2, 8), rel=6e-3)
    (c,) = _commands("layers")
    assert (c["count"], c["total_mm"]) == (8, 2) and "first_mm" not in c


async def test_a_first_layer_and_a_height_saved_together_both_stand(part):
    card = await part.up(CAR)
    await part.save(card, [_set("layers.first", 0.05, "all"), _set("layers.total", 1.0, "all")])
    (c,) = _commands("layers")
    assert (c["first_mm"], c["total_mm"]) == (0.05, 1)


async def test_layers_on_some_faces_say_the_rest_of_the_wall_has_none(part):
    card = await part.up(CAR, [{"op": "layers", "where": ["F1"], "count": 6, "first_mm": 0.1}])
    got = _by(card)
    assert got["layers.count@F1"]["value"] == 6 and got["layers.growth@F1"]["assumed"]
    assert (got[LAYERS[0]]["value"], got[LAYERS[0]]["place"], got[LAYERS[0]]["assumed"]) == (0, CARD.REST, CARD.ASSUMED)
    assert LAYERS[1] not in got
    card = (await part.save(card, [_set("layers.count", 3, "all")])).card.model_dump()
    assert {"layers.count@F1", *LAYERS} <= set(_by(card))


@pytest.mark.parametrize("mesher", ["netgen", "vmtk", "cfmesh", "snappy", "bodyfit"])
async def test_every_mesher_inside_a_part_says_its_own_layers(part, mesher):
    from meshpipeline.engines.netgen import plan as N
    from meshpipeline.engines.snappy import snappy_runner as SN
    from meshpipeline.engines.vmtk import vmtk_runner as V
    own = {"netgen": N.DEFAULT_LAYERS, "vmtk": V._DEFAULTS["boundary_layers"], "cfmesh": 0, "snappy": SN.INTERNAL_LAYERS,
           "bodyfit": P.DEFAULT_LAYERS}[mesher]
    got = _by(await part.up(PIPE, engine=mesher))
    assert got[LAYERS[0]]["value"] == own and got[LAYERS[0]]["assumed"] == CARD.ASSUMED
    if not own:
        assert LAYERS[1] not in got
    elif mesher == "snappy":
        assert got[CF.BASE]["value"] == pytest.approx(40.0 / SN.INTERNAL_CELLS_ACROSS / 2.0, rel=6e-3)
    else:
        assert got[LAYERS[1]]["value"] is None and got[LAYERS[1]]["assumed"] == CARD.LATER
    assert (LAYERS[2] in got) == (own > 0 and mesher != "vmtk")               # (VMTK's growth is its own: no setting)


async def test_a_plan_s_line_is_not_taken_off_for_a_number_nobody_set(part):
    # (what the mesher picks moves with every change, and no words were written about it)
    card = await part.up(CAR, plan="Hexahedra round the car, 5 layers.")
    card = (await part.save(card, [_set("domain.upstream", 8)])).card.model_dump()
    assert _by(card)[LAYERS[0]]["value"] == P.DEFAULT_LAYERS


# --------------------------------------------------------------------------------------------- what the run takes of the part
LEAKY = {**PIPE, "leaks": {"found": 2, "close_up_to_mm": 0.5, "leaks": []}}


async def test_the_gaps_the_run_closes_are_a_row_and_0_leaves_them_open(part):
    card = await part.up(LEAKY)
    row = _by(card)[CARD.GAPS]
    assert (row["value"], row["unit"], row["assumed"]) == (0.5, "mm", CARD.ASSUMED) and _run(card)["record"]["close_leaks_mm"] == 0.5
    for wide in (0.8, 0):
        card = (await part.save(card, [_set(CARD.GAPS, wide)])).card.model_dump()
        assert _by(card)[CARD.GAPS]["value"] == wide and not _by(card)[CARD.GAPS]["assumed"]
        assert _run(card)["record"]["close_leaks_mm"] == wide
    assert CARD.GAPS not in _by(await part.up(PIPE))


async def test_a_file_that_is_the_air_round_a_part_says_so_and_can_be_meshed_as_it_is(part):
    box = {**CAR, "air_region": {"found": True, "confidence": 0.9, "line": "This file is the air around a part."}}
    card = await part.up(box)
    assert _by(card)[CARD.AIR]["value"] == "air_around_part" and _by(card)[CARD.AIR]["assumed"] and _run(card)["record"]["air_region"] is True
    card = (await part.save(card, [_set(CARD.AIR, "as_is")])).card.model_dump()
    assert _by(card)[CARD.AIR]["value"] == "as_is" and _run(card)["record"]["air_region"] is False
    assert CARD.AIR not in _by(await part.up(CAR))


async def test_a_perforated_plate_s_answer_is_a_row(part):
    each = [{**PIPE["openings"][0], "id": k, "centroid_mm": [20, 5 * k, 0], "diameter_mm": 1.4} for k in range(3, 7)]
    plate = {**PIPE, "perforated": {"proposed": True, "kind": "plate", "holes": 4, "hole_mm": 1.4, "thickness_mm": 5.0, "holes_openings": each}}
    card = await part.up(plate)
    assert _by(card)[CARD.HOLES]["value"] == "yes" and _by(card)[CARD.HOLES]["assumed"]
    card = (await part.save(card, [_set(CARD.HOLES, "each_hole")])).card.model_dump()
    got = _by(card)
    assert got[CARD.HOLES]["value"] == "each_hole" and not got[CARD.HOLES]["assumed"]
    assert {f"part.opening@{k}" for k in range(3, 7)} <= set(got)
    assert CARD.HOLES not in _by(await part.up(PIPE))


async def test_which_way_is_up_is_a_row(part):
    assert not _by(await part.up(CAR, lies=()))[CARD.UP]["value"]                 # (nobody said: nothing is taken for it)
    card = await part.up(CAR)
    assert (_by(card)[CARD.UP]["value"], _run(card)["record"]["up_axis"]) == ("+z", "+z") and not _by(card)[CARD.UP]["assumed"]
    card = (await part.save(card, [_set(CARD.UP, "+y")])).card.model_dump()
    assert not _by(card)[CARD.UP]["assumed"] and _run(card)["record"]["up_axis"] == "+y"
    assert _commands("ground")[-1]["up"] == "+y"


async def test_the_ground_of_the_plan_turns_with_the_part_s_way_up(part):
    # (one row says it, and a change turns both)
    card = await part.up(CAR, [{"op": "flow", "direction": "+z"}, {"op": "ground", "up": "-y", "on": True}])
    assert _by(card)[CARD.UP]["value"] == _run(card)["record"]["up_axis"] == "-y" and not any(d["id"] == "ground" for d in card["form"]["details"])
    card = (await part.save(card, [_set(CARD.UP, "-x")])).card.model_dump()
    assert _by(card)[CARD.UP]["value"] == "-x" and _run(card)["record"]["up_axis"] == "-x"


async def test_the_holes_the_run_closes_are_one_closed_line_and_each_can_be_an_opening(part):
    holes = [{**PIPE["openings"][0], "id": k, "role": "not_an_opening", "centroid_mm": [40, 20, 20 * k], "diameter_mm": 3.0} for k in (3, 4, 5)]
    many = {**PIPE, "openings": [*PIPE["openings"], *holes]}
    two = {"openings": {str(o["id"]): {"role": o["role"]} for o in PIPE["openings"]}}
    card = await part.up(many, opus={"inputs": two})
    got = _by(card)
    closed = {k: r for k, r in got.items() if r.get("fold")}
    assert set(closed) == {f"part.opening@{k}" for k in (3, 4, 5)}
    assert {r["fold"] for r in closed.values()} == {CARD.CLOSED_HOLES} and {r["value"] for r in closed.values()} == {"not_an_opening"}
    assert [o["role"] for o in _run(card)["record"]["openings"]].count(SI.CLOSED) == 3
    card = (await part.save(card, [_set("part.opening", "outlet", "4")])).card.model_dump()
    assert _rows(card)["part.opening@4"] == "outlet" and not _by(card)["part.opening@4"]["fold"]
    assert [o["role"] for o in _run(card)["record"]["openings"]].count(SI.CLOSED) == 2
    # (while an inlet and an outlet are still to be found, every hole is asked for)
    assert not any(r.get("fold") for r in _by(await part.up(many, opus={"inputs": {}})).values()) or len(PIPE["openings"]) >= 2


def test_the_answers_on_the_card_are_the_part_check_s_own():
    assert {v: k for k, (v, _l) in enumerate(CARD.AIRS)} == SI.AIR and {v: k for k, (v, _l) in enumerate(CARD.PLATES)} == SI.HOLES
