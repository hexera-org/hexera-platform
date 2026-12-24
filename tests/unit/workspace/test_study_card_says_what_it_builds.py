# Responsibility: Verify that A STUDY'S OR FAMILY'S CARD SAYS WHAT ITS BUILDS USE, AND WHAT THE USER SET HOLDS IN THEM (22
#   Dec: +y saved on the card, and a family round the part planned along +z with nothing on its card to show it): what the
#   user set and Opus leaves out goes to every build and Opus is told; what every mesh has is one closed line, what each has
#   of its own another; and every kind of command there is, on every mesher, is said there.
# Boundaries: the conversation, the tools, the record and the card are the real ones (the `chat` harness of
#   test_plan_is_the_card.py plays the model's rounds); no worker builds here.
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from tests.unit.engineer.recorded import reply

from meshpipeline.application import card_builds as CB
from meshpipeline.application import card_form as CF
from meshpipeline.application import study_lead as LEAD
from meshpipeline.application import version_service as VS
from meshpipeline.contracts.workspace import CardForm, LiveCard
from meshpipeline.engineer import controls as CTL

from .test_every_command_on_the_card import FACTS, MESHERS, OPS, filled
from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import AROUND, _facts, around, chat, tube  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401


def size(mm, *where):
    return {"op": "size", "where": list(where) or ["all"], "size_mm": mm}


FAMILY = {"ratio": 1.4, "cells": 200_000, "name": "Tube", "commands": [size(10), {"op": "growth", "rate": 1.2}]}
STUDY = {"name": "Base size", "aim": {"field": "cells", "better": "low"}, "limits": [], "vary": [{"field": "base_size_mm", "from": 8, "to": 12}],
         "plan": "a map of 2", "budget": 4, "card_numbers": ["cells"],
         "points": [{"commands": [size(8), {"op": "growth", "rate": 1.2}]}, {"commands": [size(12), {"op": "growth", "rate": 1.2}]}]}


def lines(card):
    LiveCard.model_validate(card)
    return {d["id"]: d for d in card["form"]["details"]}


def said(line, n=0):
    return {r["label"]: r["value"] for r in line["items"][n]["rows"]}


def briefs(kind, card):
    if kind == "study":
        return [b["commands"] for b in LEAD.study_meta(card["ref"])["first_round"]]
    return None


@pytest.mark.parametrize("kind", ["study", "family"])
async def test_what_the_user_saved_holds_in_every_build_and_is_on_the_card(chat, kind):  # noqa: F811
    chat.check(_facts("internal"))
    await chat.say(AROUND, *around())
    saved = await chat.save([{"op": "set", "key": "flow.direction", "value": "+y"},
                             {"op": "set", "key": "part.reference", "value": 60.0},
                             {"op": "set", "key": "domain.upstream", "value": 7}])
    assert saved.card.revision == 2, saved
    # Opus plans the builds and says no direction and no far field in their commands
    await chat.say("now several of them", reply((f"propose_{kind}", copy.deepcopy(STUDY if kind == "study" else FAMILY))),
                   reply(("reply", {"message": "They are on the card."})))
    card = await chat.card()
    assert card["kind"] == kind and card["can_approve"], card
    every = said(lines(card)["every"])
    assert (every["Direction"], every["Ahead"], every["Reference length"]) == ("+y", 7, 60.0), every
    assert not any(r["editable"] for d in card["form"]["details"] for i in d["items"] for r in i["rows"])
    assert card["form"]["settings"] == [], "the card is not short: what every mesh has is under its line"
    # what is given to the workers says it too
    if kind == "study":
        given = briefs(kind, card)
    else:
        pay = (await VS._family_of(str(SID), card["ref"]))["payload"]
        given = [VS._family_brief(pay, m, float(m["scale"]), int(m["cells"]))["commands"] for m in pay["plan"]]
    assert len(given) == {"study": 2, "family": 3}[kind]
    for commands in given:
        now = {c["op"]: c for c in CTL.in_force(commands)}
        assert now["flow"]["direction"] == "+y" and now["domain"]["upstream"] == 7, commands
    # and each mesh's own size is under the other line
    each = lines(card)["each"]
    assert [i["place"] for i in each["items"]] == (["Mesh 1", "Mesh 2"] if kind == "study" else ["Coarse", "Medium", "Fine"])
    assert [said(each, n)["Size on the body"] for n in range(len(each["items"]))] == ([8, 12] if kind == "study" else [14, 10, pytest.approx(10 / 1.4)])


async def test_opus_is_told_what_was_kept_and_its_own_word_on_the_same_thing_stands(chat):  # noqa: F811
    chat.check(_facts("internal"))
    await chat.say(AROUND, *around())
    await chat.save([{"op": "set", "key": "flow.direction", "value": "+y"}, {"op": "set", "key": "ground", "value": True}])
    mine = {**FAMILY, "commands": [*FAMILY["commands"], {"op": "flow", "direction": "-x"}]}
    await chat.say("the family along minus x", reply(("propose_family", mine)), reply(("reply", {"message": "On the card."})))
    told = json.dumps(chat.model.last.asked if hasattr(chat.model.last, "asked") else chat.model.last.__dict__, default=str)
    assert "kept_from_the_user" in told and "remove_commands" in told
    every = said(lines(await chat.card())["every"])
    assert every["Direction"] == "-x" and every["On the ground"] is True, every


def test_what_is_kept_is_the_users_and_only_what_the_builds_leave_out():
    user, card = {"from": "user", "quote": "2 mm"}, {"from": "card", "change": "S1"}
    plan = [{"id": "C1", "op": "group", "name": "grip", "faces": ["F1", "F2"]}, {"id": "C2", "op": "group", "name": "base", "faces": ["F3"]},
            {"id": "C3", **size(4), "sources": {"size_mm": user}}, {"id": "C4", **size(2, "grip"), "sources": {"size_mm": user}},
            {"id": "C5", "op": "growth", "rate": 1.3, "sources": {"rate": {"from": "derived", "how": "x"}}},
            {"id": "C6", "op": "layers", "where": ["F3"], "count": 5, "sources": {"count": card}}]
    got, kept = CTL.with_the_users(plan, [{"op": "count_target", "elements": 9000}])
    assert [c.get("id") for c in kept] == ["C4", "C6"], "Opus's own growth, or a base size beside a count, was kept"
    assert [c.get("id") for c in got] == ["C1", "C4", "C6", None], "the group the size names did not come with it"
    assert CTL.with_the_users(plan, [size(9), size(1, "grip"), {"op": "layers", "where": ["F3"], "count": 2}])[1] == []
    got, kept = CTL.with_the_users(plan, [{"op": "growth", "rate": 1.1}])
    assert [c.get("id") for c in kept] == ["C3", "C4", "C6"]
    assert CTL.with_the_users(None, [size(3)]) == ([size(3)], [])


def test_a_build_that_reworks_a_mesh_keeps_that_meshs_own():
    from meshpipeline.engineer.ws_tools import _commands as CMD
    plan = SimpleNamespace(s={"controls": [{"id": "C1", **size(4), "sources": {"size_mm": {"from": "user"}}}]})
    rework = [{"op": "rework", "tool": "smooth_sizes", "where": ["F1"], "base": "#3"}]
    assert CMD.for_builds(plan, [rework]) == ([rework], {})
    lists, told = CMD.for_builds(plan, [rework, [{"op": "growth", "rate": 1.2}]])
    assert lists[0] == rework and lists[1][0]["id"] == "C1" and [c["id"] for c in told[CMD.KEPT]["commands"]] == ["C1"]


@pytest.mark.parametrize("mesher", MESHERS, ids=lambda m: f"{m[0]}-{m[2] or 'fea'}")
@pytest.mark.parametrize("op", OPS)
def test_every_kind_of_command_is_said_in_all_or_in_each(mesher, op):
    engine, purpose, flow = mesher
    of = {"s": {"engine": engine, "controls": []}, "purpose": purpose, "facts": FACTS, "flow": flow}
    # (each says something the mesher does not do by itself: a part is a solid of quadratic tetrahedra, a flow is 3D)
    said_ = {**filled(op), **({"mesh_as": {"as": "thin_sheet" if purpose == "fea" else "flow_2d"},
                               "elements": {"order": 1 if purpose == "fea" else 2}}.get(op) or {})}
    empty = CF.finish({"version": 1, "goal": {"text": "x"}, "settings": [], "limits": [], "limit_choices": [], "add_local_size": False,
                       "variables": [], "outputs": []})
    plan = CF.plan_form({"engine": engine, "controls": [said_]}, purpose=purpose, facts=FACTS, flow=flow)
    bare = CF.plan_form({"engine": engine, "controls": []}, purpose=purpose, facts=FACTS, flow=flow)

    def rows(form):
        items = [i for d in form["details"] for i in d["items"]]
        return {(r["id"], str(r["value"])) for r in [*form["settings"], *(r for i in items for r in i["rows"])]
                if r["value"] not in (None, "")} | {(x["id"], str(x["value"])) for x in form["limits"]} | {
                    (i["id"], i["place"]) for i in items if not any(r["value"] not in (None, "") for r in i["rows"])}
    new = rows(plan) - rows(bare)
    assert new or plan["left_out"] or op == "exports", "the plan's own card does not say it"
    # the same in every mesh; then in one of two only
    both = CB.with_builds(empty, [("A", [said_]), ("B", [said_])], of)
    page = CB.page(both, [])
    CardForm.model_validate(CF.page_form(page))
    assert "each" not in {d["id"] for d in page["details"]}, "nothing differs"
    assert new <= rows(both), "a command every mesh has is not on the card"
    assert both.get("left_out", "") == plan["left_out"]
    one = CB.page(CB.with_builds(empty, [("A", [said_]), ("B", [])], of), [])
    CardForm.model_validate(CF.page_form(one))
    each = [r for d in one["details"] if d["id"] == "each" for i in d["items"] if i["place"] == "A" for r in i["rows"]]
    got = {r["id"].removeprefix("each.0.") for r in each}
    assert {i for i, _v in new} <= got, "what one mesh has of its own is not on the card"


def test_a_default_is_not_said_where_the_meshes_differ():
    of = {"s": {"engine": "bodyfit", "controls": []}, "purpose": "cfd", "facts": FACTS, "flow": "external"}
    form = CF.study_form({"name": "Far field", "vary": [{"field": "upstream", "from": 5, "to": 9}]}, of=of, points=[
        {"commands": [size(9), {"op": "domain", "unit": "lengths", "upstream": n}]} for n in (5, 9)])
    live_ = [CF._setting("domain.upstream", 10, editable=True, unit="body lengths"), CF._setting("domain.sides", 10, editable=True, unit="body lengths")]
    page = CB.page(form, live_)
    line = {d["id"]: d for d in page["details"]}
    assert "Ahead" not in said(line["every"]) and said(line["every"])["Sides"] == 10
    assert [said(line["each"], n)["Ahead"] for n in (0, 1)] == [5, 9]


def test_a_study_proposed_before_this_is_drawn_as_it_was():
    form = CF.study_form({"name": "Base size", "vary": [{"field": "base_size_mm", "from": 3, "to": 6}]})
    assert form["settings"] == [] and not form.get("details") and CB.page(form, []) == form
