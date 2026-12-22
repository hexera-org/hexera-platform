# Responsibility: Verify that EVERY COMMAND A PLAN HOLDS IS ON ITS CARD (22 Dec: contact pairs and fine zones were in a run
#   and not on the card, and only the card counts): for every kind of command the engineer has a tool for, on every mesher,
#   each thing it sets is a row, a limit, a file or a line of the card, or is named as not used by that mesher; a change
#   of any such row is what the next run is given; how parts are joined is said, pair by pair, with no command too; and
#   the plan's own sentence is not shown beside a choice changed after it was written.
# Boundaries: the commands are made from the tools' own schemas (engineer/tools.COMMAND_TOOLS), so a new one is held to this
#   the day it is added; the record's checks are the real Checker's. Which mesher carries out which line is held against
#   the routes' own code in tests/unit/engineer/test_settable_is_what_the_routes_do.py.
from __future__ import annotations

import copy
import itertools

import pytest

from meshpipeline.application import card_details as CD
from meshpipeline.application import card_form as CF
from meshpipeline.contracts.workspace import CardForm
from meshpipeline.engineer import catalog as CAT
from meshpipeline.engineer import controls as CTL
from meshpipeline.engineer import settable as ST
from meshpipeline.engineer.controls import Checker
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engineer.tools import COMMAND_TOOLS

FACTS = {"parts": [{"id": "P1", "name": "Shapes/Plate"}, {"id": "P2", "name": "Shapes/Bolt"}, {"id": "P3", "name": "Shapes/Clip"}],
         "faces": [{"id": "F1", "parts": ["P1", "P2"]}, {"id": "F2", "parts": ["P2", "P3"]}, {"id": "F3", "parts": ["P1"]}]}
PLACES = {"where": ["F1", "F2"], "from": ["F3"], "within": ["P1"], "faces": ["F1", "F3"], "parts": ["P1"], "pairs": [["P1", "P2"]]}
MESHERS = [(e, "fea" if e == "gmsh" else "cfd", flow) for e, flow in sorted(ST.MESHERS)]
OPS = [op for op in COMMAND_TOOLS if op != "engine"]


def value(field, spec, n=0):
    """A value for a tool's field from its own schema (`n`: another one)."""
    if field in PLACES:
        return copy.deepcopy(PLACES[field])
    if spec.get("enum"):
        return spec["enum"][n % len(spec["enum"])]
    if spec.get("type") == "array":
        members = (spec.get("items") or {}).get("enum") or ["x"]
        return members[: 1 + n] if len(members) > 1 else members
    if field == "expression":
        return ["0.5 + 0.1*x", "0.7 + 0.1*x"][n]
    return {"number": [2.5, 3.5][n], "integer": [4, 6][n], "boolean": n == 0}.get(spec.get("type"), ["grip", "base"][n])


def filled(op):
    """The command with every one of its fields set."""
    c = {"op": op}
    for field, spec in COMMAND_TOOLS[op]["function"]["parameters"]["properties"].items():
        if field not in CD.REASONS:
            c[field] = value(field, spec)
    if op == "structured":
        c.pop("parts")                       # (faces or parts)
    if op == "group":
        c.pop("parts")
    if op == "elements":
        c["order"] = 2                       # (1 is what every flow mesher makes)
    return {**c, "sources": {k: {"from": "derived", "how": f"{v} fits the part"} for k, v in c.items()
                             if isinstance(v, int | float) and not isinstance(v, bool) or k == "up" or (op, k) == ("flow", "direction")}}


class Record:
    """The record a build restores, with the real _add and Checker on a part of three parts."""
    _add = EngineerSession._add

    def __init__(self, controls, engine="gmsh", purpose="fea"):
        self.s = {"controls": [{"id": f"C{i}", **copy.deepcopy(c)} for i, c in enumerate(controls)], "next_control": 50,
                  "engine": engine, "card_plan": "As the card says.", "card_plan_controls": [], "said": [], "looks": []}
        self.t, self.purpose, self.routes = {"warnings": []}, purpose, {engine: object()}

    def _checker(self):
        known = {p["id"] for p in FACTS["parts"]} | {f["id"] for f in FACTS["faces"]}
        return Checker(lambda r: r == "all" or r in known, 120.0, [], set(), CAT.ENGINES, cards=set(self.s.get("card_changes") or {}))

    def _measured_expect(self):
        return None


def form_of(controls, mesher=MESHERS[2]):
    engine, purpose, flow = mesher
    s = controls.s if isinstance(controls, Record) else Record(controls, engine, purpose).s
    form = CF.plan_form(s, purpose=purpose, facts=FACTS, flow=flow)
    CardForm.model_validate(CF.page_form(form))
    return form


def saved(record, form, ops, monkeypatch, mesher):
    """The card after a Save of `ops`, and the record after the run took it: (the card, the card the record would make)."""
    new, said, norm = CF.edit_form(form, ops, kind="plan")
    monkeypatch.setattr(CF, "_log", lambda _sid: [{"id": "S1", "revision": 2, "ops": norm, "said": said}])
    CF.take(record, "x")
    assert record.s["card_changes"]["S1"]["refused"] == [], (ops, record.s["card_changes"])
    return new, form_of(record, mesher)


GMSH = next(m for m in MESHERS if m[0] == "gmsh")


def lines(form):
    return {d["id"]: d for d in form["details"]}


def said_of(form):
    """Everything the card's rows, limits, files and lines say, by the row's key; and the lines' ids."""
    keys = {r["key"] for r in form["settings"]} | {r["key"] for r in CD.rows(form)} | {f"limit.{x['metric']}" for x in form["limits"]}
    return keys, set(lines(form))


# ------------------------------------------------------------------------------------ nothing a run uses is unsaid
@pytest.mark.parametrize("op", OPS)
@pytest.mark.parametrize("mesher", MESHERS, ids=lambda m: f"{m[0]}-{m[2] or m[1]}")
def test_every_thing_a_command_sets_is_on_the_card_or_said_not_to_be_used(mesher, op):
    command = filled(op)
    if op == "mesh_as":
        command["as"] = "thin_sheet" if mesher[1] == "fea" else "flow_2d"       # (a solid is what every mesher makes)
    base = [{"op": "size", "where": ["all"], "size_mm": 3.0}] if op != "count_target" else []
    form = form_of([*base, command], mesher)
    keys, opened = said_of(form)
    missing = []
    for field in command:
        if field in ("op", "sources", *CD.PLACES) or (op, field) in CD.SAID_WITH:
            continue
        if (op, field, mesher[1]) == ("elements", "kind", "cfd"):
            continue                         # (a flow mesh's cell shapes come with its mesher, which is on the card)
        # (the card's own words for it: a row's key, a limit, a file, or a line's row)
        row = [k for k, v in CF.SETTINGS.items() if (v[2], v[3]) == (op, field)]
        shown = f"{op}.{field}" in keys or any(k in keys for k in row) or f"limit.{field}" in keys \
            or (op == "count_target" and "limit.elements" in keys) or (op == "exports" and form["outputs"])
        # (of a command none of which is used, one of its rows or its kind)
        row = [k for k, v in CF.SETTINGS.items() if v[2] == op] if not any(k.startswith(f"{op}.") or k in CF.SETTINGS and CF.SETTINGS[k][2] == op for k in keys) else row
        words = [CD.kind_words(op).lower(), CD.FIELD_WORDS.get(field, field).lower(), *(CF.SETTINGS[k][1].lower() for k in row),
                 *(CF.LIMITS[field][0].lower() for _ in [0] if field in CF.LIMITS), *(("the element count", "elements") if op == "count_target" else ())]
        if not shown and not any(w in form["left_out"].lower() for w in words):
            missing.append(field)
    assert not missing, (missing, sorted(keys), form["left_out"])
    # and where it goes: the line's own places, or the row's
    if op in opened and op not in ("joints", "group"):
        assert all(i["place"] for i in lines(form)[op]["items"]) or not any(k in command for k in CD.PLACES), lines(form)[op]


def test_a_thickness_set_beside_a_solid_is_said_not_to_be_used_and_one_only_measured_is_not():
    walls = {**FACTS, "faces": [{"id": "F1", "parts": ["P1"], "thickness_mm": 2.0, "area_mm2": 9.0}]}
    for given, said in (({"thickness_mm": 2.5}, True), ({}, False)):
        s = Record([{"op": "mesh_as", "where": ["all"], "as": "solid", **given}]).s
        form = CF.plan_form(s, purpose="fea", facts=walls, flow="")
        assert ("hickness" in form["left_out"]) is said and "mesh_as.thickness" not in said_of(form)[0], form["left_out"]


def test_a_command_no_tool_makes_and_one_from_a_tool_yet_to_come_are_on_the_card(monkeypatch):
    form = form_of([{"op": "fix_spot", "spot": 2, "tool": "remesh", "size_mm": 0.4, "why": "bad"},
                    {"op": "script", "code": "a\nb\nc"}], GMSH)
    assert [(d["label"], [i["removable"] for i in d["items"]]) for d in form["details"][-2:]] == [
        ("Spot fixes", [True]), ("Opus's own script", [True])]
    assert not any(r["editable"] for r in CD.rows(form) if r["key"].split(".")[0] in ("fix_spot", "script"))
    tool = {"function": {"parameters": {"required": ["depth_mm"], "properties": {
        "depth_mm": {"type": "number"}, "where": {"type": "array"}, "style": {"type": "string", "enum": ["soft", "hard"]}}}}}
    monkeypatch.setattr("meshpipeline.engineer.tools.COMMAND_TOOLS", {**COMMAND_TOOLS, "dimple": tool})
    monkeypatch.setattr(CD, "used", lambda table, op: CD.fields(op))
    form = form_of([{"op": "dimple", "where": ["F1"], "depth_mm": 0.3}], GMSH)
    line = lines(form)["dimple"]
    assert (line["label"], line["says"]) == ("Dimple", "F1 \u00b7 depth 0.3 mm")
    assert [(r["label"], r["value"], r["unit"], r["editable"]) for r in line["items"][0]["rows"]] == [
        ("Depth", 0.3, "mm", True), ("Style", "", "", True)]


# ------------------------------------------------------------------------------------ what is changed is what is run
def _edits():
    for mesher in MESHERS:
        for op in OPS:
            form = form_of([filled(op)], mesher) if op in COMMAND_TOOLS else None
            for d in form["details"]:
                for i in d["items"]:
                    for r in i["rows"]:
                        if d["id"] == op and r["editable"]:
                            yield pytest.param(mesher, op, r["id"], id=f"{mesher[0]}-{mesher[2] or mesher[1]}-{r['key']}-{r['id'].rsplit('.', 1)[-1]}")


@pytest.mark.parametrize(("mesher", "op", "row_id"), list(_edits()))
def test_each_line_changed_on_the_card_is_what_the_run_is_given(mesher, op, row_id, monkeypatch):
    record = Record([filled(op)], mesher[0], mesher[1])
    form = form_of(record, mesher)
    _line, _item, row = CD.target(form, row_id)
    field = row["key"].split(".", 1)[1]
    spec = COMMAND_TOOLS[op]["function"]["parameters"]["properties"][field]
    if CD.member(row) and row["value"] and filled(op)[field] == [row_id.rsplit(".", 1)[-1]]:
        with pytest.raises(CF.RowErrors, match="Keep at least one"):
            CF.edit_form(form, [{"op": "set_detail", "id": row_id, "value": False}], kind="plan")
        return
    for new in [a["value"] for a in row["allowed"] if a["value"] != row["value"]] if row.get("allowed") else [value(field, spec, 1)]:
        rec, was = copy.deepcopy(record), copy.deepcopy(form)
        after, run = saved(rec, was, [{"op": "set_detail", "id": row_id, "value": new}], monkeypatch, mesher)
        assert after["details"] == run["details"], (row_id, new)           # the card as saved is the card of the run's record
        given = [c for c in CTL.in_force(rec.s["controls"]) if c["op"] == op]
        if CD.member(row):
            assert (row_id.rsplit(".", 1)[-1] in given[-1][field]) == new
        else:
            assert [c.get(field) for c in given if c.get(field) == (None if new == "" else new)], (given, new)
        # (nothing else of it is changed)
        assert {k: v for k, v in given[-1].items() if k not in (field, "sources", "id")} == \
            {k: v for k, v in filled(op).items() if k not in (field, "sources")}


def test_two_zones_each_have_their_own_and_one_can_be_taken_off(monkeypatch):
    src = {"sources": {k: {"from": "derived", "how": "0.5, 0.8, 3, 6 and 10 mm fit the part"} for k in ("near_mm", "far_mm", "over_mm")}}
    zones = [{"op": "graded_size", "from": ["F1"], "near_mm": 0.5, "far_mm": 3.0, "over_mm": 10.0, **src},
             {"op": "graded_size", "from": ["F3"], "near_mm": 0.8, "far_mm": 3.0, "over_mm": 6.0, "within": ["P1"], **src}]
    record = Record([{"op": "group", "name": "grip", "faces": ["F1"]}, *zones])
    form = form_of(record, GMSH)
    line = lines(form)["graded_size"]
    assert (line["label"], line["says"]) == ("Fine zones", "grip, F3 in Plate")
    assert [(r["label"], r["value"]) for r in line["items"][1]["rows"]] == [("Size there", 0.8), ("Size away", 3.0), ("Reach", 6.0)]
    second = line["items"][1]
    form, run = saved(record, form, [{"op": "set_detail", "id": second["rows"][2]["id"], "value": 9},
                                     {"op": "remove_detail", "id": line["items"][0]["id"]}], monkeypatch, GMSH)
    assert form["details"] == run["details"] and lines(form)["graded_size"]["says"] == "F3 in Plate \u00b7 size there 0.8 mm, size away 3 mm, reach 9 mm"
    assert [(c["from"], c["over_mm"]) for c in record.s["controls"] if c["op"] == "graded_size"] == [(["F3"], 9)]


def test_a_name_and_another_value_of_the_same_command_in_one_save(monkeypatch):
    """(what a command is known by changes with the first of them: the next still finds it)"""
    record = Record([{"op": "expression_size", "expression": "0.5 + 0.1*x"}, {"op": "optimise", "method": "netgen", "passes": 2}])
    form = form_of(record, GMSH)
    ids = {r["key"]: r["id"] for r in CD.rows(form)}
    form, run = saved(record, form, [{"op": "set_detail", "id": ids["optimise.method"], "value": "mmg"},
                                     {"op": "set_detail", "id": ids["optimise.passes"], "value": 3},
                                     {"op": "set_detail", "id": ids["expression_size.expression"], "value": "0.9"}], monkeypatch, GMSH)
    assert form["details"] == run["details"]
    assert [(c["method"], c["passes"]) for c in record.s["controls"] if c["op"] == "optimise"] == [("mmg", 3)]
    assert [c["expression"] for c in record.s["controls"] if c["op"] == "expression_size"] == ["0.9"]


@pytest.mark.parametrize(("key", "bad", "why"), [
    ("graded_size.near_mm", "", "needs a number"), ("graded_size.near_mm", -1, ""), ("graded_size.near_mm", "wide", ""),
    ("group.name", " ", "needs a value"), ("joints.how", "glued", "")])
def test_a_value_that_cannot_be_is_said_on_its_own_row(key, bad, why):
    form = form_of([filled(key.split(".")[0])], GMSH)
    row = next(r for r in CD.rows(form) if r["key"] == key)
    with pytest.raises(CF.RowErrors) as ei:
        CF.edit_form(form, [{"op": "set_detail", "id": row["id"], "value": bad}], kind="plan")
    assert [r["id"] for r in ei.value.rows] == [row["id"]] and why in ei.value.rows[0]["why"]
    with pytest.raises(CF.RowErrors):
        CF.edit_form(form, [{"op": "set_detail", "id": "graded_size:gone.near_mm", "value": 1}], kind="plan")


# ------------------------------------------------------------------------------------------------ how parts are joined
def how(form):
    line = lines(form)["joints"]
    return {i["rows"][0]["label"]: i["rows"][0]["value"] for i in line["items"]}, [i["rows"][0]["label"] for i in line["others"]]


def test_how_parts_are_joined_is_on_the_card_with_no_command_and_each_pair_has_its_own(monkeypatch):
    record = Record([{"op": "size", "where": ["all"], "size_mm": 3.0}])
    form = form_of(record, GMSH)
    assert lines(form)["joints"]["says"] == "Bonded where parts meet"
    assert how(form) == ({"Every pair that meets": "bonded"}, ["Plate + Bolt", "Bolt + Clip"])
    # one pair on its own, picked from the ones offered
    form, run = saved(record, form, [{"op": "set_detail", "id": "joints:P2+P3.how", "value": "contact"}], monkeypatch, GMSH)
    assert form["details"] == run["details"]
    assert how(form) == ({"Every other pair": "bonded", "Bolt + Clip": "contact"}, ["Plate + Bolt"])
    assert lines(form)["joints"]["says"] == "Contact on 1 pair, Bonded elsewhere"
    assert [(c["how"], c.get("pairs")) for c in record.s["controls"] if c["op"] == "joints"] == [("contact", [["P2", "P3"]])]
    # every other pair, the one pair keeping its own
    form, run = saved(record, form, [{"op": "set_detail", "id": "joints:*.how", "value": "tie"}], _later(monkeypatch), GMSH)
    assert form["details"] == run["details"] and how(form)[0] == {"Every other pair": "tie", "Bolt + Clip": "contact"}
    _as_built(record, form)
    # and joined as every other pair again
    form, run = saved(record, form, [{"op": "remove_detail", "id": "joints:P2+P3"}], _later(monkeypatch), GMSH)
    assert form["details"] == run["details"] and how(form)[0] == {"Every pair that meets": "tie"}
    _as_built(record, form)


def test_what_a_real_run_got_and_its_card_did_not_say_is_in_the_lines():
    # (three live runs of 22 Dec: bolted plates, a roller race and a fan, read from what the mesher was given)
    pairs = [("contact", ["P1", "P2"]), ("contact", ["P2", "P3"]), ("bonded", ["P1", "P3"])]
    form = form_of([{"op": "graded_size", "from": ["F1", "F2"], "near_mm": 1, "far_mm": 3, "over_mm": 15},
                    *({"op": "joints", "how": h, "pairs": [p]} for h, p in pairs),
                    {"op": "group", "name": "FIXED_END", "faces": ["F1"]}, {"op": "group", "name": "LOAD_END", "faces": ["F2"]}], GMSH)
    assert {k: v["says"] for k, v in lines(form).items()} == {
        "graded_size": "F1, F2 \u00b7 size there 1 mm, size away 3 mm, reach 15 mm", "group": "FIXED_END, LOAD_END",
        "joints": "Contact on 2 pairs, Bonded elsewhere"}
    boxes = [{"box": {"min": [i, 0, 0], "max": [i + 1, 1, 1]}} for i in range(6)]
    form = form_of([{"op": "graded_size", "from": boxes, "near_mm": 0.4, "far_mm": 2, "over_mm": 5}], GMSH)
    assert lines(form)["graded_size"]["says"].startswith("6 regions \u00b7 size there 0.4 mm")
    form = form_of([{"op": "layers", "where": ["all"], "count": 12, "builder": "grown_on_wall"}], next(m for m in MESHERS if m[0] == "bodyfit" and m[2] == "external"))
    assert "Grown on wall" in lines(form)["layers"]["says"]


def _later(monkeypatch):
    """The next Save of the same card: its own change id."""
    class Next:
        def setattr(self, where, name, log):
            row = {**log("x")[0], "id": f"S{next(COUNT)}"}
            monkeypatch.setattr(where, name, lambda _sid: [row, {**row, "id": "S1"}])
    return Next()


COUNT = itertools.count(2)


def _as_built(record, form):
    """Each pair as the mesher joins it (engines/fea_engineer_joints.kind_of) is what its row says."""
    from meshpipeline.engines.fea_engineer_joints import kind_of
    cmds = [c for c in CTL.in_force(record.s["controls"]) if c["op"] == "joints"]
    line = lines(form)["joints"]
    for i in [*line["items"][1:], *line["others"]]:
        p, q = (int(x[1:]) for x in i["where"])
        assert kind_of(cmds, p, q, True)[0] == i["rows"][0]["value"], i


@pytest.mark.parametrize("cmds", [
    [{"op": "joints", "how": "contact", "pairs": [["P1", "P2"], ["P3", "P2"]]}, {"op": "joints", "how": "tie", "pairs": [["P2", "P1"]]}],
    [{"op": "joints", "how": "contact", "pairs": [["P1", "P2"]]}, {"op": "joints", "how": "bonded"}],
    [{"op": "joints", "how": "tie"}, {"op": "joints", "how": "contact", "pairs": [["P2", "P3"]], "gap_mm": 0.2,
                                      "sources": {"gap_mm": {"from": "derived", "how": "the 0.2 mm gap measured"}}}]])
def test_a_pairs_row_is_how_the_mesher_joins_it(cmds, monkeypatch):
    record = Record(cmds)
    form = form_of(record, GMSH)
    _as_built(record, form)
    form, run = saved(record, form, [{"op": "set_detail", "id": "joints:P1+P2.how", "value": "tie"}]
                      if how(form)[0].get("Plate + Bolt") != "tie" else
                      [{"op": "set_detail", "id": "joints:P1+P2.how", "value": "bonded"}], monkeypatch, GMSH)
    assert form["details"] == run["details"]
    _as_built(record, form)


def test_one_part_alone_says_nothing_of_joints():
    s = Record([{"op": "size", "where": ["all"], "size_mm": 3.0}]).s
    form = CF.plan_form(s, purpose="fea", facts={"parts": FACTS["parts"][:1], "faces": [{"id": "F1", "parts": ["P1"]}]})
    assert form["details"] == []


# --------------------------------------------------------------------------------------------- the mesher, the sentence
def test_a_line_the_next_mesher_does_not_use_is_said_and_comes_back():
    form = form_of([{"op": "graded_size", "from": ["F1"], "near_mm": 0.5, "far_mm": 3.0, "over_mm": 10.0},
                    {"op": "layers", "where": ["all"], "count": 5, "builder": "cell_by_cell"}], ("bodyfit", "cfd", "external"))
    assert list(lines(form)) == ["graded_size", "layers", "domain"]
    other, _said, _ops = CF.edit_form(form, [{"op": "set", "key": "mesher", "value": "snappy"}], kind="plan")
    assert [d["id"] for d in other["details"]] == ["domain"] and "Fine zones on F1" in other["left_out"] and "Layers method" in other["left_out"]
    back, _said, _ops = CF.edit_form(other, [{"op": "set", "key": "mesher", "value": "bodyfit"}], kind="plan")
    assert back["details"] == form["details"] and back["left_out"] == ""


def test_the_plans_sentence_goes_when_a_choice_is_changed_after_it(monkeypatch):
    """(a7220's walk: two openings changed on the part, and the sentence above the rows still named the old ones.)"""
    from meshpipeline.engineer.ws_tools.card_saved import plan_line_agrees
    record = Record([{"op": "size", "where": ["all"], "size_mm": 3.0}, {"op": "joints", "how": "bonded"}])
    record.s["plan_to_build"], record.s["card_plan_controls"] = True, copy.deepcopy(record.s["controls"])
    form = form_of(record, GMSH)
    assert form["goal"]["text"] == "As the card says." and plan_line_agrees(record, "") is None
    # a number the sentence does not say leaves it
    kept, _said, _ops = CF.edit_form(form, [{"op": "set", "key": "size.base", "where": ["all"], "value": 2}], kind="plan")
    assert kept["goal"]["text"] == "As the card says."
    new, run = saved(record, form, [{"op": "set_detail", "id": "joints:*.how", "value": "contact"}], monkeypatch, GMSH)
    assert new["goal"]["text"] == "" == run["goal"]["text"]
    # and Opus is asked for it again, once, with what was changed
    sent = plan_line_agrees(record, "")
    assert "changed on the card: Joints, every pair that meets: Bonded \u2192 Contact" in sent["refused"]
    assert plan_line_agrees(record, "") is None
    for op in ({"op": "set", "key": "part.opening", "where": ["O1"], "value": "outlet"}, {"op": "remove_local_size", "where": ["F1"]},
               {"op": "set", "key": "refinement", "where": ["all"], "value": False}):
        assert CD.in_words(op), op
    for op in ({"op": "set", "key": "size.base", "value": 2.0}, {"op": "tick_output", "format": "unv", "ticked": True},
               {"op": "add_limit", "metric": "min_quality", "value": 0.2}):
        assert not CD.in_words(op), op


def test_a_stored_card_keeps_its_lines_and_drops_only_what_cannot_be_read():
    from meshpipeline.application import card_older as CO
    form = form_of([filled("graded_size"), filled("joints")], GMSH)
    assert CO.form(copy.deepcopy(form), "plan")["details"] == form["details"]
    odd = {**copy.deepcopy(form), "commands": [*form["commands"], {"op": "graded_size", "from": 7, "near_mm": {"a": 1}}, "x", {"op": None}],
           "about": {"meets": [["P1"], 3], "parts": ["x"]}}
    assert [d["id"] for d in CO.form(odd, "plan")["details"]] == [d["id"] for d in form["details"]]
    before = {k: v for k, v in form.items() if k not in ("commands", "about", "details")}
    assert CO.form(before, "plan")["details"] == []
