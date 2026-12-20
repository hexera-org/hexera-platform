# Responsibility: Verify the FEA analysis read from the user's words after the old "What will you analyze?" question
#       (no longer asked - render first, 10 Dec): a named analysis wins, a question takes nothing.
# Boundaries: pure over messages; no model.
from __future__ import annotations

from meshpipeline.agents.intake import flow


def _asked_then(*users):
    msgs = [{"role": "assistant", "content": "Geometry received. What are you meshing this for?"},
            {"role": "user", "content": "FEA"},
            {"role": "user", "content": flow._stage_continue()},
            {"role": "assistant", "content": "What will you analyze?"}]
    return msgs + [{"role": "user", "content": u} for u in users]


def test_a_named_analysis_wins_and_a_question_takes_nothing():
    assert flow.analysis_said(_asked_then()) == ""
    assert flow.analysis_said(_asked_then("Proceed", "make it modal")) == "modal"
    assert flow.analysis_said(_asked_then("buckling")) == "buckling"
    # a question is still a question: nothing taken
    assert flow.analysis_said(_asked_then("what's the difference?")) == ""
