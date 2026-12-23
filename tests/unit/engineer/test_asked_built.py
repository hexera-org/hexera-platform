# Responsibility: Verify everything a card's commands ask that a finished mesh can show is held against it, on whichever mesher built it: a row the mesh does not show is not done, said with both numbers, and what the user's card asked is told as missed at the end.
# Boundaries: rows and facts only; no mesher is run (tests/card_rows_built.py does that in the lab).
# Collaborates with: meshpipeline.engineer.asked_built, .session.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.engineer.asked_built import LINES, on_the_card, told
from meshpipeline.engineer.session import EngineerSession

FACTS = {"parts": {"P1": {}}, "faces": {"F1": {}, "F2": {}}, "layers": {"all": 3.0, "F1": 5.0, "F2": 1.0}, "order": 1,
         "kinds": {"prisms": 11940, "tetrahedra": 5034}, "wall_layers": {"first_layer_mm": {"built": 0.142}, "whole_stack_mm": {"built": 0.516}},
         "quality": {"max_non_ortho": 41.0, "max_skewness": 0.61, "max_aspect_ratio": 6.2, "min": 0.18}, "growth": {"max": 1.5}}


def _mesh(size: float = 1.25, **facts):
    return SimpleNamespace(facts={**FACTS, **facts}, size_where_asked=lambda refs, asked=None: {"mm": size})


def _row(c: dict, mesh=None, *, by: str = "card", flow: bool = True, done: bool = True, elements: int = 100) -> dict:
    row = {"id": "C1", "op": c["op"], "done": done, "note": "written as asked"}
    told([row], [{"id": "C1", **c, "sources": {k: {"from": by} for k in c}}], mesh or _mesh(), elements, flow=flow)
    return row


@pytest.mark.parametrize(("c", "asked", "built"), [
    ({"op": "layers", "where": ["all"], "count": 3, "total_mm": 1.35}, "1.35 mm", "0.516 mm"),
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


@pytest.mark.parametrize(("middle", "met"), [(1.062, False), (0.41, True), (0.5, True), (None, True)])
def test_a_region_in_the_air_is_held_to_the_middle_of_its_cells(middle, met):
    # (lab, 22 Dec: 0.446 mm asked in a box round a bar, every cell in it coarser, and its row done)
    row = _row({"op": "size", "where": [{"box": [0, 0, 0, 1, 1, 1]}], "size_mm": 0.446},
               _mesh(air={"regions": [{"id": "C1", "built": {"median": middle}}, {"id": "C9", "built": {"median": 50.0}}]}))
    assert row["done"] is met and (met or [m["what"] for m in row["missed"]] == ["size in the region 0.446 mm"])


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
    assert got == {"asks": {"total": 2, "missed": 2}, "lines": ["Not met: 6 layers on the wall (measured 3 on average)",
                                                                 "Not met: height of all layers 1.35 mm (measured 0.516 mm)"]}
    assert _session({"op": "elements", "kind": "hexahedra"}, by).unmet_of("b1")["lines"] == [
        "Not met: kind of element hexahedra (measured prisms and tetrahedra)"]


@pytest.mark.parametrize("field", ["total_mm", "count"])
def test_a_line_that_judges_the_same_thing_is_the_one_said(field):
    c = {"op": "layers", "where": ["all"], "count": 6, "total_mm": 1.35}
    line = {"id": "L1", "kind": "asked", "says": "the layers", "measure": {"what": LINES[field]}, "at_least": 1}
    left = {m["id"] for m in on_the_card(_session(c, "card").s["builds"]["b1"], [(line, "card")])}
    assert left == {"C1.count", "C1.total_mm"} - {f"C1.{field}"}
    assert _session(c, "derived").unmet_of("b1") == {}
