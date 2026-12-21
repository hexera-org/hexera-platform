# Responsibility: Verify the intake's system text says what the code does (re-audit 9 intake D5-D7, wave 10 decision 4):
#   the application chooses the engine and nobody is asked (a typed engine wins), only the Proceed button starts the
#   run, and a cell count the user volunteers is kept as their note, never dropped.
# Boundaries: the composed system text (system.txt plus INTAKE_PROMPT_BLOCKS) and the tool schema; no model is called.
from __future__ import annotations

from meshpipeline.agents.intake import agent as intake


def _system() -> str:
    return intake.compose_intake_system()


def _tool(name: str) -> dict:
    return next(t["function"] for t in intake.INTAKE_TOOLS if t["function"]["name"] == name)


def test_no_engine_question_or_confirmation_is_described():
    s = _system()
    assert "confirm_engine_selection" not in s
    assert "one-line engine question" not in s and "the user confirms it" not in s
    assert "explicitly agrees" not in s
    assert "the APPLICATION chooses the engine" in s and "nobody is asked" in s
    for _name, purpose, _build in intake.INTAKE_PROMPT_BLOCKS:
        assert "its one question" not in purpose and "asked once, as a proposal" not in purpose, purpose


def test_the_engine_source_describes_no_question():
    props = _tool("submit_requirements")["parameters"]["properties"]
    assert "engine question" not in props["engine_source"]["description"]
    assert "THEY CONFIRMED" not in props["mesh_engine"]["description"]
    assert "nobody was asked" in props["engine_source"]["description"]


def test_only_the_proceed_button_starts_the_run():
    s = _system()
    assert "A plain yes, or the Proceed button, starts the run" not in s
    assert "Only the Proceed button starts the run; no message does." in s


def test_a_volunteered_cell_count_is_kept_as_the_users_note():
    s = _system()
    assert "without recording it" not in s
    assert "if the user volunteers a count, pass their words as a user_note_quotes entry" in s
