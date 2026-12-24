# Responsibility: Verify everything a card's commands ask that a finished mesh can show is held against it, on whichever mesher built it: a row the mesh does not show is not done, said with both numbers, and what the user's card asked is told as missed at the end.
# Boundaries: rows and facts only; no mesher is run (tests/card_rows_built.py does that in the lab).
# Collaborates with: meshpipeline.engineer.asked_built, .session.
from __future__ import annotations

from types import MappingProxyType, SimpleNamespace

import pytest

from meshpipeline.engineer.asked_built import LINES, NOT_DONE, on_the_card, told
from meshpipeline.engineer.session import EngineerSession

FACTS = {"parts": {"P1": {}}, "faces": {"F1": {}, "F2": {}}, "layers": {"all": 3.0, "F1": 5.0, "F2": 1.0}, "order": 1,
         "kinds": {"prisms": 11940, "tetrahedra": 5034}, "wall_layers": {"first_layer_mm": {"built": 0.142}, "whole_stack_mm": {"built": 0.516}},
         "quality": {"max_non_ortho": 41.0, "max_skewness": 0.61, "max_aspect_ratio": 6.2, "min": 0.18}, "growth": {"max": 1.5}}


def _mesh(size: float = 1.25, *, sides=MappingProxyType({}), **facts):
    return SimpleNamespace(facts={**FACTS, **facts}, size_where_asked=lambda refs, asked=None: {"mm": size},
                           sides_where_asked=lambda refs, asked=None: [{"of": k, "mm": v} for k, v in sides.items()])


def _row(c: dict, mesh=None, *, by: str = "card", flow: bool = True, done: bool = True, elements: int = 100) -> dict:
    row = {"id": "C1", "op": c["op"], "done": done, "note": "written as asked"}
    told([row], [{"id": "C1", **c, "sources": {k: {"from": by} for k in c}}], mesh or _mesh(), elements, flow=flow)
    return row


@pytest.mark.parametrize(("c", "asked", "built"), [
    ({"op": "layers", "where": ["all"], "count": 3, "total_mm": 1.35}, "1.35 mm", "0.516 mm in the middle of the wall"),
    ({"op": "layers", "where": ["P1"], "count": 3, "first_mm": 0.3}, "0.3 mm", "0.142 mm"),
    ({"op": "layers", "where": ["all"], "count": 6}, "6", "3 on average"),
    ({"op": "layers", "where": ["F1", "F2"], "count": 5}, "5", "1 on average"),
    ({"op": "size", "where": ["all"], "size_mm": 3.1}, "3.1 mm", "1.25 mm"),
    ({"op": "size", "where": ["F1"], "size_mm": 0.5}, "0.5 mm", "1.25 mm"),
    ({"op": "elements", "kind": "hexahedra"}, "hexahedra", "prisms and tetrahedra"),
    ({"op": "elements", "kind": "tetrahedra", "order": 2}, "2", "1"),
    ({"op": "quality_limits", "max_skewness": 0.5}, "0.5 at most", "0.61"),
    ({"op": "quality_limits", "max_non_ortho": 30}, "30 at most", "41"),
    ({"op": "quality_limits", "max_aspect_ratio": 5}, "5 at most", "6.2"),
    ({"op": "quality_limits", "max_growth": 1.2}, "1.2 at most", "1.5"),
    ({"op": "quality_limits", "min_quality": 0.3}, "0.3 at least", "0.18")])
def test_a_row_the_mesh_does_not_show_is_not_done_and_says_both_numbers(c, asked, built):
    row = _row(c)
    assert row["done"] is False and asked in row["note"] and built in row["note"] and row["note"].endswith("What this mesher did: written as asked")
    assert [(m["asked"], m["built"]) for m in row["missed"]] == [(asked, built)]


@pytest.mark.parametrize("c", [
    {"op": "layers", "where": ["all"], "count": 3, "first_mm": 0.13, "total_mm": 0.5}, {"op": "layers", "where": ["all"], "count": 0},
    {"op": "layers", "where": ["F1"], "count": 5, "first_mm": 9.0}, {"op": "size", "where": ["all"], "size_mm": 1.4},
    {"op": "size", "where": ["F1"], "size_mm": 0.9}, {"op": "size", "where": [{"box": [0, 0, 0, 1, 1, 1]}], "size_mm": 9.0},
    {"op": "elements", "kind": "prisms", "order": 1}, {"op": "elements", "kind": "tet4"},
    {"op": "quality_limits", "max_skewness": 0.7, "min_quality": 0.1}, {"op": "growth", "rate": 1.01}])
def test_a_row_the_mesh_shows_or_cannot_show_stays_as_its_mesher_left_it(c):
    assert _row(c) == {"id": "C1", "op": c["op"], "done": True, "note": "written as asked"}


@pytest.mark.parametrize(("sides", "off"), [({"fluid": 1.062}, ["of the cells in"]), ({"fluid": 0.41}, []), ({"fluid": 0.5}, []), ({}, []),
                                            ({"fluid": 0.45, "wall": 1.236}, ["on the wall in"]),
                                            ({"fluid": 0.9, "wall": 1.2}, ["of the cells in", "on the wall in"])])
def test_a_region_is_held_to_the_middle_of_its_cells_and_of_the_wall_in_it(sides, off):
    # (lab, 22 Dec: 0.446 mm asked in a box round a bar, every cell in it coarser, and its row done; 0.7 mm in a box at a
    # bracket's hole: the cells 0.645 and the wall in it 1.236, and nothing said of the wall)
    row = _row({"op": "size", "where": [{"box": [0, 0, 0, 1, 1, 1]}], "size_mm": 0.446},
               _mesh(sides=sides))
    assert row["done"] is (not off) and [m["what"] for m in row.get("missed") or []] == [f"size {w} the region 0.446 mm" for w in off]


@pytest.mark.parametrize(("c", "asked"), [({"op": "growth", "rate": 1.1}, "3 mm"),
                                          ({"op": "graded_size", "from": ["all"], "near_mm": 2.0, "far_mm": 6.0, "over_mm": 40.0}, "3 mm")])
def test_cells_that_did_not_grow_off_the_wall_are_told(c, asked):
    at = lambda size, off=10.0: _mesh(2.0, air={"deep": {"off_wall_mm": off, "size_mm": size}})      # noqa: E731
    row = _row(c, at(2.0))
    assert row["done"] is False and f"2 mm built, {asked} asked" in row["note"]
    assert _row(c, at(4.0))["done"] and _row(c, at(2.0, off=3.0))["done"]                 # (grown, and no room to grow in)


def test_a_limit_the_mesh_has_no_number_for_is_told():
    row = _row({"op": "quality_limits", "max_growth": 1.2}, _mesh(growth=None))
    assert row["done"] is False and "not measured" in row["note"] and row["missed"][0]["built"] == "not measured"


def test_a_solids_sizes_are_its_own_rows_and_a_fact_not_measured_misses_nothing():
    assert _row({"op": "size", "where": ["all"], "size_mm": 9.0}, flow=False)["done"]
    bare = SimpleNamespace(facts={}, size_where_asked=lambda *_: None)
    for c in ({"op": "quality_limits", "max_skewness": 0.1}, {"op": "layers", "count": 9, "total_mm": 1.0}, {"op": "elements", "kind": "hexahedra"},
              {"op": "size", "where": ["all"], "size_mm": 1.0}):
        assert _row(c, bare)["done"]


def test_a_row_its_mesher_refused_keeps_its_words_and_what_was_missed():
    row = _row({"op": "quality_limits", "max_skewness": 0.5}, done=False)
    assert row["note"] == "written as asked" and row["missed"][0]["built"] == "0.61"


def _session(c: dict, by: str, lines=(), verdicts=None) -> SimpleNamespace:
    cmd = {"id": "C1", **c, "sources": {k: {"from": by} for k in c}}
    ns = SimpleNamespace(purpose="cfd", t={"lines": list(lines)}, s={"builds": {"b1": {
        "applied": [_row(c, by=by)], "controls": [cmd], "verdicts": verdicts or {}, "measured": {}}}})
    for name in ("_not_met", "unmet_of", "_row_said"):
        setattr(ns, name, getattr(EngineerSession, name).__get__(ns))
    return ns


@pytest.mark.parametrize("by", ["user", "card"])
def test_the_user_is_told_what_their_card_asked_and_the_mesh_does_not_have(by):
    got = _session({"op": "layers", "where": ["all"], "count": 6, "total_mm": 1.35}, by).unmet_of("b1")
    assert got == {"asks": {"total": 2, "missed": 2}, "broken": 0, "lines": ["Not met: 6 layers on the wall (measured 3 on average)",
                                                                 "Not met: height of all layers 1.35 mm (measured 0.516 mm in the middle of the wall)"]}
    assert _session({"op": "elements", "kind": "hexahedra"}, by).unmet_of("b1")["lines"] == [
        "Not met: kind of element hexahedra (measured prisms and tetrahedra)"]


@pytest.mark.parametrize("field", ["total_mm", "count"])
def test_a_line_that_judges_the_same_thing_is_the_one_said(field):
    c = {"op": "layers", "where": ["all"], "count": 6, "total_mm": 1.35}
    line = {"id": "L1", "kind": "asked", "says": "the layers", "measure": {"what": LINES[field]}, "at_least": 1}
    left = {m["id"] for m in on_the_card(_session(c, "card").s["builds"]["b1"], [(line, "card")])}
    assert left == {"C1.count", "C1.total_mm"} - {f"C1.{field}"}
    assert _session(c, "derived").unmet_of("b1") == {}


#: a made-up fan: 14 layers on all of the wall, from 0.04 mm growing 1.2 - so 2.37 mm in all
FAN = {"layers": {"all": 14.0}, "wall_layers": {"first_layer_mm": {"built": 0.04}, "whole_stack_mm": {
    "asked": 2.368, "built": 2.367, "lower_than_asked_pct": 55.0, "thinnest": 0.602, "thinnest_on": "F1"}}}
ROWS = {"op": "layers", "where": ["all"], "count": 14, "first_mm": 0.04, "growth": 1.2}


@pytest.mark.parametrize(("typed", "by", "head"), [({}, "user", "Not everywhere"), ({"total_mm": 2.368}, "user", "Not met"),
                                                   ({}, "derived", "Not everywhere"), ({"total_mm": 2.368}, "derived", "Not everywhere")])
def test_layers_lower_than_the_card_on_part_of_the_wall_are_listed_with_the_share_and_the_thinnest(typed, by, head):
    """The message said "It matches the card ... 14 layers on 100% of the wall"; most of the wall had them lower."""
    row = _row({**ROWS, **typed}, _mesh(**FAN), by=by)
    assert row["done"] and "lower on 55% of the wall, 0.602 mm at the thinnest (F1)" in row["note"]          # (carried out, and not everywhere)
    s = _session(ROWS | typed, by)
    s.s["builds"]["b1"].update(applied=[row], controls=[{"id": "C1", **ROWS, **typed, "sources": {k: {"from": by} for k in ROWS | typed}}])
    s.t["planned"] = s.s["builds"]["b1"]["controls"]
    got = s.unmet_of("b1")
    # the typical wall has the 2.37 mm: in the headline and the count only where the user gave the height itself, in the list always (a fan with
    # its count, first layer and growth all built as asked read "1 of the 5 things you asked for was not met", for a height nobody had said)
    assert got["lines"] == [f"{head}: height of all layers 2.37 mm" + (" (measured " if head == "Not met" else "; ")
                            + "lower on 55% of the wall, 0.602 mm at the thinnest (F1)" + (")" if head == "Not met" else "")]
    theirs = head == "Not met"
    assert got["asks"] == {"total": int(theirs), "missed": int(theirs)} and got["broken"] == 0
    assert [bool(s._not_met("b1")[k]) for k in ("rows", "partly")] == [theirs, not theirs]


def test_a_number_set_otherwise_after_the_plan_does_not_hide_what_the_wall_is_short_of():
    """The first layer was set anew on the way, and the height missing on half the wall fell out of the list with it."""
    plan = {"id": "C1", **ROWS, "first_mm": 0.03, "sources": {f: {"from": "derived"} for f in ("count", "first_mm", "growth")}}
    cmd = {**plan, "first_mm": 0.04}
    (r,) = on_the_card({"applied": [_row(ROWS, _mesh(**FAN), by="derived")], "controls": [cmd]}, [], [plan])
    assert r["source"] == "plan" and r["partly"] and r["built"].startswith("lower on 55% of the wall")
    assert on_the_card({"applied": [_row(ROWS, _mesh(**FAN), by="derived")], "controls": [cmd]}, [], []) == []        # (no card had it)


def test_a_typical_wall_lower_than_the_plan_is_in_the_headline():
    squeezed = {**FAN, "wall_layers": {**FAN["wall_layers"], "whole_stack_mm": {"asked": 2.368, "built": 1.8, "lower_than_asked_pct": 71.0}}}
    s = _session(ROWS, "derived")
    s.s["builds"]["b1"]["applied"] = [_row(ROWS, _mesh(**squeezed), by="derived")]
    s.t["planned"] = s.s["builds"]["b1"]["controls"]
    got = s._not_met("b1")
    (line,) = s.unmet_of("b1")["lines"]                  # (said with the number it follows from, where that one is off)
    assert not got["partly"] and line.startswith("Not as planned: ") and "is 1.8 mm in the middle of the wall, lower on 71% of the wall" in line


def test_layers_lower_in_the_corners_alone_are_in_the_list_and_not_in_the_headline(tmp_path):
    from tests.unit.engineer.test_older_routes_unmet_delivery import _delivered, _status

    from meshpipeline.application import final_result as FR
    line = "Not everywhere: height of all layers 2.37 mm; lower on 55% of the wall, 0.602 mm at the thinnest (F1)"
    size = "Not as planned: 1.6 mm on the walls of the holes; it came out at 1.1 mm"
    for lines, verdict in (([line], "delivered, with notes"), ([size, line], f"delivered. {size}.")):
        ws = _delivered(tmp_path, {"unmet": {"asks": {"total": 0, "missed": 0}, "lines": lines, "broken": 0}, "reviewed": True})
        outcome, listed = _status(ws)
        assert outcome == "passed_with_notes" and [x for x in listed if x in lines] == lines
        caveat = FR.measured_verdict_caveat(FR.RunOutcome.from_graph_state({
            "openfoam_workspace": str(ws), "executor_success": True, "reviewer_verdict": "PASS", "engine": "gmsh", "purpose": "fea",
            "run_owner": "opus"}))
        said = FR._render_outcome(FR.FinalResult(
            schema_version=FR.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o", status=FR.TerminalStatus.succeeded,
            reviewer_verdict=FR.ReviewVerdict.passed, review_execution=FR.ReviewExecution.completed,
            requirement_caveats=[caveat]))
        assert f"Verdict: {verdict}" in said.splitlines()


def test_a_height_that_follows_from_one_number_of_opuss_own_is_not_said_as_asked():
    row = _row(ROWS, _mesh(**FAN))
    cmd = {"id": "C1", **ROWS, "sources": {"count": {"from": "derived"}, "first_mm": {"from": "user"}, "growth": {"from": "user"}}}
    assert [r["source"] for r in on_the_card({"applied": [row], "controls": [cmd]}, [], [cmd])] == ["plan"]
    # "14 layers from 0.04 mm", the growth the mesher's own: so is the height
    bare = {k: v for k, v in ROWS.items() if k != "growth"}
    cmd = {"id": "C1", **bare, "sources": {k: {"from": "user"} for k in bare}}
    (r,) = on_the_card({"applied": [_row(bare, _mesh(**FAN))], "controls": [cmd]}, [], [cmd])
    assert r["source"] == "plan" and r["built"].startswith("lower on 55% of the wall")


def test_layers_as_high_as_the_card_everywhere_miss_nothing():
    even = {**FAN, "wall_layers": {**FAN["wall_layers"], "whole_stack_mm": {"asked": 2.368, "built": 2.367, "lower_than_asked_pct": 0.0, "thinnest": 2.36}}}
    assert "missed" not in _row(ROWS, _mesh(**even))


def test_layers_that_grow_slower_than_the_card_are_told_with_what_it_does_to_their_height():
    # (hexc_o1_cross, 22 Dec: growing 1.14 as built, 1.2 on the card, "as on the card")
    from meshpipeline.engines.bodyfit.plan import stack_height
    c = {"op": "layers", "where": ["all"], "count": 8, "first_mm": 0.05, "growth": 1.2}
    built = {"layers": {"all": 8.0}, "wall_layers": {"first_layer_mm": {"built": 0.05}, "whole_stack_mm": {
        "asked": stack_height(0.05, 1.2, 8), "built": stack_height(0.05, 1.14, 8), "lower_than_asked_pct": 100.0}}}
    (m,) = _row(c, _mesh(**built))["missed"]
    assert (m["field"], m["asked"], m["built"]) == ("growth", "1.2", "1.14") and "height of all layers" in m["note"]


def test_layers_on_chosen_faces_are_held_to_their_own_groups_numbers():
    c = {"op": "layers", "where": ["F1"], "count": 5, "first_mm": 0.1, "growth": 1.2}
    group = {"group": "C1", "faces": ["F1"], "first_mm": 0.2, "growth": 1.2, "stack_mm": 0.744, "asked_mm": 0.744, "lower_pct": 0.0}
    assert [m["field"] for m in _row(c, _mesh(layer_groups=[group]))["missed"]] == ["first_mm"]


@pytest.mark.parametrize(("c", "off"), [
    ({"upstream": 100.0, "downstream": 200.0}, []), ({"upstream": 150.0}, [("box upstream 150 mm", "100 mm")]),
    ({"top": 5.0, "unit": "lengths"}, [("box top 100 mm (5 body lengths)", "80 mm")]), ({"sides": 4.0, "unit": "lengths"}, []),
    ({"bottom": 50.0}, []), ({"far_cell_mm": 10.0}, [("largest cell far out 10 mm", "24 mm")]), ({"far_cell_mm": 20.0}, [])])
def test_the_air_round_the_part_is_held_to_the_box_that_was_laid(c, off):
    cfd = {"box_reach_mm": {"upstream": 100.0, "downstream": 201.0, "sides": 80.0, "top": 80.0}, "body_length_mm": 20.0}      # (on a ground)
    row = _row({"op": "domain", **c}, _mesh(cfd=cfd, air={"all": {"max": 24.0}}))
    assert [(m["what"], m["built"]) for m in row.get("missed") or []] == off


@pytest.mark.parametrize(("by", "planned", "source"), [("user", True, "words"), ("card", True, "card"), ("derived", True, "plan"), ("derived", False, "")])
@pytest.mark.parametrize("c", [{"op": "joints", "default": "contact"}, {"op": "ground", "gap_mm": 2.0}, {"op": "exports", "add": ["bdf"]},
                               {"op": "structured", "where": ["P1"]}, {"op": "group", "name": "inlet", "where": ["F1"]}])
def test_a_row_its_mesher_did_not_carry_out_is_listed_whatever_kind_it_is(c, by, planned, source):
    row = {"id": "C1", "op": c["op"], "done": False, "note": "its faces share no edge"}
    cmd = {"id": "C1", **c, "sources": {k: {"from": by} for k in c if k != "op"}}
    got = on_the_card({"applied": [row], "controls": [cmd]}, [], [cmd] if planned else [])
    assert [(r["source"], r["built"], r["note"]) for r in got] == ([(source, NOT_DONE, "its faces share no edge")] if source else [])


@pytest.mark.parametrize("key", [int, str])           # (the facts file has the counts as text)
def test_a_face_with_fewer_layers_than_asked_is_named_with_how_much_of_it_has_how_many(key):
    """4 on the wall, 2 on F1, none on F5: the row said "4 layers on the whole wall", done, with 1 to 3 on the faces asked for 4."""
    each = {"F1": {2: 100.0}, "F2": {1: 70.0, 3: 20.0, 4: 10.0}, "F3": {1: 100.0}, "F4": {3: 4.0, 4: 96.0}, "F5": {0: 100.0}}
    facts = {"layers": {"all": 4.0}, "layer_shares": {f: {key(k): v for k, v in s.items()} for f, s in each.items()}}
    asks = [{"id": "a", "op": "layers", "where": ["all"], "count": 4}, {"id": "b", "op": "layers", "where": ["F5"], "count": 0},
            {"id": "c", "op": "layers", "where": ["F1"], "count": 2}]

    def told_of(facts):
        rows = [{"id": c["id"], "op": "layers", "done": True, "note": "laid"} for c in asks]
        told(rows, asks, SimpleNamespace(facts=facts), None, flow=True)
        return rows
    wall, none, two = told_of(facts)
    assert not wall["done"] and none["done"] and two["done"] and two["note"] == "laid; all of them everywhere, counted on the mesh"
    assert wall["missed"][0]["built"] == "fewer on F3 (1 on all of it), F2 (1 on 70% of it, 3 on 20% of it)"
    facts["layer_shares"].update(F2={key(4): 100.0}, F3={key(4): 100.0})
    wall = told_of(facts)[0]
    assert wall["done"] and "missed" not in wall and wall["note"] == "laid; fewer than 4 on a part of F4 (3 on 4% of it)"


def test_one_wish_has_one_verdict_and_a_size_that_was_built_is_never_not_done():
    """22 Dec: "about 3 mm" met in its line (2.65 mm, 25 %) and "not done" in its command's row (2.68 mm, 10 %)."""
    from meshpipeline.engineer.routes.sheet_fea import size_off
    c = {"id": "C3", "op": "size", "where": ["all"], "size_mm": 3, "sources": {"size_mm": {"from": "user", "quote": "about 3 mm"}}}
    m = size_off(c, "all", 0.0, {}, 2.678)
    build = {"controls": [c], "applied": [{"id": "C3", "op": "size", "done": False, "note": "elements are about 2.678 mm", "missed": [m]}]}
    line = {"id": "A1", "measure": {"what": "element_size", "where": ["F3", "F5"]}, "target": 3, "tolerance_pct": 25}
    assert on_the_card(build, [(line, "words")]) == []
    tight, other, own = {**line, "tolerance_pct": 5}, {**line, "target": 4}, line
    for lines in ([], [(tight, "words")], [(other, "words")], [(own, "engineer")]):
        (r,) = on_the_card(build, lines)
        assert (r["what"], r["asked"], r["built"]) == ("size on the part 3 mm", "3 mm", "2.68 mm"), r


def test_a_place_with_two_sizes_hands_over_both_and_a_rework_takes_its_miss_away():
    from meshpipeline.engineer.routes import sheet_fea as SF
    c = {"id": "C5", "op": "size", "where": ["F6"], "size_mm": 1.5}

    def facts(a, b):
        return {"faces": {"F6": {"count": 84, "median": (a + b) / 2, "two_ways": {"round": a, "along": b, "rows": [12, 12]}}}}
    was, now = facts(0.654, 2.86), facts(1.5, 2.86)
    plan = object.__new__(SF.Plan)
    plan.base_facts = was
    row = {"id": "C5", "op": "size", "done": False, "note": SF.there(was, "F6", 1.5)[0], "missed": [SF.size_off(c, "F6", 1.5, was)]}
    assert row["missed"][0]["got"] == [0.654] and row["missed"][0]["built"] == "0.654 mm round it, 2.86 mm along it"
    after = plan._since(c, row, now)
    assert after["done"] and "missed" not in after and after["note"].startswith("F6: elements are about 1.5 mm round it")
    assert plan._since(c, row, was)["missed"] == row["missed"]


@pytest.mark.parametrize(("tol", "told"), [(40, 0), (25, 1)])
def test_a_wall_size_of_a_flow_mesh_is_one_wish_too(tol, told):
    """2.5 mm on the card and 1.7 mm on the wall stood in one list twice, by its line and by its command's row: where the user gave the
    size, one wish missed counted as two; and a size inside its line's own bar was still said missed by the row's."""
    c = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 2.5}
    line = {"id": "L1", "kind": "asked", "says": "2.5 mm cells", "measure": {"what": "element_size", "where": ["F1", "F2"]}, "target": 2.5,
            "tolerance_pct": tol, "source": "words"}
    s = _session(c, "user", [line], {"L1": not told})
    s.s["builds"]["b1"].update(applied=[_row(c, SimpleNamespace(facts={"cells": 1}, size_where_asked=lambda *_: {"mm": 1.7}), by="user")],
                               measured={"L1": 1.7})
    assert s.s["builds"]["b1"]["applied"][0]["missed"][0]["built"] == "1.7 mm"
    got = s.unmet_of("b1")
    assert (got["asks"], len(got["lines"])) == ({"total": 1, "missed": 1}, 1) if told else got == {}
