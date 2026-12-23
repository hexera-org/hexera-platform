# Responsibility: Verify that a line of the checklist Opus wrote wrongly never reaches the user as something they did not get: the review can
# say that a line measures something else than its words, Opus writes it anew or drops it at any time, and what the card or the user's
# words set is still checked, with or without a line.
# Boundaries: recorded model replies; the numbers are the 18-layer fan's own (lab, 22 Dec 2026); one real gmsh build on a synthetic part.
# Collaborates with: engineer/acceptance.py (corrected, layer_growth), engineer/checker.py (line_is_wrong), engineer/session.py.
from __future__ import annotations

import asyncio
import importlib.util
from types import SimpleNamespace

import pytest
from tests.unit.engineer.recorded import Recorded, _Repeat, decide, derived, locked_ids, reply, result

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import checker as CHK

#: "18 layers growing 1.25" as Opus wrote it: the measure is the height of the whole stack
A4 = {"id": "A4", "says": "layers grow 1.25", "kind": "asked", "measure": {"what": "layer_stack", "where": ["wall"]}, "target": 1.25,
      "tolerance_pct": 10}
RIGHT = {**A4, "measure": {"what": "layer_growth"}}
FLOOR = {"id": "valid", "says": "no inverted elements", "kind": "quality", "product_floor": True, "measure": {"what": "inverted"}, "at_most": 0}
FAN = SimpleNamespace(facts={"layers": {"all": 18}, "wall_layers": {"first_layer_mm": {"built": 0.029}, "whole_stack_mm": {"built": 6.323}}})


def test_the_layers_growth_is_a_measure_of_its_own():
    assert ACC.within(A4, ACC.measure(A4, FAN, "bodyfit")) is False
    assert ACC.measure(RIGHT, FAN, "bodyfit") == pytest.approx(1.25, abs=0.001) and ACC.number_words(RIGHT, 1.25) == "1.25"
    flat = SimpleNamespace(facts={"layers": {"all": 4}, "wall_layers": {"first_layer_mm": {"built": 1.0}, "whole_stack_mm": {"built": 4.0}}})
    assert ACC.measure(RIGHT, flat, "") == pytest.approx(1.0, abs=0.001)
    assert ACC.measure(RIGHT, SimpleNamespace(facts={"layers": {"all": 0}}), "") is None


def test_a_line_is_written_anew_or_dropped_and_the_products_floor_is_not():
    lines = [A4, FLOOR]
    new, done, wrong = ACC.corrected(lines, [{"id": "A4", "line": RIGHT, "why": "it measured the stack"}], lambda r: True, flow=True)
    assert wrong == [] and new == [RIGHT, FLOOR] and done[0]["was"] == A4 and done[0]["now"] == RIGHT
    assert ACC.corrected(lines, [{"id": "A4", "drop": True, "why": "said twice"}], lambda r: True)[0] == [FLOOR]
    for bad in ([{"id": "valid", "drop": True, "why": "x"}], [{"id": "A4", "drop": True}], [{"id": "A9", "drop": True, "why": "x"}], [], None,
                [{"id": "A4", "why": "x"}], [{"id": "A4", "line": {**RIGHT, "target": None}, "why": "x"}]):
        same, done, wrong = ACC.corrected(lines, bad, lambda r: True)
        assert same is lines and done == [] and wrong, bad


def test_the_review_says_a_line_is_written_wrongly_and_it_then_judges_nothing():
    """The fan's review passed the line and said why; code failed it all the same on 6.323 for 1.25."""
    said = {"lines": [{"id": "A4", "pass": True, "line_is_wrong": "the height of the whole stack"},
                      {"id": "valid", "pass": False, "line_is_wrong": "nothing"}], "summary": "as asked"}
    got = asyncio.run(CHK.judge(Recorded([reply(("verdict", said))]), review={}, lines=[A4, FLOOR], measured={"A4": 6.323, "valid": 3}))
    assert got["verdicts"] == {"A4": None, "valid": False} and got["lines_wrong"] == ["A4"] and "height of the whole stack" in got["notes"]["A4"]
    plain = {"lines": [{"id": "A4", "pass": True}, {"id": "valid", "pass": True}]}
    got = asyncio.run(CHK.judge(Recorded([reply(("verdict", plain))]), review={}, lines=[A4, FLOOR], measured={"A4": 6.323, "valid": 0}))
    assert got["verdicts"]["A4"] is False and "lines_wrong" not in got


SIZE = {"id": "A1", "says": "6 mm cells", "kind": "asked", "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 40}
WRONG = {"id": "A2", "says": "6 mm cells everywhere", "kind": "asked", "measure": {"what": "element_count"}, "target": 6.0, "tolerance_pct": 10}
FIXED = {**SIZE, "id": "A2", "says": "6 mm cells everywhere"}


def _by_the_number():
    return _Repeat(lambda messages: reply(("verdict", {"lines": [{"id": i, "pass": True} for i in locked_ids(messages)], "summary": "read"})))


def _run(tmp_path, *replies, checker=None):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import session
    tmp_path.mkdir(parents=True, exist_ok=True)
    eng = Recorded([reply(("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("6 mm")}}),
                          ("state_plan", {"message": "Blocks at 6 mm.", "acceptance": [SIZE, WRONG]}), ("build", {})),
                    reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()), *replies],
                   when_empty=reply(("report", {"message": "Your mesh is ready: 6 mm blocks."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker or _by_the_number())
    return s, asyncio.run(s.turn("blocks at 6 mm")), eng


needs_gmsh = pytest.mark.skipif(importlib.util.find_spec("gmsh") is None, reason="needs gmsh")


@needs_gmsh
def test_a_wrong_line_put_right_after_the_review_is_nothing_the_user_missed(tmp_path):
    fix = reply(("correct_checklist", {"changes": [{"id": "A2", "line": FIXED, "why": "it measured the number of elements"}]}))
    s, _out, eng = _run(tmp_path / "a", reply(("report", {"message": "x"})), checker=_by_the_number())
    assert s.unmet_of("b1")["asks"] == {"total": 2, "missed": 1}              # (left as it is: the fault)
    s, _out, eng = _run(tmp_path / "b", fix, reply(decide()))
    assert s.unmet_of("b1") == {} and s.s["builds"]["b1"]["verdicts"]["A2"] is True
    assert result(eng.requests[-1][0], "correct_checklist")["measured_now"]["b1"]["A2"]["inside_its_bar"] is True


@needs_gmsh
def test_it_can_be_put_right_when_only_the_report_is_left_and_the_review_reads_what_changed(tmp_path):
    seen = []

    def review(messages):
        seen.append(str(messages))
        return reply(("verdict", {"lines": [{"id": i, "pass": True} for i in locked_ids(messages)], "summary": "read"}))
    s, _out, eng = _run(tmp_path, reply(decide()), reply(("correct_checklist", {"changes": [{"id": "A2", "drop": True, "why": "the same as A1"}]})),
                        checker=_Repeat(review))
    assert s.t["phase"] == "done" and s.unmet_of("b1") == {} and [ln["id"] for ln in s.t["lines"]][:1] == ["A1"]
    assert "A2" not in s.s["builds"]["b1"]["verdicts"] and any("checklist_corrected" in m and "the same as A1" in m for m in seen)


@needs_gmsh
def test_a_line_dropped_never_hides_what_the_card_set(tmp_path):
    s, _out, _eng = _run(tmp_path, reply(("correct_checklist", {"changes": [{"id": "A1", "line": {**SIZE, "target": 9.0, "kind": "needed"}, "why": "coarser is fine"},
                                                                              {"id": "A2", "drop": True, "why": "x"}]})), reply(decide()))
    b = s.s["builds"]["b1"]
    b["controls"] = [{"id": "c1", "op": "size", "size_mm": 6.0, "sources": {"size_mm": {"from": "user"}}}]
    b["applied"] = [{"id": "c1", "missed": [{"field": "size_mm", "what": "cell size about 6 mm", "asked": "about 6 mm", "built": "9 mm"}]}]
    b["verdicts"]["A1"] = True
    got = s._not_met("b1")
    assert [r["what"] for r in got["rows"]] == ["cell size about 6 mm"] and got["asked_not_met"] == 1
