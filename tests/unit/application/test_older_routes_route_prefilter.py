# Responsibility: Verify the route pre-filter before the plan step (purpose_map.opus_route) and Opus's override of it
#   (purpose_map.with_route_set, kept by its set_route): words the patterns misread or miss go where Opus read them, and
#   every reader of the route agrees - the part check's stage (fea_check.stage_route) and the intake (reading_for).
#   With nothing set by Opus, the patterns still decide as they did.
# Boundaries: pure functions over the conversation; the tool's own record is tested in test_older_routes_route_tool.
from __future__ import annotations

import pytest

from meshpipeline.application import fea_check
from meshpipeline.application import purpose_map as pm


def _said(*words: str) -> list[dict]:
    return [{"role": "user", "content": w} for w in words]


# ------------------------------------------------------------------------------- the patterns, when Opus said nothing
@pytest.mark.parametrize(("words", "kind", "topology"), [
    ("Structural FEA of this bracket, a solid mesh", pm.OPUS_FEA, ""),
    ("check whether this bracket holds 5 kN", pm.OPUS_FEA, ""),
    ("air around the wing", pm.OPUS_CFD, "external"),
    ("hydraulic pressure drop through the valve", pm.OPUS_CFD, "internal"),
    ("for OpenFOAM", pm.OPUS_UNSAID, ""),                      # a flow, through or around not said: Opus asks
    ("mesh this wing", pm.OPUS_UNSAID, ""),                    # nothing said
    ("a shell model with CQUAD4 for Femap", pm.OPUS_NOT, ""),  # a shell: the shell route
])
def test_with_nothing_set_the_patterns_still_decide(words, kind, topology):
    got, reading = pm.opus_route(_said(words))
    assert got == kind and reading.topology == topology


@pytest.mark.parametrize(("words", "topology"), [
    ("CFD around the heat sink", "external"),
    ("external aerodynamics of the car, including the brake cooling ducts", "external"),
    ("internal flow through the cooling jacket", "internal"),
    ("coolant flow through this manifold", "internal"),
])
def test_cooling_words_on_an_uploaded_part_are_a_flow_opus_meshes(words, topology):
    # (the patterns call these electronics cooling, whose uploaded-part case the stage checks as a flow and runs as CFD)
    assert pm.read_purpose(words).route == pm.ROUTE_ELECTRONICS
    got, reading = pm.opus_route(_said(words))
    assert got == pm.OPUS_CFD and reading.route == pm.ROUTE_FLOW and reading.topology == topology


def test_cooling_words_with_no_flow_kind_leave_the_purpose_open_for_opus():
    got, _ = pm.opus_route(_said("cooling of this PCB enclosure with 3 fans, 40 W"))
    assert got == pm.OPUS_UNSAID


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
    kept = pm.with_route_set(_said(words), analysis)
    got, reading = pm.opus_route(kept)
    assert got == kind and reading.route == route
    assert pm.reading_for(kept).route == route              # the intake reads the same route
    assert fea_check.stage_route(None, kept) == stage       # and the part check opens on it


def test_opus_s_fea_is_its_solid_whatever_shell_words_the_patterns_find():
    words = _said("the outer shell of the pump housing: stress analysis please")    # (a housing's shell, a part)
    assert pm.opus_route(words)[0] != pm.OPUS_FEA
    assert pm.opus_route(pm.with_route_set(words, "fea"))[0] == pm.OPUS_FEA


def test_opus_says_a_route_it_does_not_mesh_and_the_stage_still_opens_on_the_analysis():
    words = _said("Ich brauche ein Schalenmodell aus der Mittelfläche")     # a shell model from the mid-surface
    assert pm.opus_route(words)[0] == pm.OPUS_UNSAID                       # (the patterns: nothing said)
    kept = pm.with_route_set(words, "fea", opus=False)
    assert pm.opus_route(kept)[0] == pm.OPUS_NOT
    assert pm.reading_for(kept).route == pm.ROUTE_FEA and fea_check.stage_route(None, kept) == "fea"
    again = pm.with_route_set(kept, "fea")                                  # Opus says it meshes it after all
    assert pm.OPUS_OFF not in again[-1] and pm.opus_route(again)[0] == pm.OPUS_FEA


def test_opus_s_route_holds_over_later_words_that_name_no_analysis():
    kept = pm.with_route_set(_said("CFD around the heat sink"), "external_cfd") + _said(
        "make the fins finer, they are 2 mm thick", "and it has to hold 5 kN")
    got, reading = pm.opus_route(kept)
    assert got == pm.OPUS_CFD and reading.topology == "external"


def test_a_later_message_that_names_another_analysis_outright_is_the_latest_word():
    kept = pm.with_route_set(_said("análisis estructural de esta pieza"), "fea") + _said(
        "actually run CFD on it instead, air flowing around it")
    got, reading = pm.opus_route(kept)
    assert got == pm.OPUS_CFD and reading.route == pm.ROUTE_FLOW


def test_a_later_route_opus_set_beats_its_earlier_one():
    kept = pm.with_route_set(_said("análisis estructural de esta pieza"), "fea", opus=False)
    kept = pm.with_route_set(kept + _said("nein, doch Strömung durch das Rohr"), "internal_cfd")
    got, reading = pm.opus_route(kept)
    assert got == pm.OPUS_CFD and reading.topology == "internal"


def test_a_route_that_is_not_one_changes_nothing():
    words = _said("mesh this wing")
    assert pm.with_route_set(words, "electronics") == words
    assert pm.with_route_set([], "fea") == []
