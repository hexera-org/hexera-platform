# Responsibility: Verify that a card an older version kept still opens, saves and starts (22 Dec: every external project from
#   before the far field's "Below" row went answered 500): its rows are today's with the values that still mean something,
#   what nothing takes now is said on it, one that cannot be read asks for a new plan, and no stored key, value or shape
#   makes a read of the card, a Save, a press or Opus's own reading of it raise.
# Boundaries: real: the card's record and routes, the form, the press and the approval record, over the harness of
#   test_plan_is_the_card (a tube made here). tests/fixtures/older_cards.json: cards the code of older versions wrote
#   itself (the first with a form, and those before #648, #650 and #652), every kind and state.
# ruff: noqa: F811 - the fixtures are imported from the harness
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from meshpipeline.application import card_form as CF
from meshpipeline.application import card_older as OLDER
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.contracts.workspace import LiveCard

from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import (  # noqa: F401
    AROUND,
    FAR,
    STRESS,
    THROUGH,
    _facts,
    _plan,
    _sets,
    around,
    chat,
    lies,
    reply,
    stress,
    through,
    tube,
)
from .test_study_lead_proceed_route import SID, route  # noqa: F401

WRITTEN = json.loads((Path(__file__).parents[2] / "fixtures" / "older_cards.json").read_text(encoding="utf-8"))
HOW_IT_LIES = [{"op": "set", "key": "part.up", "value": "+y"}, {"op": "set", "key": "ground", "value": False}]
SAY = {"external": (AROUND, around), "internal": (THROUGH, through), "fea": (STRESS, stress)}


def _r(stage, key, label, value, unit="", **more):
    return {"stage": stage, "key": key, "label": label, "value": value, "unit": unit, "editable": True, "id": key, **more}


def _far(top=600, bottom=600, unit="mm"):
    return [_r("Far field", f"domain.{k}", label, v, unit, range={"gt": 0}) for k, label, v in (
        ("upstream", "Ahead", 600), ("downstream", "Behind", 1500), ("sides", "Sides", 500), ("top", "Above", top),
        ("bottom", "Below", bottom)) if v is not None]


def _old(kind: str, *rows, **form) -> dict:
    """A plan's form as the versions before 22 Dec kept it: no rows set aside, no order, each row with its id."""
    fea = kind == "fea"
    settings = [_r("Mesher", "mesher", "Mesher", "gmsh" if fea else "bodyfit", allowed=[
        {"value": "gmsh" if fea else "bodyfit", "label": "x"}]), _r("Sizes", "size.base", "Base size", 3, "mm"),
        *([_r("Elements", "elements.order", "Order", 2, allowed=[{"value": 2, "label": "Quadratic"}])] if fea else []),
        *([_r("Flow", "flow.direction", "Direction", "+z", allowed=[{"value": "+z", "label": "+z"}])]
          if kind == "external" else []), *rows]
    got = {"version": 1, "goal": {"analysis": "fea" if fea else "cfd", "text": "Hexahedra.", **({} if fea else {"flow": kind})},
           "settings": settings, "limits": [], "limit_choices": [], "add_local_size": False, "variables": [],
           "outputs": [{"format": "inp" if fea else "export_openfoam_case", "label": "x", "ticked": True, "editable": not fea,
                        "id": "output:x"}], **form}
    return {**got, "saved": {r["id"]: r.get("value") for r in settings if isinstance(r, dict) and "id" in r}}


@pytest.fixture
def older(chat):
    """older(kind, form): this part's waiting card is that older one."""
    async def put(kind, form, **row):
        words, rounds = SAY[kind]
        chat.check(_facts("internal" if kind == "internal" else "external"))
        # (round a part, the Opus of then set no up, direction, ground or far field, and its plan was taken as it was)
        plan = _plan("Hexahedra round the tube.")
        await chat.say(words, *([_sets("external_cfd", words), plan, plan] if kind == "external" else rounds()))
        now = CR.front(str(SID))
        kept = {k: v for k, v in now.items() if k != "part"}        # (the part was not kept on the card)
        assert CR._write(str(SID), {**kept, "form": form, **row})
        return chat
    return put


def _rows(card):
    return {r["key"]: r for r in card["form"]["settings"]}


@pytest.mark.parametrize(("kind", "rows"), [
    ("external", _far()), ("external", _far(unit="body lengths")), ("internal", []), ("fea", [])])
async def test_an_older_card_opens_with_today_s_rows_and_is_saved_and_started(older, kind, rows):
    form = _old(kind, *rows)
    it = await older(kind, form)
    card = await it.card()
    got = _rows(card)
    # (round a part, no card kept which way is up and whether it stands on the ground: they are open, never guessed)
    open_ = CARD.SET_FLOW_HERE.format(rows="Up and On the ground") if kind == "external" else ""
    assert card["missing"] == open_ and card["can_approve"] == (not open_) and not card["form"]["left_out"]
    assert got["size.base"]["value"] == 3 and got["mesher"]["value"] == ("gmsh" if kind == "fea" else "bodyfit")
    if kind == "external":
        assert "domain.bottom" not in got and got["domain.top"]["label"] == CF.ABOVE_AND_BELOW
        assert (got["domain.top"]["value"], got["domain.top"]["unit"]) == (600, rows[0]["unit"])
        assert got["domain.sides"]["value"] == 500 and got["flow.direction"]["value"] == "+z"
    saved = await it.save([{"op": "set", "key": "size.base", "value": 4}, *(HOW_IT_LIES if open_ else [])])
    assert _rows(saved.card.model_dump(mode="json"))["size.base"]["value"] == 4
    run = await it.press()
    assert run["input_kind"] and CR.front(str(SID))["state"] == CR.APPROVED
    assert LiveCard.model_validate(await it.card()).state == "approved"


@pytest.mark.parametrize("direction", ["+x", None], ids=["a direction of the old rules", "no direction"])
async def test_opus_sets_on_its_next_message_what_an_older_card_leaves_open_and_the_plan_starts(older, direction):
    """A project kept from before 23 Dec, round a part: the stored check says a way up, a direction and a far field read off
    the shape, or none. None of them counts; the card opens and says what is open, and the user's next message is enough."""
    form = _old("external")
    form["settings"] = [r for r in form["settings"] if r["key"] != "flow.direction"]
    it = await older("external", form)
    facts = _facts("external")
    it.check(facts)
    from meshpipeline.application import geometry_check as GC
    check = GC.read_check(str(SID))
    check["proposal"].update(flow_axis=direction, up_axis="+z" if direction else None, grounded=bool(direction),
                             requested_extents={"upstream": 5, "downstream": 10, "lateral": 5, "vertical": 5} if direction else {})
    GC._store_json(GC.check_object_key(str(SID), "scout.json"), check)
    card = await it.card()
    assert not card["can_approve"] and card["missing"] == CARD.SET_FLOW_HERE.format(rows="Up, Direction, On the ground and Far field")
    got = _rows(card)
    assert not got["flow.direction"]["value"] and got["domain.upstream"]["value"] is None and got["domain.upstream"]["asks"]
    await it.say("Go on with it.", lies("+x", "+y"), _plan("As before."))
    card = await it.card()
    got = _rows(card)
    assert card["can_approve"] and not card["missing"]
    assert (got["flow.direction"]["value"], got["part.up"]["value"], got["ground"]["value"]) == ("+x", "+y", False)
    assert got["domain.downstream"]["value"] == FAR["downstream"]
    await it.press()


@pytest.mark.parametrize(("top", "bottom", "shown", "said"), [
    (600, 900, 600, "Below 900 mm"), (None, 900, 900, ""), (600, None, 600, ""), (600, "wide", 600, "Below wide mm")])
async def test_the_far_field_s_two_distances_are_one_and_the_card_shows_the_one_that_is_built(older, top, bottom, shown, said):
    """Both meshers reach the same distance up and down and take the one above when they differ: that one is on the card,
    and the other is said, never dropped unsaid - also after a Save, which keeps the card as today's."""
    it = await older("external", _old("external", *_far(top, bottom)))
    for _ in range(2):
        card = await it.card()
        assert _rows(card)["domain.top"]["value"] == shown
        assert card["form"]["left_out"] == (CF.NOT_USED_NOW.format(what=said) if said else "")
        await it.save([{"op": "set", "key": "domain.sides", "value": 700}])
    assert _rows(await it.card())["domain.sides"]["value"] == 700


@pytest.mark.parametrize("name", WRITTEN)
async def test_every_card_an_older_version_wrote_opens_and_a_plan_that_waits_is_saved(chat, name):
    was = WRITTEN[name]
    flow = "internal" if "internal" in name else "external"
    words, rounds = SAY["fea" if "-fea-" in name else flow]
    chat.check(_facts(flow))
    await chat.say(words, *rounds())
    assert CR._write(str(SID), was)
    card = await chat.card()
    if was["state"] == CR.WITHDRAWN:
        assert card is None
        return
    assert card["kind"] == was["kind"] and card["state"] == ("approved" if was["state"] == CR.APPROVED else "waiting")
    assert card["missing"] != CP.OLDER_PLAN and bool(card["form"]) == bool(was["form"])
    if was["kind"] != "plan" or was["state"] != CR.WAITING:
        return
    now, then = _rows(card), {r["key"]: r for r in was["form"]["settings"]}
    # (thin sheet was a mesher of its own once: it is what the part is meshed as now)
    mesher, kind = OLDER.MESHERS_WERE.get(then["mesher"]["value"], (then["mesher"]["value"], None))
    assert now["mesher"]["value"] == mesher and (kind is None or now["mesh_as"]["value"] == kind)
    for key in ("size.base", "domain.upstream", "domain.top", "elements.order"):
        if key in now and key in then:
            assert (now[key]["value"], now[key]["unit"]) == (then[key]["value"], then[key]["unit"])
    if "size.base" in now:
        got = await chat.save([{"op": "set", "key": "size.base", "value": 3.5}])
        assert _rows(got.card.model_dump(mode="json"))["size.base"]["value"] == 3.5


@pytest.mark.parametrize("kind", SAY)
async def test_an_older_plan_card_that_was_taken_back_stays_away(older, kind):
    """A card taken back was not shown before, and does not come back with a Proceed button (a project of 22 Dec)."""
    it = await older(kind, _old(kind, *(_far() if kind == "external" else [])), state=CR.WITHDRAWN)
    was = CR.front(str(SID))
    assert await it.card() is None
    with pytest.raises(HTTPException):        # (a page that still draws it)
        await it.live.press(was["id"], was["revision"])
    assert not it.live.jobs and CR.front(str(SID))["state"] == CR.WITHDRAWN and CR.said_to_opus(str(SID)) == ""


async def test_a_plan_whose_card_was_kept_without_all_its_commands_shows_them_once_and_they_are_built(chat, tmp_path):
    # (the run was given them all the same: a fine zone and a named face were in it and not on the card)
    from meshpipeline.engineer import record as REC
    chat.check(_facts("external"))
    mm = {k: {"from": "derived", "how": "the base size, 3 mm"} for k in ("near_mm", "far_mm", "over_mm")}
    await chat.say(STRESS, _sets("fea", STRESS), reply(
        ("set_group", {"name": "rim", "faces": ["F1"]}),
        ("set_graded_size", {"from": ["F1"], "near_mm": 0.5, "far_mm": 3.0, "over_mm": 10.0, "sources": mm})),
        _plan("Fine at the rim."))
    assert REC.save(tmp_path / "chat", str(SID))         # (as run_talk does after the turn)
    now = CR.front(str(SID))
    assert {"graded_size", "group"} <= {d["id"] for d in now["form"]["details"]}, "today's card has them"
    old = {k: v for k, v in now["form"].items() if k not in ("commands", "about", "details")}
    assert CR._write(str(SID), {**now, "form": old})
    card = await chat.card()
    assert CR.front(str(SID))["form"]["details"] == now["form"]["details"] and card["revision"] == now["revision"] + 1
    assert (await chat.card())["revision"] == card["revision"], "taken once"
    reach = next(r for d in card["form"]["details"] for i in d["items"] for r in i["rows"] if r["label"] == "Reach")
    await chat.save([{"op": "set_detail", "id": reach["id"], "value": 7}])
    assert next(c for c in CR.front(str(SID))["form"]["commands"] if c["op"] == "graded_size")["over_mm"] == 7
    await chat.press()


async def test_what_nothing_takes_now_is_said_and_the_rest_carried_over(older):
    form = _old("external", *_far(), _r("Sizes", "wake.length", "Wake", 40, "mm"),
                {"key": "layers.count", "value": "12", "where": "all"}, {"key": "size.local", "value": 0.5, "unit": "cm", "where": ["F1"]},
                {"key": "growth", "value": "fast"}, {"key": "size.local", "value": 2, "unit": "furlongs", "where": ["F2"]},
                limits=[{"metric": "max_non_ortho", "value": 65}, {"metric": "max_warp", "label": "Max warp", "value": 7},
                        {"metric": "elements"}],
                outputs=[{"format": "export_ensight", "ticked": False}, {"format": "export_tecplot", "ticked": True}],
                add_local_size="yes", places=None, colour="blue")
    it = await older("external", form)
    card = await it.card()
    got = _rows(card)
    assert got["layers.count"]["value"] == 12 and got["layers.count"]["where"] == ["all"]
    local = [r for r in card["form"]["settings"] if r["key"] == "size.local"]
    assert [(r["value"], r["unit"], r["where"]) for r in local] == [(5, "mm", ["F1"])]
    assert [(lim["metric"], lim["value"]) for lim in card["form"]["limits"]] == [("max_non_ortho", 65)]
    files = {o["format"]: o["ticked"] for o in card["form"]["outputs"]}
    assert files["export_ensight"] is False and files["export_openfoam_case"] is True and "export_tecplot" not in files
    for words in ("Wake 40 mm", "Growth fast", "Max warp 7"):
        assert words in card["form"]["left_out"]
    await it.save(HOW_IT_LIES)
    assert (await it.card())["can_approve"] and "Wake" not in CR.said_to_opus(str(SID)).split("Its form")[-1].split("left")[0]
    await it.press()


@pytest.mark.parametrize("form", [
    _old("external", _r("Mesher", "mesher", "Mesher", "tgrid")) | {"settings": [_r("Mesher", "mesher", "Mesher", "tgrid")]},
    _old("external") | {"settings": [_r("Mesher", "mesher", "Mesher", "vmtk")]},
    {"settings": "none"}, ["a", "list"], "words", {"version": 9}], ids=["a_mesher_gone", "a_mesher_of_another_flow", "no_rows", "a_list", "words", "other"])
async def test_a_plan_that_cannot_be_read_asks_for_a_new_one_which_replaces_it(older, form):
    it = await older("external", form)
    card = await it.card()
    assert card["state"] == "waiting" and not card["can_approve"] and card["missing"] == CP.OLDER_PLAN and card["form"] is None
    with pytest.raises(HTTPException) as no:
        await it.live.press()
    assert no.value.detail["message"] == CP.OLDER_PLAN and not it.live.jobs
    assert "make the plan again" in CR.said_to_opus(str(SID))
    # the very same plan told again is taken: it is not "nothing changed"
    words, rounds = SAY["external"]
    await it.say(words, *rounds())
    card = await it.card()
    assert card["can_approve"] and card["form"]["settings"] and "make the plan again" not in CR.said_to_opus(str(SID))
    await it.press()


#: what a stored value may turn out to be
JUNK = [None, "", "x", -1, 0, 1e400, True, [], ["a"], {}, {"a": 1}]


def _spoiled(node, at=()):
    """Every way one value of a stored card is missing or is something else: (where, the card)."""
    for key in (list(node) if isinstance(node, dict) else range(len(node))):
        yield (*at, key), None
        if isinstance(node[key], dict | list) and node[key]:
            yield from _spoiled(node[key], (*at, key))


async def test_no_stored_value_missing_or_of_another_shape_makes_the_card_raise(chat):
    """Each value of a today's card and of an older one in turn taken away, and in turn every kind of junk: the card is
    read, drawn in the page's contract and told to Opus; it is a card, or none."""
    chat.check(_facts("external"))
    await chat.say(AROUND, *around())
    now = CR.front(str(SID))
    n = 0
    for row in ({**now, "form": _old("external", *_far(600, 900), _r("Layers", "layers.count", "Layers", 9, where=["all"],
                                                                 place="Whole part"), limits=[{
                                                                     "metric": "max_non_ortho", "label": "x", "op": "<=",
                                                                     "value": 60, "unit": "", "removable": True}])}, now):
        for path, _ in list(_spoiled(row)):
            for junk in ("gone", *JUNK):
                bad = copy.deepcopy(row)
                at = bad
                for k in path[:-1]:
                    at = at[k]
                if junk == "gone":
                    del at[path[-1]]
                else:
                    at[path[-1]] = junk
                assert CR._write(str(SID), bad)
                got = CR.front(str(SID))
                n += 1
                if got is None:
                    continue
                form = got.get("form")
                if form:
                    live_rows = CARD.live_rows(chat.row, form, got.get("part") or {})
                    got = {**got, "form": CF.with_live(form, live_rows)}
                shown = CR.shown(got)
                if shown is not None:
                    LiveCard.model_validate(shown)
                CR.said_to_opus(str(SID))
    assert n > 1000


def _forms():
    ctl = [{"op": "size", "where": ["all"], "size_mm": 3}, {"op": "size", "where": ["F1", "F2"], "size_mm": 1.5},
           {"op": "growth", "rate": 1.2}, {"op": "auto_refinement", "on": True, "points_per_circle": 24},
           {"op": "layers", "where": ["all"], "count": 5, "first_mm": 0.1, "growth": 1.2},
           {"op": "flow", "direction": "-x"}, {"op": "ground", "on": True, "up": "+z"},
           {"op": "domain", "upstream": 3, "top": 4, "unit": "lengths"}, {"op": "quality_limits", "max_non_ortho": 65},
           {"op": "count_target", "elements": 100000}, {"op": "exports", "leave_out": ["export_ensight"]},
           {"op": "group", "name": "rims", "faces": ["F1", "F2"]}, {"op": "elements", "kind": "hexahedra"}]
    for purpose, flow in (("fea", ""), ("cfd", "external"), ("cfd", "internal")):
        for engine in (o["value"] for o in CF.options("mesher", purpose, flow)):
            yield f"{engine}-{flow or purpose}", CF.plan_form({"engine": engine, "controls": ctl, "card_plan": "A plan."},
                                                              purpose=purpose, flow=flow)


@pytest.mark.parametrize("form", [pytest.param(f, id=i) for i, f in _forms()])
def test_today_s_card_comes_out_as_it_went_in(form):
    assert OLDER.form(copy.deepcopy(form), "plan") == form
    row = {"id": "c_1", "revision": 3, "kind": "plan", "ref": None, "title": "Single mesh", "rows": [["Element", "Hexahedra"]],
           "finger": "f", "state": CR.WAITING, "at": 12.5, "turn": "k", "data": {}, "form": form, "part": {"analysis": "fea"},
           "repair": {"choice": "direct", "why": "", "by": ""}, "last_plan": "p"}
    assert OLDER.card(copy.deepcopy(row)) == row


def test_a_study_s_and_a_family_s_form_too():
    study = CF.study_form({"name": "Base size", "aim": {"field": "cells", "better": "low"}, "limits": [
        {"field": "worst_shape", "op": ">=", "value": 0.2}], "vary": [{"field": "size_mm", "from": 1, "to": 3}]})
    family = CF.family_form({"name": "Bracket", "plan": [{"scale": 1.4}, {"scale": 1.0}, {"scale": 0.7}], "size_mm": 4})
    of = {"s": {"engine": "bodyfit"}, "purpose": "cfd", "facts": None, "flow": "external"}
    builds = [{"commands": [{"op": "size", "where": ["all"], "size_mm": n}, {"op": "flow", "direction": "+y"}]} for n in (1, 3)]
    said = CF.study_form({"name": "Base size", "vary": [{"field": "size_mm", "from": 1, "to": 3}]}, points=builds, of=of)
    assert said["settings"] and said["details"] and said["varies"]
    assert OLDER.form({**said, "settings": [*said["settings"], {"key": "x"}]}, "study") == said, "a row nothing reads took the card"
    for kind, form in (("study", study), ("family", family), ("study", said)):
        assert form["variables"] and OLDER.form(copy.deepcopy(form), kind) == form
    broken = {**study, "variables": [{"name": "size_mm"}, "x"], "limits": [{"metric": "y", "op": "about", "value": 1}], "goal": 3}
    assert OLDER.form(broken, "study")["variables"] == []


@pytest.mark.parametrize("op", [
    {"op": "set", "key": "domain.bottom", "value": 900, "unit": "mm"}, {"op": "set", "key": "wake.length", "value": 4},
    {"op": "add_limit", "metric": "max_warp", "value": 7}, {"op": "remove_limit", "metric": "max_warp"}])
def test_a_save_kept_from_an_older_card_is_taken_without_a_row_there_is_no_more(op):
    far = {"op": "domain", "top": 600, "unit": "mm"}
    assert CF.actions({"controls": [far]}, op, "cs_1") == []
    if op.get("key") == "domain.bottom":
        (act, got), = CF.actions({"controls": []}, op, "cs_1")
        assert act == "add" and got["top"] == 900 and "bottom" not in got
