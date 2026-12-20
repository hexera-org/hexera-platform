# Responsibility: Verify that places named by their shape in FEA notes (thin edges, roots) never turn into a whole part made finer.
"""NOTE-30."""
from __future__ import annotations

from meshpipeline.engines import fea_part_sizes as PS
from meshpipeline.engines import fea_place_words as FW

ASK = ("Structural FEA mesh of this part for Nastran. Fine elements at the leading and trailing edges and the "
       "blade roots")


def test_the_places_are_read_from_the_ask():
    assert FW.places_in(ASK) == ["thin_edges", "roots"]
    assert FW.places_in("The trailing edge is where it was cut.") == []          # no ask for finer
    assert FW.places_in("refine the neck") == ["roots"]
    assert FW.places_in("") == []


def test_the_parts_reader_never_makes_whole_parts_finer_for_these_words():
    ps = {"status": "used", "features": {}, "parts": [],
          "entries": [{"ask": "refine", "parts": ["Part_1", "Part_2"], "quote": ASK}]}
    assert PS.sizes_of(ps) == {}
    plain = {**ps, "entries": [{"ask": "refine", "parts": ["Part_1"], "quote": "make Part_1 finer"}]}
    assert PS.sizes_of(plain)["Part_1"]["scale"] == 0.5
