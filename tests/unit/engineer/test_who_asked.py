# Responsibility: Verify that "you asked for" is only ever the user's own words and what they set on the card, whatever kind Opus wrote on a line and whatever its
# review calls a finding: one case per source a thing can come from, so that a new source fails here until it is said which side it is on; that
# nothing the plan had is hidden; and that the run's outcome reads the same count.
# Boundaries: the count and the words made of it (engineer/session._not_met and what reads it); the review and the mesh are played back.
# Collaborates with: engineer/asked_by.py, engineer/session.py, engineer/asked_built.py, engineer/checker.py, application/final_result.py.
from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.unit.engineer.test_older_routes_unmet_delivery import _delivered, _status

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import asked_by as AB
from meshpipeline.engineer import checker as CHK
from meshpipeline.engineer import session as S

SAID = ["air blowing over this fan, 2 mm cells, 14 layers starting at 0.04 mm growing 1.15, coarse far out"]
RIDGE = {"what": "Along the F1 ridge the layer stack thins to 0.6 mm", "where": "F1 at (31.5, -9.2, 24.8)", "number": 0.602, "unit": "mm",
         "was_asked": True, "asked": "14 layers, 1.62 mm in all"}


def _size(mm: float, by: str, lid: str = "C1") -> dict:
    return {"id": lid, "op": "size", "where": ["all"], "size_mm": mm, "sources": {"size_mm": {"from": by}}}


def _line(what: str, bar: dict, *, lid: str = "A1", kind: str = "asked", says: str = "the thing", **more) -> dict:
    return {"id": lid, "says": says, "kind": kind, "measure": {"what": what, "where": ["wall"]}, **bar, **more}


def _session(tmp_path, lines=(), *, off=(), controls=(), broken=(), look=(), applied=(), measured=None) -> S.EngineerSession:
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=None, checker=None)
    s._ensure_scene = lambda: SimpleNamespace(facts={}, exists=lambda r: True, what=lambda refs: [])
    s.s["said"], s.s["controls"] = list(SAID), [dict(c) for c in controls]
    build = {"ok": True, "elements": 840_000, "engine": "bodyfit", "reviewed": True, "controls": s.s["controls"], "applied": list(applied),
             "measured": {ln["id"]: 0.5 for ln in lines} | (measured or {}), "verdicts": {ln["id"]: ln["id"] not in off for ln in lines},
             "numbers": {"elements": 840_000}, "review": {"by": "checker", "notes": {}, "broken": list(broken), "worth_a_look": list(look)}}
    s.s["builds"] = {"b1": build}
    s.t = {"mode": "build", "words": "", "phase": "must_report", "messages": [], "builds": ["b1"], "best": "b1", "echo": "", "unmet": [],
           "lines": [dict(ln) for ln in lines], "planned": s.s["controls"]}
    return s


def _off(lines, **kw) -> dict:
    return {"lines": lines, "off": [ln["id"] for ln in lines], **kw}


#: ONE MISS FROM EVERY SOURCE THERE IS, each as Opus, the review or the product writes it down
MISSES = {
    AB.WORDS: _off([_line("element_size", {"target": 2.0, "tolerance_pct": 20})]),
    AB.CARD: _off([_line("element_size", {"target": 2.2, "tolerance_pct": 20})], controls=[_size(2.2, "card")]),
    AB.PLAN: _off([_line("element_size", {"target": 1.2, "tolerance_pct": 20})], controls=[_size(1.2, "derived")]),
    AB.ENGINEER: _off([_line("layer_coverage", {"at_least": 90}, kind="needed")]),
    AB.REVIEW: {"broken": [RIDGE]},
    AB.PRODUCT: _off([_line("inverted", {"at_most": 0}, kind="quality", product_floor=True)]),
}


def test_every_source_a_miss_can_come_from_has_its_case_here():
    assert set(MISSES) == set(AB.SOURCES) and {AB.WORDS, AB.CARD} == set(AB.ASKED)
    with pytest.raises(ValueError, match="no source"):
        AB.row("somewhere new", id="X", what="x")


@pytest.mark.parametrize("source", list(MISSES))
def test_only_the_users_words_and_what_they_set_on_the_card_are_ever_counted_as_asked(tmp_path, source):
    s = _session(tmp_path, **MISSES[source])
    got, theirs = s._not_met("b1"), source in AB.ASKED
    assert got["asked_not_met"] == got["asked"] == int(theirs)
    assert [r["source"] for r in got["rows"]] == ([] if source == AB.ENGINEER else [source])
    given, words, record = s._delivering("b1"), s._fallback_words("report"), s.unmet_of("b1")
    assert ("not_met" in given) is ("Not as asked" in words) is theirs
    # whoever set it, what the plan had and what is broken is told; only a working note of Opus's own is no part of the delivery
    held = {AB.PLAN: "card_off", AB.REVIEW: "found_broken", AB.PRODUCT: "found_broken", AB.ENGINEER: "own_targets_off"}
    assert theirs or held[source] in given
    status, listed = _status(_delivered(tmp_path, {"reviewed": True, "met": True, "misses": [], **({"unmet": record} if record else {})}))
    # (nothing was asked and missed, nothing is broken: a pass that names the number of the plan that came out otherwise)
    assert status == ("asks_not_met" if theirs else "passed" if source == AB.ENGINEER else "passed_with_notes" if source == AB.PLAN else "delivered_with_concerns")
    assert len(listed) == (0 if source == AB.ENGINEER else 1)


@pytest.mark.parametrize("found", ["broken", "worth_a_look"])
def test_the_fans_ridge_is_a_fact_beside_four_things_asked_and_four_met(tmp_path, found):
    """"1 of the 5 things you asked for was not met", the fifth a finding of its own review."""
    lines = [_line("element_size", {"target": 2, "tolerance_pct": 20}), _line("layer_count", {"equals": 14}, lid="A2"),
             _line("first_layer", {"target": 0.04, "tolerance_pct": 15}, lid="A3"), _line("layer_growth", {"target": 1.15, "tolerance_pct": 10}, lid="A4"),
             _line("layer_coverage", {"at_least": 90}, lid="N1", kind="needed")]
    s = _session(tmp_path, lines, **{"broken" if found == "broken" else "look": CHK._found([RIDGE])})
    got = s._not_met("b1")
    assert (got["asked"], got["asked_not_met"]) == (4, 0)
    given = s._delivering("b1")
    assert "not_met" not in given and given["found_broken" if found == "broken" else "worth_a_look"]["rows"][0]["where"] == RIDGE["where"]
    assert "asked" not in s._fallback_words("report").lower() and "thins to 0.6 mm (0.602 mm)" in s._fallback_words("report")
    if found == "worth_a_look":                                 # (a sound mesh with a fact to tell: nothing is open on it)
        assert s.unmet_of("b1") == {}
    else:
        assert s.unmet_of("b1")["asks"] == {"total": 4, "missed": 0} and s.unmet_of("b1")["lines"][0].startswith("Found broken: ")


def test_a_size_opus_picked_itself_is_told_as_plainly_and_never_as_asked_for(tmp_path):
    """Lab, 22 Dec 2026: "second order tets, you pick the sizes" ended as "1 of the 6 things you asked for was not met", over Opus's own
    1.2 mm on a tube that came out at 0.79 mm."""
    line = _line("element_size", {"target": 1.2, "tolerance_pct": 25}, says="1.2 mm on the tube")
    s = _session(tmp_path, [line], off=["A1"], controls=[_size(1.2, "derived")], measured={"A1": 0.794})
    assert s.unmet_of("b1") == {"asks": {"total": 0, "missed": 0}, "broken": 0, "lines": ["Not as planned: 1.2 mm on the tube; it came out at 0.794 mm"]}
    given = s._delivering("b1")["card_off"]
    assert given["rows"][0]["built"] == "0.794 mm" and "does not match the card: never say it does" in given["rule"]
    assert "Not as planned: 1.2 mm on the tube (it came out at 0.794 mm)." in s._fallback_words("report")
    # the same row with no line of the checklist on it: read off the build itself
    missed = [{"id": "C1", "op": "size", "missed": [{"field": "size_mm", "what": "size 1.2 mm", "asked": "1.2 mm", "built": "0.79 mm"}]}]
    s = _session(tmp_path / "2", controls=[_size(1.2, "derived")], applied=missed)
    assert [r["source"] for r in s._not_met("b1")["rows"]] == [AB.PLAN] and s._not_met("b1")["asked"] == 0
    s.t["planned"] = [_size(3.0, "derived")]                    # (a try of Opus's own during the run was never on the card)
    assert s._not_met("b1")["rows"] == []


def test_a_row_the_user_set_counts_though_opus_calls_its_line_its_own(tmp_path):
    missed = [{"id": "C1", "op": "size", "missed": [{"field": "size_mm", "what": "size 2.2 mm", "asked": "2.2 mm", "built": "3.1 mm"}]}]
    own = _line("element_size", {"target": 2.2, "tolerance_pct": 60}, kind="needed")
    s = _session(tmp_path, [own], controls=[_size(2.2, "card")], applied=missed)
    assert (s._not_met("b1")["asked_not_met"], s._not_met("b1")["asked"]) == (1, 1)


def test_words_without_a_number_are_theirs_when_they_are_quoted_exactly():
    line = _line("element_size", {"at_least": 20}, bar_is="yours")
    whose = lambda **k: AB.source_of({**line, **k}, said=SAID, plan=[])      # noqa: E731
    assert whose(quote="coarse far out") == AB.WORDS
    assert whose() == whose(quote="very coarse far out") == whose(quote="") == AB.PLAN
    # the list keeps what code found, whatever was written there, and Opus is told which lines are the plan's own
    lines, whose_lines = ACC.sourced([{**line, "source": "words"}], said=SAID, plan=[])
    assert lines[0]["source"] == AB.PLAN and whose_lines.startswith("A1: chosen by you") and ACC.digest(lines) == ACC.digest([line])
    # a mesher they named, and a mesher Opus took
    engine = {"id": "A2", "kind": "asked", "measure": {"what": "engine"}, "equals": "snappy"}
    named = {"op": "engine", "name": "snappy", "sources": {"name": {"from": "user"}}}
    assert (AB.source_of(engine, said=SAID, plan=[named]), AB.source_of(engine, said=SAID, plan=[])) == (AB.WORDS, AB.PLAN)


@pytest.mark.parametrize(("by", "mark", "lead"), [("derived", "passed_with_notes", "Not as planned"), ("card", "asks_not_met", "Not met")])
def test_a_stress_mesh_finer_than_the_sizes_opus_chose_is_delivered_with_notes(tmp_path, by, mark, lead):
    """The user leaves the sizes to Opus, and two places come out finer than its plan: both are listed, and a valid mesh is marked with
    no concern for them. The same two sizes set on the card by the user are what they asked for, and missed."""
    lines = [_line("element_size", {"target": 1.6, "tolerance_pct": 25}, lid="A1", says="1.6 mm on the walls of the holes"),
             _line("element_size", {"target": 2.0, "tolerance_pct": 25}, lid="A2", says="2 mm in the corner")]
    s = _session(tmp_path, lines, off=["A1", "A2"], controls=[_size(1.6, by, "C2"), _size(2.0, by, "C3")], measured={"A1": 1.1, "A2": 1.4})
    s.purpose, s.s["said"] = "fea", ["a mesh for stress, choose the sizes yourself"]
    s.s["builds"]["b1"].update(engine="gmsh", elements=52_000, numbers={"elements": 52_000})
    unmet = s.unmet_of("b1")
    assert [ln.split(":")[0] for ln in unmet["lines"]] == [lead, lead] and "1.1 mm" in unmet["lines"][0] and "1.4 mm" in unmet["lines"][1]
    outcome, listed = _status(_delivered(tmp_path, {"unmet": unmet, "reviewed": True}))
    assert outcome == mark and "1.1 mm" in " ".join(listed) and "1.4 mm" in " ".join(listed)
