# Responsibility: Pin wave 4's FEA-engine words (fea D1, D2, D4, D7 and decision 2): a kept route's lines never call a
# model "Opus" when the route is not Opus's, never speak in the first person or promise a typed word action, and the
# gmsh builder's prompt no longer describes the 3D structural solid it never receives.
# Boundaries: text only - nothing is planned, meshed or asked of a model.
from __future__ import annotations

import re

from meshpipeline.engines import fea_driver as FD
from meshpipeline.engines import shell_ai_fix, shell_ai_loop
from meshpipeline.engines.gmsh import builder_guidance, pack

_FIRST_PERSON = re.compile(r"\b(I|I'll|I've|me|my)\b")


def test_the_shell_ai_loop_words_never_name_opus():
    # the loop asks the shell_fixer route (engines/shell_ai_settings), which is not Opus by default (fea D1)
    for words in (*shell_ai_fix.STOP_WORDS.values(), *shell_ai_loop.NOT_RUN_WORDS.values(), shell_ai_loop.UNDONE_WORDS):
        assert "Opus" not in words, words


def test_the_solid_instead_line_is_a_plain_notice():
    # fea D4: no "tell me what to change first" - the run is Opus's from here and no code acts on it
    words = FD.solid_instead_words("the walls could not be measured")
    assert not _FIRST_PERSON.search(words) and "tell" not in words.lower()
    assert words.endswith("the result says how it went.")


def test_the_held_and_ask_lines_promise_no_typed_words():
    # decision 2: what a run with a count does, never "type an element count"
    for words in (FD.held_words(9_000_000, 3_000_000, 3_000_000), FD.ask_words(9_000_000, 3_000_000)):
        assert "type" not in words.lower() and "say" not in words.lower() and not _FIRST_PERSON.search(words)


def test_the_gmsh_builder_prompt_serves_cfd_and_2d_only():
    # fea D7: a 3D structural solid is meshed by Opus (fea_driver.driver_for), never by the builder
    assert "base plate" not in pack.GMSH_SYSTEM and "where the user said the force acts" not in pack.GMSH_SYSTEM
    assert "For a structural job that closed volume is the solid body" not in pack.GMSH_SYSTEM
    assert "2D PLANAR" in pack.GMSH_SYSTEM and "supplied fluid domain" in pack.GMSH_SYSTEM
    assert "SOLID" not in builder_guidance.BRIEFING.geometry_line
    assert builder_guidance.BRIEFING.domain_default != "structural FEA"
