# Responsibility: Verify what the run's trace keeps of a checklist line for the page (engineer/build_trace.held_to): what its number is
#   held to and the number the mesh has, both with their unit; "asked" only where the user gave the number.
# Boundaries: pure: one line and one number. How a row says them is tests/unit/workspace/test_build_graph_fixes.py.
from __future__ import annotations

import pytest

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import build_trace as BT

ASKED = {"kind": "asked", "source": "words"}


def _line(what: str, more: dict, **bar) -> dict:
    return {"id": "L1", "says": "as the line says it", "measure": {"what": what, "where": ["P1"]}, **more, **bar}


@pytest.mark.parametrize(("line", "got", "bar", "built"), [
    (_line("element_size", ASKED, target=1.2, tolerance_pct=20), 0.7937, "asked 1.2 mm", "0.794 mm"),
    (_line("through_wall", ASKED, at_least=2), 1.494, "asked at least 2", "1.49"),
    (_line("kind_share", ASKED, at_least=99), 92.4, "asked at least 99%", "92.4%"),
    (_line("layer_count", {"kind": "asked", "source": "card"}, equals=19), 12, "asked 19", "12"),
    (_line("element_count", ASKED, at_most=20000000), 24500000, "asked at most 20,000,000", "24,500,000"),
    # what nobody asked is never called asked: a number of the card Opus chose, its own aim, the product's or a solver's limit
    (_line("first_layer", {"kind": "asked", "source": "plan"}, target=0.029, tolerance_pct=15), 0.051, "planned 0.029 mm", "0.051 mm"),
    (_line("element_size", {"kind": "needed", "source": "engineer"}, target=3.0, tolerance_pct=25), 4.1, "aimed at 3 mm", "4.1 mm"),
    (_line("max_non_ortho", {"kind": "quality", "source": "product"}, at_most=70), 75.7, "limit 70 degrees", "75.7 degrees"),
    (_line("layer_coverage", {"kind": "needed"}, at_least=90), 41.25, "limit 90%", "41.2%"),
    (_line("element_size", {"kind": "asked", "bar_is": "yours"}, at_most=3.9), 5.0, "limit 3.9 mm", "5 mm"),
])
def test_a_line_says_what_it_is_held_to_and_what_was_built_with_the_unit(line, got, bar, built):
    assert BT.held_to(line, got) == {"bar": bar, "built": built}


def test_the_shape_measure_has_a_plain_name_for_a_row():
    line = _line("min_quality", {"kind": "quality", "source": "product"}, at_least=0.1)
    assert BT.held_to(line, 0.06) == {"row": "worst shape", "bar": "limit 0.1", "built": "0.06"}


@pytest.mark.parametrize(("line", "got"), [
    (_line("by_eye", ASKED), None), (_line("engine", ASKED, equals="a mesher"), "another"), (_line("element_order", ASKED, equals=2), 1),
    (_line("inverted", {"kind": "quality"}, at_most=0), 3), (_line("element_size", ASKED, target=1.2, tolerance_pct=20), None),
])
def test_a_line_with_no_number_to_hold_says_none(line, got):
    assert BT.held_to(line, got) == {}


def test_a_place_with_two_sizes_says_both():
    line = _line("element_size", ASKED, target=1.2, tolerance_pct=20)
    assert BT.held_to(line, 1.31, "1.31 mm round it, 2.86 mm along it")["built"] == "1.31 mm round it, 2.86 mm along it"


def test_every_measure_can_be_said():
    for what in ACC.MEASURES:
        got = BT.held_to(_line(what, ASKED, at_most=5.0), 6.0)
        assert set(got) <= {"row", "bar", "built"} and (what in BT.NO_BAR or got["bar"].startswith("asked at most 5")), what


def test_the_trace_keeps_them_with_the_line():
    line = _line("element_size", ASKED, target=1.2, tolerance_pct=20)
    rec = {"ok": True, "measured": {"L1": 0.7937}, "verdicts": {"L1": False}}
    row = BT.trace_of({"builds": {"b1": rec}}, {"builds": ["b1"], "lines": [line]})["builds"][0]
    assert row["checklist"] == [{"id": "L1", "says": "as the line says it", "measured": 0.7937, "bar": "asked 1.2 mm", "built": "0.794 mm", "passed": False}]
