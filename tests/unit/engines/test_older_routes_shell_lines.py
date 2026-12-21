# Responsibility: Verify a kept shell route's line says a plain fact, never an ask to type (re-audit 8 fea D16): the
#   part-smaller-than-one-element stop (gmsh/shell_adapter.too_small_words).
# Boundaries: the pure words function only.
from __future__ import annotations

import pytest

pytest.importorskip("gmsh")


def test_a_part_smaller_than_one_element_is_said_as_a_fact():
    from meshpipeline.engines.gmsh.shell_adapter import too_small_words
    words = too_small_words((0.0, 0.0, 0.0, 12.0, 5.0, 1.0), 1.0, 20.0)
    assert words.startswith("the part is only 12 mm across and every face of it is smaller than one 20 mm element")
    assert "under about 1.2 mm (a tenth of the part) would fit it" in words
    assert "ask for" not in words and "check the" not in words
