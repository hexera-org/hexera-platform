# Responsibility: Verify that the card shows only what the mesher set on it carries out (engineer/settable) and that a
#   change of mesher changes the rows and says what no longer applies, and brings it back with a mesher that uses it; that
#   of a base size and an element count one is on the card, the last one the user set; that a value the part cannot have
#   is refused on its row; and that the far field says one distance above and below, and each distance in mm.
# Boundaries: the form and its Save (application/card_form, card_part) on plain records; the live card's own path is
#   test_card_part's harness.
# ruff: noqa: F811 - the fixtures `live`, `part` and `route` are imported from the harness
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_rule as CR
from meshpipeline.contracts.workspace import CardForm, LiveCard
from meshpipeline.engineer import settable as ST

from .test_card_form import Record
from .test_card_part import CAR, LIES, PIPE, _rows, _set, part  # noqa: F401
from .test_live_card_rule import live  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

USER, OPUS = {"from": "user", "quote": "x"}, {"from": "derived", "how": "the part's own thickness, 10 cells over it"}
FULL = [
    {"id": "C1", "op": "size", "where": ["all"], "size_mm": 4.0, "sources": {"size_mm": USER}},
    {"id": "C2", "op": "size", "where": ["F12"], "size_mm": 1.0, "sources": {"size_mm": USER}},
    {"id": "C3", "op": "size", "where": [{"box": [0, 0, 0, 9, 9, 9]}], "size_mm": 2.0, "sources": {"size_mm": USER}},
    {"id": "C4", "op": "growth", "rate": 1.2, "sources": {"rate": USER}},
    {"id": "C5", "op": "auto_refinement", "on": True, "where": ["all"], "points_per_circle": 36,
     "elements_through_thickness": 3, "sources": {}},
    {"id": "C6", "op": "layers", "where": ["all"], "count": 5, "first_mm": 0.1, "growth": 1.2, "total_mm": 0.8},
    {"id": "C7", "op": "layers", "where": ["F12"], "count": 2},
    {"id": "C8", "op": "quality_limits", "max_non_ortho": 65, "max_skewness": 3, "max_growth": 1.3, "min_quality": 0.2},
]


def _form(engine, flow="external", controls=FULL, purpose="cfd"):
    form = CF.plan_form({"engine": engine, "controls": controls, "card_plan": ""}, purpose=purpose, flow=flow)
    CardForm.model_validate(CF.page_form(form))
    return form


def _ids(form):
    return [r["id"] for r in form["settings"]]


def _metrics(form):
    return [lim["metric"] for lim in form["limits"]]


def _save(form, *ops, part=None):
    new, said, norm = CF.edit_form(form, list(ops), kind="plan", part=part)
    CardForm.model_validate(CF.page_form(new))
    return new, said, norm


def _why(form, *ops, part=None):
    with pytest.raises(CF.RowErrors) as got:
        CF.edit_form(form, list(ops), kind="plan", part=part)
    return [(r["op"], r["id"], r["why"]) for r in got.value.rows]


# ------------------------------------------------------------------------------------------- each mesher's rows
@pytest.mark.parametrize("mesher", [m for m in ST.MESHERS if m[1]], ids="-".join)
def test_every_row_on_the_card_is_one_its_mesher_carries_out(mesher):
    table, form = ST.of(*mesher), _form(*mesher)
    assert {r["key"] for r in form["settings"]} <= table.rows and set(_metrics(form)) <= {*table.limits, CF.COUNT}
    assert {c["metric"] for c in form["limit_choices"]} <= {*table.limits, CF.COUNT, CF.BASE}
    # what was set and is not on it is said, by name
    if mesher[0] != "bodyfit":
        assert "does not use: " in form["left_out"] and "Growth" in form["left_out"], form["left_out"]


def test_snappy_round_a_body_shows_its_sizes_its_layers_and_its_one_limit():
    form = _form("snappy")
    ids = _ids(form)
    # (the layers set last are the wall's; a size at a face and in a region of the air are its own too)
    assert [i for i in ids if not i.startswith("size.local")] == ["mesher", "size.base", "layers.count@F12"]
    assert len(ids) == 5 and "size.local@F12" in ids and form["add_local_size"]
    assert form["settings"][-1]["place"] == "Whole part" and _metrics(form) == ["max_skewness"]
    for words in ("Growth", "Automatic refinement", "Elements round a circle", "Elements through thin walls",
                  "Max non-orthogonality 65 °", "Max size ratio 1.3"):
        assert words in form["left_out"], (words, form["left_out"])
    assert "Local size" not in form["left_out"]
    # a skewness its strict checks do not reach is no limit of its
    loose = _form("snappy", controls=[{"id": "q", "op": "quality_limits", "max_skewness": 6}])
    assert _metrics(loose) == [] and "Max skewness 6" in loose["left_out"]
    assert _why(form, {"op": "add_limit", "metric": "max_skewness", "value": 6}) == [
        (0, "limit:max_skewness", "Max skewness must be at most 4.")]


def test_a_first_layer_on_snappy_needs_no_base_size():
    alone = [{"id": "C6", "op": "layers", "where": ["all"], "count": 5, "first_mm": 0.1}]
    for flow in ("external", "internal"):
        form = _form("snappy", flow, controls=alone)
        assert "layers.first@all" in _ids(form) and form["left_out"] == ""


def test_a_change_of_mesher_changes_the_rows_says_what_no_longer_applies_and_brings_it_back():
    hexcore = _form("bodyfit")
    assert {"growth", "refinement@all", "refinement.points_per_circle@all", "size.local@F12"} <= set(_ids(hexcore))
    assert hexcore["left_out"] == "Hex core does not use: Elements through thin walls, Total height, Min element shape 0.2."
    snappy, said, ops = _save(hexcore, _set("mesher", "snappy"), _set("growth", 1.15))
    assert ops == [_set("mesher", "snappy"), _set("growth", 1.15)]              # (in the order the page sent them)
    assert said[0].startswith("Mesher: hex core → snappyHexMesh. SnappyHexMesh does not use: ") and "Growth" in said[0]
    assert _ids(snappy) == _ids(_form("snappy")) and [c["metric"] for c in snappy["limit_choices"]] == ["elements"]
    back, said, _ops = _save(snappy, _set("mesher", "bodyfit"))
    assert _ids(back) == _ids(hexcore) and sorted(_metrics(back)) == sorted(_metrics(hexcore))
    assert next(r for r in back["settings"] if r["key"] == "growth")["value"] == 1.15
    assert {r["id"]: r.get("place") for r in back["settings"]} == {r["id"]: r.get("place") for r in hexcore["settings"]}


def test_the_layers_set_last_are_the_ones_a_whole_wall_mesher_lays():
    hexcore = _form("bodyfit")
    assert [i for i in _ids(hexcore) if i.startswith("layers.count")] == ["layers.count@all", "layers.count@F12"]
    # (Saved, the whole wall's command is the later one in the record too)
    new, _said, _ops = _save(hexcore, _set("layers.count", 6, "all"), _set("mesher", "cfmesh"))
    assert [i for i in _ids(new) if i.startswith("layers.")] == ["layers.count@all", "layers.first@all",
                                                                 "layers.growth@all"]
    assert "Layers on F12" in new["left_out"]


# ---------------------------------------------------------------------------------- one of a size and a count
@pytest.mark.parametrize("mesher", ST.MESHERS, ids=lambda m: "-".join(m).strip("-"))
def test_on_every_mesher_one_of_a_base_size_and_a_count_is_on_the_card(mesher):
    count = {"id": "N", "op": "count_target", "elements": 500000, "sources": {"elements": OPUS}}
    purpose = "cfd" if mesher[1] else "fea"
    form = _form(*mesher, [FULL[0], count], purpose)
    assert "size.base" in _ids(form) and _metrics(form) == []
    name = "size on the body" if mesher[1] == "external" else "base size"
    # the user sets a count: the size goes, and is offered again; and the other way round
    counted, said, _ops = _save(form, {"op": "add_limit", "metric": CF.COUNT, "value": 900000})
    assert "size.base" not in _ids(counted) and _metrics(counted) == [CF.COUNT]
    assert said == ["Added limit: Elements about 900,000 (instead of the " + name + " of 4 mm)"]
    assert CF.BASE in [c["metric"] for c in counted["limit_choices"]]
    sized, said, ops = _save(counted, {"op": "add_limit", "metric": CF.BASE, "value": 3})
    assert "size.base" in _ids(sized) and _metrics(sized) == []
    assert said == ["Added " + name + ": 3 mm (instead of the elements of 900,000)"]
    assert ops == [_set("size.base", 3)]
    # a new value of the one there leaves nothing else to say
    assert _save(sized, _set("size.base", 2))[1] == [name.capitalize() + ": 3 mm → 2 mm"]


def test_both_in_one_save_is_refused_on_both_rows():
    got = _why(_form("bodyfit"), _set("size.base", 3), {"op": "add_limit", "metric": CF.COUNT, "value": 900000})
    assert got == [(0, "size.base", CF.ONE_SIZE), (1, "limit:elements", CF.ONE_SIZE)]


def test_the_record_takes_a_count_over_the_base_size_and_a_base_size_over_a_count(live):
    s = {"engine": "snappy", "controls": [dict(FULL[0])], "said": ["x"], "looks": [], "next_control": 9}
    rec, sid = Record(s, "cfd"), str(SID)
    for ops, left in (([{"op": "add_limit", "metric": CF.COUNT, "value": 900000}], "count_target"),
                      ([{"op": "add_limit", "metric": CF.BASE, "value": 3}], "size")):
        CR.put_up(sid, "plan", None, "Single mesh", rows=[["Plan", "x"]], what=left,
                  form=CF.plan_form(s, purpose="cfd", flow="external"))
        card = CR.front(sid)
        assert CF.save(sid, card["id"], card["revision"], ops)[0] == CR.OK
        CF.take(rec, sid)
        assert [c["op"] for c in s["controls"]] == [left]


# ------------------------------------------------------------------------------------- the run's own mesher
@pytest.mark.parametrize("flow", ["external", "internal"])
@pytest.mark.parametrize("asked", [True, False], ids=["the_user_s", "opus_s_choice"])
def test_the_run_is_made_with_the_mesher_on_the_card_whoever_set_it(live, flow, asked):
    """Opus's mesher, then each other one saved on the card with no message after it (22 Dec: both were built on the hex
    core, and the Builds list said "hex core" of a Snappy run), and back: what Proceed gives the run names it, the run
    starts on its route, every screen has that name from the job, and the run's session takes the Save and refuses none."""
    from meshpipeline.agents.intake.approval import engineer_payload
    from meshpipeline.application.build_ledger_db import job_fields
    from meshpipeline.application.card_part import mesher_of
    from meshpipeline.engines import cfd_engineer as CE
    sid, purpose = str(SID), f"{flow}_cfd"
    first = "snappy"
    s = {"engine": first, "engine_as_asked": asked, "controls": [dict(FULL[0])], "said": ["x"], "looks": [], "next_control": 9}

    def run():
        """The mesher the run of the card as it is now is made with, once everything that reads it says the same."""
        made = engineer_payload({"analysis": purpose, "mesher": mesher_of(CR.front(sid)["form"], purpose),
                                 "input_kind": "fluid-domain", "patches": [{"name": "in", "type": "inlet"},
                                                                           {"name": "out", "type": "outlet"}]})
        got = CE.start_engine(purpose, None, made["mesh_engine"], made["engine_source"])[0]
        job = SimpleNamespace(dispatch_payload=made, status="running", final_result=None)
        assert job_fields(job)["engine"] == made["mesh_engine"] == got
        return got
    CR.put_up(sid, "plan", None, "Single mesh", rows=[["Plan", "x"]], what="p",
              form=CF.plan_form(s, purpose="cfd", flow=flow))
    assert run() == first
    row = next(r for r in CR.front(sid)["form"]["settings"] if r["key"] == "mesher")
    others = [a["value"] for a in row["allowed"]]
    assert set(others) == {e for e in CE.ROUTE_OF if CE.route_name(e, {"purpose": purpose})}    # (each one offered builds it)
    for engine in [*(e for e in others if e != first), first]:
        card = CR.front(sid)
        assert CF.save(sid, card["id"], card["revision"], [_set("mesher", engine)])[0] == CR.OK
        assert run() == engine                       # (the record still says the one before)
    rec = Record(s, "cfd")
    rec.routes = {run(): object()}                   # (the run's own route, the only one it has)
    CF.take(rec, sid, for_next_turn=False)
    assert s["engine"] == first == run() and not s["card_changes"][CF.changes(sid)[-1]["id"]]["refused"]


def test_a_mesher_on_the_card_that_cannot_make_the_mesh_starts_nothing_and_says_why():
    from meshpipeline.application.card_part import mesher_of
    form = {"settings": [{"key": "mesher", "value": "vmtk"}]}
    assert mesher_of(form, "internal_cfd") == "vmtk"
    with pytest.raises(ValueError, match="VMTK cannot mesh CFD, the flow around the part. Choose another mesher on the card"):
        mesher_of(form, "external_cfd")
    assert mesher_of(None, "external_cfd") == "bodyfit" and mesher_of({"settings": [{"key": "mesher", "value": "shell"}]}, "fea") == "gmsh"


# ------------------------------------------------------------------------------- values the part cannot have
SIZE = {"size_mm": [120.0, 60.0, 30.0]}


@pytest.mark.parametrize(("ops", "row", "why"), [
    ([_set("size.base", 50000)], "size.base", "The part is 120 mm long. The size must be smaller than that."),
    ([_set("size.base", 120)], "size.base", "The part is 120 mm long. The size must be smaller than that."),
    ([_set("size.local", 500, "F12")], "size.local@F12", "The part is 120 mm long. The size must be smaller than that."),
    ([_set("size.base", 1e-8)], "size.base", "That is more cells than the biggest machine holds on a part 120 mm long."),
    ([_set("layers.first", 40, "all")], "layers.first@all",
     "The first layer would be 40 mm high on cells of 4 mm. Make it thinner than the cells."),
    # (the row this Save set is the one told: here the cells went under the layers)
    ([_set("size.base", 0.05)], "size.base",
     "The first layer would be 0.1 mm high on cells of 0.05 mm. Make it thinner than the cells."),
    ([_set("layers.count", 60, "all")], "layers.count@all",
     "The layers would be 28,170 mm high together, on a part 120 mm long."),
    ([_set("layers.count", 9000, "all")], "layers.count@all",
     "The layers would be far too high together, on a part 120 mm long."),
    ([{"op": "add_limit", "metric": "elements", "value": 10 ** 12}], "limit:elements",
     "The biggest machine holds about 346,000,000 cells."),
])
def test_a_value_no_mesh_of_the_part_can_have_is_refused_on_its_row(ops, row, why):
    ((i, at, said),) = _why(_form("bodyfit"), *ops, part=SIZE)
    assert (i, at, said) == (0, row, why)


def test_layers_must_fit_in_half_the_narrowest_opening_and_a_fine_value_is_taken():
    form = _form("bodyfit", "internal")
    through = {**SIZE, "opening_mm": 1.5}
    assert _why(form, _set("layers.first", 0.2, "all"), part=through)[0][2] == (
        "The layers would be 1.488 mm high together, and the narrowest opening is 1.5 mm wide. They must fit in half "
        "of it.")
    _save(form, _set("layers.first", 0.05, "all"), part=through)
    # what the user did not touch is not held against them, and a part of unknown size refuses nothing by it
    _save(form, _set("growth", 1.3), part={"size_mm": [1.0, 1.0, 1.0]})
    _save(form, _set("size.base", 50000))


async def test_the_live_cards_save_checks_against_the_parts_own_size(part):
    card = await part.up(CAR, [dict(FULL[0])])
    with pytest.raises(HTTPException) as got:
        await part.save(card, [_set("size.base", 50000)])
    assert got.value.status_code == 422 and got.value.detail["rows"] == [
        {"op": 0, "id": "size.base", "why": "The part is 1,055 mm long. The size must be smaller than that."}]
    assert (await part.live.card())["revision"] == card["revision"]
    pipe = await part.up(PIPE, [dict(FULL[0])])
    assert CARD.part_size(str(SID), CARD.stage_of(str(SID))) == {"size_mm": [40.0, 40.0, 200.0], "opening_mm": 40.0}
    assert (await part.save(pipe, [_set("size.base", 3)])).card.form.saved["size.base"] == 3


async def test_the_live_card_changes_its_rows_with_the_mesher(part):
    card = await part.up(CAR, FULL[:5])
    assert "growth" in _rows(card) and card["form"]["left_out"]
    got = (await part.save(card, [_set("mesher", "snappy")])).card.model_dump()
    LiveCard.model_validate(got)
    assert "growth" not in _rows(got) and "Growth" in got["form"]["left_out"]
    assert _rows(got)["domain.upstream"] == _rows(card)["domain.upstream"]
    assert "Growth" in CF.changes(str(SID))[-1]["said"][0]                     # (Opus reads it on its next turn)


# ------------------------------------------------------------------------------------------------- the far field
def _domain(**sides):
    return {"id": "D", "op": "domain", "unit": "lengths", **sides}


async def test_above_and_below_are_one_row_in_free_air_and_above_alone_on_a_ground(part):
    ground = {"id": "G", "op": "ground", "up": "+z", "on": True}
    free = {**ground, "on": False}
    for controls, label, value in (
            ([free], CF.ABOVE_AND_BELOW, None), ([free, _domain(top=7, bottom=3)], CF.ABOVE_AND_BELOW, 7),
            ([free, _domain(bottom=3)], CF.ABOVE_AND_BELOW, 3), ([ground], CF.ABOVE, None),
            ([ground, _domain(top=7)], CF.ABOVE, 7)):
        card = await part.up(CAR, controls, lies=LIES[:2])
        far = [r for r in card["form"]["settings"] if r["key"].startswith("domain.")]
        assert [r["key"] for r in far][-1] == "domain.top" and len(far) == 4, far
        assert (far[-1]["label"], far[-1]["value"]) == (label, value), controls
    # set, it is one distance in the record: the old one below goes
    s = {"engine": "bodyfit", "controls": [_domain(top=7, bottom=3)]}
    ((what, c),) = CF.actions(s, {**_set("domain.top", 5), "unit": "body lengths"}, "cs_1")
    assert what == "add" and c["top"] == 5 and "bottom" not in c


async def test_a_distance_in_body_lengths_carries_its_mm_for_each_way_the_flow_can_run(part):
    card = await part.up(CAR, [_domain(upstream=4)])
    far = {r["key"]: r for r in card["form"]["settings"] if r["key"].startswith("domain.")}
    assert all(r["lengths_mm"] == {"x": 1054.6, "y": 428.8, "z": 343.42} for r in far.values())
    # (and the reference length nobody typed: it is the part's own along whichever way the flow runs)
    ref = next(r for r in card["form"]["settings"] if r["key"] == "part.reference")
    assert ref["lengths_mm"] == far["domain.upstream"]["lengths_mm"] and ref["value"] == ref["lengths_mm"]["x"]
    # (a distance typed in mm is one already)
    card = await part.up(CAR, [{**_domain(upstream=4000), "unit": "mm"}])
    assert all(r.lengths_mm is None for r in LiveCard.model_validate(card).form.settings if r.key.startswith("domain."))
    # (kept on the record as the plan has it, not as it was read)
    assert not any("lengths_mm" in r for r in CR.front(str(SID))["form"]["settings"])
