# Responsibility: Verify a model turn never erases a mark on the session's gate that it does not own.
# Boundaries: the turn's gate patch alone (agents/intake/turn._gate_patch), no model and no store.
from __future__ import annotations

import dataclasses

import meshpipeline.agents.intake.turn as turn
from meshpipeline.agents.intake import plan_talk as PT


def test_a_model_turn_carries_the_marks_it_does_not_own():
    waiting = {"text": "4 elements through this", "turns": 1}
    gate = {"selection": {"id": "s"}, "admission": None, "approval": None, PT.WAITING: waiting}
    state = {"job_id": "j", "session_id": "s", "user_id": "u", "intake_gate": gate,
             "messages": [{"role": "user", "content": "no idea"}]}
    ctx = turn.hydrate(state, state["messages"])
    patch = turn._gate_patch(ctx)
    assert patch[PT.WAITING] == waiting
    assert set(turn.MODEL_GATE_KEYS) <= set(patch)
    # what the model owns it still writes: a selection it replaced is the new one
    assert turn._gate_patch(dataclasses.replace(ctx, selection={"id": "t"}))["selection"] == {"id": "t"}
