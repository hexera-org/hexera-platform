# Responsibility: Verify that a target Opus set itself is its own working note: it can bring Opus back to a mesh, it never marks a
# delivered one as short of something, and cells finer than it are no miss; and that Opus's own number on the user's loose words
# never overrules the review's look at them.
# Boundaries: a real gmsh build on a synthetic part with recorded model replies; no database.
# Collaborates with: engineer/acceptance.py (own_target, own_bar), engineer/session.py (_not_met, _own_off), engineer/checker.py.
from __future__ import annotations

import asyncio
import importlib.util

import pytest
from tests.unit.engineer.recorded import Recorded, _Repeat, decide, derived, locked_ids, reply, result

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import ready_mesh as RM

SIZE = {"what": "element_size", "where": ["all"]}
OWN = {"id": "N1", "says": "about 0.6 mm round the tap", "kind": "needed", "measure": SIZE, "target": 0.6, "tolerance_pct": 30}
THEIRS = {**OWN, "id": "A1", "kind": "asked"}


def test_cells_finer_than_an_own_target_are_no_miss_and_finer_than_asked_still_are():
    """Live manifold, 22 Dec 2026: 0.364 mm for the 0.6 mm Opus had aimed at put a concern on a good mesh."""
    assert ACC.within(OWN, 0.364) is True and ACC.miss(OWN, 0.364) == 0.0
    assert ACC.within(OWN, 0.9) is False and ACC.miss(OWN, 0.9) > 0
    assert ACC.within(THEIRS, 0.364) is False
    floor = {"id": "valid", "kind": "quality", "product_floor": True, "measure": {"what": "inverted"}, "at_most": 0}
    assert ACC.own_target(OWN) and not ACC.own_target(THEIRS) and not ACC.own_target(floor)


def test_the_engineers_own_number_on_their_words_is_told_and_judges_nothing():
    """Live elbow, 22 Dec 2026: "hexahedra in the middle" was there in the cut and failed on Opus's own half of the cells."""
    line = {"id": "A4", "says": "hexahedra fill the middle", "kind": "asked", "bar_is": "yours",
            "measure": {"what": "kind_share", "kind": "hexahedra"}, "at_least": 50}
    assert ACC.within(line, 2.35) is None and ACC.miss(line, 2.35) == 0.0
    assert ACC.within({**line, "bar_is": "theirs"}, 2.35) is False
    assert ACC.within({**line, "kind": "needed"}, 2.35) is False            # (Opus's own line still tells Opus)


def test_the_ready_mesh_meets_what_was_asked_whatever_opus_aimed_at():
    rec = {"measured": {"A1": 0.6, "N1": 1.2}, "elements": 10}
    row = RM.row_of("b1", rec, [THEIRS, OWN])
    assert row["meets_everything_asked"] is True and [m.get("your_own_target") for m in row["misses"]] == ["nobody asked for it"]
    assert RM.row_of("b1", {"measured": {"A1": 1.2, "N1": 0.6}}, [THEIRS, OWN])["meets_everything_asked"] is False


def _run(tmp_path, checker, lines, *replies, words="blocks at 6 mm"):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import session
    eng = Recorded([reply(("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("6 mm")}}),
                          ("state_plan", {"message": "Blocks at 6 mm.", "acceptance": lines}), ("build", {})),
                    reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()), *replies],
                   when_empty=reply(("report", {"message": "Your mesh is ready: 6 mm blocks."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker)
    return s, asyncio.run(s.turn(words)), eng


def _fails(*bad):
    return _Repeat(lambda messages: reply(("verdict", {"lines": [
        {"id": i, "pass": i not in bad, "note": "off" if i in bad else ""} for i in locked_ids(messages)], "summary": "read"})))


@pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")
def test_a_mesh_off_opuss_own_target_goes_out_with_nothing_not_met(tmp_path):
    asked = {"id": "A1", "says": "6 mm blocks", "kind": "asked", "measure": SIZE, "target": 6, "tolerance_pct": 40}
    own = {"id": "N1", "says": "about 2 mm in the corners", "kind": "needed", "measure": SIZE, "target": 2, "tolerance_pct": 10}
    s, out, eng = _run(tmp_path, _fails("N1"), [asked, own])
    assert out.delivered == "b1" and s.t["sendbacks"] == 0
    assert s.unmet_of("b1") == {} and not s._has_misses("b1")
    told = result(eng.requests[-1][0], "decide")
    assert any("N1" in w and "never something not met" in w for w in told["weigh"])
    given = told["delivering"]
    assert "not_met" not in given and "N1" not in given["verdicts"] and given["own_targets_off"]["rows"][0]["id"] == "N1"
    assert "not met" not in s.said_by_code().lower() if hasattr(s, "said_by_code") else True


@pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")
def test_an_own_line_the_review_judged_by_eye_comes_back_to_opus_once_and_never_as_not_met(tmp_path):
    asked = {"id": "A1", "says": "6 mm blocks", "kind": "asked", "measure": SIZE, "target": 6, "tolerance_pct": 40}
    own = {"id": "N1", "says": "even rows", "kind": "needed", "measure": {"what": "by_eye", "look_for": "even rows"}}
    s, out, eng = _run(tmp_path, _fails("N1"), [asked, own], reply(decide()))
    assert out.delivered == "b1" and len(s.t["decisions"]) == 2
    first = [m for m, _t in eng.requests if result(m, "decide").get("review") == "passed what was asked"]
    assert first and s.unmet_of("b1") == {}


@pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")
def test_a_line_that_was_asked_still_goes_out_as_not_met(tmp_path):
    asked = {"id": "A1", "says": "2 mm blocks", "kind": "asked", "measure": SIZE, "target": 2, "tolerance_pct": 10}
    s, out, _eng = _run(tmp_path, _fails("A1"), [asked], reply(decide()), words="blocks at 2 mm, 6 mm to begin with")
    assert out.delivered == "b1" and s.unmet_of("b1")["asks"] == {"total": 1, "missed": 1} and s._has_misses("b1")
