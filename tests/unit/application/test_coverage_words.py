"""WORD-tmp6: a reviewer note says one measured layer-coverage figure per wall (S09-12, C-10)."""
from __future__ import annotations

from meshpipeline.application import coverage_words as CW

CAR = {"layer_coverage_pct": 25.47, "layers_requested": 10, "layer_area_full_pct": 20.3, "layer_area_any_pct": 38.0, "per_patch_layers": {
    "body": {"target": 10, "layers": 10, "coverage_pct": 24.1, "area_with_full_layers": 0.19},
    "wheels": {"target": 10, "layers": 10, "coverage_pct": 31.2, "area_with_full_layers": 0.24},
    "ground": {"target": 0, "layers": 0, "coverage_pct": 0.0}}}


def test_a_finding_with_three_figures_for_one_wall_says_the_measured_one_once():
    finding = ("Measured layer coverage is only 25.47%. All 10 layers occur on 74.83% of wall area and at least one "
               "layer on 90.42%. The stack thins at the sharp rear edges.")
    said = CW.one_figure(finding, CAR)
    assert "74.83" not in said and "90.42" not in said
    # the measured shares once, in the page's words, with each wall's own
    assert said == ("The stack thins at the sharp rear edges. "             # what holds is kept
                    "Measured: all 10 wall layers on 20.3% of the walls, fewer on 17.7%, none on 62% (every layer: body 19%, "
                    "wheels 24%).")


def test_over_a_hundred_percent_is_never_said():
    q = {"layer_coverage_pct": 93.32, "per_patch_layers": {"hull": {"target": 15, "coverage_pct": 93.32}}}
    finding = ("93.32% requested-cell coverage, mean 14.541 of 15 layers, and at least one layer over 100% of wall "
               "area. All 15 layers occur over 92.57%.")
    said = CW.one_figure(finding, q)
    assert "100%" not in said and "92.57" not in said
    assert said == "Measured: 93.3% of the wall layers asked were built."


def test_a_bar_the_sentence_states_is_not_a_figure_to_check():
    said = "Layers cover 25.5% of the wall; the check needs 80%."
    assert CW.check(said, CW.facts(CAR)) == ""
    assert CW.one_figure(said, CAR) == said


def test_a_finding_about_something_else_is_left_as_it_is():
    said = "Cells degrade at the sharp trailing edge: 12% of them are skewed past 0.9."
    assert CW.one_figure(said, CAR) == said


def test_with_no_measured_figure_only_the_impossible_goes():
    said = CW.one_figure("All 5 layers cover 104% of the wall. The wake is coarse.", {})
    assert said == "The wake is coarse."


def test_the_guard_names_why():
    f = CW.facts(CAR)
    assert CW.check("At least one layer on 101% of the wall.", f) == "over 100%"
    assert CW.check("All 10 layers occur on 74.83% of wall area.", f) == "not the measured figure"
    assert CW.check("The wheels' layers cover 31% of their faces.", f) == ""
    assert CW.check("At least one layer on 38% of the wall, all 10 on 20%.", f) == ""       # (both measured: neither is dropped)
