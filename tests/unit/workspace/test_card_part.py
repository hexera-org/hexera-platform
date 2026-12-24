# Responsibility: Verify the part's own rows on the plan's card (22 Dec: everything configurable is on the card): the unit,
#   what the file is, the flow round or through, the reference length and the openings, read from the part check's stage;
#   the direction and the far field with their defaults for a flow round the part and none for one through it; a Save of
#   them kept on the stage and confirmed; a change of the flow or the unit planned again by Opus with nothing started;
#   and the plan's line on the card never saying another number than its commands.
# Boundaries: the harness is test_study_lead_proceed_route's (the real card record, Save and route; Opus's turn recorded),
#   over the in-memory object store; the stage is drawn by the real check (geometry_check.restage).
# ruff: noqa: F811 - the fixtures `live` and `route` are imported from the harness
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from meshpipeline.api.v1 import chat_card
from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import engineer_part
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import plan_record as PLAN
from meshpipeline.contracts.workspace import CardForm, LiveCard
from meshpipeline.engineer.ws_tools import card_saved

from .test_live_card_rule import live  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

PIPE = {"body_kind": "bar", "flow": "internal", "input_kind": "body-surface", "size_mm": [40.0, 40.0, 200.0],
        "scale_to_m": 0.001,
        "openings": [{"id": 1, "role": "inlet", "shape": "circle", "normal": [0, 0, -1], "centroid_mm": [20, 20, 0],
                      "diameter_mm": 40.0},
                     {"id": 2, "role": "outlet", "shape": "circle", "normal": [0, 0, 1], "centroid_mm": [20, 20, 200],
                      "diameter_mm": 40.0}]}
CAR = {"body_kind": "single_solid", "input_kind": "solid-body", "flow": "external",
       "size_mm": [1054.6, 428.8, 343.42], "scale_to_m": 0.001, "unit": "mm", "notes": [], "openings": [],
       "reading": {"read": True}}
VISION = {"part": "a part", "openings": [], "confidence": 0.8}
SIDES = ["domain.upstream", "domain.downstream", "domain.sides", "domain.top"]
#: how a flow round the part meets it, as Opus sets it in every plan of one from the pictures of the part (engineer/flow_setup)
SEEN = {"from": "pictures", "why": "the nose is at -x and the feet are at -z", "sure": True}
LIES = [{"id": "L1", "op": "flow", "direction": "+x", "sources": {"direction": SEEN}},
        {"id": "L2", "op": "ground", "up": "+z", "on": True, "sources": {"up": SEEN, "on": SEEN}},
        {"id": "L3", "op": "domain", "unit": "lengths", "upstream": 4.0, "downstream": 9.0, "sides": 3.0, "top": 2.5,
         "sources": dict.fromkeys(("upstream", "downstream", "sides", "top"), SEEN)}]
FAR = [4.0, 9.0, 3.0, 2.5]


def _s(controls=(), plan="Hexahedra round the part.", **kw) -> dict:
    return {"engine": "bodyfit", "controls": [dict(c) for c in controls], "card_plan": plan, "plan_to_build": True,
            "said": [], "builds": {}, **kw}


def _rows(card: dict) -> dict:
    return {r["id"]: r["value"] for r in card["form"]["settings"]}


@pytest.fixture
def part(live, monkeypatch):
    """The live card of a flow part, Opus's from the upload: `part(facts, controls)` puts its plan up."""
    from meshpipeline.agents.intake import message as msg
    unit = {"unit": "mm"}
    monkeypatch.setattr(engineer_part, "bound_unit", lambda sid: dict(unit) if unit["unit"] else None)
    monkeypatch.setattr(CP, "_opus", lambda session: True)
    async def set_messages(db, sid, kept):
        live.repo.row.messages = kept

    async def change_unit(sid, want, **kw):
        unit["unit"] = want.value
        return {"change": SimpleNamespace(reread=True)}
    live.repo.set_messages = set_messages
    monkeypatch.setattr(msg, "engineer_unit_change", change_unit)

    def store_json(name, v):
        gc._store_json(gc.check_object_key(str(SID), name), v)

    async def up(facts, controls=(), opus=None, lies=LIES, **kw):
        facts, to = copy.deepcopy(facts), PLAN.OF_FLOW[facts["flow"]]
        if facts["flow"] == "external":
            controls = [*(c for c in lies if c["op"] not in {x["op"] for x in controls}), *controls]
        opus = {"analysis": to, "flow": facts["flow"], **(opus or {})}
        if facts["flow"] == "internal" and "inputs" not in opus:
            opus["inputs"] = {"openings": {str(o["id"]): {"role": o["role"]} for o in facts["openings"]}}
        store_json(gc.OPUS_STAGE, opus)
        store_json("scout.json", {
            "status": "ready", "named": True, "written_at": 1.0, "facts": facts, "vision": dict(VISION),
            "proposal": gc._proposal(facts, dict(VISION), words="", opus=opus), "purpose_text": "", "opus_stage": opus,
            "snapshots": []})
        row = live.repo.row
        row.purpose, row.intake_gate, row.request_txt = "", {}, ""
        row.messages = [{"role": "user", "content": "Mesh this."}]
        EC._plan_card(str(SID), SimpleNamespace(s=_s(controls, flow=facts["flow"], **kw), t={}, purpose="cfd",
                                                dir="/nowhere"), 0.0)
        return await live.card()

    async def save(card, ops):
        return await chat_card.save_card(SID, chat_card.SaveIn(id=card["id"], revision=card["revision"], ops=ops),
                                         owner_id="alice", organization_id="")
    return SimpleNamespace(up=up, save=save, unit=unit, live=live,
                           stage=lambda: gc.read_check(str(SID))["proposal"])


def _set(key, value, *where):
    return {"op": "set", "key": key, "value": value, **({"where": list(where)} if where else {})}


# ------------------------------------------------------------------------------------------------------ the rows
async def test_a_body_in_a_flow_has_its_part_rows_first_and_its_direction_and_far_field_last(part):
    card = await part.up(CAR)
    LiveCard.model_validate(card)
    form = card["form"]
    # (what the mesher picks by itself, and is marked so: test_card_says_what_the_run_takes)
    keys = [r["key"] for r in form["settings"] if r["key"] in SIDES or not r.get("assumed")]
    assert keys == ["part.unit", "part.flow", "part.up", "part.reference", "mesher", "flow.direction", "ground", *SIDES]
    got = _rows(card)
    assert (got["part.unit"], got["part.flow"], got["part.up"], got["flow.direction"], got["ground"]) == ("mm", "external", "+z", "+x", True)
    assert got["part.reference"] == pytest.approx(CAR["size_mm"][0], rel=1e-5)                 # (its length along the flow)
    assert [got[k] for k in SIDES] == FAR
    assert {r["unit"] for r in form["settings"] if r["key"] in SIDES} == {"body lengths"}
    assert all(r["editable"] for r in form["settings"]) and got.items() <= form["saved"].items()
    # (read as the card is drawn: the card's record keeps the plan's own rows alone)
    assert [r["key"] for r in CR.front(str(SID))["form"]["settings"]] == [
        "mesher", "flow.direction", "ground", *SIDES]


async def test_opus_is_told_every_row_the_user_sees_and_which_of_them_the_user_set(part):
    """It was told the rows as they are kept, so of a flow it never heard the direction, the ground and the far field its own
    card showed; and a build was not told which of them the user had changed."""
    card = await part.up(CAR)
    drawn = [[a, b] for a, b in CF.said_rows(card["form"])]
    told = CF.told_rows(CR.front(str(SID)), str(SID))
    assert [[a, b] for a, b, _ in told if a != CF.PLAN_LINE] == drawn and not any(mine for *_, mine in told)
    said = CR.said_to_opus(str(SID))
    assert all(f"{a}: {b}" in said for a, b in drawn) and "the user set this on the card" not in said
    await part.save(card, [_set("domain.downstream", 30)])
    told = {a: (b, mine) for a, b, mine in CF.told_rows(CR.front(str(SID)), str(SID))}
    assert [a for a, (_b, mine) in told.items() if mine] == [next(r["label"] for r in card["form"]["settings"]
                                                                  if r["key"] == "domain.downstream")]
    assert CR.said_to_opus(str(SID)).count("(the user set this on the card)") == 1


async def test_a_flow_through_the_part_has_its_openings_and_no_far_field(part):
    card = await part.up(PIPE)
    assert [r["key"] for r in card["form"]["settings"] if not r.get("assumed")] == [
        "part.unit", "part.file", "part.flow", "part.opening", "part.opening", "mesher"]
    openings = [r for r in card["form"]["settings"] if r["key"] == "part.opening"]
    assert [(r["where"], r["value"]) for r in openings] == [(["1"], "inlet"), (["2"], "outlet")]
    assert all(r["label"] and r["stage"] == "Openings" for r in openings)


def test_whatever_the_shape_nothing_of_the_flow_has_a_value_nobody_set():
    def rows(stage, controls=()):
        form = CF.plan_form(_s(controls), purpose="cfd", flow="external")
        return {r["key"]: r["value"] for r in (*form["settings"], *CARD.default_rows(form, {"flow": "external", **stage}))}
    for size in ([1400.0, 1400.0, 113.0], [50.0, 900.0, 60.0], [100.0, 100.0, 100.0]):
        got = rows({"size_mm": size}, [{"op": "flow", "direction": "+z"}, {"op": "ground", "up": "+y", "on": False}])
        assert [got[k] for k in SIDES] == [None] * 4 and got["flow.direction"] == "+z"
        got = rows({"size_mm": size})
        assert not got["flow.direction"] and got["ground"] == "" and [got[k] for k in SIDES] == [None] * 4
    # (a part whose size is not read yet has the rows too: it is Opus's to set, not the size's)
    assert [rows({})[k] for k in SIDES] == [None] * 4
    through = CF.plan_form(_s(), purpose="cfd", flow="internal")
    assert CARD.default_rows(through, {"flow": "internal", "size_mm": [1.0, 1.0, 1.0]}) == []


async def test_what_opus_set_stands_and_a_side_it_left_is_said_to_be_open_in_its_unit(part):
    src = {"from": "user", "quote": "2 m"}
    card = await part.up(CAR, [{"id": "C1", "op": "flow", "direction": "-x", "sources": {"direction": src}},
                               {"id": "C2", "op": "domain", "upstream": 2000, "unit": "mm", "sources": {"upstream": src}}])
    rows = {r["key"]: r for r in card["form"]["settings"]}
    assert rows["flow.direction"]["value"] == "-x" and rows["domain.upstream"]["value"] == 2000
    assert {rows[k]["unit"] for k in SIDES} == {"mm"}
    assert [(rows[k]["value"], rows[k]["assumed"], rows[k]["asks"]) for k in SIDES[1:]] == [(None, CARD.NOT_YET, True)] * 3
    assert not card["can_approve"] and card["missing"] == CARD.SET_FLOW_HERE.format(rows="Behind, Sides and Above")
    assert [k for k in rows if k.startswith("domain.")] == SIDES


# ------------------------------------------------------------------------------------------------------ the Save
async def test_a_side_that_is_changed_becomes_a_command_in_body_lengths_and_the_rest_stay_as_set(part):
    from .test_card_form import Record, _record
    card = await part.up(CAR)
    got = (await part.save(card, [_set("domain.downstream", 30), _set("flow.direction", "+y")])).card.model_dump()
    assert _rows(got)["domain.downstream"] == 30 and _rows(got)["flow.direction"] == "+y"
    assert _rows(got)["domain.upstream"] == FAR[0]
    s = {**_record([dict(c) for c in LIES], engine="bodyfit"), "part_seen": ["skin"]}
    CF.take(Record(s, "cfd"), str(SID))
    by = {c["op"]: c for c in s["controls"]}
    assert by["domain"]["downstream"] == 30 and by["domain"]["unit"] == "lengths" and by["domain"]["upstream"] == FAR[0]
    assert by["flow"]["direction"] == "+y"
    assert [a["kind"] for a in part.live.asked] == [EC.CHECK_KIND] and part.live.jobs == []


async def test_an_opening_closed_on_the_card_stays_on_it_so_it_can_be_opened_again(part):
    card = await part.up(PIPE)
    got = (await part.save(card, [_set("part.opening", "not_an_opening", "2")])).card.model_dump()
    assert _rows(got)["part.opening@2"] == "not_an_opening"
    again = (await part.save(got, [_set("part.opening", "outlet", "2")])).card.model_dump()
    assert _rows(again)["part.opening@2"] == "outlet"


# ---------------------------------------------------------------------------------------- the line and the rows agree
def _layers(n):
    return {"id": "C1", "op": "layers", "where": ["all"], "count": n, "first_mm": 0.02}


def test_a_line_kept_while_its_commands_changed_is_not_shown():
    s = _s([_layers(5)], plan="Hexahedra with 5 layers on the wall.", card_plan_controls=[_layers(5)])
    assert CF.plan_form(s, purpose="cfd")["goal"]["text"] == s["card_plan"]
    s["controls"] = [_layers(7)]
    assert CF.plan_form(s, purpose="cfd")["goal"]["text"] == ""
    # (a size that went is found the same way; one that did not change is not)
    size = {"id": "C2", "op": "size", "where": ["all"], "size_mm": 2.5}
    s = _s([{**size, "size_mm": 2.0}], plan="Cells of 2.5 mm.", card_plan_controls=[size])
    assert CF.plan_line(s) == "" and CF.plan_line({**s, "controls": [size]}) == "Cells of 2.5 mm."


def test_a_save_that_changes_a_number_the_line_says_drops_the_line():
    form = CF.plan_form(_s([_layers(5)], plan="Hexahedra with 5 layers."), purpose="cfd")
    new, _said, _ops = CF.edit_form(form, [_set("layers.count", 7, "all")], kind="plan")
    CardForm.model_validate(CF.page_form(new))
    assert new["goal"]["text"] == ""
    kept, _said, _ops = CF.edit_form(form, [_set("layers.first", 0.03, "all")], kind="plan")
    assert kept["goal"]["text"] == "Hexahedra with 5 layers."


@pytest.mark.parametrize(("plan", "was", "off"), [
    ("", [_layers(5)], "5 is not set any more"),                              # (kept while its commands changed)
    ("", [_layers(7)], ""),
    ("Hexahedra, 7 layers, at least 3 cell layers across the gap.", [_layers(5)], ""),      # (Opus wrote it just now)
])
def test_opus_is_sent_back_once_when_its_line_was_kept_over_a_change(plan, was, off):
    s = _s([_layers(7)], plan="Hexahedra with 5 layers.", card_plan_controls=was)
    session = SimpleNamespace(s=s, t={"reply_plan": plan})
    got = card_saved.plan_line_agrees(session, "Here is the plan.")
    assert (off in got["refused"]) if off else got is None
    assert card_saved.plan_line_agrees(session, "Here is the plan.") is None


async def test_an_opening_changed_on_the_part_takes_opus_s_line_about_the_old_ones_off_the_card(part):
    # (an outlet added and another made an inlet on the part; the line above them named the old ones)
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    line = lambda card: [v for k, v in card["rows"] if k == CF.PLAN_LINE] + [card["form"]["goal"]["text"]]      # noqa: E731
    before = await part.up(PIPE)
    assert line(before) == ["Hexahedra round the part."] * 2
    opus = SimpleNamespace(s=_s(card_plan_part=CARD.part_said(CARD.part_of(str(SID)))), t={}, session_id=str(SID))
    assert card_saved.plan_line_agrees(opus, "Here it is.") is None
    SI.user_openings(str(SID), [{"id": 2, "role": "inlet"}], 0.001)
    card = await part.live.card()
    assert line(card) == [""] and card["revision"] == before["revision"] + 1 and _rows(card)["part.opening@2"] == "inlet"
    # Opus is asked for the line again at its next reply; the line it gives then is about the part as it is
    assert "inlet" in card_saved.plan_line_agrees(opus, "Here it is.")["refused"] and CF.plan_line(opus.s) == ""
    opus.t = {"reply_plan": "Two inlets."}
    card_saved.plan_line_agrees(opus, "Here it is.")
    assert opus.t["part_said"] == CARD.part_said(CARD.part_of(str(SID)))


async def test_more_measured_that_the_card_does_not_show_leaves_its_revision(part):
    """A press on its way when a later fact lands is still of what is on screen; a row that changed is a new revision."""
    before = await part.up(PIPE)
    row = CR.front(str(SID))
    more = {**row["part"], "stage": {**row["part"]["stage"], "seed_point_mm": [20.0, 20.0, 90.0]}}
    assert CR.hold_part(str(SID), row["id"], row["revision"], more)
    now = CR.front(str(SID))
    assert now["revision"] == before["revision"] and now["part"]["stage"]["seed_point_mm"] == [20.0, 20.0, 90.0]
    other = copy.deepcopy(more)
    other["stage"]["openings"][1]["role"] = "inlet"
    assert CR.hold_part(str(SID), row["id"], row["revision"], other)
    assert CR.front(str(SID))["revision"] == before["revision"] + 1


async def test_the_card_takes_in_what_is_measured_after_its_plan_and_changes_nothing_anybody_set(live, monkeypatch, tmp_path):  # noqa: F811
    """The plan is made on the basics; the walls come later: the thin part's own wall is then a row of the same card. What
    the user set stays, and a card that was started is as it was pressed."""
    import json
    monkeypatch.setattr(CP, "_opus", lambda session: True)
    (tmp_path / "scene").mkdir()
    faces = [{"id": f"F{n}", "parts": ["P1"], "area_mm2": 100.0} for n in (1, 2)]

    def scene(**more):
        (tmp_path / "scene" / "scene.json").write_text(json.dumps(
            {"parts": [{"id": "P1", "name": "Plate"}], "faces": [{**f, **more} for f in faces], "edges": []}), encoding="utf-8")
    s = {"engine": "gmsh", "controls": [{"op": "mesh_as", "where": ["all"], "as": "thin_sheet"}, {"op": "size", "where": ["all"], "size_mm": 4.0}],
         "card_plan": "Thin mesh.", "plan_to_build": True, "said": [], "builds": {}}
    opus = SimpleNamespace(s=s, t={}, purpose="fea", dir=str(tmp_path))
    scene()
    EC._plan_card(str(SID), opus, 0.0)
    before = CR.front(str(SID))

    def rows():
        return {r["key"]: r["value"] for r in CR.front(str(SID))["form"]["settings"]}
    assert "mesh_as.thickness" not in rows() and rows()["size.base"] == 4.0
    EC._facts_on_card(str(SID), opus)
    assert CR.front(str(SID))["revision"] == before["revision"], "nothing more was measured"
    scene(thickness_mm=2.0)
    EC._facts_on_card(str(SID), opus)
    now = CR.front(str(SID))
    assert rows()["mesh_as.thickness"] == 2.0 and rows()["size.base"] == 4.0 and now["id"] == before["id"]
    assert now["revision"] == before["revision"] + 1 and now["form"]["goal"] == before["form"]["goal"]
    # (the record sets something else than the card: that is Opus's or the user's to put on it)
    s["controls"][1]["size_mm"] = 9.0
    scene(thickness_mm=3.0)
    EC._facts_on_card(str(SID), opus)
    assert rows()["mesh_as.thickness"] == 2.0 and rows()["size.base"] == 4.0
    s["controls"][1]["size_mm"] = 4.0
    CR._write(str(SID), {**now, "state": CR.APPROVED})
    EC._facts_on_card(str(SID), opus)
    assert rows()["mesh_as.thickness"] == 2.0, "a started card is as it was pressed"


def test_what_the_check_measures_later_makes_no_line_old():
    was = [["part.unit", "Unit", ""], ["part.flow", "Flow", "internal"]]
    more = [["part.unit", "Unit", "mm"], ["part.flow", "Flow", "internal"], ["part.opening", "in", "inlet"]]
    assert CARD.part_moved(was, more) == [] == CARD.part_moved(None, more) == CARD.part_moved(more, was[1:])
    assert CARD.part_moved(more, [*more[:2], ["part.opening", "feed", "inlet"]]) == ["feed: inlet", "in: gone"]


def test_no_words_of_opus_s_line_are_read_for_a_count():
    s = _s([_layers(7)], plan="7 layers on the wall, at least 3 cell layers across the gap.", card_plan_controls=[_layers(7)])
    assert CF.plan_line(s) == s["card_plan"]


# ------------------------------------------------------------------------------------ the part's rows, saved and run
async def _run(part) -> dict:
    row = CR.front(str(SID))
    return CARD.run_of(row["form"], row["part"])


async def test_after_a_run_the_part_can_be_meshed_for_something_else_in_the_unit_it_was_meshed_in(part):
    await part.up(CAR)
    row = CR.front(str(SID))
    rows = CARD.live_rows(SimpleNamespace(id=SID, job_id="j1"), row["form"], row["part"])
    # (a row of the plan's own has only what is read beside it here)
    assert [r["key"] for r in rows if not r.get("editable", True)] == ["part.unit"]


async def test_the_reference_length_typed_on_the_card_is_the_run_s_and_the_far_field_is_measured_in_it(part):
    card = await part.up(CAR)
    assert "reference_length_m" not in await _run(part)          # (measured: the mesher measures it, as the card shows it)
    got = (await part.save(card, [_set("part.reference", 500)])).card.model_dump()
    assert got["id"] == card["id"] and got["revision"] > card["revision"] and _rows(got)["part.reference"] == 500
    run = await _run(part)
    assert run["reference_length_m"] == 0.5 and run["requested_extents"]["upstream"] == _rows(got)["domain.upstream"]
    assert run["record"]["reference_length_typed"] and run["record"]["reference_length_mm"] == 500
    # (Opus is told on its next turn; it is asked nothing and nothing starts)
    assert CF.changes(str(SID))[-1]["said"] and [a["kind"] for a in part.live.asked] == [EC.CHECK_KIND] and part.live.jobs == []


async def test_the_ground_on_the_card_is_the_run_s_ground(part):
    card = await part.up(CAR, [{**LIES[1], "on": False}])
    assert (await _run(part))["patches"] == []
    got = (await part.save(card, [_set("ground", True)])).card.model_dump()
    assert _rows(got)["ground"] is True
    run = await _run(part)
    assert run["patches"] == [{"name": "ground", "type": "wall"}] and run["record"]["grounded"] is True


async def test_what_the_file_is_and_its_openings_reach_the_run_from_the_card(part):
    facts = copy.deepcopy(PIPE)
    facts["openings"][1]["role"] = "inlet"
    card = await part.up(facts)
    assert not card["can_approve"] and "outlet" in card["missing"] and card["missing_row"] == "part.opening"
    got = (await part.save(card, [_set("part.opening", "outlet", "2"), _set("part.file", "fluid-domain")])).card.model_dump()
    assert _rows(got)["part.opening@2"] == "outlet" and got["missing"] != card["missing"]
    run = await _run(part)
    assert run["input_kind"] == "fluid-domain" and [p["type"] for p in run["patches"]] == ["inlet", "outlet", "wall"]
    assert run["patches"][1]["near_mm"] == [20, 20, 200]


async def test_a_change_of_the_flow_stays_on_the_card_and_waits_for_the_plan_opus_is_asked_for(part):
    card = await part.up(CAR, opus={"flow_axis": "+x", "flow_axis_said": "nose at -x"})
    got = (await part.save(card, [_set("part.flow", "internal")])).card
    record = PLAN.read(str(SID))
    assert PLAN.analysis(record) == PLAN.INTERNAL and "flow_axis" not in record
    assert got.id == card["id"] and not got.can_approve and "flow around the part" in got.missing
    (ask,) = part.live.asked
    assert ask["kind"] == CARD.REPLAN_KIND and "Flow: Around the part \u2192 Through the part" in ask["text"]
    assert part.live.jobs == [] and len(part.live.repo.row.messages) == 1          # (nothing typed for the user)


async def test_a_change_of_the_unit_is_planned_again_and_is_saved_alone(part):
    card = await part.up(CAR)
    with pytest.raises(HTTPException) as no:
        await part.save(card, [_set("part.unit", "in"), _set("part.reference", 500)])
    assert no.value.status_code == 422 and no.value.detail["rows"] == [
        {"op": 1, "id": "part.reference", "why": CARD.UNIT_ALONE}]
    assert part.unit["unit"] == "mm"
    got = await part.save(card, [_set("part.unit", "in")])
    assert got.card is None and part.unit["unit"] == "in"
    assert "Unit: Millimetres \u2192 Inches" in part.live.asked[0]["text"] and part.live.jobs == []


async def test_when_opus_cannot_be_asked_the_old_plan_still_cannot_start_and_the_user_is_told(part, monkeypatch):
    card = await part.up(CAR)
    monkeypatch.setattr(EC, "ask", lambda *a, **k: "")
    with pytest.raises(HTTPException) as no:
        await part.save(card, [_set("part.flow", "internal")])
    assert no.value.status_code == 409 and no.value.detail["message"] == CP.NOT_REPLANNED
    assert not no.value.detail["card"]["can_approve"]


async def test_one_bad_row_keeps_nothing_of_the_save(part):
    card = await part.up(CAR)
    was = PLAN.read(str(SID))
    with pytest.raises(HTTPException) as no:
        await part.save(card, [_set("ground", True), _set("part.reference", -1)])
    assert [(r["id"], r["why"]) for r in no.value.detail["rows"]] == [
        ("part.reference", "Reference length must be above 0.")]
    assert PLAN.read(str(SID)) == was and CF.changes(str(SID)) == []


async def test_a_message_opus_never_got_to_holds_proceed_until_the_card_has_it(part, monkeypatch):
    card = await part.up(CAR)
    assert card["can_approve"]
    EC._write_owed(str(SID), {"key": "k", "asked": ["k"], "since": 1.0})
    EC._write_slot(str(SID), "k", {"status": "failed", "since": 1.0, "words": "finer at the holes"})
    late = await part.live.card()
    assert not late["can_approve"] and late["missing"] == CP.OPUS_MISSED
    with pytest.raises(HTTPException) as no:
        await part.live.press()
    assert no.value.status_code == 409 and part.live.jobs == []
    EC._answered(str(SID), "k2", EC.unanswered(str(SID)))      # (the next turn took it in and answered it)
    assert (await part.live.card())["can_approve"]


# --------------------------------------------------------------------- one direction, from one place
#: a blower whose longest side is x and whose shape could be read along y (22 Dec: Opus said "along the blower's longest side"
#: to a card that showed +y)
BLOWER = {**CAR, "size_mm": [51.8, 51.0, 15.0],
          "flow_axis_reading": [{"rule": "along", "axes": ["y"], "confidence": 0.8, "reason": "its blades turn round y"}]}


def _told(controls=()) -> str:
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    return SI.stage_text(CARD.stage_of(str(SID)), controls)


async def test_what_nobody_set_of_the_flow_is_empty_on_the_card_holds_proceed_and_is_opus_s_to_set(part):
    card = await part.up(BLOWER, lies=())
    got = _rows(card)
    assert got["part.up"] == got["flow.direction"] == got["ground"] == ""
    assert not card["can_approve"] and card["missing_row"] == "part.up"
    assert card["missing"] == CARD.SET_FLOW_HERE.format(rows="Up, Direction, On the ground and Far field")
    said = _told()
    assert "NOT SET YET" in said and all(w in said for w in CARD.FLOW_WORDS.values()) and "+y" not in said and "blades" not in said
    with pytest.raises(ValueError, match="way the flow runs"):
        CARD.run_of(card["form"], CARD.part_of(str(SID)))
    assert "flow_axis" not in ((CARD.around_of(str(SID)) or {}).get("far_field") or {})


async def test_a_direction_opus_or_the_user_sets_is_the_row_and_the_words_and_the_run(part):
    card = await part.up(BLOWER)
    row = next(r for r in card["form"]["settings"] if r["key"] == "flow.direction")
    assert row["value"] == "+x" and not row.get("assumed") and card["can_approve"], card["missing"]
    said = _told(LIES)
    assert "the flow runs along +x" in said and "+y" not in said and "NOT SET YET" not in said
    assert f"reference length {_rows(card)['part.reference']:g} mm, along +x" in said
    assert (await _run(part))["flow_axis"] == "+x"


@pytest.mark.parametrize("sure", [True, False])
async def test_a_row_set_from_the_pictures_says_why_and_asks_to_be_checked_where_they_leave_it_open(part, sure):
    seen = {"from": "pictures", "why": "the slots open towards -z", "sure": sure}
    card = await part.up(CAR, [{"id": "C1", "op": "flow", "direction": "+x", "sources": {"direction": seen}}])
    rows = {r["key"]: r for r in card["form"]["settings"]}
    assert rows["flow.direction"]["why"] == "The slots open towards -z" and bool(rows["flow.direction"].get("check")) is not sure
    got = (await part.save(card, [_set("flow.direction", "-x")])).card.model_dump()
    row = next(r for r in got["form"]["settings"] if r["key"] == "flow.direction")
    assert row["value"] == "-x" and not row.get("why") and not row.get("check")          # (theirs now: no reason of Opus's on it)


def test_the_flow_tool_names_no_direction_of_its_own():
    from meshpipeline.engineer import tools as T
    said = next(t for t in T.ACT if t["function"]["name"] == "set_flow")
    assert "longest side" not in str(said)
