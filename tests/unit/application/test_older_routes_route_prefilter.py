# Responsibility: Verify the route pre-filter before the plan step (purpose_map.opus_route) and Opus's override of it
#   (purpose_map.with_route_set, kept by its set_route): words the patterns misread or miss go where Opus read them, and
#   every reader of the route agrees - the part check's stage (fea_check.stage_route) and the intake (reading_for).
#   With nothing set by Opus, no pattern decides (decision 3, 20 Dec): the route is open and Opus reads the words.
# Boundaries: pure functions over the conversation; the tool's own record is tested in test_older_routes_route_tool.
from __future__ import annotations

import pytest
from tests.unit.said_route import said_route

from meshpipeline.application import fea_check
from meshpipeline.application import purpose_map as pm


def _said(*words: str) -> list[dict]:
    return [{"role": "user", "content": w} for w in words]


# ---------------------------------------------------------------------------- no pattern decides, when Opus said nothing
@pytest.mark.parametrize("words", [
    "Structural FEA of this bracket, a solid mesh",
    "check whether this bracket holds 5 kN",
    "air around the wing",
    "hydraulic pressure drop through the valve",
    "for OpenFOAM",
    "mesh this wing",
    "a shell model with CQUAD4 for Femap",                 # (a shell ask is Opus's to read and hand over)
    "2D plane stress model of this bracket",
    "CFD around the heat sink",                             # (cooling words: the patterns' electronics cooling)
    "coolant flow through this manifold",
    "cooling of this PCB enclosure with 3 fans, 40 W",
])
def test_with_nothing_set_no_pattern_decides(words):
    got, reading = pm.opus_route(_said(words))
    assert got == pm.OPUS_UNSAID and reading.route == "" and reading.topology == ""


# --------------------------------------------------------------------------------------------- Opus's reading wins
@pytest.mark.parametrize(("words", "analysis", "kind", "route", "stage"), [
    ("stress in the pipe wall from the water flowing through it", "fea", pm.OPUS_FEA, pm.ROUTE_FEA, "fea"),
    ("análisis estructural de esta pieza", "fea", pm.OPUS_FEA, pm.ROUTE_FEA, "fea"),
    ("Festigkeitsberechnung dieses Bauteils", "fea", pm.OPUS_FEA, pm.ROUTE_FEA, "fea"),
    ("simulación del flujo de aire alrededor del coche", "external_cfd", pm.OPUS_CFD, pm.ROUTE_FLOW, "flow"),
    ("Strömung durch das Rohr", "internal_cfd", pm.OPUS_CFD, pm.ROUTE_FLOW, "flow"),
    ("quiero una malla para CFD externo", "external_cfd", pm.OPUS_CFD, pm.ROUTE_FLOW, "flow"),
    ("wind loads on this sign", "fea", pm.OPUS_FEA, pm.ROUTE_FEA, "fea"),
])
def test_opus_s_route_wins_over_words_the_patterns_misread_or_miss(words, analysis, kind, route, stage):
    before, _ = pm.opus_route(_said(words))
    assert before != kind                                   # (the patterns alone get it wrong, or leave it open)
    kept = said_route(_said(words), analysis)
    got, reading = pm.opus_route(kept)
    assert got == kind and reading.route == route
    assert pm.reading_for(kept).route == route              # the intake reads the same route
    assert fea_check.stage_route(None, kept) == stage       # and the part check opens on it


def test_opus_s_fea_is_its_solid_whatever_shell_words_the_patterns_find():
    words = _said("the outer shell of the pump housing: stress analysis please")    # (a housing's shell, a part)
    assert pm.opus_route(words)[0] != pm.OPUS_FEA
    assert pm.opus_route(said_route(words, "fea"))[0] == pm.OPUS_FEA


def test_opus_s_route_holds_over_later_words_that_name_no_analysis():
    kept = said_route(_said("CFD around the heat sink"), "external_cfd") + _said(
        "make the fins finer, they are 2 mm thick", "and it has to hold 5 kN")
    got, reading = pm.opus_route(kept)
    assert got == pm.OPUS_CFD and reading.topology == "external"


def test_a_later_message_never_changes_opus_s_route_by_rule():
    # (Opus reads that message and sets the route again itself: set_route, or reopen_part_check after the check)
    kept = said_route(_said("análisis estructural de esta pieza"), "fea") + _said(
        "actually run CFD on it instead, air flowing around it")
    got, reading = pm.opus_route(kept)
    assert got == pm.OPUS_FEA and reading.route == pm.ROUTE_FEA


def test_a_later_route_opus_set_beats_its_earlier_one():
    kept = list(_said("análisis estructural de esta pieza"))
    kept = said_route(kept + _said("nein, doch Strömung durch das Rohr"), "internal_cfd")
    got, reading = pm.opus_route(kept)
    assert got == pm.OPUS_CFD and reading.topology == "internal"


def test_nothing_said_sets_nothing():
    assert said_route([], "fea") == []
