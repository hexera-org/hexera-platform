# Responsibility: Verify the unit a sentence names is read with its slips ("metrees", "milimetres") and that words which
# only look like a unit ("meteor", "mere") never are one.
# Boundaries: the words alone (agents/intake/unit_clarification); what a named unit does is test_unit_change_in_chat's.
from __future__ import annotations

import random

import pytest

import meshpipeline.agents.intake.unit_clarification as uc
from meshpipeline.contracts.geometry_units import LengthUnit


# ----------------------------------------------------------------------- slips ----
@pytest.mark.parametrize("said,unit", [
    ("metrees", LengthUnit.metre), ("metrse", LengthUnit.metre), ("metrrs", LengthUnit.metre),
    ("milimetres", LengthUnit.millimetre), ("millimetrs", LengthUnit.millimetre), ("milimeters", LengthUnit.millimetre),
    ("inchs", LengthUnit.inch), ("centimetrs", LengthUnit.centimetre), ("its in metrees", LengthUnit.metre),
    ("The file uses metres", LengthUnit.metre),
])
def test_a_unit_word_with_a_slip_is_that_unit(said, unit):
    assert uc.stated_unit(said) is unit


@pytest.mark.parametrize("said", ["meteor", "letters", "centre", "matters", "meterage", "inchworm"])
def test_words_that_only_look_like_units_are_not_units(said):
    assert uc.stated_unit(said) is None
    assert uc.stated_unit(f"the file is {said}") is None


# ----------------------------------------------------------------------- the fuzz ----
_SAYINGS = ["the file is in {u}", "units are {u}", "it's in {u}", "the model was drawn in {u}",
            "The file uses {u}", "coordinates are in {u}", "everything is in {u}", "{U}"]
_SPELL = {LengthUnit.millimetre: ["mm", "millimetres", "millimeters", "MM", "milimetres"],
          LengthUnit.metre: ["metres", "meters", "metre", "metrse"],
          LengthUnit.inch: ["inches", "inch", "inchs"], LengthUnit.centimetre: ["cm", "centimetres"]}
_OPENINGS = ["water through this pipe elbow at 2 m/s", "air over the wing at 50 m/s", "flow through the duct"]


def _fuzz():
    rng = random.Random(20260929)
    out = []
    for unit, spellings in _SPELL.items():
        for say in _SAYINGS:
            for sp in spellings:
                text = say.format(u=sp, U=sp)
                opening = rng.choice(_OPENINGS)
                out.append((rng.choice((f"{opening}. {text}.", f"{text}, {opening}", text)), unit))
    return out


@pytest.mark.parametrize("said,unit", _fuzz())
def test_every_way_of_stating_the_unit_is_read(said, unit):
    if said.lower().startswith(tuple(s.split("{")[0].lower() for s in _SAYINGS if not s.startswith("{"))) \
            or any(k in said.lower() for k in ("file", "units are", "it's in", "drawn in", "coordinates", "everything")):
        assert uc.stated_unit(said) is unit, said


@pytest.mark.parametrize("said", ["it is a mere formality, no idea about units", "mere", "metro", "inched along",
                                  "the metes and bounds", "a meteor"])
def test_real_words_one_letter_from_a_unit_are_never_a_unit(said):
    # review on #92: "mere" was repaired into "metre" and taken as the file's unit
    assert uc.stated_unit(said) is None, said
