# Responsibility: Verify the card as a form (brief item 5, groundwork G5; Areen's feedback 2: Save, then Proceed): the
#   form is derived from the plan as it really is (Opus's record, a study, a family) with nothing invented, every row with
#   an id and its saved value; each edit op changes it, and a value that can't work is refused on its own row; a Save is
#   the same card at its next revision and adds nothing to the chat (no message, no Opus turn); Opus reads what was
#   saved as context on its next turn only; Proceed builds the latest saved revision and refuses an older one.
# Boundaries: the harness is test_study_lead_proceed_route's (the real route, card record, press and gate; Opus's turn
#   scripted). The record's own checks are engineer/controls.Checker's, run through engineer/session._add on a small
#   stand-in of the record (no part is read).
# ruff: noqa: F811 - the fixtures `live` and `route` are imported from the harness
from __future__ import annotations

import copy
import inspect
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.api.v1 import chat_card
from meshpipeline.application import card_form as CF
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.contracts.workspace import CardForm, LiveCard
from meshpipeline.engineer import catalog as CAT
from meshpipeline.engineer.controls import FROM_CARD, Checker, check_source
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engineer.ws_tools import card_saved

from .test_live_card_rule import _family, live  # noqa: F401
from .test_study_lead_proceed_route import SID, _study, route  # noqa: F401

#: AN OPUS RECORD AS A TURN LEAVES IT: a bracket, quadratic tetrahedra, 2.5 mm, 0.8 mm at the bolt holes, a shape floor
#: automatic refinement with its points round a circle
CONTROLS = [
    {"id": "C1", "op": "group", "name": "bolt_holes", "faces": ["F12", "F13"]},
    {"id": "C2", "op": "size", "where": ["all"], "size_mm": 2.5,
     "sources": {"size_mm": {"from": "user", "quote": "2.5 mm"}}},
    {"id": "C3", "op": "size", "where": ["F12", "F13"], "size_mm": 0.8,
     "sources": {"size_mm": {"from": "user", "quote": "0.8 mm at the bolt holes"}}},
    {"id": "C4", "op": "elements", "kind": "tetrahedra", "order": 2},
    {"id": "C5", "op": "quality_limits", "min_quality": 0.2,
     "sources": {"min_quality": {"from": "user", "quote": "shape at least 0.2"}}},
    {"id": "C6", "op": "auto_refinement", "on": True, "where": ["all"], "points_per_circle": 12,
     "sources": {"points_per_circle": {"from": "derived", "how": "12 round the 6 mm holes keeps them round"}}},
]
PLAN = "Quadratic tetrahedra, 2.5 mm base, 0.8 mm at the bolt holes, worst shape at least 0.2."
FACES = {"F12", "F13", "F20", "P1"}


def _record(controls=None, engine: str = "gmsh") -> dict:
    return {"plan_to_build": True, "card_plan": PLAN, "engine": engine, "delivered": None,
            "controls": [dict(c) for c in (CONTROLS if controls is None else controls)], "next_control": 8,
            "said": ["2.5 mm", "0.8 mm at the bolt holes", "shape at least 0.2", "about 400k elements"], "looks": []}


def _row(form: dict, key: str, where=None) -> dict | None:
    return next((r for r in form["settings"] if r["key"] == key and (where is None or r.get("where") == where)), None)


class Record:
    """THE RECORD A TURN OR A BUILD RESTORES, as far as taking a card change needs it: Opus's commands, and the record's
    own _add (the real one) with the real Checker on a part with faces F12, F13, F20 and part P1."""
    _add = EngineerSession._add

    def __init__(self, s: dict, purpose: str = "fea"):
        self.s, self.t, self.purpose, self.routes = s, {}, purpose, {"gmsh": object()}

    def _checker(self) -> Checker:
        return Checker(lambda r: r == "all" or r in FACES, 120.0, self.s["said"], set(self.s["looks"]), CAT.ENGINES,
                       cards=set(self.s.get("card_changes") or {}), seen=bool(self.s.get("part_seen")))

    def _measured_expect(self):
        return None


def _plan_up(controls=None) -> dict:
    s = _record(controls)
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={"plan_given": True}), time.time())
    return s


async def _save(card: dict, ops: list):
    return await chat_card.save_card(SID, chat_card.SaveIn(id=card["id"], revision=card["revision"], ops=ops),
                                     owner_id="alice", organization_id="")


# ---------------------------------------------------------------------------------------------- the derivation
def test_the_plan_form_is_opus_record_row_by_row():
    form = CF.plan_form(_record(), purpose="structural")
    CardForm.model_validate(CF.page_form(form))
    assert form["goal"] == {"analysis": "fea", "text": PLAN}
    keys = [(r["stage"], r["key"], r["value"]) for r in form["settings"]]
    assert keys == [("Mesher", "mesher", "gmsh"), ("Mesher", "mesh_as", "solid"), ("Mesher", "volume_mesher", "hxt"),
                    ("Elements", "elements.kind", "tetrahedra"), ("Elements", "elements.order", 2),
                    ("Sizes", "size.base", 2.5), ("Sizes", "size.local", 0.8), ("Sizes", "refinement", True),
                    ("Sizes", "refinement.points_per_circle", 12)]
    local = _row(form, "size.local")
    assert local["where"] == ["F12", "F13"] and local["place"] == "bolt_holes" and local["removable"] is True
    assert local["unit"] == "mm" and local["range"] == {"gt": 0}
    assert [c["value"] for c in _row(form, "elements.kind")["allowed"]] == ["tetrahedra", "hexahedra",
                                                                             "hexahedra_by_splitting"]
    assert [(lim["metric"], lim["op"], lim["value"]) for lim in form["limits"]] == [("min_quality", ">=", 0.2)]
    # (+ Add limit offers what the FEA route measures, and not what is on the card already)
    assert [c["metric"] for c in form["limit_choices"]] == ["max_aspect_ratio", "max_growth", "elements"]
    assert [(o["format"], o["ticked"], o["editable"]) for o in form["outputs"]] == [
        ("inp", True, False), ("bdf", True, False), ("cdb", True, False), ("msh", True, False), ("unv", False, True)]
    assert form["add_local_size"] is True and form["variables"] == []


def test_a_body_named_before_the_join_is_said_in_the_users_words_and_its_save_reaches_every_part_it_became():
    """An assembly's first card comes before its join (engineer/bodies): Opus names its bodies by ids the user never reads, and a Save on
    one of them holds for all of the parts the join made of it."""
    facts = {"parts": [{"id": "body1", "name": "Frame", "box_mm": [0, 0, 0, 80, 50, 6]},
                       {"id": "body2", "name": "kit/Screw", "box_mm": [0, 0, 0, 4, 4, 12]},
                       {"id": "body3", "name": "kit/Screw", "box_mm": [20, 0, 0, 24, 4, 12]}], "faces": [], "edges": []}
    form = CF.with_commands(CF.plan_form(_record([
        {"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0}, {"id": "C2", "op": "size", "where": ["body2"], "size_mm": 0.5},
        {"id": "C3", "op": "mesh_as", "where": ["body1"], "as": "shell", "thickness_mm": 6.0},
        {"id": "C4", "op": "contact_pairs", "pairs": [["body1", "body3"]], "how": "bonded"}]), purpose="fea", facts=facts), {}, facts)
    read = [r.get(k) or "" for r in form["settings"] for k in ("label", "place")] + [
        w for d in form.get("details") or [] for i in [*d["items"], *(d.get("others") or [])]
        for w in (d["label"], i["place"], *(r["label"] for r in i["rows"]))]
    assert not [w for w in read if "body" in w.replace("body alone", "")], read
    assert _row(form, "size.local", ["body2"])["place"] == "the Screw of 12 x 4 x 4 mm near (2, 2, 6)"
    assert _row(form, "mesh_as", ["body1"])["place"] == "Frame"
    became = {"body1": ["P1"], "body2": ["P2", "P4"], "body3": ["P3"]}
    assert CF._renamed({"op": "set", "key": "size.local", "where": ["body2", "body1"], "value": 0.4}, became)["where"] == ["P2", "P4", "P1"]
    of = {"op": "contact_pairs", "pairs": [["body1", "body2"]], "how": "bonded"}
    assert CF._renamed({"op": "set_detail", "of": of, "field": "how", "value": "tied"}, became)["of"]["pairs"] == [["P1", "P2"], ["P1", "P4"]]
    plain = {"op": "set", "key": "size.base", "value": 2.0}
    assert CF._renamed(plain, became) == plain and CF._renamed(plain, None) == plain


def test_nothing_the_plan_does_not_have_is_on_the_form():
    form = CF.plan_form(_record([]), purpose="fea")
    assert [r["key"] for r in form["settings"]] == ["mesher", "mesh_as", "volume_mesher", "elements.kind", "elements.order"]
    from meshpipeline.engineer.routes.gmsh_fea import DEFAULT_ORDER, ELEMENT_KINDS, default_mesher
    # (what the route builds when none is set, from the route's own constants)
    assert _row(form, "elements.kind")["value"] == ELEMENT_KINDS[0]
    assert _row(form, "elements.order")["value"] == DEFAULT_ORDER
    # the mesher shown is the one the route builds with on this kind of part (21 Dec: it said Delaunay and built HXT)
    for facts in (None, {"loaded": {"volumes": 1}}, {"loaded": {"volumes": 3}}, {"loaded": {"solid_from_faces": True}}):
        shown = _row(CF.plan_form(_record([]), purpose="fea", facts=facts), "volume_mesher")["value"]
        assert shown == default_mesher(facts)
    assert _row(form, "volume_mesher")["value"] == "hxt"
    assert form["limits"] == [] and _row(form, "size.base") is None and _row(form, "growth") is None


def test_a_later_command_on_the_same_places_is_the_one_shown():
    form = CF.plan_form(_record([*CONTROLS, {"id": "C8", "op": "size", "where": ["all"], "size_mm": 3.0}]),
                        purpose="fea")
    assert [r["value"] for r in form["settings"] if r["key"] == "size.base"] == [3]


def test_a_flow_mesh_form_has_its_layers_its_cells_said_and_its_downloads():
    controls = [{"id": "C1", "op": "layers", "where": ["all"], "count": 5, "first_mm": 0.02, "growth": 1.2},
                {"id": "C2", "op": "elements", "kind": "hexahedra"}]       # (what the hex core makes: nothing to set)
    form = CF.plan_form(_record(controls, engine="bodyfit"), purpose="cfd")
    CardForm.model_validate(CF.page_form(form))
    assert form["goal"]["analysis"] == "cfd"
    assert [(r["key"], r["value"]) for r in form["settings"] if r["stage"] == "Layers"] == [
        ("layers.count", 5), ("layers.first", 0.02), ("layers.growth", 1.2)]
    assert _row(form, "elements.kind") is None and form["left_out"] == ""
    inside = CF.plan_form(_record(controls, engine="bodyfit"), purpose="cfd", flow="internal")
    assert _row(inside, "elements.kind") is None        # (hexahedra wherever they fit inside too: nothing to choose)
    # (the limits the hex core keeps, and of a count and a base size the ones not set)
    assert [c["metric"] for c in form["limit_choices"]] == ["max_aspect_ratio", "max_growth", "max_skewness",
                                                            "max_non_ortho", "elements", "size.base"]
    assert all(o["ticked"] and o["editable"] for o in form["outputs"]) and form["outputs"]
    assert {c["value"] for c in _row(form, "mesher")["allowed"]} == {
        n for n, e in CAT.ENGINES.items() if "cfd" in e["purposes"]}


def test_the_flow_the_far_field_and_the_files_of_a_cfd_plan_are_changed_on_the_card(live, tmp_path):
    """Areen, 22 Dec: the direction and the far field were greyed boxes on the part's panel, and the files' ticks took no
    click. They are the card's own rows, saved and built like the rest."""
    from meshpipeline.engines import cfd_exports as CX
    user = {"from": "user", "quote": "2.5 mm"}
    s = _record([{"id": "C1", "op": "flow", "direction": "-x", "sources": {"direction": user}},
                 {"id": "C2", "op": "domain", "upstream": 10, "downstream": 20, "unit": "lengths",
                  "sources": {"upstream": user, "downstream": user}},
                 {"id": "C3", "op": "ground", "up": "+z", "on": True, "sources": {"up": user}}], engine="bodyfit")
    form = CF.plan_form(s, purpose="cfd")
    CardForm.model_validate(CF.page_form(form))
    assert [(r["key"], r["value"], r["unit"]) for r in form["settings"][1:]] == [
        ("flow.direction", "-x", ""), ("ground", True, ""), ("domain.upstream", 10, "body lengths"),
        ("domain.downstream", 20, "body lengths")]
    _new, _said, ops = CF.edit_form(form, [
        {"op": "set", "key": "flow.direction", "value": "+x"}, {"op": "set", "key": "domain.downstream", "value": 15},
        {"op": "set", "key": "ground", "value": False},
        {"op": "tick_output", "format": "export_fluent", "ticked": False}], kind="plan")
    rec = Record(s, "cfd")
    for op in ops:
        for what, c in CF.actions(s, op, "cs_1"):
            assert what == "add"
            s["card_changes"] = {"cs_1": {}}
            assert not rec._checker().review(c)[0], (c, rec._checker().review(c))
            CF._remove(s, c["op"], None)
            s["controls"].append(c)
    after = CF.plan_form(s, purpose="cfd")
    assert {r["key"]: r["value"] for r in after["settings"][1:]} == {
        "flow.direction": "+x", "domain.upstream": 10, "domain.downstream": 15, "ground": False}
    assert [(o["format"], o["ticked"]) for o in after["outputs"]] == [
        ("export_openfoam_case", True), ("export_fluent", False), ("export_ensight", True)]
    # the build leaves that file out, and a later build that wants it again makes it
    CX.ask(tmp_path, s["controls"])
    assert CX.skipped(tmp_path) == {CX.FLUENT_ZIP}
    CX.ask(tmp_path, [])
    assert CX.skipped(tmp_path) == set()


def test_the_shell_route_shows_its_mesher_alone():
    form = CF.plan_form(_record(engine="shell"), purpose="fea")
    assert [r["key"] for r in form["settings"]] == ["mesher"] and form["limits"] == [] and not form["add_local_size"]


async def test_opus_plan_puts_its_form_on_the_card(live):
    _plan_up()
    card = await live.card()
    form = card["form"]
    assert form["settings"] and form["goal"]["text"] == PLAN and form["revision"] == card["revision"]
    # (the saved values the page diffs against: one per row, by the row's id)
    assert form["saved"]["size.base"] == 2.5 and form["saved"]["size.local@F12,F13"] == 0.8
    assert form["saved"]["limit:min_quality"] == 0.2 and form["saved"]["output:unv"] is False
    assert set(form["saved"]) == {r["id"] for r in form["settings"]} | {lim["id"] for lim in form["limits"]} | {
        o["id"] for o in form["outputs"]} | {x["id"] for d in form["details"] for i in d["items"] for x in (i, *i["rows"])}
    said = CR.said_to_opus(str(SID))
    assert "Named groups: bolt_holes \u00b7 F12, F13" in said
    assert "Save them" in said and "Base size: 2.5 mm" in said and "Min element shape: \u2265 0.2" in said


async def test_a_family_card_has_its_range_and_a_study_card_its_aim_limits_and_range(live):
    await _family(live, 4.0)
    fam = (await live.card())["form"]
    assert [(v["name"], v["unit"], v["count"], v["editable"]) for v in fam["variables"]] == [("size_mm", "mm", 3, False)]
    assert fam["variables"][0]["from_"] > 4.0 > fam["variables"][0]["to"]          # (coarse to fine, around 4 mm)
    _study(live, 2)
    st = (await live.card())["form"]
    study = live.lead.LEAD.get_study(CR.front(str(SID))["ref"])
    assert st["variables"] and st["variables"][0]["name"] == study["vary"][0]["field"]
    assert st["variables"][0]["count"] == 2
    assert [lim["metric"] for lim in st["limits"]] == [lim["field"] for lim in study["limits"]]


# ------------------------------------------------------------------------------------------------- the edit ops
@pytest.mark.parametrize(("op", "check", "said"), [
    ({"op": "set", "key": "size.base", "value": "2"}, lambda f: _row(f, "size.base")["value"] == 2,
     "Base size: 2.5 mm → 2 mm"),
    ({"op": "set", "key": "elements.order", "value": 1}, lambda f: _row(f, "elements.order")["value"] == 1,
     "Order: Quadratic → Linear"),
    ({"op": "set", "key": "size.local", "where": ["F12", "F13"], "value": 0.5},
     lambda f: _row(f, "size.local")["value"] == 0.5, "Local size on bolt_holes: 0.8 mm → 0.5 mm"),
    ({"op": "set", "key": "refinement", "where": ["all"], "value": False},
     lambda f: _row(f, "refinement")["value"] is False, "Automatic refinement: On → Off"),
    ({"op": "add_limit", "metric": "max_aspect_ratio", "value": 8},
     lambda f: f["limits"][-1] == {"id": "limit:max_aspect_ratio", "metric": "max_aspect_ratio",
                                   "label": "Max aspect ratio", "op": "<=", "value": 8, "unit": "", "removable": True}
     and "max_aspect_ratio" not in [c["metric"] for c in f["limit_choices"]], "Added limit: Max aspect ratio ≤ 8"),
    ({"op": "add_limit", "metric": "min_quality", "value": 0.3}, lambda f: f["limits"][0]["value"] == 0.3,
     "Limit Min element shape: 0.2 → 0.3"),
    ({"op": "remove_limit", "metric": "min_quality"},
     lambda f: f["limits"] == [] and "min_quality" in [c["metric"] for c in f["limit_choices"]],
     "Removed limit: Min element shape"),
    # (a count takes the base size's place, and the base size is offered again)
    ({"op": "add_limit", "metric": "elements", "value": 400000},
     lambda f: _row(f, "size.base") is None and "size.base" in [c["metric"] for c in f["limit_choices"]],
     "Added limit: Elements about 400,000 (instead of the base size of 2.5 mm)"),
    ({"op": "add_local_size", "where": ["F20"], "value": 0.4},
     lambda f: _row(f, "size.local", ["F20"])["value"] == 0.4, "Added local size: F20 0.4 mm"),
    ({"op": "remove_local_size", "where": ["F12", "F13"]}, lambda f: _row(f, "size.local") is None,
     "Removed local size on bolt_holes"),
    ({"op": "tick_output", "format": "unv", "ticked": True},
     lambda f: next(o for o in f["outputs"] if o["format"] == "unv")["ticked"] is True,
     "I-DEAS universal .unv: written"),
])
def test_each_edit_op_changes_the_form_and_its_saved_values(op, check, said):
    form = CF.plan_form(_record(), purpose="fea")
    new, words, ops = CF.edit_form(form, [op], kind="plan")
    CardForm.model_validate(CF.page_form(new))
    assert check(new) and words == [said] and len(ops) == 1
    # (the saved values are the new ones: nothing differs from the saved card after a Save)
    assert new["saved"] == CF.finish(copy.deepcopy(new))["saved"]
    assert form == CF.plan_form(_record(), purpose="fea")           # (the form given is never changed)


@pytest.mark.parametrize(("ops", "why"), [
    ([{"op": "delete_everything"}], "not one the card takes"),
    ([{"op": "set", "key": "size.base", "value": 0}], "Base size must be above 0."),
    ([{"op": "set", "key": "size.base", "value": "fine"}], "Base size needs a number."),
    ([{"op": "set", "key": "elements.order", "value": 3}], "Order is one of: Linear, Quadratic."),
    ([{"op": "set", "key": "elements.kind", "value": "bricks"}], "Element type is one of"),
    ([{"op": "set", "key": "growth", "value": 1.3}], "That setting is not on the card."),
    ([{"op": "set", "key": "size.local", "where": ["F99"], "value": 1}], "That setting is not on the card."),
    ([{"op": "set", "key": "refinement.points_per_circle", "where": ["all"], "value": 2.5}], "is a whole number"),
    ([{"op": "add_limit", "metric": "min_quality", "value": 1.5}], "Min element shape must be at most 1."),
    ([{"op": "add_limit", "metric": "max_non_ortho", "value": 70}], "not one this card offers"),
    ([{"op": "add_limit", "metric": "max_aspect_ratio", "value": 0.5}], "Max aspect ratio must be at least 1."),
    ([{"op": "remove_limit", "metric": "max_growth"}], "That limit is not on the card."),
    ([{"op": "add_local_size", "where": [], "value": 1}], "Pick the faces"),
    ([{"op": "add_local_size", "where": ["F12; drop"], "value": 1}], "Pick the faces"),
    ([{"op": "add_local_size", "where": ["F20"], "value": -1}], "The size must be above 0."),
    ([{"op": "remove_local_size", "where": ["F20"]}], "That local size is not on the card."),
    ([{"op": "tick_output", "format": "inp", "ticked": False}], "That file can't be changed on the card."),
    ([{"op": "tick_output", "format": "unv", "ticked": "yes"}], "Tick the file or untick it."),
])
def test_a_value_that_cannot_work_is_said_on_its_own_row(ops, why):
    form = CF.plan_form(_record(), purpose="fea")
    with pytest.raises(CF.RowErrors) as ei:
        CF.edit_form(form, ops, kind="plan")
    assert len(ei.value.rows) == 1 and ei.value.rows[0]["op"] == 0 and why in ei.value.rows[0]["why"]


def test_every_bad_row_is_said_and_none_of_the_save_is_taken():
    form = CF.plan_form(_record(), purpose="fea")
    with pytest.raises(CF.RowErrors) as ei:
        CF.edit_form(form, [{"op": "set", "key": "size.base", "value": -2},
                            {"op": "set", "key": "elements.order", "value": 1},
                            {"op": "set", "key": "size.local", "where": ["F12", "F13"], "value": 0}], kind="plan")
    assert [(r["op"], r["id"]) for r in ei.value.rows] == [(0, "size.base"), (2, "size.local@F12,F13")]
    assert _row(form, "size.base")["value"] == 2.5 and _row(form, "elements.order")["value"] == 2


@pytest.mark.parametrize(("ops", "kind", "why"), [
    ([], "plan", "Nothing was changed."),
    ([{"op": "set", "key": "size.base", "value": 2}] * 41, "plan", "at most 40"),
    ([{"op": "set", "key": "size.base", "value": 2}], "family", "changed through Opus"),
    ([{"op": "set", "key": "size.base", "value": 2}], "study", "changed through Opus"),
])
def test_a_save_that_cannot_be_taken_at_all_is_refused_in_plain_words(ops, kind, why):
    with pytest.raises(CF.EditError, match=why):
        CF.edit_form(CF.plan_form(_record(), purpose="fea"), ops, kind=kind)


# ---------------------------------------------------------------------------------------------- the Save, end to end
async def test_a_save_is_the_cards_next_revision_and_adds_nothing_to_the_chat(live):
    _plan_up()
    before = await live.card()
    said_before = [dict(m) for m in live.repo.row.messages]
    asked_before = list(live.asked)
    got = await _save(before, [{"op": "set", "key": "size.base", "value": 2},
                               {"op": "add_limit", "metric": "max_aspect_ratio", "value": 8}])
    card = got.card.model_dump(mode="json", by_alias=True)
    assert (card["id"], card["revision"]) == (before["id"], before["revision"] + 1)
    assert card["form"]["revision"] == card["revision"] and card["form"]["saved"]["size.base"] == 2
    assert card["form"]["saved"]["limit:max_aspect_ratio"] == 8 and card["can_approve"] is True
    # (no user bubble, no line, nothing started; Opus looks at the saved plan against the part, a turn nobody typed)
    assert live.repo.row.messages == said_before and live.jobs == []
    assert [a["kind"] for a in live.asked[len(asked_before):]] == [EC.CHECK_KIND]
    assert [c["said"] for c in CF.changes(str(SID))] == [["Base size: 2.5 mm → 2 mm",
                                                          "Added limit: Max aspect ratio ≤ 8"]]
    LiveCard.model_validate(card)
    assert await live.card() == got.card.model_dump(mode="json")


async def test_proceed_builds_the_latest_saved_revision_and_refuses_an_older_one(live):
    _plan_up()
    before = await live.card()
    await _save(before, [{"op": "set", "key": "size.base", "value": 2}])
    with pytest.raises(HTTPException) as old:
        await live.press(before["id"], before["revision"])
    assert old.value.status_code == 409 and old.value.detail["message"] == CP.OLD_CARD
    assert old.value.detail["card"]["revision"] == before["revision"] + 1 and live.jobs == []
    await live.press()
    assert len(live.jobs) == 1 and CR.front(str(SID))["revision"] == before["revision"] + 1


async def test_a_save_on_an_older_revision_or_with_values_that_cannot_work_is_refused_with_the_card(live):
    _plan_up()
    before = await live.card()
    await _save(before, [{"op": "set", "key": "size.base", "value": 2}])
    with pytest.raises(HTTPException) as old:
        await _save(before, [{"op": "set", "key": "size.base", "value": 3}])
    assert old.value.status_code == 409 and old.value.detail["message"] == CP.OLD_CARD
    now = await live.card()
    with pytest.raises(HTTPException) as bad:
        await _save(now, [{"op": "set", "key": "size.base", "value": -1},
                          {"op": "add_limit", "metric": "min_quality", "value": 3}])
    assert bad.value.status_code == 422 and bad.value.detail["message"] == CP.SAVE_ROWS
    assert [(r["id"], r["why"]) for r in bad.value.detail["rows"]] == [
        ("size.base", "Base size must be above 0."), ("limit:min_quality", "Min element shape must be at most 1.")]
    assert bad.value.detail["card"]["revision"] == now["revision"] and len(CF.changes(str(SID))) == 1


async def test_a_save_while_opus_is_answering_waits_for_its_answer(live, monkeypatch):
    _plan_up()
    monkeypatch.setattr(EC, "busy", lambda sid: True)
    before = await live.card()
    with pytest.raises(HTTPException) as no:
        await _save(before, [{"op": "set", "key": "size.base", "value": 2}])
    assert no.value.detail["message"] == CP.SAVE_WHILE_OPUS and CF.changes(str(SID)) == []


async def test_a_card_with_no_form_and_a_family_card_take_no_save(live):
    CR.put_up(str(SID), "version", "vp_1", CR.title("version", "Wing v1.2"), rows=[["Note", "Base"]])
    card = await live.card()
    assert card["form"] is None
    with pytest.raises(HTTPException) as no:
        await _save(card, [{"op": "set", "key": "size.base", "value": 2}])
    assert no.value.detail["message"] == "This card has nothing to change on it."
    await _family(live, 4.0)
    with pytest.raises(HTTPException) as fam:
        await _save(await live.card(), [{"op": "set", "key": "size.base", "value": 2}])
    assert "changed through Opus" in fam.value.detail["message"]


# ------------------------------------------------------------------------------------ its words follow its rows
async def test_opus_line_goes_with_a_save_and_the_record_of_the_press_says_what_was_built(live):
    """Seen on the site, 22 Dec: the card said "Quadratic tetrahedra, 3 mm body" over rows saying linear and 2.4 mm."""
    _plan_up()
    before = await live.card()
    assert before["rows"] == [["Plan", PLAN]] and PLAN in CR.said_to_opus(str(SID))
    await _save(before, [{"op": "set", "key": "size.base", "value": 2}, {"op": "set", "key": "elements.order", "value": 1}])
    assert (await live.card())["rows"] == []
    told = CR.said_to_opus(str(SID))
    assert PLAN not in told and "Base size: 2 mm" in told and "Linear" in told
    got = (await live.press()).model_dump(mode="json", by_alias=True)["card"]
    said = dict(got["rows"])
    assert got["state"] == "approved" and "Plan" not in said and said["Base size"] == "2 mm"
    assert "Linear" in said.values() and "2.5" not in str(said["Base size"]) and "base size 2 mm" in got["short"]
    # (a build is told the same rows, and that the user set these two)
    told = {a: (b, mine) for a, b, mine in CF.told_rows(CR.front(str(SID)), str(SID))}
    assert {a: b for a, (b, _mine) in told.items()} == said
    assert sorted(a for a, (_b, mine) in told.items() if mine) == ["Base size", "Order"]
    # (the page's answer and its next read are one record: the conversation keeps it once)
    now = await live.card()
    assert (now["rows"], now["short"]) == (got["rows"], got["short"])


async def test_an_unchanged_plan_keeps_opus_line_and_every_row_is_in_its_record(live):
    _plan_up()
    form = (await live.card())["form"]
    got = (await live.press()).model_dump(mode="json", by_alias=True)["card"]
    assert got["rows"][0] == ["Plan", PLAN] and got["short"] == PLAN
    said = {k for k, _v in got["rows"]}
    for r in (r for r in form["settings"] if r["value"] not in (None, "")):
        assert any(k.startswith(r["label"]) for k in said), r
    assert {x["label"] for x in form["limits"]} | {d["label"] for d in form.get("details") or []} <= said


async def test_a_started_card_is_never_said_to_have_changed(live, monkeypatch):
    _plan_up()
    card = await live.card()
    await live.press()
    for over, why in ((False, CP.STARTED_ASK), (True, CP.STARTED_CHANGE)):
        monkeypatch.setattr(CR, "can_change", lambda row, over=over: over)

        async def going(*_a):
            return False
        monkeypatch.setattr(CP, "_run_going", going)
        with pytest.raises(HTTPException) as no:
            await _save(card, [{"op": "set", "key": "size.base", "value": 2}])
        assert no.value.status_code == 409 and no.value.detail["message"] == why
    assert CF.changes(str(SID)) == [] and len(live.jobs) == 1


async def test_a_plan_made_again_with_nothing_different_is_the_same_revision(live):
    """The user's Save is taken by Opus's next turn, which puts the same plan up: the card on their screen still works."""
    s, _change = _saved([{"op": "set", "key": "size.base", "value": 2}])
    card = await live.card()
    CF.take(Record(s), str(SID))
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={}), time.time())
    now = await live.card()
    assert (now["id"], now["revision"]) == (card["id"], card["revision"])
    assert {**now["form"], "goal": None} == {**card["form"], "goal": None}
    await _save(card, [{"op": "set", "key": "size.base", "value": 3}])
    assert (await live.card())["revision"] == card["revision"] + 1


# ------------------------------------------------------------------------------------- into the record, and built
def _saved(ops: list) -> tuple[dict, dict]:
    s = _plan_up()
    card = CR.front(str(SID))
    got, _row_now, change, _why = CF.save(str(SID), card["id"], card["revision"], ops)
    assert got == CR.OK
    return s, change


def test_the_record_takes_each_save_once_as_commands_whose_source_is_the_card(live):
    s, change = _saved([
        {"op": "set", "key": "size.base", "value": 2}, {"op": "add_local_size", "where": ["F20"], "value": 0.4},
        {"op": "add_limit", "metric": "max_aspect_ratio", "value": 8},
        {"op": "tick_output", "format": "unv", "ticked": True}, {"op": "set", "key": "elements.order", "value": 1}])
    rec = Record(s)
    lines = CF.take(rec, str(SID))
    assert len(lines) == 1 and "THE USER SAVED THE CARD" in lines[0] and "refused" not in lines[0]
    eff = {(c["op"], str(c.get("where"))): c for c in CF.effective(s["controls"])}
    src = {"from": FROM_CARD, "change": change["id"]}
    assert eff[("size", "['all']")]["size_mm"] == 2 and eff[("size", "['all']")]["sources"]["size_mm"] == src
    assert eff[("size", "['F20']")]["size_mm"] == 0.4
    ql = eff[("quality_limits", "None")]
    assert ql["min_quality"] == 0.2 and ql["max_aspect_ratio"] == 8
    # (a field the card did not touch keeps its own source)
    assert ql["sources"]["min_quality"]["from"] == "user" and ql["sources"]["max_aspect_ratio"] == src
    assert eff[("exports", "None")]["formats"] == ["unv"] and eff[("elements", "None")]["order"] == 1
    assert eff[("elements", "None")]["kind"] == "tetrahedra"
    assert CF.take(rec, str(SID)) == []                             # (taken once)
    # PROCEED BUILDS THE SAVED VALUES: the record's form now is the saved card's
    after = CF.plan_form(s, purpose="fea")
    card = CR.front(str(SID))["form"]
    assert after["saved"] == card["saved"]


def test_opus_reads_what_was_saved_on_its_next_turn_only(live):
    s, _change = _saved([{"op": "set", "key": "size.base", "value": 2},
                         {"op": "add_limit", "metric": "max_aspect_ratio", "value": 8}])
    rec = Record(s)
    CF.take(rec, str(SID))
    words = card_saved.card_saved(rec)
    assert "THE USER SAVED THE CARD (nobody typed this" in words
    assert "Base size: 2.5 mm → 2 mm; Added limit: Max aspect ratio ≤ 8" in words
    assert card_saved.card_saved(rec) is None                       # (said once: the turn after has nothing)
    # (the build tells it in its own facts and keeps nothing for a later turn)
    s2, _c = _saved([{"op": "set", "key": "size.base", "value": 3}])
    rec2 = Record(s2)
    assert CF.take(rec2, str(SID), for_next_turn=False) and card_saved.card_saved(rec2) is None


def test_a_command_the_record_refuses_is_said_and_the_card_follows_the_record(live):
    s, _change = _saved([{"op": "add_local_size", "where": ["F77"], "value": 0.4}])
    card = CR.front(str(SID))
    assert _row(card["form"], "size.local", ["F77"]) is not None
    lines = CF.take(Record(s), str(SID))
    assert "refused some of it" in lines[0] and "F77" in lines[0]
    # (Opus's turn ends: its plan goes up from the record - the refused size is not on the card any more)
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={}), time.time())
    now = CR.front(str(SID))
    assert now["revision"] == card["revision"] + 1 and _row(now["form"], "size.local", ["F77"]) is None


def test_a_turn_that_began_before_a_save_never_puts_its_plan_over_it(live):
    s = _plan_up()
    card = CR.front(str(SID))
    CF.save(str(SID), card["id"], card["revision"], [{"op": "set", "key": "size.base", "value": 2}])
    saved = CR.front(str(SID))
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={"plan_given": True}), time.time())   # (it took nothing)
    assert CR.front(str(SID)) == saved


@pytest.mark.parametrize("pressed", ["starting", "started"])
def test_a_card_pressed_while_opus_turn_was_ending_gets_no_second_one_beside_it(live, pressed):
    """A satellite of 8.9 MB (23 Dec): the turn was still storing its record when Proceed was pressed, and put the same plan up
    again as a new card with a Proceed of its own."""
    began = time.time()
    s = _plan_up()
    card = CR.front(str(SID))
    assert CR.claim(str(SID), card["id"], card["revision"])[0] == CR.OK
    if pressed == "started":
        CR.started(str(SID), card["id"], {"job_id": "j1"})
    now = CR.front(str(SID))
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={"plan_given": True}), began)
    assert CR.front(str(SID)) == now
    # (the next turn's plan is a new card, as ever)
    CR.started(str(SID), card["id"], {"job_id": "j1"})
    EC._plan_card(str(SID), SimpleNamespace(s={**s, "card_plan": "1 mm everywhere"}, t={"plan_given": True}), time.time())
    assert CR.front(str(SID))["id"] != card["id"]


def test_a_card_pressed_while_its_rows_were_being_made_gets_no_second_one_either(live, monkeypatch):
    """The same satellite: the press fell between the look at the card and the writing of it."""
    began = time.time()
    s = _plan_up()
    card, rows = CR.front(str(SID)), CF.plan_form

    def pressed_meanwhile(*a, **k):
        assert CR.claim(str(SID), card["id"], card["revision"])[0] == CR.OK
        return rows(*a, **k)
    monkeypatch.setattr(CF, "plan_form", pressed_meanwhile)
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={"plan_given": True}), began)
    now = CR.front(str(SID))
    assert (now["id"], now["state"]) == (card["id"], CR.STARTING)


def test_opus_cannot_write_a_card_source_of_its_own():
    assert check_source({"from": FROM_CARD, "change": "cs_made_up"}, said=[], looks=set()) != ""
    assert check_source({"from": FROM_CARD, "change": "cs_1"}, said=[], looks=set(), cards={"cs_1"}) == ""


def test_the_build_takes_the_saves_before_it_builds_and_a_talk_turn_before_opus_reads():
    from meshpipeline.engines import fea_engineer as FE
    src = inspect.getsource(FE)
    assert src.index("CF.take(session, sid, renamed={**renamed, **no_place}, for_next_turn=False)") < src.index(
        "build_turn_input(words, facts")
    talk = inspect.getsource(EC._talk)
    assert talk.index("CF.take") < talk.index("session.talk(")
    # (no path hands a Save to Opus as a turn of its own)
    assert "ask(" not in inspect.getsource(CP.save_card) and "ask(" not in inspect.getsource(CF)


def test_what_a_solid_alone_takes_leaves_the_card_with_it_and_comes_back_with_it():
    """Mesh as changed on the card: the rows and closed lines a thin sheet does nothing with are named and set aside, the
    rest of the card stands, and a solid again has them all."""
    s = {"engine": "gmsh", "goal": "fea", "controls": [
        {"id": "C1", "op": "size", "where": ["all"], "size_mm": 4.0}, {"id": "C2", "op": "small_features", "merge": True},
        {"id": "C3", "op": "group", "name": "grip", "faces": ["F1"]},
        {"id": "C4", "op": "auto_refinement", "on": True, "where": ["all"], "elements_through_thickness": 4}]}
    solid = CF.plan_form(s, purpose="fea")

    def seen(form):
        return {r["key"] for r in form["settings"]}, {d["id"] for d in form["details"]}
    assert "refinement.through_thickness" in seen(solid)[0] and seen(solid)[1] == {"small_features", "group"}
    row = next(r for r in solid["settings"] if r["key"] == "mesh_as")
    sheet = CF.edit_form(solid, [{"op": "set", "key": "mesh_as", "where": row["where"], "value": "thin_sheet"}], kind="plan")[0]
    rows, lines = seen(sheet)
    assert not {"refinement.through_thickness", "volume_mesher"} & rows and lines == {"group"}
    assert "Tiny features" in sheet["left_out"] and next(r["value"] for r in sheet["settings"] if r["key"] == "size.base") == 4.0
    row = next(r for r in sheet["settings"] if r["key"] == "mesh_as")
    back = CF.edit_form(sheet, [{"op": "set", "key": "mesh_as", "where": row["where"], "value": "solid"}], kind="plan")[0]
    assert seen(back) == seen(solid) and back["left_out"] == solid["left_out"]
