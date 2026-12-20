"""CFDREQ-37 (rulebook 122): the flow conditions are asked AFTER the plan, not before it - the reader of a stored
conversation.

(The chat side - the plan first, then the question under it, OK / Resolve the wall / typed conditions redoing the plan
- was the intake's on a 3D flow from a CAD or triangle upload. Every such part is Opus's from the upload on, and Opus
settles the fluid, the speed and the wall in its own plan (lead decision 10, 20 Dec): those chat tests went with it.)"""
from __future__ import annotations

from tests.unit.agents.intake import flow_steps as FS

from meshpipeline.agents.intake import flow


def test_a_stored_conversation_with_the_question_before_the_plan_still_reads():
    old = [{"role": "assistant", "content": "What flows through it, and how fast? I'd go with water at 20 °C at 1 m/s at "
                                            "the inlet, with wall functions (y⁺ 30–300) - OK, or tell me what to change."}]
    assert FS.steps(old) == [flow.FLOW_QUESTION] and flow.is_conditions_question(old[0]["content"])
